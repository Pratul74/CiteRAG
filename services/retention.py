from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from core.config import settings
from db.session import AsyncSessionLocal
from models import AskRequestRecord, Chunk, Conversation, Document, Message
from services.uploads import stored_upload_path


async def remove_document_citations(session, document_id) -> int:
    target = str(document_id)
    removed = 0
    messages = list((await session.execute(select(Message))).scalars())
    for message in messages:
        citations = message.citations or []
        retained = [
            citation for citation in citations
            if not isinstance(citation, dict) or str(citation.get("document_id", "")) != target
        ]
        if len(retained) != len(citations):
            removed += len(citations) - len(retained)
            message.citations = retained
            message.content = "This answer was removed because a cited document was deleted."
            message.structured = {"found": False, "summary": "", "points": []}

    records = list((await session.execute(select(AskRequestRecord))).scalars())
    for record in records:
        response = deepcopy(record.response or {})
        citations = response.get("citations") or []
        retained = [
            citation for citation in citations
            if not isinstance(citation, dict) or str(citation.get("document_id", "")) != target
        ]
        if len(retained) != len(citations):
            removed += len(citations) - len(retained)
            response["citations"] = retained
            response["found"] = False
            response["summary"] = ""
            response["points"] = []
            response["answer"] = "I couldn't find the answer in the retained documents."
            record.response = response
    return removed


async def cleanup_expired_data(
    retention_days: int | None = None,
    session_factory=AsyncSessionLocal,
) -> dict[str, int]:
    days = settings.DATA_RETENTION_DAYS if retention_days is None else retention_days
    if days <= 0:
        return {"conversations": 0, "documents": 0, "chunks": 0, "citations": 0}

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    counts = {"conversations": 0, "documents": 0, "chunks": 0, "citations": 0}
    storage_keys: list[str] = []
    async with session_factory() as session:
        conversations = list((await session.execute(
            select(Conversation).where(Conversation.updated_at < cutoff)
        )).scalars())
        conversation_ids = [conversation.id for conversation in conversations]
        for conversation in conversations:
            await session.delete(conversation)
        counts["conversations"] = len(conversations)
        if conversation_ids:
            await session.execute(delete(AskRequestRecord).where(
                AskRequestRecord.conversation_id.in_(conversation_ids)
            ))

        documents = list((await session.execute(
            select(Document).where(Document.created_at < cutoff)
        )).scalars())
        document_ids = {str(document.id) for document in documents}
        for document in documents:
            if document.storage_key:
                storage_keys.append(document.storage_key)

        if document_ids:
            chunk_ids = list((await session.execute(
                select(Chunk.id).where(Chunk.document_id.in_([document.id for document in documents]))
            )).scalars())
            counts["chunks"] = len(chunk_ids)
            await session.execute(delete(Chunk).where(
                Chunk.document_id.in_([document.id for document in documents])
            ))
            for document in documents:
                counts["citations"] += await remove_document_citations(session, document.id)
                await session.delete(document)
            counts["documents"] = len(documents)

        await session.commit()

    for storage_key in storage_keys:
        stored_upload_path(storage_key).unlink(missing_ok=True)
    return counts
