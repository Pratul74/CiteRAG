import uuid

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10_000)
    top_k: int | None = Field(default=None, ge=1, le=20)
    document_ids: list[uuid.UUID] | None = None
    conversation_id: uuid.UUID | None = None
    idempotency_key: str = Field(min_length=8, max_length=128)


class UploadedDocument(BaseModel):
    document_id: uuid.UUID
    filename: str
    chunks: int = 0
    status: str = "pending"
    status_url: str


class DocumentIngestionStatus(BaseModel):
    document_id: uuid.UUID
    filename: str
    status: str
    chunks: int = 0
    error_code: str | None = None
    error_reason: str | None = None


class Citation(BaseModel):
    source_id: int
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    content: str
    score: float
    citation: str
    page_number: int | None = None


class AnswerPoint(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    heading: str = Field(description="Short label, 2-5 words")
    detail: str = Field(description="One or two sentences grounded in the context")
    source_ids: list[StrictInt] = Field(description="Source numbers supporting this point")

class StructuredAnswer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    found: bool = Field(description="False if the context does not contain the answer")
    summary: str = Field(description="One-sentence direct answer")
    points: list[AnswerPoint] = Field(default_factory=list, description="Distinct supporting points")

class AskResponse(BaseModel):

    model_config = ConfigDict(strict=True, extra="forbid")

    found: bool = False
    summary: str = ""
    points: list[AnswerPoint] = Field(default_factory=list)
    citations: list[Citation]
    conversation_id: uuid.UUID
    answer: str
