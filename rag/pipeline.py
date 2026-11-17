from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Iterable
from uuid import UUID

from dotenv import load_dotenv
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI

from db.session import AsyncSessionLocal
from rag.adapters import to_langchain_document
from rag.embeddings import MistralEmbedding
from rag.loaders import LoaderFactory
from rag.splitters import SplitterFactory
from rag.vectorstores import PGVectorStore
from repositories import DocumentRepo
from schemas import ChunkCreate, ChunkRead, ChunkSearchResult, DocumentCreate

load_dotenv()


RAG_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """
You are CiteRAG, an AI-powered document assistant.

Answer the user's question only from the provided context. If the context does
not contain the answer, say: "I couldn't find the answer in the uploaded document."
Keep the answer concise and include the citation identifiers that support it.
""",
        ),
        (
            "human",
            "Question:\n{question}\n\nContext:\n{context}",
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
        self, contents: bytes, filename: str
    ) -> tuple[UUID, list[ChunkRead]]:
        docs = self.loader_factory.load_file(contents, filename=filename)
        return await self._ingest_loaded(docs, source=filename, title=filename)

    async def ingest_url(self, url: str) -> tuple[UUID, list[ChunkRead]]:
        docs = self.loader_factory.load_url(url)
        title = self._first_title(docs, fallback=url)
        return await self._ingest_loaded(docs, source=url, title=title)

    async def search(
        self,
        query: str,
        k: int = 5,
        document_ids: list[UUID] | None = None,
    ) -> list[ChunkSearchResult]:
        query_embedding = await self.embedding_model.aembed(query)
        async with AsyncSessionLocal() as session:
            store = PGVectorStore(session, self.ef_search)
            return await store.search(query_embedding, k=k, document_ids=document_ids)

    async def answer(
        self,
        question: str,
        k: int = 5,
        document_ids: list[UUID] | None = None,
        llm: ChatGoogleGenerativeAI | None = None,
    ) -> str:
        answer, _ = await self.answer_with_sources(
            question, k=k, document_ids=document_ids, llm=llm
        )
        return answer

    async def answer_with_sources(
        self,
        question: str,
        k: int = 5,
        document_ids: list[UUID] | None = None,
        llm: ChatGoogleGenerativeAI | None = None,
    ) -> tuple[str, list[ChunkSearchResult]]:
        results = await self.search(question, k=k, document_ids=document_ids)
        context = self.format_context(results)
        model = llm or ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite")
        chain = RAG_PROMPT | model
        response = await chain.ainvoke({"question": question, "context": context})
        content = response.content
        if not isinstance(content, str):
            content = str(content)
        return content, results

    async def _ingest_loaded(
        self,
        docs,
        source: str,
        title: str,
    ) -> tuple[UUID, list[ChunkRead]]:
        langchain_docs = to_langchain_document(docs)
        chunks = self._split(langchain_docs)
        if not chunks:
            raise ValueError(f"No chunks produced for source: {source}")

        embeddings = await self.embedding_model.aembed_batch(
            [chunk.page_content for chunk in chunks]
        )

        async with AsyncSessionLocal() as session:
            document_repo = DocumentRepo(session)
            document = await document_repo.create(
                **DocumentCreate(title=title, source=source).model_dump()
            )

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

            store = PGVectorStore(session, self.ef_search)
            saved_chunks = await store.add(chunk_rows)
            return document.id, saved_chunks

    def _split(self, docs) -> list:
        by_source_type: dict[str, list] = {}
        for doc in docs:
            by_source_type.setdefault(doc.metadata["source_type"], []).append(doc)

        chunks = []
        for source_type, source_docs in by_source_type.items():
            splitter = self.splitter_factory.get_splitter(source_type=source_type)
            chunks.extend(splitter.split(source_docs))
        return chunks

    @staticmethod
    def format_context(results: Iterable[ChunkSearchResult]) -> str:
        blocks = []
        for result in results:
            citation = RAGPipeline._citation(result)
            blocks.append(f"[{citation}]\n{result.content}")
        return "\n\n".join(blocks)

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
