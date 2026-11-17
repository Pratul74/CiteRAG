import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core import settings
from models import Chunk, Document
from schemas import ChunkCreate, ChunkRead, ChunkSearchResult
from .base import BaseVectorStore


class PGVectorStore(BaseVectorStore):
    def __init__(self, db: AsyncSession, ef_search: int | None = None):
        self.db = db
        self.ef_search = ef_search

    async def add(self, chunks: list[ChunkCreate]) -> list[ChunkRead]:
        if not chunks:
            return []

        missing = [c.chunk_index for c in chunks if c.embedding is None]
        if missing:
            raise ValueError(f"Chunks missing embeddings: indexes {missing}")

        rows = [Chunk(**c.model_dump()) for c in chunks]
        self.db.add_all(rows)
        await self.db.commit()
        await self.db.flush()
        return [ChunkRead.model_validate(r) for r in rows]

    async def search(
        self,
        embedding: list[float],
        k: int = 5,
        document_ids: list[uuid.UUID] | None = None,
        owner_id: str | None = None,
        score_threshold: float | None = None,
    ) -> list[ChunkSearchResult]:
        if len(embedding) != settings.EMBEDDING_DIMENSION:
            raise ValueError(
                f"Expected embedding of length {settings.EMBEDDING_DIMENSION}, got {len(embedding)}"
            )

        if self.ef_search is not None:
            await self.db.execute(
                text(f"SET LOCAL hnsw.ef_search = {int(self.ef_search)}")
            )

        distance = Chunk.embedding.cosine_distance(embedding)

        stmt = (
            select(Chunk, distance.label("distance"))
            .where(Chunk.embedding.is_not(None))
            .order_by(distance)
            .limit(k)
        )
        if document_ids:
            stmt = stmt.where(Chunk.document_id.in_(document_ids))
        if owner_id is not None:
            stmt = stmt.join(Document, Document.id == Chunk.document_id).where(Document.owner_id == owner_id)
        if score_threshold is not None:
            stmt = stmt.where(distance <= 1.0 - score_threshold)

        result = await self.db.execute(stmt)

        return [
            ChunkSearchResult(
                **ChunkRead.model_validate(chunk).model_dump(),
                score=1.0 - dist,
            )
            for chunk, dist in result.all()
        ]
        
