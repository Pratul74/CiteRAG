from contextlib import asynccontextmanager
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator
import asyncio
import uuid
from uuid import UUID

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from core.config import settings
from db.database import engine
from db.session import AsyncSessionLocal, close_db
from rag.pipeline import RAGPipeline
from models import AskRequestRecord, AuthSession, AuthUser, Chunk, Conversation, Document, Message
from schemas import (
    AnswerPoint, AskRequest, AskResponse, AuthTokenResponse, AuthUserSummary, Citation, ConversationCreate, ConversationRead, ConversationRename, Credentials,
    ConversationSummary, DocumentIngestionStatus, MessageRead, StructuredAnswer, UploadedDocument,
)
from services.ingestion import process_ingestion_job, resume_interrupted_ingestions
from services.uploads import (
    UploadValidationError,
    sanitize_filename,
    store_upload,
    stored_upload_path,
    validate_upload_content,
)
from services.auth import (
    enforce_ask_limit, enforce_auth_rate_limit, enforce_upload_limit,
    make_session_token, require_user, revoke_session_token,
)
from services.ask_errors import AskServiceError, AskTimeout, AskUpstreamFailure
from services.passwords import hash_password, verify_password
from services.retention import remove_document_citations
from services.observability import (
    RequestTelemetryMiddleware,
    increment,
    metrics_snapshot,
)


SERVICE_NAME = "citerag"
SERVICE_VERSION = "0.1.0"
_pipeline: RAGPipeline | None = None
_DUMMY_PASSWORD_HASH = hash_password("not-a-real-user-password")


def validate_answer_sources(raw_answer: Any, result_count: int) -> StructuredAnswer:
    try:
        candidate = StructuredAnswer.model_validate(raw_answer)
    except (ValidationError, TypeError, ValueError):
        return StructuredAnswer(found=False, summary="", points=[])

    if not candidate.found or not candidate.points or not candidate.summary.strip():
        return StructuredAnswer(found=False, summary="", points=[])

    valid_ids = set(range(1, max(0, result_count) + 1))
    points = []
    for point in candidate.points:
        source_ids = list(dict.fromkeys(
            source_id for source_id in point.source_ids
            if type(source_id) is int and source_id in valid_ids
        ))
        if source_ids:
            points.append(point.model_copy(update={"source_ids": source_ids}))

    if not points:
        return StructuredAnswer(found=False, summary="", points=[])

    return StructuredAnswer(
        found=True,
        summary=candidate.summary.strip(),
        points=points,
    )


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    recovery_task = asyncio.create_task(resume_interrupted_ingestions(get_pipeline))
    try:
        yield
    finally:
        recovery_task.cancel()
        with suppress(asyncio.CancelledError):
            await recovery_task
        await close_db()


app = FastAPI(
    title="CiteRAG API",
    description="Document retrieval and question answering service.",
    version=SERVICE_VERSION,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)


class RequestBodyLimitMiddleware:

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        content_length = next((value.decode() for key, value in scope["headers"] if key.lower() == b"content-length"), None)
        if content_length:
            try:
                too_large = int(content_length) > self.max_bytes
            except ValueError:
                too_large = True
            if too_large:
                await JSONResponse(status_code=413, content={"detail": "Request body is too large"})(scope, receive, send)
                return
        messages = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > self.max_bytes:
                    await JSONResponse(status_code=413, content={"detail": "Request body is too large"})(scope, receive, send)
                    return
                if not message.get("more_body", False):
                    break
            elif message["type"] == "http.disconnect":
                return
        async def replay():
            if messages:
                return messages.pop(0)
            return await receive()
        await self.app(scope, replay, send)


app.add_middleware(RequestBodyLimitMiddleware, max_bytes=settings.MAX_REQUEST_BODY_BYTES)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.CORS_ALLOWED_ORIGINS.split(",") if origin.strip()],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
app.add_middleware(RequestTelemetryMiddleware)


_frontend_dir = Path(__file__).parent.parent / "frontend"
_frontend_build = _frontend_dir / "dist"
app.mount(
    "/app",
    StaticFiles(directory=_frontend_build if _frontend_build.exists() else _frontend_dir / "legacy", html=True),
    name="frontend",
)


