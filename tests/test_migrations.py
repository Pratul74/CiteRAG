from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
import unittest
from uuid import uuid4

import asyncpg
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.engine import make_url

import rag.pipeline as rag_pipeline
from core.config import settings
from models import Chunk, Document
from rag.pipeline import RAGPipeline


ADMIN_URL_ENV = "CITERAG_MIGRATION_TEST_ADMIN_URL"
PREVIOUS_REVISION = "f7a8b9c0d1e2"
HEAD_REVISION = "g8a9b0c1d2e3"


@unittest.skipUnless(os.getenv(ADMIN_URL_ENV), f"Set {ADMIN_URL_ENV} to run PostgreSQL migration checks")
class MigrationLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        admin_url = make_url(os.environ[ADMIN_URL_ENV])
        if admin_url.get_backend_name() != "postgresql":
            raise ValueError(f"{ADMIN_URL_ENV} must be a PostgreSQL URL")
        cls.database_name = f"citerag_migration_test_{uuid4().hex}"
        cls.admin_url = admin_url.set(drivername="postgresql").render_as_string(hide_password=False)
        cls.test_url = admin_url.set(
            drivername="postgresql+asyncpg", database=cls.database_name
        ).render_as_string(hide_password=False)
        cls.test_asyncpg_url = admin_url.set(
            drivername="postgresql", database=cls.database_name
        ).render_as_string(hide_password=False)

        async def create_database():
            connection = await asyncpg.connect(cls.admin_url)
            try:
                await connection.execute(f'CREATE DATABASE "{cls.database_name}"')
            finally:
                await connection.close()

        asyncio.run(create_database())
        cls.old_migration_url = os.environ.get("CITERAG_MIGRATION_DATABASE_URL")
        os.environ["CITERAG_MIGRATION_DATABASE_URL"] = cls.test_url
        cls.config = Config("alembic.ini")

    @classmethod
    def tearDownClass(cls):
        if cls.old_migration_url is None:
            os.environ.pop("CITERAG_MIGRATION_DATABASE_URL", None)
        else:
            os.environ["CITERAG_MIGRATION_DATABASE_URL"] = cls.old_migration_url

        async def drop_database():
            connection = await asyncpg.connect(cls.admin_url)
            try:
                await connection.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = $1 AND pid <> pg_backend_pid()",
                    cls.database_name,
                )
                await connection.execute(f'DROP DATABASE IF EXISTS "{cls.database_name}"')
            finally:
                await connection.close()

        asyncio.run(drop_database())

    def current_revision(self) -> str:
        async def read_revision():
            connection = await asyncpg.connect(self.test_asyncpg_url)
            try:
                return await connection.fetchval("SELECT version_num FROM alembic_version")
            finally:
                await connection.close()

        return asyncio.run(read_revision())

    def test_fresh_upgrade_previous_version_upgrade_and_downgrade(self):
        command.upgrade(self.config, "head")
        self.assertEqual(self.current_revision(), HEAD_REVISION)
        command.check(self.config)
        self._verify_backup_restore()

    def _verify_backup_restore(self):
        """Dump migrated fixture data, restore to a second disposable database."""
        dump_exe = os.getenv("CITERAG_PG_DUMP") or shutil.which("pg_dump")
        restore_exe = os.getenv("CITERAG_PG_RESTORE") or shutil.which("pg_restore")
        if not dump_exe or not restore_exe:
            candidate = r"C:\Program Files\PostgreSQL\18\bin"
            dump_exe = dump_exe or os.path.join(candidate, "pg_dump.exe")
            restore_exe = restore_exe or os.path.join(candidate, "pg_restore.exe")
        if not os.path.isfile(dump_exe) or not os.path.isfile(restore_exe):
            self.skipTest("pg_dump and pg_restore are required for backup/restore verification")

        restore_name = f"citerag_restore_test_{uuid4().hex}"
        restore_url = make_url(self.test_asyncpg_url).set(database=restore_name).render_as_string(hide_password=False)

        async def create_restore_database():
            connection = await asyncpg.connect(self.admin_url)
            try:
                await connection.execute(f'CREATE DATABASE "{restore_name}"')
            finally:
                await connection.close()

        asyncio.run(create_restore_database())
        url = make_url(self.admin_url)
        process_env = os.environ.copy()
        if url.password:
            process_env["PGPASSWORD"] = url.password
        if url.query.get("sslmode"):
            process_env["PGSSLMODE"] = str(url.query["sslmode"])
        connection_args = ["--host", url.host or "localhost", "--username", url.username or ""]
        if url.port:
            connection_args += ["--port", str(url.port)]
        try:
            with tempfile.TemporaryDirectory(prefix="citerag-backup-test-") as temp_dir:
                dump_path = os.path.join(temp_dir, "citerag.dump")
                async def seed_fixture():
                    connection = await asyncpg.connect(self.test_asyncpg_url)
                    try:
                        await connection.execute(
                            "INSERT INTO document (id, title, source, owner_id, ingestion_status, ingestion_attempts) "
                            "VALUES ($1, $2, $3, $4, $5, $6)",
                            uuid4(), "restore-fixture.txt", "restore-fixture.txt", "restore-owner", "ready", 0,
                        )
                    finally:
                        await connection.close()
                asyncio.run(seed_fixture())

                dump_result = subprocess.run([
                    dump_exe, "--format=custom", "--file", dump_path, *connection_args,
                    "--dbname", self.database_name,
                ], env=process_env, capture_output=True, text=True)
                self.assertEqual(dump_result.returncode, 0, "pg_dump failed for disposable database")
                restore_result = subprocess.run([
                    restore_exe, "--exit-on-error", "--no-owner", *connection_args,
                    "--dbname", restore_name, dump_path,
                ], env=process_env, capture_output=True, text=True)
                self.assertEqual(restore_result.returncode, 0, "pg_restore failed for disposable database")

                async def verify_restore():
                    connection = await asyncpg.connect(restore_url)
                    try:
                        version = await connection.fetchval("SELECT version_num FROM alembic_version")
                        title = await connection.fetchval("SELECT title FROM document WHERE title = $1", "restore-fixture.txt")
                        return version, title
                    finally:
                        await connection.close()
                self.assertEqual(asyncio.run(verify_restore()), (HEAD_REVISION, "restore-fixture.txt"))
        finally:
            async def drop_restore_database():
                connection = await asyncpg.connect(self.admin_url)
                try:
                    await connection.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = $1 AND pid <> pg_backend_pid()", restore_name,
                    )
                    await connection.execute(f'DROP DATABASE IF EXISTS "{restore_name}"')
                finally:
                    await connection.close()
            asyncio.run(drop_restore_database())

    def test_pipeline_ingestion_persists_chunks_idempotently(self):
        command.upgrade(self.config, "head")
        engine = create_async_engine(self.test_url)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        original_session_factory = rag_pipeline.AsyncSessionLocal
        rag_pipeline.AsyncSessionLocal = session_factory

        class FakeEmbeddingModel:
            model = "migration-test-embedding"

            async def aembed_batch(self, texts):
                return [[1.0] + [0.0] * (settings.EMBEDDING_DIMENSION - 1) for _ in texts]

            async def aembed(self, text):
                return [1.0] + [0.0] * (settings.EMBEDDING_DIMENSION - 1)

        document_id = uuid4()
        pipeline = RAGPipeline(embedding_model=FakeEmbeddingModel())

        async def ingest_twice_and_count():
            async with session_factory() as session:
                session.add(Document(
                    id=document_id,
                    title="pipeline-fixture.txt",
                    source="pipeline-fixture.txt",
                    ingestion_status="processing",
                    owner_id="user-a",
                ))
                await session.commit()

            first_id, first_chunks = await pipeline.ingest_bytes(
                b"The first fixture passage is indexed.",
                "pipeline-fixture.txt",
                document_id=document_id,
            )
            second_id, second_chunks = await pipeline.ingest_bytes(
                b"The replacement fixture passage is indexed.",
                "pipeline-fixture.txt",
                document_id=document_id,
            )
            other_document_id = uuid4()
            async with session_factory() as session:
                session.add(Document(
                    id=other_document_id, title="other-user.txt", source="other-user.txt",
                    ingestion_status="processing", owner_id="user-b",
                ))
                await session.commit()
            await pipeline.ingest_bytes(
                b"This passage belongs to another owner.", "other-user.txt",
                document_id=other_document_id,
            )
            owned_search = await pipeline.search("fixture query", owner_id="user-a")
            async with session_factory() as session:
                count = await session.scalar(
                    select(func.count(Chunk.id)).where(Chunk.document_id == document_id)
                )
                contents = list((await session.execute(
                    select(Chunk.content).where(Chunk.document_id == document_id)
                )).scalars())
            return first_id, first_chunks, second_id, second_chunks, count, contents, owned_search, other_document_id

        try:
            first_id, first_chunks, second_id, second_chunks, count, contents, owned_search, other_document_id = asyncio.run(
                ingest_twice_and_count()
            )
        finally:
            rag_pipeline.AsyncSessionLocal = original_session_factory
            asyncio.run(engine.dispose())

        self.assertEqual(first_id, document_id)
        self.assertEqual(second_id, document_id)
        self.assertGreaterEqual(len(first_chunks), 1)
        self.assertGreaterEqual(len(second_chunks), 1)
        self.assertEqual(count, len(second_chunks))
        self.assertTrue(all("replacement" in content for content in contents))
        self.assertTrue(owned_search)
        self.assertTrue(all(result.document_id == document_id for result in owned_search))
        self.assertNotIn(other_document_id, {result.document_id for result in owned_search})

        command.downgrade(self.config, PREVIOUS_REVISION)
        self.assertEqual(self.current_revision(), PREVIOUS_REVISION)

        command.upgrade(self.config, "head")
        self.assertEqual(self.current_revision(), HEAD_REVISION)
        command.check(self.config)


if __name__ == "__main__":
    unittest.main()

