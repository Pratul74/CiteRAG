import datetime
import uuid

from pydantic import BaseModel, Field


class ConversationCreate(BaseModel):
    title: str = Field(default="New chat", min_length=1, max_length=200)
    document_ids: list[uuid.UUID] = Field(default_factory=list)


class ConversationSummary(BaseModel):
    id: uuid.UUID
    title: str
    document_ids: list[uuid.UUID]
    created_at: datetime.datetime
    updated_at: datetime.datetime


class MessageRead(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    citations: list[dict]
    created_at: datetime.datetime


class ConversationRead(ConversationSummary):
    messages: list[MessageRead]
