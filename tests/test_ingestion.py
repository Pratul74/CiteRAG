from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from unittest.mock import patch as mock_patch

import pymupdf
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import api.main as api_main
import services.ingestion as ingestion_service
from core.config import settings
from db.database import Base
from models import Chunk, Document
from rag.loaders.exceptions import LoaderError
from rag.loaders.pdf import PDFLoader
from rag.pipeline import RAGPipeline
from services.uploads import sanitize_filename
from services.auth import reset_rate_limits


class SuccessfulPipeline:
    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.observed_statuses: list[str] = []

    async def ingest_bytes(self, contents, filename, *, document_id):
        async with self.session_factory() as session:
            document = await session.get(Document, document_id)
            self.observed_statuses.append(document.ingestion_status)
            session.add(Chunk(
                id=uuid4(), document_id=document_id, chunk_index=0,
                content="Indexed fixture text.", page_number=None, start_char=None,
                end_char=None, meta={}, embedding=None, embedding_model="fake",
                created_at=datetime.now(timezone.utc),
            ))
            await session.commit()
        return document_id, []


class FailingPipeline(SuccessfulPipeline):
    async def ingest_bytes(self, contents, filename, *, document_id):
        await super().ingest_bytes(contents, filename, document_id=document_id)
        raise LoaderError("The PDF is malformed or truncated. Upload a readable PDF.", code="invalid_pdf")


class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="citerag-ingestion-test-")
        self.root = Path(self.temp_dir.name)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.root / 'ingestion.sqlite3'}")
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async def create_schema():
            async with self.engine.begin() as connection:
                await connection.run_sync(lambda sync_connection: Base.metadata.create_all(
                    sync_connection, tables=[Document.__table__, Chunk.__table__]
                ))

        asyncio.run(create_schema())
        self.pipeline = SuccessfulPipeline(self.session_factory)
        self.original_api_session_factory = api_main.AsyncSessionLocal
        self.original_service_session_factory = ingestion_service.AsyncSessionLocal
        api_main.AsyncSessionLocal = self.session_factory
        ingestion_service.AsyncSessionLocal = self.session_factory
        self.original_pipeline = api_main._pipeline
        self.tokens_patcher = mock_patch.object(settings, "CITERAG_AUTH_TOKENS", '{"test-user":"test-token"}')
        self.tokens_patcher.start()
        reset_rate_limits()
        api_main.app.dependency_overrides[api_main.get_pipeline] = lambda: self.pipeline
        self.settings_patches = [
            patch.object(settings, "UPLOAD_STORAGE_DIR", self.root / "private-uploads"),
            patch.object(settings, "MAX_UPLOAD_BYTES", 64),
            patch.object(settings, "INGESTION_MAX_ATTEMPTS", 1),
            patch.object(settings, "INGESTION_RETRY_DELAY_SECONDS", 0),
        ]
        for patcher in self.settings_patches:
            patcher.start()
        self.client = TestClient(api_main.app, headers={"Authorization": "Bearer test-token"})

    def tearDown(self):
        self.client.close()
        self.tokens_patcher.stop()
        reset_rate_limits()
        api_main.app.dependency_overrides.pop(api_main.get_pipeline, None)
        api_main.AsyncSessionLocal = self.original_api_session_factory
        ingestion_service.AsyncSessionLocal = self.original_service_session_factory
        api_main._pipeline = self.original_pipeline
        for patcher in reversed(self.settings_patches):
            patcher.stop()
        asyncio.run(self.engine.dispose())
        self.temp_dir.cleanup()

    def test_upload_rejects_oversized_and_type_mismatch(self):
        oversized = self.client.post(
            "/api/v1/documents/upload",
            files={"file": ("large.txt", b"x" * 65, "text/plain")},
        )
        self.assertEqual(oversized.status_code, 413)

        disguised_pdf = self.client.post(
            "/api/v1/documents/upload",
            files={"file": ("document.txt", b"%PDF-1.7\n", "text/plain")},
        )
        self.assertEqual(disguised_pdf.status_code, 415)
        self.assertEqual(sanitize_filename(r"..\private\notes.txt"), "notes.txt")

    def test_upload_rate_limit_returns_retry_after(self):
        with mock_patch.object(settings, "UPLOAD_RATE_LIMIT_PER_HOUR", 1):
            reset_rate_limits()
            first = self.client.post("/api/v1/documents/upload", files={
                "file": ("first.txt", b"first readable fixture", "text/plain"),
            })
            second = self.client.post("/api/v1/documents/upload", files={
                "file": ("second.txt", b"second readable fixture", "text/plain"),
            })
        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 429)
        self.assertIn("retry-after", second.headers)

    def test_text_upload_returns_pending_then_status_reports_ready(self):
        response = self.client.post(
            "/api/v1/documents/upload",
            files={"file": ("../notes.txt", b"A readable text file.", "application/octet-stream")},
        )
        self.assertEqual(response.status_code, 202)
        body = response.json()
        self.assertEqual(body["filename"], "notes.txt")
        self.assertEqual(body["status"], "pending")
        self.assertIn(body["status"], {"pending", "processing", "ready", "failed"})
        self.assertEqual(self.pipeline.observed_statuses, ["processing"])

        status_response = self.client.get(body["status_url"])
        self.assertEqual(status_response.status_code, 200)
        status_body = status_response.json()
        self.assertEqual(status_body["status"], "ready")
        self.assertEqual(status_body["chunks"], 1)
        self.assertIsNone(status_body["error_reason"])
        self.assertEqual(list((self.root / "private-uploads").iterdir()), [])

    def test_corrupt_pdf_upload_reports_terminal_processing_error(self):
        self.pipeline = RAGPipeline(embedding_model=object())
        response = self.client.post(
            "/api/v1/documents/upload",
            files={"file": ("truncated.pdf", b"%PDF-1.4\n", "application/pdf")},
        )
        self.assertEqual(response.status_code, 202)
        status_body = self.client.get(response.json()["status_url"]).json()
        self.assertEqual(status_body["status"], "failed")
        self.assertEqual(status_body["error_code"], "invalid_pdf")
        self.assertEqual(
            status_body["error_reason"],
            "The PDF is malformed or truncated. Upload a readable PDF.",
        )

    def test_terminal_job_failure_leaves_no_chunks_and_safe_status(self):
        self.pipeline = FailingPipeline(self.session_factory)
        response = self.client.post(
            "/api/v1/documents/upload",
            files={"file": ("broken.txt", b"Readable enough for type validation.", "text/plain")},
        )
        self.assertEqual(response.status_code, 202)
        body = response.json()
        status_response = self.client.get(body["status_url"])
        self.assertEqual(status_response.status_code, 200)
        status_body = status_response.json()
        self.assertEqual(status_body["status"], "failed")
        self.assertEqual(status_body["error_code"], "invalid_pdf")
        self.assertEqual(
            status_body["error_reason"],
            "The PDF is malformed or truncated. Upload a readable PDF.",
        )

        async def count_chunks():
            async with self.session_factory() as session:
                return await session.scalar(select(func.count(Chunk.id)))

        self.assertEqual(asyncio.run(count_chunks()), 0)

        self.pipeline = SuccessfulPipeline(self.session_factory)
        retry = self.client.post(f"/api/v1/documents/{body['document_id']}/retry")
        self.assertEqual(retry.status_code, 202)
        self.assertEqual(retry.json()["status"], "pending")
        retried_status = self.client.get(body["status_url"]).json()
        self.assertEqual(retried_status["status"], "ready")
        self.assertEqual(retried_status["chunks"], 1)
        self.assertEqual(list((self.root / "private-uploads").iterdir()), [])