def get_pipeline() -> RAGPipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = RAGPipeline()
    return _pipeline


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _database_check() -> tuple[bool, str | None]:
    async def probe() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(probe(), timeout=2.0)
        return True, None
    except Exception as exc:
        return False, str(exc)


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/app/")


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "timestamp": _timestamp(),
    }


@app.get("/health/live", tags=["health"])
async def liveness() -> dict[str, str]:
    return {"status": "alive", "service": SERVICE_NAME}


@app.get("/health/ready", tags=["health"])
async def readiness() -> JSONResponse:
    database_ok, error = await _database_check()
    payload: dict[str, Any] = {
        "status": "ready" if database_ok else "not_ready",
        "service": SERVICE_NAME,
        "timestamp": _timestamp(),
        "checks": {"database": "ok" if database_ok else "error"},
    }
    if error:
        payload["error"] = error.split("?", 1)[0]
    return JSONResponse(
        status_code=status.HTTP_200_OK if database_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload,
    )


@app.get("/health/details", tags=["health"])
async def health_details(request: Request) -> JSONResponse:
    database_ok, error = await _database_check()
    configured = {
        "google_api_key": bool(settings.GOOGLE_API_KEY),
        "mistral_api_key": bool(settings.MISTRAL_API_KEY),
        "database_url": bool(settings.DATABASE_URL),
    }
    all_ok = database_ok and all(configured.values())
    payload: dict[str, Any] = {
        "status": "ok" if all_ok else "degraded",
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "timestamp": _timestamp(),
        "checks": {
            "database": "ok" if database_ok else "error",
            "configuration": "ok" if all(configured.values()) else "error",
        },
        "configuration": configured,
        "request_id": request.headers.get("x-request-id"),
        "retrieval": {
            "top_k": settings.RETRIEVAL_TOP_K,
            "score_threshold": settings.RETRIEVAL_SCORE_THRESHOLD,
            "chunk_size": settings.CHUNK_SIZE,
            "chunk_overlap": settings.CHUNK_OVERLAP,
        },
    }
    if error:
        payload["database_error"] = error.split("?", 1)[0]
    return JSONResponse(
        status_code=status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload,
    )


@app.get("/metrics", tags=["health"])
async def metrics(user_id: str = Depends(require_user)) -> dict:
    return metrics_snapshot()


@app.post("/api/v1/auth/register", response_model=AuthTokenResponse, status_code=201, tags=["auth"])
async def register(request: Credentials, http_request: Request) -> AuthTokenResponse:
    enforce_auth_rate_limit(http_request, "register")
    username = request.username.lower()
    async with AsyncSessionLocal() as session:
        existing = (await session.execute(select(AuthUser).where(AuthUser.username == username))).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail={"code": "account_exists", "message": "That username is unavailable."})
        user = AuthUser(
            username=username,
            password_hash=await asyncio.to_thread(hash_password, request.password),
        )
        token, token_hash, expires_at = make_session_token()
        session.add(user)
        try:
            await session.flush()
            session.add(AuthSession(user_id=user.id, token_hash=token_hash, expires_at=expires_at))
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail={
                "code": "account_exists", "message": "That username is unavailable.",
            }) from exc
        return AuthTokenResponse(
            access_token=token,
            expires_in=settings.AUTH_SESSION_TTL_HOURS * 3600,
            user=AuthUserSummary(id=user.id, username=user.username),
        )


@app.post("/api/v1/auth/login", response_model=AuthTokenResponse, tags=["auth"])
async def login(request: Credentials, http_request: Request) -> AuthTokenResponse:
    enforce_auth_rate_limit(http_request, "login")
    username = request.username.lower()
    async with AsyncSessionLocal() as session:
        user = (await session.execute(select(AuthUser).where(AuthUser.username == username))).scalar_one_or_none()
        password_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
        password_valid = await asyncio.to_thread(verify_password, request.password, password_hash)
        if user is None or not password_valid:
            raise HTTPException(status_code=401, detail={
                "code": "invalid_credentials", "message": "Username or password is incorrect.",
            }, headers={"WWW-Authenticate": "Bearer"})
        token, token_hash, expires_at = make_session_token()
        session.add(AuthSession(user_id=user.id, token_hash=token_hash, expires_at=expires_at))
        await session.commit()
        return AuthTokenResponse(
            access_token=token,
            expires_in=settings.AUTH_SESSION_TTL_HOURS * 3600,
            user=AuthUserSummary(id=user.id, username=user.username),
        )


