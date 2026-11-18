from __future__ import annotations

import argparse
import asyncio
import os
import random
import time
from pathlib import Path
from typing import Iterable
from uuid import UUID

from dotenv import load_dotenv
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.exceptions import OutputParserException
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import ValidationError

from db.session import AsyncSessionLocal
from core.config import settings
from models import Chunk, Document
from rag.adapters import to_langchain_document
from rag.embeddings import MistralEmbedding
from rag.loaders import LoaderFactory
from rag.splitters import SplitterFactory
from rag.vectorstores import PGVectorStore
from schemas import AskResponse, ChunkCreate, ChunkRead, ChunkSearchResult, StructuredAnswer
from sqlalchemy import delete
from rag.loaders.exceptions import LoaderError
from services.ask_errors import AskRateLimited, AskTimeout, AskUpstreamFailure, InvalidModelOutput
from services.observability import (
    emit_event,
    increment,
    record_duration,
    record_retrieval_scores,
    record_token_usage,
)

load_dotenv()


RAG_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """
You are CiteRAG, an AI-powered document assistant.

Answer only from the provided context. Return the required structured object.
If context does not contain the answer, set found=false, summary="", and points=[].
Otherwise provide a one-sentence summary and distinct points. Each point must
cite supporting 1-based source numbers from the context. Do not use markdown.
{repair_guidance}
""",
        ),
        (
            "human",
            "Recent conversation:\n{history}\n\nQuestion:\n{question}\n\nContext:\n{context}",
        ),
    ]
)