class PDFLoaderTests(unittest.TestCase):
    def test_corrupt_and_truncated_pdf_errors_are_specific(self):
        for label, payload in (("malformed", b"not a PDF"), ("truncated", b"%PDF-1.4\n")):
            with self.subTest(kind=label), self.assertRaises(LoaderError) as error:
                PDFLoader().load(payload)
            self.assertEqual(error.exception.code, "invalid_pdf")

    def test_password_protected_pdf_is_rejected(self):
        document = pymupdf.open()
        document.new_page()
        encrypted = document.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner-password",
            user_pw="user-password",
        )
        document.close()
        with self.assertRaises(LoaderError) as error:
            PDFLoader().load(encrypted)
        self.assertEqual(error.exception.code, "encrypted_pdf")

    def test_image_only_or_blank_pdf_reports_no_extractable_text(self):
        document = pymupdf.open()
        document.new_page()
        blank_pdf = document.tobytes()
        document.close()
        with patch.object(PDFLoader, "_ocr_page", return_value=""):
            with self.assertRaises(LoaderError) as error:
                PDFLoader().load(blank_pdf)
        self.assertEqual(error.exception.code, "image_only_pdf")

    def test_page_limit_is_enforced_before_extraction(self):
        document = pymupdf.open()
        document.new_page()
        document.new_page()
        two_page_pdf = document.tobytes()
        document.close()
        with patch.object(settings, "MAX_PDF_PAGES", 1):
            with self.assertRaises(LoaderError) as error:
                PDFLoader().load(two_page_pdf)
        self.assertEqual(error.exception.code, "page_limit_exceeded")


class IngestionLimitTests(unittest.TestCase):
    def test_extracted_text_limit_is_enforced_before_embedding(self):
        pipeline = RAGPipeline.__new__(RAGPipeline)
        extracted = [type("Text", (), {"page_content": "four"})()]
        with patch("rag.pipeline.to_langchain_document", return_value=extracted), \
                patch.object(settings, "MAX_EXTRACTED_TEXT_CHARS", 3):
            with self.assertRaises(LoaderError) as error:
                asyncio.run(RAGPipeline._ingest_loaded(pipeline, object(), "safe.txt", "safe.txt"))
        self.assertEqual(error.exception.code, "extracted_text_limit_exceeded")

    def test_chunk_count_limit_is_enforced_before_embedding(self):
        pipeline = RAGPipeline.__new__(RAGPipeline)
        extracted = [type("Text", (), {"page_content": "small"})()]
        pipeline._split = lambda _: [object(), object()]
        with patch("rag.pipeline.to_langchain_document", return_value=extracted), \
                patch.object(settings, "MAX_EXTRACTED_TEXT_CHARS", 10), \
                patch.object(settings, "MAX_CHUNKS_PER_DOCUMENT", 1):
            with self.assertRaises(LoaderError) as error:
                asyncio.run(RAGPipeline._ingest_loaded(pipeline, object(), "safe.txt", "safe.txt"))
        self.assertEqual(error.exception.code, "chunk_limit_exceeded")


if __name__ == "__main__":
    unittest.main()