@app.post("/api/v1/auth/logout", status_code=204, tags=["auth"])
async def logout(request: Request, user_id: str = Depends(require_user)) -> None:
    authorization = request.headers.get("authorization", "")
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    if token:
        await revoke_session_token(token)


@app.post(
    "/api/v1/documents/upload",
    response_model=UploadedDocument,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["documents"],
)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    pipeline: RAGPipeline = Depends(get_pipeline),
    user_id: str = Depends(enforce_upload_limit),
) -> UploadedDocument:
    filename = sanitize_filename(file.filename)

    contents = await file.read(settings.MAX_UPLOAD_BYTES + 1)
    if len(contents) > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File is too large; maximum size is {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    try:
        filename = validate_upload_content(filename, contents)
    except UploadValidationError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    document_id = uuid.uuid4()
    storage_key = store_upload(document_id, filename, contents)
    try:
        async with AsyncSessionLocal() as session:
            document = Document(
                id=document_id,
                owner_id=user_id,
                title=filename,
                source=filename,
                ingestion_status="pending",
                storage_key=storage_key,
                ingestion_attempts=0,
            )
            session.add(document)
            await session.commit()
    except Exception:
        (settings.UPLOAD_STORAGE_DIR / storage_key).unlink(missing_ok=True)
        raise

    background_tasks.add_task(process_ingestion_job, document_id, pipeline)
    return UploadedDocument(
        document_id=document_id,
        filename=filename,
        chunks=0,
        status="pending",
        status_url=f"/api/v1/documents/{document_id}/status",
    )


@app.get(
    "/api/v1/documents/{document_id}/status",
    response_model=DocumentIngestionStatus,
    tags=["documents"],
)
async def get_document_status(document_id: UUID, user_id: str = Depends(require_user)) -> DocumentIngestionStatus:
    async with AsyncSessionLocal() as session:
        document = (await session.execute(select(Document).where(
            Document.id == document_id, Document.owner_id == user_id
        ))).scalar_one_or_none()
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found")
        chunks_result = await session.execute(
            select(func.count(Chunk.id)).where(Chunk.document_id == document_id)
        )
        return DocumentIngestionStatus(
            document_id=document.id,
            filename=document.title,
            status=document.ingestion_status,
            chunks=chunks_result.scalar_one(),
            error_code=document.ingestion_error_code,
            error_reason=document.ingestion_error_reason,
        )


@app.post(
    "/api/v1/documents/{document_id}/retry",
    response_model=UploadedDocument,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["documents"],
)
async def retry_document_ingestion(
    document_id: UUID,
    background_tasks: BackgroundTasks,
    pipeline: RAGPipeline = Depends(get_pipeline),
    user_id: str = Depends(enforce_upload_limit),
) -> UploadedDocument:
    async with AsyncSessionLocal() as session:
        document = (await session.execute(select(Document).where(
            Document.id == document_id, Document.owner_id == user_id
        ))).scalar_one_or_none()
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found")
        if document.ingestion_status != "failed" or not document.storage_key:
            raise HTTPException(status_code=409, detail="Document is not available for retry")
        if not stored_upload_path(document.storage_key).is_file():
            raise HTTPException(status_code=409, detail="The original upload is no longer available")
        document.ingestion_status = "pending"
        document.ingestion_attempts = 0
        document.ingestion_error_code = None
        document.ingestion_error_reason = None
        await session.commit()
        filename = document.title

    background_tasks.add_task(process_ingestion_job, document_id, pipeline)
    return UploadedDocument(
        document_id=document_id,
        filename=filename,
        status="pending",
        chunks=0,
        status_url=f"/api/v1/documents/{document_id}/status",
    )


@app.post(
    "/api/v1/chat/ask",
    response_model=AskResponse,
    tags=["chat"],
)
async def ask_question(
    request: AskRequest,
    pipeline: RAGPipeline = Depends(get_pipeline),
    user_id: str = Depends(enforce_ask_limit),
) -> AskResponse:
    async def execute_ask() -> AskResponse:
        async with AsyncSessionLocal() as session:
            existing_request = (await session.execute(select(AskRequestRecord).where(
                AskRequestRecord.owner_id == user_id,
                AskRequestRecord.idempotency_key == request.idempotency_key,
            ))).scalar_one_or_none()
            if existing_request is not None:
                return AskResponse.model_validate(existing_request.response, strict=False)

            conversation = None
            if request.conversation_id:
                conversation = (await session.execute(select(Conversation).where(
                    Conversation.id == request.conversation_id, Conversation.owner_id == user_id
                ))).scalar_one_or_none()
                if conversation is None:
                    raise HTTPException(status_code=404, detail="Conversation not found")
                document_ids = request.document_ids or [uuid.UUID(value) for value in conversation.document_ids]
            else:
                document_ids = request.document_ids or []
            if document_ids:
                owned_ids = set((await session.execute(select(Document.id).where(
                    Document.id.in_(document_ids), Document.owner_id == user_id
                ))).scalars())
                if len(owned_ids) != len(set(document_ids)):
                    raise HTTPException(status_code=404, detail="Document not found")
            conversation_id = conversation.id if conversation else uuid.uuid4()
            history = ""
            if conversation is not None:
                history_result = await session.execute(
                    select(Message).where(Message.conversation_id == conversation_id)
                    .order_by(Message.created_at.desc()).limit(4)
                )
                history_rows = list(reversed(history_result.scalars().all()))
                history = "\n".join(f"{row.role}: {row.content}" for row in history_rows)

        try:
            structured, results = await asyncio.wait_for(
                pipeline.answer_with_sources(
                    request.question, k=request.top_k or settings.RETRIEVAL_TOP_K,
                    document_ids=document_ids or None,
                    history=history, owner_id=user_id,
                ),
                timeout=settings.ASK_TOTAL_TIMEOUT_SECONDS,
            )
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise AskTimeout() from exc
        except AskServiceError:
            raise
        except Exception as exc:
            raise AskUpstreamFailure() from exc
        structured = validate_answer_sources(structured, len(results))
        referenced_ids = {source_id for point in structured.points for source_id in point.source_ids}
        citations = [
            Citation(
                source_id=i, chunk_id=result.id, document_id=result.document_id,
                content=result.content, score=result.score,
                citation=RAGPipeline._citation(result), page_number=result.page_number,
            )
            for i, result in enumerate(results, start=1) if i in referenced_ids
        ]
        answer = AskResponse(
            answer="", found=structured.found, summary=structured.summary,
            points=structured.points, citations=citations, conversation_id=conversation_id,
        )
        answer = answer.model_copy(update={"answer": RAGPipeline.render(answer, results)})
        try:
            async with AsyncSessionLocal() as session:
                conversation = (await session.execute(select(Conversation).where(
                    Conversation.id == conversation_id, Conversation.owner_id == user_id
                ))).scalar_one_or_none() if request.conversation_id else None
                if request.conversation_id and conversation is None:
                    raise HTTPException(status_code=404, detail="Conversation not found")
                if conversation is None:
                    conversation = Conversation(
                        id=conversation_id, title=request.question[:80], owner_id=user_id,
                        document_ids=[str(value) for value in document_ids],
                    )
                    session.add(conversation)
                conversation.updated_at = datetime.now(timezone.utc)
                session.add_all([
                    Message(conversation_id=conversation_id, role="user", content=request.question),
                    Message(
                        conversation_id=conversation_id, role="assistant", content=answer.answer,
                        citations=[citation.model_dump(mode="json") for citation in answer.citations],
                        structured=answer.model_dump(mode="json"),
                    ),
                    AskRequestRecord(
                        owner_id=user_id, idempotency_key=request.idempotency_key,
                        conversation=conversation, response=answer.model_dump(mode="json"),
                    ),
                ])
                await session.commit()
        except IntegrityError:
            async with AsyncSessionLocal() as session:
                existing_request = (await session.execute(select(AskRequestRecord).where(
                    AskRequestRecord.owner_id == user_id,
                    AskRequestRecord.idempotency_key == request.idempotency_key,
                ))).scalar_one_or_none()
                if existing_request is not None:
                    return AskResponse.model_validate(existing_request.response, strict=False)
            raise
        return answer

    try:
        return await asyncio.wait_for(execute_ask(), timeout=settings.ASK_TOTAL_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, TimeoutError) as exc:
        increment("errors", "upstream_timeout")
        raise HTTPException(
            status_code=504,
            detail={"code": "upstream_timeout", "message": AskTimeout.message},
        ) from exc
    except AskServiceError as exc:
        increment("errors", exc.code)
        headers = {"Retry-After": "2"} if exc.code == "upstream_rate_limited" else None
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
            headers=headers,
        ) from exc


