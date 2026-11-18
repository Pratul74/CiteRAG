from __future__ import annotations

import asyncio
import io
import logging
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import api.main as api_main
from api.main import RequestBodyLimitMiddleware
from db.database import Base
from models import AskRequestRecord, Chunk, Conversation, Document, Message
from core.config import settings
from services.auth import reset_rate_limits
from services.ask_errors import AskRateLimited, AskTimeout, AskUpstreamFailure, InvalidModelOutput
from services.observability import metrics_snapshot, reset_metrics
from schemas import AnswerPoint, ChunkSearchResult, StructuredAnswer


class FakePipeline:

    def __init__(self):
        self.histories: list[str] = []
        self.calls = 0
        self.top_ks: list[int] = []

    async def answer_with_sources(self, question, *, k, document_ids, history, owner_id=None):
        self.histories.append(history)
        self.calls += 1
        self.top_ks.append(k)
        if question == "unknown question":
            return StructuredAnswer(found=False, summary="", points=[]), []

        return StructuredAnswer(
            found=True,
            summary="The source says the answer is stable.",
            points=[
                AnswerPoint(
                    heading="Supported",
                    detail="This claim has one real source.",
                    source_ids=[1, 1, 99],
                ),
                AnswerPoint(
                    heading="Invented",
                    detail="This claim cites no retrieved source.",
                    source_ids=[99],
                ),
            ],
        ), [
            ChunkSearchResult(
                id=uuid4(), document_id=uuid4(), chunk_index=0,
                content="Fixture passage one.", page_number=1, start_char=0,
                end_char=24, meta={"title": "fixture.txt", "citation": "fixture.txt, page 1"},
                embedding_model="fake", created_at=datetime.now(timezone.utc), score=0.95,
            ),
            ChunkSearchResult(
                id=uuid4(), document_id=uuid4(), chunk_index=1,
                content="Fixture passage two.", page_number=2, start_char=0,
                end_char=24, meta={"title": "fixture.txt", "citation": "fixture.txt, page 2"},
                embedding_model="fake", created_at=datetime.now(timezone.utc), score=0.75,
            ),
        ]


class AskFlowIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="citerag-ask-test-")
        db_path = Path(self.temp_dir.name) / "ask-flow.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async def create_schema():
            async with self.engine.begin() as connection:
                await connection.run_sync(lambda sync_connection: Base.metadata.create_all(
                    sync_connection,
                    tables=[Conversation.__table__, Document.__table__, Chunk.__table__, Message.__table__, AskRequestRecord.__table__],
                ))

        asyncio.run(create_schema())

        self.original_session_factory = api_main.AsyncSessionLocal
        self.original_pipeline = api_main._pipeline
        self.tokens_patcher = patch.object(settings, "CITERAG_AUTH_TOKENS", '{"user-a":"token-a","user-b":"token-b"}')
        self.tokens_patcher.start()
        reset_rate_limits()
        reset_metrics()
        self.fake_pipeline = FakePipeline()
        api_main.AsyncSessionLocal = self.session_factory
        api_main.app.dependency_overrides[api_main.get_pipeline] = lambda: self.fake_pipeline
        self.client = TestClient(api_main.app, headers={"Authorization": "Bearer token-a"})

    def tearDown(self):
        self.client.close()
        self.tokens_patcher.stop()
        reset_rate_limits()
        reset_metrics()
        api_main.app.dependency_overrides.pop(api_main.get_pipeline, None)
        api_main.AsyncSessionLocal = self.original_session_factory
        api_main._pipeline = self.original_pipeline
        asyncio.run(self.engine.dispose())
        self.temp_dir.cleanup()

    def test_ask_persists_history_filters_citations_and_handles_not_found(self):
        invalid = self.client.post("/api/v1/chat/ask", json={"question": "", "idempotency_key": "invalid-key"})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(self.fake_pipeline.histories, [])

        first_request = {"question": "first question", "top_k": 2, "idempotency_key": "first-question-key"}
        first = self.client.post("/api/v1/chat/ask", json=first_request)
        self.assertEqual(first.status_code, 200)
        first_payload = first.json()
        self.assertEqual(set(first_payload), {
            "found", "summary", "points", "citations", "conversation_id", "answer"
        })
        self.assertTrue(first_payload["found"])
        self.assertEqual(first_payload["summary"], "The source says the answer is stable.")
        self.assertEqual(len(first_payload["points"]), 1)
        self.assertEqual(first_payload["points"][0]["source_ids"], [1])
        self.assertEqual([citation["source_id"] for citation in first_payload["citations"]], [1])
        self.assertNotIn("Invented", first_payload["answer"])
        conversation_id = first_payload["conversation_id"]
        conversation_uuid = UUID(conversation_id)
        replay = self.client.post("/api/v1/chat/ask", json=first_request)
        self.assertEqual(replay.json(), first_payload)
        self.assertEqual(self.fake_pipeline.calls, 1)

        second = self.client.post("/api/v1/chat/ask", json={
            "question": "unknown question", "conversation_id": conversation_id,
            "idempotency_key": "unknown-question-key",
        })
        self.assertEqual(second.status_code, 200)
        second_payload = second.json()
        self.assertEqual(second_payload["conversation_id"], conversation_id)
        self.assertEqual(self.fake_pipeline.top_ks, [2, settings.RETRIEVAL_TOP_K])
        self.assertFalse(second_payload["found"])
        self.assertEqual(second_payload["summary"], "")
        self.assertEqual(second_payload["points"], [])
        self.assertEqual(second_payload["citations"], [])
        self.assertEqual(second_payload["answer"], "I couldn't find the answer in the uploaded document.")
        self.assertIn("user: first question", self.fake_pipeline.histories[1])
        self.assertIn("assistant: The source says the answer is stable.", self.fake_pipeline.histories[1])
        self.assertNotIn("unknown question", self.fake_pipeline.histories[1])

        async def load_rows():
            async with self.session_factory() as session:
                conversation = await session.get(Conversation, conversation_uuid)
                messages_result = await session.execute(
                    select(Message)
                    .where(Message.conversation_id == conversation_uuid)
                    .order_by(Message.created_at, Message.id)
                )
                return conversation, list(messages_result.scalars())

        conversation, messages = asyncio.run(load_rows())
        self.assertEqual(conversation.title, "first question")
        self.assertCountEqual([message.role for message in messages], [
            "user", "assistant", "user", "assistant",
        ])
        first_assistant = next(
            message for message in messages
            if message.role == "assistant" and message.content == first_payload["answer"]
        )
        not_found_assistant = next(
            message for message in messages
            if message.role == "assistant" and message.structured["found"] is False
        )
        self.assertEqual(first_assistant.structured["answer"], first_payload["answer"])
        self.assertEqual(first_assistant.citations[0]["source_id"], 1)
        self.assertEqual(not_found_assistant.citations, [])
        renamed = self.client.patch(f"/api/v1/conversations/{conversation_uuid}", json={"title": "  Evidence review  "})
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["title"], "Evidence review")
        self.assertEqual(self.client.patch(f"/api/v1/conversations/{conversation_uuid}", json={"title": "   "}).status_code, 422)
        other_user = TestClient(api_main.app, headers={"Authorization": "Bearer token-b"})
        try:
            self.assertEqual(other_user.patch(f"/api/v1/conversations/{conversation_uuid}", json={"title": "stolen"}).status_code, 404)
        finally:
            other_user.close()

    def test_authentication_and_cross_user_access_are_hidden(self):
        async def create_user_b_resources():
            async with self.session_factory() as session:
                document = Document(title="private.txt", source="private.txt", owner_id="user-b")
                conversation = Conversation(title="private chat", owner_id="user-b", document_ids=[])
                session.add_all([document, conversation])
                await session.commit()
                return document.id, conversation.id

        document_id, conversation_id = asyncio.run(create_user_b_resources())
        unauthenticated = TestClient(api_main.app)
        try:
            self.assertEqual(unauthenticated.get("/api/v1/conversations").status_code, 401)
            self.assertEqual(unauthenticated.post("/api/v1/documents/upload", files={
                "file": ("a.txt", b"text", "text/plain"),
            }).status_code, 401)
        finally:
            unauthenticated.close()

        self.assertEqual(self.client.get("/api/v1/conversations").json(), [])
        self.assertEqual(self.client.get("/api/v1/documents").json(), [])
        self.assertEqual(self.client.get(f"/api/v1/conversations/{conversation_id}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/v1/conversations/{conversation_id}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/v1/documents/{document_id}/status").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/v1/documents/{document_id}").status_code, 404)
        ask_conversation = self.client.post("/api/v1/chat/ask", json={
            "question": "probe", "conversation_id": str(conversation_id), "idempotency_key": "probe-chat-key",
        })
        self.assertEqual(ask_conversation.status_code, 404)
        ask_document = self.client.post("/api/v1/chat/ask", json={
            "question": "probe", "document_ids": [str(document_id)], "idempotency_key": "probe-doc-key",
        })
        self.assertEqual(ask_document.status_code, 404)

        user_b_client = TestClient(api_main.app, headers={"Authorization": "Bearer token-b"})
        try:
            self.assertEqual([row["id"] for row in user_b_client.get("/api/v1/conversations").json()], [str(conversation_id)])
            self.assertEqual([row["document_id"] for row in user_b_client.get("/api/v1/documents").json()], [str(document_id)])
            self.assertEqual(user_b_client.get(f"/api/v1/conversations/{conversation_id}").status_code, 200)
            self.assertEqual(user_b_client.delete(f"/api/v1/documents/{document_id}").status_code, 204)
        finally:
            user_b_client.close()

    def test_configured_cors_is_explicit_without_credentials(self):
        response = self.client.options("/api/v1/chat/ask", headers={
            "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:5173")
        self.assertNotIn("access-control-allow-credentials", response.headers)

    def test_ask_rate_limit_applies_by_user_and_ip(self):
        with patch.object(settings, "ASK_RATE_LIMIT_PER_MINUTE", 1):
            reset_rate_limits()
            first = self.client.post("/api/v1/chat/ask", json={"question": "first", "idempotency_key": "rate-limit-first"})
            second = self.client.post("/api/v1/chat/ask", json={"question": "second", "idempotency_key": "rate-limit-second"})
            other_user = TestClient(api_main.app, headers={"Authorization": "Bearer token-b"})
            try:
                third = other_user.post("/api/v1/chat/ask", json={"question": "third", "idempotency_key": "rate-limit-third"})
            finally:
                other_user.close()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(third.status_code, 429)
        self.assertIn("retry-after", second.headers)

    def test_failed_generation_persists_nothing_and_returns_typed_error(self):
        class FailingPipeline:
            async def answer_with_sources(self, *args, **kwargs):
                raise AskUpstreamFailure()

        api_main.app.dependency_overrides[api_main.get_pipeline] = lambda: FailingPipeline()
        response = self.client.post("/api/v1/chat/ask", json={
            "question": "A test question", "idempotency_key": "failure-test-key",
        })
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"], {
            "code": "upstream_failure",
            "message": "The answer service could not complete the request. Please try again.",
        })
        self.assertNotIn("raw provider secret", response.text)

        async def counts():
            async with self.session_factory() as session:
                return (
                    await session.scalar(select(func.count(Conversation.id))),
                    await session.scalar(select(func.count(Message.id))),
                    await session.scalar(select(func.count(AskRequestRecord.id))),
                )
        from sqlalchemy import func
        self.assertEqual(asyncio.run(counts()), (0, 0, 0))

        api_main.app.dependency_overrides[api_main.get_pipeline] = lambda: self.fake_pipeline
        retry = self.client.post("/api/v1/chat/ask", json={
            "question": "A test question", "idempotency_key": "failure-test-key",
        })
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(asyncio.run(counts()), (1, 2, 1))

    def test_typed_ask_errors_have_stable_status_and_codes(self):
        failures = [
            (AskTimeout(), 504, "upstream_timeout"),
            (AskRateLimited(), 503, "upstream_rate_limited"),
            (InvalidModelOutput(), 502, "invalid_model_output"),
        ]
        for index, (failure, expected_status, expected_code) in enumerate(failures):
            class FailingPipeline:
                async def answer_with_sources(self, *args, **kwargs):
                    raise failure
            api_main.app.dependency_overrides[api_main.get_pipeline] = lambda: FailingPipeline()
            response = self.client.post("/api/v1/chat/ask", json={
                "question": "Failure mapping test", "idempotency_key": f"error-case-key-{index}",
            })
            self.assertEqual(response.status_code, expected_status)
            self.assertEqual(response.json()["detail"]["code"], expected_code)
            self.assertNotIn("traceback", response.text.lower())

    def test_total_ask_deadline_returns_504_without_persisting_messages(self):
        class SlowPipeline:
            async def answer_with_sources(self, *args, **kwargs):
                await asyncio.sleep(0.05)

        api_main.app.dependency_overrides[api_main.get_pipeline] = lambda: SlowPipeline()
        with patch.object(settings, "ASK_TOTAL_TIMEOUT_SECONDS", 0.001):
            response = self.client.post("/api/v1/chat/ask", json={
                "question": "Deadline test", "idempotency_key": "total-deadline-key",
            })
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json()["detail"]["code"], "upstream_timeout")

        from sqlalchemy import func
        async def counts():
            async with self.session_factory() as session:
                return await session.scalar(select(func.count(Message.id)))
        self.assertEqual(asyncio.run(counts()), 0)

    def test_request_logs_are_content_free_and_include_request_id(self):
        logger = logging.getLogger("citerag.events")
        capture = io.StringIO()
        handler = logging.StreamHandler(capture)
        logger.addHandler(handler)
        try:
            response = self.client.post("/api/v1/chat/ask", headers={"X-Request-ID": "PRIVATE_REQUEST_ID_SENTINEL"}, json={
                "question": "PRIVATE_QUESTION_SENTINEL", "idempotency_key": "observability-key-01",
            })
        finally:
            logger.removeHandler(handler)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers.get("x-request-id"))
        logs = capture.getvalue()
        self.assertIn('"event":"http_request"', logs)
        self.assertIn('"route":"/api/v1/chat/ask"', logs)
        self.assertNotIn("PRIVATE_QUESTION_SENTINEL", logs)
        self.assertNotIn("PRIVATE_REQUEST_ID_SENTINEL", logs)
        self.assertNotIn("Fixture passage one", logs)
        metrics = self.client.get("/metrics").json()
        self.assertGreaterEqual(metrics["durations"]["request"]["count"], 1)

    def test_request_body_limit_rejects_chunked_oversize(self):
        sent = []

        async def app(scope, receive, send):
            raise AssertionError("oversized request reached the app")

        async def receive():
            return {"type": "http.request", "body": b"123456", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "headers": []}
        middleware = RequestBodyLimitMiddleware(app, max_bytes=5)
        asyncio.run(middleware(scope, receive, send))
        self.assertEqual(sent[0]["status"], 413)
        self.assertIn(b"Request body is too large", sent[1]["body"])


if __name__ == "__main__":
    unittest.main()
