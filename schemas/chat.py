import uuid

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10_000)
    top_k: int = Field(default=5, ge=1, le=20)
    document_ids: list[uuid.UUID] | None = None
    conversation_id: uuid.UUID | None = None


class UploadedDocument(BaseModel):
    document_id: uuid.UUID
    filename: str
    chunks: int


class Citation(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    content: str
    score: float
    citation: str


class AskResponse(BaseModel):
    answer: str
    citations: list[Citation]
    conversation_id: uuid.UUID
