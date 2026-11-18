from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.database import Base
from models import AskRequestRecord, AuthSession, AuthUser, Chunk, Conversation, Document, Message
from services.retention import cleanup_expired_data


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="citerag-retention-")
        self.root = Path(self.temp.name)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.root / 'retention.sqlite3'}")
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async def create_tables():
            async with self.engine.begin() as connection:
                await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[
                    Document.__table__, Chunk.__table__, Conversation.__table__, Message.__table__,
                    AskRequestRecord.__table__, AuthUser.__table__, AuthSession.__table__,
                ]))
        asyncio.run(create_tables())

    def tearDown(self):
        asyncio.run(self.engine.dispose())
        self.temp.cleanup()

    def test_cleanup_removes_old_rows_chunks_spool_files_and_cited_text(self):
        old = datetime.now(timezone.utc) - timedelta(days=40)
        doc_id, chunk_id, conversation_id = uuid4(), uuid4(), uuid4()
        file_path = self.root / f"{doc_id.hex}.txt"
        file_path.write_text("private source bytes", encoding="utf-8")

        async def seed():
            async with self.sessions() as session:
                session.add_all([
                    Document(id=doc_id, title="private.txt", source="private.txt", owner_id="user",
                             storage_key=file_path.name, created_at=old),
                    Chunk(id=chunk_id, document_id=doc_id, chunk_index=0, content="private passage",
                          meta={}, embedding=None, created_at=old),
                    Conversation(id=conversation_id, title="Old chat", owner_id="user", document_ids=[str(doc_id)],
                                 created_at=old, updated_at=datetime.now(timezone.utc)),
                    Message(conversation_id=conversation_id, role="assistant", content="private answer",
                            citations=[{"document_id": str(doc_id), "content": "private passage"}],
                            structured={"found": True, "summary": "private answer", "points": []}, created_at=old),
                    AskRequestRecord(owner_id="user", idempotency_key="retention-test-key",
                                     conversation_id=conversation_id,
                                     response={"answer": "private answer", "citations": [
                                         {"document_id": str(doc_id), "content": "private passage"}
                                     ]}, created_at=old),
                ])
                await session.commit()

        asyncio.run(seed())
        with patch("services.retention.settings.UPLOAD_STORAGE_DIR", self.root):
            result = asyncio.run(cleanup_expired_data(30, self.sessions))
        self.assertEqual(result, {"conversations": 0, "documents": 1, "chunks": 1, "citations": 2})
        self.assertFalse(file_path.exists())

        async def counts():
            async with self.sessions() as session:
                return (
                    await session.scalar(select(func.count(Document.id))),
                    await session.scalar(select(func.count(Chunk.id))),
                    await session.scalar(select(func.count(Message.id))),
                    await session.scalar(select(func.count(AskRequestRecord.id))),
                )
        self.assertEqual(asyncio.run(counts()), (0, 0, 1, 1))

        async def safe_payloads():
            async with self.sessions() as session:
                message = (await session.execute(select(Message))).scalar_one()
                record = (await session.execute(select(AskRequestRecord))).scalar_one()
                return message.content, message.citations, record.response
        message, citations, response = asyncio.run(safe_payloads())
        self.assertNotIn("private", message)
        self.assertEqual(citations, [])
        self.assertEqual(response["citations"], [])
        self.assertFalse(response["found"])

    def test_zero_days_disables_cleanup(self):
        self.assertEqual(asyncio.run(cleanup_expired_data(0, self.sessions)), {
            "conversations": 0, "documents": 0, "chunks": 0, "citations": 0,
        })


if __name__ == "__main__":
    unittest.main()
