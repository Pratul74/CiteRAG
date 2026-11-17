import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field

from core import settings


class ChunkCreate(BaseModel):
    document_id: uuid.UUID
    chunk_index: int = Field(ge=0)
    content: str = Field(min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    start_char: int | None = Field(default=None, ge=0)
    end_char: int | None = Field(default=None, ge=0)
    meta: dict = Field(default_factory=dict)
    embedding: list[float] | None = Field(
        default=None, min_length=settings.EMBEDDING_DIMENSION, max_length=settings.EMBEDDING_DIMENSION
    )
    embedding_model: str | None = None


class ChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    content: str
    page_number: int | None
    start_char: int | None
    end_char: int | None
    meta: dict
    embedding_model: str | None
    created_at: datetime.datetime

class ChunkSearchResult(ChunkRead):
    score: float = Field(ge=-1, le=1)
