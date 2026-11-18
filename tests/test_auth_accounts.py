from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import api.main as api_main
import services.auth as auth_service
from core.config import settings
from db.database import Base
from models import AskRequestRecord, AuthSession, AuthUser, Chunk, Conversation, Document, Message
from services.auth import reset_rate_limits
from services.passwords import verify_password


class AuthAccountTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="citerag-auth-test-")
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp_dir.name) / 'auth.sqlite3'}")
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        tables = [
            Document.__table__, Chunk.__table__, Conversation.__table__, Message.__table__,
            AskRequestRecord.__table__, AuthUser.__table__, AuthSession.__table__,
        ]

        async def create_schema():
            async with self.engine.begin() as connection:
                await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        asyncio.run(create_schema())

        self.old_api_sessions = api_main.AsyncSessionLocal
        self.old_auth_sessions = auth_service.AsyncSessionLocal
        api_main.AsyncSessionLocal = self.session_factory
        auth_service.AsyncSessionLocal = self.session_factory
        async def no_op(*args, **kwargs):
            return None
        self.recovery_patch = patch.object(api_main, "resume_interrupted_ingestions", no_op)
        self.close_db_patch = patch.object(api_main, "close_db", no_op)
        self.recovery_patch.start()
        self.close_db_patch.start()
        self.token_patch = patch.object(settings, "CITERAG_AUTH_TOKENS", "{}")
        self.token_patch.start()
        reset_rate_limits()
        self.client = TestClient(api_main.app)

    def tearDown(self):
        self.client.close()
        self.token_patch.stop()
        reset_rate_limits()
        api_main.AsyncSessionLocal = self.old_api_sessions
        auth_service.AsyncSessionLocal = self.old_auth_sessions
        self.recovery_patch.stop()
        self.close_db_patch.stop()
        asyncio.run(self.engine.dispose())
        self.temp_dir.cleanup()

    def test_register_login_and_logout_issue_and_revoke_sessions(self):
        password = "correct horse battery staple"
        registered = self.client.post("/api/v1/auth/register", json={
            "username": "Alice_1", "password": password,
        })
        self.assertEqual(registered.status_code, 201)
        first = registered.json()
        self.assertEqual(first["user"]["username"], "alice_1")
        self.assertEqual(first["token_type"], "bearer")
        self.assertNotIn("password", first)

        async def get_hash_and_expiry():
            async with self.session_factory() as session:
                user = (await session.execute(select(AuthUser).where(AuthUser.username == "alice_1"))).scalar_one()
                auth_session = (await session.execute(select(AuthSession).where(AuthSession.user_id == user.id))).scalar_one()
                return user.password_hash, auth_session.expires_at
        stored_hash, expiry = asyncio.run(get_hash_and_expiry())
        self.assertTrue(stored_hash.startswith("scrypt$"))
        self.assertNotEqual(stored_hash, password)
        self.assertTrue(verify_password(password, stored_hash))

        authenticated_client = TestClient(api_main.app, headers={
            "Authorization": f"Bearer {first['access_token']}",
        })
        try:
            self.assertEqual(authenticated_client.get("/api/v1/conversations").status_code, 200)
        finally:
            authenticated_client.close()

        login = self.client.post("/api/v1/auth/login", json={
            "username": "ALICE_1", "password": password,
        })
        self.assertEqual(login.status_code, 200)
        self.assertNotEqual(login.json()["access_token"], first["access_token"])
        wrong_password = self.client.post("/api/v1/auth/login", json={
            "username": "alice_1", "password": "wrong password with enough length",
        })
        self.assertEqual(wrong_password.status_code, 401)
        self.assertEqual(wrong_password.json()["detail"]["code"], "invalid_credentials")

        duplicate = self.client.post("/api/v1/auth/register", json={
            "username": "ALICE_1", "password": password,
        })
        self.assertEqual(duplicate.status_code, 409)
        logout = authenticated_client = TestClient(api_main.app, headers={
            "Authorization": f"Bearer {login.json()['access_token']}",
        })
        try:
            self.assertEqual(authenticated_client.post("/api/v1/auth/logout").status_code, 204)
            self.assertEqual(authenticated_client.get("/api/v1/conversations").status_code, 401)
        finally:
            authenticated_client.close()

    def test_registration_enforces_password_and_login_rate_limits(self):
        short_password = self.client.post("/api/v1/auth/register", json={
            "username": "shortpass", "password": "short",
        })
        self.assertEqual(short_password.status_code, 422)
        with patch.object(settings, "AUTH_RATE_LIMIT_PER_MINUTE", 1):
            reset_rate_limits()
            first = self.client.post("/api/v1/auth/login", json={
                "username": "missing", "password": "long enough password",
            })
            second = self.client.post("/api/v1/auth/login", json={
                "username": "missing", "password": "long enough password",
            })
        self.assertEqual(first.status_code, 401)
        self.assertEqual(second.status_code, 429)
        self.assertIn("retry-after", second.headers)

    def test_expired_session_is_rejected(self):
        registered = self.client.post("/api/v1/auth/register", json={
            "username": "expire_me", "password": "correct horse battery staple",
        })
        token = registered.json()["access_token"]

        async def expire():
            async with self.session_factory() as session:
                auth_session = (await session.execute(select(AuthSession))).scalar_one()
                auth_session.expires_at = auth_session.created_at
                await session.commit()
        asyncio.run(expire())
        expired_client = TestClient(api_main.app, headers={"Authorization": f"Bearer {token}"})
        try:
            self.assertEqual(expired_client.get("/api/v1/conversations").status_code, 401)
        finally:
            expired_client.close()


if __name__ == "__main__":
    unittest.main()