class RAGPipeline:
    def __init__(
        self,
        embedding_model: MistralEmbedding | None = None,
        loader_factory: type[LoaderFactory] = LoaderFactory,
        splitter_factory: type[SplitterFactory] = SplitterFactory,
        ef_search: int | None = 100,
    ):
        self.embedding_model = embedding_model or MistralEmbedding()
        self.loader_factory = loader_factory
        self.splitter_factory = splitter_factory
        self.ef_search = ef_search

    async def ingest_file(self, path: str | Path) -> tuple[UUID, list[ChunkRead]]:
        path = Path(path)
        docs = self.loader_factory.load_file(path)
        return await self._ingest_loaded(docs, source=str(path), title=path.name)

    async def ingest_bytes(
        self, contents: bytes, filename: str, document_id: UUID | None = None
    ) -> tuple[UUID, list[ChunkRead]]:
        docs = await asyncio.to_thread(
            self.loader_factory.load_file, contents, filename=filename
        )
        return await self._ingest_loaded(
            docs, source=filename, title=filename, document_id=document_id
        )

    async def ingest_url(self, url: str) -> tuple[UUID, list[ChunkRead]]:
        docs = self.loader_factory.load_url(url)
        title = self._first_title(docs, fallback=url)
        return await self._ingest_loaded(docs, source=url, title=title)

    async def search(
        self,
        query: str,
        k: int | None = None,
        document_ids: list[UUID] | None = None,
        owner_id: str | None = None,
    ) -> list[ChunkSearchResult]:
        started = time.perf_counter()
        try:
            query_embedding = await self.embedding_model.aembed(query)
            async with AsyncSessionLocal() as session:
                store = PGVectorStore(session, self.ef_search)
                results = await store.search(
                    query_embedding,
                    k=k or settings.RETRIEVAL_TOP_K,
                    document_ids=document_ids,
                    owner_id=owner_id,
                    score_threshold=settings.RETRIEVAL_SCORE_THRESHOLD,
                )
            scores = [result.score for result in results]
            record_retrieval_scores(scores)
            emit_event(
                "retrieval_complete", count=len(results),
                score_min=min(scores) if scores else None,
                score_max=max(scores) if scores else None,
                score_mean=(sum(scores) / len(scores)) if scores else None,
            )
            return results
        except Exception:
            increment("errors", "retrieval_failure")
            raise
        finally:
            elapsed = time.perf_counter() - started
            record_duration("retrieval", elapsed)
            emit_event("retrieval_latency", duration_ms=round(elapsed * 1000, 3))

    async def answer(
        self,
        question: str,
        k: int | None = None,
        document_ids: list[UUID] | None = None,
        llm: ChatGoogleGenerativeAI | None = None,
    ) -> str:
        answer, results = await self.answer_with_sources(
            question, k=k, document_ids=document_ids, llm=llm
        )
        return self.render(answer, results)

    async def answer_with_sources(
        self,
        question: str,
        k: int | None = None,
        document_ids: list[UUID] | None = None,
        llm: ChatGoogleGenerativeAI | None = None,
        history: str = "",
        owner_id: str | None = None,
    ) -> tuple[StructuredAnswer, list[ChunkSearchResult]]:
        results = await self.search(question, k=k, document_ids=document_ids, owner_id=owner_id)
        context = self.format_context(results)
        model = llm or ChatGoogleGenerativeAI(
            model=os.getenv("CITERAG_MODEL", "gemini-3.5-flash-lite")
        )
        chain = RAG_PROMPT | model.with_structured_output(StructuredAnswer)
        answer = await self._invoke_structured(
            chain, {"question": question, "context": context, "history": history}
        )
        return answer, results

    async def _invoke_structured(self, chain, values: dict) -> StructuredAnswer:
        repair_guidance = ""
        for repair_attempt in range(2):
            payload = {**values, "repair_guidance": repair_guidance}
            for attempt in range(settings.LLM_MAX_ATTEMPTS):
                usage_handler = UsageMetadataCallbackHandler()
                call_started = time.perf_counter()
                increment("llm_calls")
                try:
                    raw = await asyncio.wait_for(
                        chain.ainvoke(payload, config={"callbacks": [usage_handler]}),
                        timeout=settings.LLM_CALL_TIMEOUT_SECONDS,
                    )
                except (asyncio.TimeoutError, TimeoutError) as exc:
                    if attempt + 1 < settings.LLM_MAX_ATTEMPTS:
                        await self._retry_delay(attempt)
                        continue
                    raise AskTimeout() from exc
                except (ValidationError, OutputParserException):
                    raw = None
                    parse_failed = True
                    break
                except Exception as exc:
                    if self._is_transient(exc) and attempt + 1 < settings.LLM_MAX_ATTEMPTS:
                        await self._retry_delay(attempt)
                        continue
                    if self._is_rate_limited(exc):
                        raise AskRateLimited() from exc
                    raise AskUpstreamFailure() from exc
                else:
                    parse_failed = False
                    try:
                        return StructuredAnswer.model_validate(raw)
                    except (ValidationError, TypeError, ValueError):
                        parse_failed = True
                finally:
                    elapsed = time.perf_counter() - call_started
                    record_duration("llm_call", elapsed)
                    self._record_usage(usage_handler)
                    emit_event("llm_call", duration_ms=round(elapsed * 1000, 3))
                if parse_failed:
                    if repair_attempt == 0:
                        repair_guidance = (
                            "Your previous response did not match the required schema. "
                            "Return only a valid object matching the requested structured schema."
                        )
                        break
                    raise InvalidModelOutput() from None
        raise InvalidModelOutput()

    @staticmethod
    def _record_usage(handler) -> None:
        usage_by_model = getattr(handler, "usage_metadata", {}) or {}
        for usage in usage_by_model.values():
            input_tokens = int(usage.get("input_tokens", 0) or 0)
            output_tokens = int(usage.get("output_tokens", 0) or 0)
            total_tokens = int(usage.get("total_tokens", input_tokens + output_tokens) or 0)
            record_token_usage(input_tokens, output_tokens, total_tokens)

    @staticmethod
    async def _retry_delay(attempt: int) -> None:
        base = settings.LLM_RETRY_BASE_DELAY_SECONDS * (2 ** attempt)
        await asyncio.sleep(base + random.uniform(0, min(base, 0.25)))

    @staticmethod
    def _provider_status(exc: Exception):
        status_code = getattr(exc, "status_code", None) or getattr(exc, "status", None)
        response = getattr(exc, "response", None)
        return status_code or getattr(response, "status_code", None)

    @classmethod
    def _is_rate_limited(cls, exc: Exception) -> bool:
        name = type(exc).__name__.lower()
        code = getattr(exc, "code", None)
        if callable(code):
            try:
                code = code()
            except Exception:
                code = None
        return (
            cls._provider_status(exc) == 429
            or "ratelimit" in name
            or "resourceexhausted" in name
            or "resource_exhausted" in str(code).lower()
        )

    @classmethod
    def _is_transient(cls, exc: Exception) -> bool:
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError)):
            return True
        if cls._provider_status(exc) in {429, 500, 502, 503, 504} or cls._is_rate_limited(exc):
            return True
        name = type(exc).__name__.lower()
        return any(token in name for token in (
            "timeout", "temporar", "unavailable", "serviceunavailable", "internalservererror",
            "connectionerror", "connectionreset", "servererror",
        ))

    async def _ingest_loaded(
        self,
        docs,
        source: str,
        title: str,
        document_id: UUID | None = None,
    ) -> tuple[UUID, list[ChunkRead]]:
        langchain_docs = await asyncio.to_thread(to_langchain_document, docs)
        extracted_chars = sum(len(doc.page_content) for doc in langchain_docs)
        if extracted_chars > settings.MAX_EXTRACTED_TEXT_CHARS:
            raise LoaderError(
                f"Extracted text exceeds the {settings.MAX_EXTRACTED_TEXT_CHARS}-character limit.",
                code="extracted_text_limit_exceeded",
            )
        chunks = await asyncio.to_thread(self._split, langchain_docs)
        if not chunks:
            raise LoaderError("No readable text was found in the uploaded file.", code="no_text_found")
        if len(chunks) > settings.MAX_CHUNKS_PER_DOCUMENT:
            raise LoaderError(
                f"The document exceeds the {settings.MAX_CHUNKS_PER_DOCUMENT}-chunk limit.",
                code="chunk_limit_exceeded",
            )

        embeddings = await self.embedding_model.aembed_batch(
            [chunk.page_content for chunk in chunks]
        )

        async with AsyncSessionLocal() as session:
            if document_id is None:
                document = Document(title=title, source=source, ingestion_status="ready", owner_id="legacy")
                session.add(document)
                await session.flush()
            else:
                document = await session.get(Document, document_id)
                if document is None:
                    raise LoaderError("The document record is unavailable. Upload the file again.", code="document_missing")
                await session.execute(delete(Chunk).where(Chunk.document_id == document_id))

            chunk_rows = [
                ChunkCreate(
                    document_id=document.id,
                    chunk_index=index,
                    content=chunk.page_content,
                    page_number=self._page_number(chunk.metadata),
                    start_char=chunk.metadata.get("start_index"),
                    meta=chunk.metadata,
                    embedding=embeddings[index],
                    embedding_model=getattr(self.embedding_model, "model", None),
                )
                for index, chunk in enumerate(chunks)
            ]

            rows = [Chunk(**chunk.model_dump()) for chunk in chunk_rows]
            session.add_all(rows)
            await session.commit()
            return document.id, [ChunkRead.model_validate(row) for row in rows]

    def _split(self, docs) -> list:
        by_source_type: dict[str, list] = {}
        for doc in docs:
            by_source_type.setdefault(doc.metadata["source_type"], []).append(doc)

        chunks = []
        for source_type, source_docs in by_source_type.items():
            splitter_kwargs = {"chunk_size": settings.CHUNK_SIZE}
            if settings.CHUNK_OVERLAP is not None:
                splitter_kwargs["chunk_overlap"] = settings.CHUNK_OVERLAP
            chunks.extend(self.splitter_factory.get_splitter(
                source_type=source_type, **splitter_kwargs
            ).split(source_docs))
        return chunks

    @staticmethod
    def format_context(results: Iterable[ChunkSearchResult]) -> str:
        blocks = []
        for index, result in enumerate(results, start=1):
            citation = RAGPipeline._citation(result)
            blocks.append(f"[Source {index}] ({citation})\n{result.content}")
        return "\n\n".join(blocks)

    @staticmethod
    def render(answer: StructuredAnswer | AskResponse, results: Iterable[ChunkSearchResult]) -> str:
        if not answer.found:
            return "I couldn't find the answer in the uploaded document."
        result_list = list(results)
        lines = [answer.summary.strip()]
        for index, point in enumerate(answer.points, start=1):
            lines.append(f"{index}. {point.heading}: {point.detail}")
            valid = [sid for sid in point.source_ids if 1 <= sid <= len(result_list)]
            if valid:
                lines.append("   Sources: " + ", ".join(f"[Source {sid}]" for sid in dict.fromkeys(valid)))
        return "\n".join(line for line in lines if line)

    @staticmethod
    def _citation(result: ChunkSearchResult) -> str:
        if result.meta.get("citation"):
            return result.meta["citation"]
        if result.page_number:
            return f"{result.meta.get('title', 'document')}, page {result.page_number}"
        if result.meta.get("page_start") and result.meta.get("page_end"):
            return (
                f"{result.meta.get('title', 'document')}, "
                f"pages {result.meta['page_start']}-{result.meta['page_end']}"
            )
        return result.meta.get("title") or str(result.id)

    @staticmethod
    def _page_number(metadata: dict) -> int | None:
        page = metadata.get("page") or metadata.get("page_start")
        return page if isinstance(page, int) else None

    @staticmethod
    def _first_title(docs, fallback: str) -> str:
        first = docs[0] if isinstance(docs, list) else docs
        return getattr(first, "title", None) or fallback


async def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest and query documents with CiteRAG.")
    parser.add_argument("source", help="File path or URL to ingest.")
    parser.add_argument("--question", "-q", help="Question to answer after ingesting.")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()

    pipeline = RAGPipeline()
    if args.source.startswith(("http://", "https://")):
        document_id, chunks = await pipeline.ingest_url(args.source)
    else:
        document_id, chunks = await pipeline.ingest_file(args.source)

    print(f"Ingested document {document_id} with {len(chunks)} chunks.")

    if args.question:
        answer = await pipeline.answer(
            args.question,
            k=args.top_k,
            document_ids=[document_id],
        )
        print(answer)


if __name__ == "__main__":
    asyncio.run(main())