@app.post("/api/v1/conversations", response_model=ConversationSummary, status_code=201, tags=["conversations"])
async def create_conversation(request: ConversationCreate, user_id: str = Depends(require_user)) -> ConversationSummary:
    async with AsyncSessionLocal() as session:
        if request.document_ids:
            owned_ids = set((await session.execute(select(Document.id).where(
                Document.id.in_(request.document_ids), Document.owner_id == user_id
            ))).scalars())
            if len(owned_ids) != len(set(request.document_ids)):
                raise HTTPException(status_code=404, detail="Document not found")
        conversation = Conversation(
            title=request.title,
            owner_id=user_id,
            document_ids=[str(value) for value in request.document_ids],
        )
        session.add(conversation)
        await session.commit()
        await session.refresh(conversation)
        return ConversationSummary.model_validate(conversation, from_attributes=True)


@app.get("/api/v1/conversations", response_model=list[ConversationSummary], tags=["conversations"])
async def list_conversations(user_id: str = Depends(require_user)) -> list[ConversationSummary]:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Conversation).where(Conversation.owner_id == user_id).order_by(Conversation.updated_at.desc())
        )
        return [ConversationSummary.model_validate(row, from_attributes=True) for row in result.scalars()]


@app.get("/api/v1/conversations/{conversation_id}", response_model=ConversationRead, tags=["conversations"])
async def get_conversation(conversation_id: UUID, user_id: str = Depends(require_user)) -> ConversationRead:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(Conversation.id == conversation_id, Conversation.owner_id == user_id)
        )
        conversation = result.scalar_one_or_none()
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return ConversationRead(
            id=conversation.id,
            title=conversation.title,
            document_ids=conversation.document_ids,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            messages=[MessageRead.model_validate(message, from_attributes=True) for message in conversation.messages],
        )


