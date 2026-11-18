from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable
from uuid import UUID

from sqlalchemy import delete, select, update

from core.config import settings
from db.session import AsyncSessionLocal
from models import Chunk, Document
from rag.loaders.exceptions import LoaderError
from rag.pipeline import RAGPipeline
from services.uploads import stored_upload_path
from services.observability import emit_event, increment, record_duration


logger = logging.getLogger(__name__)


async def process_ingestion_job(document_id: UUID, pipeline: RAGPipeline) -> None:
    while True:
        async with AsyncSessionLocal() as session:
            claim = await session.execute(
                update(Document)
                .where(
                    Document.id == document_id,
                    Document.ingestion_status == "pending",
                    Document.ingestion_attempts < settings.INGESTION_MAX_ATTEMPTS,
                )
                .values(
                    ingestion_status="processing",
                    ingestion_attempts=Document.ingestion_attempts + 1,
                    ingestion_error_code=None,
                    ingestion_error_reason=None,
                )
                .returning(Document.title, Document.storage_key, Document.ingestion_attempts)
            )
            row = claim.one_or_none()
            await session.commit()
        if row is None:
            return

        title, storage_key, attempt_count = row
        attempt_started = time.perf_counter()
        outcome = "ready"
        error_code = None
        try:
            if not storage_key:
                raise LoaderError(
                    "The stored upload is unavailable. Upload the file again.",
                    code="upload_missing",
                )
            file_path = stored_upload_path(storage_key)
            if not file_path.is_file():
                raise LoaderError(
                    "The stored upload is unavailable. Upload the file again.",
                    code="upload_missing",
                )
            contents = await asyncio.to_thread(file_path.read_bytes)
            await pipeline.ingest_bytes(contents, title, document_id=document_id)

            async with AsyncSessionLocal() as session:
                document = await session.get(Document, document_id)
                if document is None:
                    return
                document.ingestion_status = "ready"
                document.ingestion_error_code = None
                document.ingestion_error_reason = None
                document.storage_key = None
                await session.commit()
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Processed upload spool file could not be removed", extra={"document_id": str(document_id)})
            return
        except asyncio.CancelledError:
            outcome = "interrupted"
            raise
        except Exception as exc:
            if isinstance(exc, LoaderError):
                error_code = exc.code
                error_reason = str(exc)
            else:
                logger.warning(
                    "Document ingestion attempt failed: %s",
                    type(exc).__name__,
                    extra={"document_id": str(document_id)},
                )
                error_code = "ingestion_failed"
                error_reason = "The document could not be processed. Retry or upload it again."

            is_terminal = attempt_count >= settings.INGESTION_MAX_ATTEMPTS
            outcome = "failed" if is_terminal else "retrying"
            increment("errors", error_code)
            async with AsyncSessionLocal() as session:
                await session.execute(delete(Chunk).where(Chunk.document_id == document_id))
                document = await session.get(Document, document_id)
                if document is not None:
                    document.ingestion_status = "failed" if is_terminal else "pending"
                    document.ingestion_error_code = error_code
                    document.ingestion_error_reason = error_reason
                await session.commit()

            if is_terminal:
                return
            delay = settings.INGESTION_RETRY_DELAY_SECONDS * (2 ** (attempt_count - 1))
            if delay:
                await asyncio.sleep(delay)
        finally:
            elapsed = time.perf_counter() - attempt_started
            record_duration("ingestion", elapsed)
            emit_event(
                "ingestion_attempt", document_id=str(document_id), attempt=attempt_count,
                outcome=outcome, error_code=error_code,
            )


async def resume_interrupted_ingestions(pipeline_factory: Callable[[], RAGPipeline]) -> None:
    async with AsyncSessionLocal() as session:
        await session.execute(
            update(Document)
            .where(
                Document.ingestion_status == "processing",
                Document.ingestion_attempts >= settings.INGESTION_MAX_ATTEMPTS,
            )
            .values(
                ingestion_status="failed",
                ingestion_error_code="ingestion_interrupted",
                ingestion_error_reason="Processing stopped before it could finish. Retry or upload again.",
            )
        )
        await session.execute(
            update(Document)
            .where(
                Document.ingestion_status == "processing",
                Document.ingestion_attempts < settings.INGESTION_MAX_ATTEMPTS,
            )
            .values(ingestion_status="pending")
        )
        await session.commit()
        result = await session.execute(
            select(Document.id).where(
                Document.ingestion_status == "pending",
                Document.ingestion_attempts < settings.INGESTION_MAX_ATTEMPTS,
            )
        )
        document_ids = list(result.scalars())

    if document_ids:
        pipeline = pipeline_factory()
        for document_id in document_ids:
            await process_ingestion_job(document_id, pipeline)