@app.patch("/api/v1/conversations/{conversation_id}", response_model=ConversationSummary, tags=["conversations"])
async def rename_conversation(
    conversation_id: UUID,
    request: ConversationRename,
    user_id: str = Depends(require_user),
) -> ConversationSummary:
    async with AsyncSessionLocal() as session:
        conversation = (await session.execute(select(Conversation).where(
            Conversation.id == conversation_id, Conversation.owner_id == user_id
        ))).scalar_one_or_none()
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        conversation.title = request.title
        await session.commit()
        await session.refresh(conversation)
        return ConversationSummary.model_validate(conversation, from_attributes=True)


@app.delete("/api/v1/conversations/{conversation_id}", status_code=204, tags=["conversations"])
async def delete_conversation(conversation_id: UUID, user_id: str = Depends(require_user)) -> None:
    async with AsyncSessionLocal() as session:
        conversation = (await session.execute(select(Conversation).where(
            Conversation.id == conversation_id, Conversation.owner_id == user_id
        ))).scalar_one_or_none()
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        await session.delete(conversation)
        await session.commit()


@app.get("/api/v1/documents", tags=["documents"])
async def list_documents(user_id: str = Depends(require_user)) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(Document).where(Document.owner_id == user_id).order_by(Document.created_at.desc()))).scalars()
        return [{"document_id": str(row.id), "filename": row.title, "status": row.ingestion_status} for row in rows]


@app.delete("/api/v1/documents/{document_id}", status_code=204, tags=["documents"])
async def delete_document(document_id: UUID, user_id: str = Depends(require_user)) -> None:
    async with AsyncSessionLocal() as session:
        document = (await session.execute(select(Document).where(
            Document.id == document_id, Document.owner_id == user_id
        ))).scalar_one_or_none()
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found")
        storage_key = document.storage_key
        await remove_document_citations(session, document.id)
        await session.execute(delete(Chunk).where(Chunk.document_id == document.id))
        await session.delete(document)
        await session.commit()
    if storage_key:
        stored_upload_path(storage_key).unlink(missing_ok=True)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("api.main:app", host="0.0.0.0", port=8000, reload=False)


