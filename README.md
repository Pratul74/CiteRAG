# CiteRAG

CiteRAG is a document-ingestion and cited question-answering service backed by PostgreSQL and pgvector. It provides a React web client and an authenticated api.

## Requirements and setup

Install the Python dependencies from `requirements.txt`, use PostgreSQL with the pgvector extension, and configure the required provider and database settings in a local `.env` file. Keep `.env`, API tokens, and other credentials out of source control. Then run:

```powershell
alembic upgrade head
python -m api.main
```

The API is available at `http://localhost:8000`; its OpenAPI schema is at `http://localhost:8000/openapi.json`. The frontend is served at `http://localhost:8000/app/`.

Health endpoints:

- `GET /health` and `GET /health/live` report process liveness.
- `GET /health/ready` reports database readiness and returns `503` if PostgreSQL is unavailable.
- `GET /health/details` adds non-secret configuration status and effective retrieval settings.

## Authentication and API use

Register with `POST /api/v1/auth/register` or sign in with `POST /api/v1/auth/login`, sending `{"username":"...","password":"..."}`. Usernames are case-insensitive, 3–32 characters, and may contain letters, numbers, `_`, `.`, and `-`. Passwords must be 12–128 characters and are stored as scrypt hashes. Successful login returns an opaque bearer token; only its SHA-256 hash is stored. Sessions expire after 12 hours by default (`AUTH_SESSION_TTL_HOURS`), and `POST /api/v1/auth/logout` revokes the current session. The browser keeps the token in memory, so reloading or signing out clears it. Use TLS at the public edge, and never place tokens in URLs, browser storage, logs, or source control.

Self-service registration has no email verification or password recovery. Registration and login are limited by `AUTH_RATE_LIMIT_PER_MINUTE` (default 10 per client IP). Optional operator tokens can be configured with `CITERAG_AUTH_TOKENS`, a JSON mapping of stable owner IDs to high-entropy secrets. Configure this through a secret manager or environment, never a committed `.env`. Existing documents and conversations are assigned owner `legacy` during ownership migration; configure an intentional token for that owner or reassign the data before access.

Set `CORS_ALLOWED_ORIGINS` to a comma-separated list of exact allowed origins. Wildcards and credentialed CORS are disabled. Every document and conversation read, list, ask, status, retry, and delete is scoped to the authenticated owner; other owners' IDs return 404. Retrieval applies the owner filter in SQL.

Abuse controls: `ASK_RATE_LIMIT_PER_MINUTE` defaults to 20, `UPLOAD_RATE_LIMIT_PER_HOUR` to 10, and `MAX_REQUEST_BODY_BYTES` to 27 MiB. Rate limits are per owner and client IP, held in process memory, and return 429 with `Retry-After`. Use one API process unless the limiter is moved to shared storage; configure any proxy so client IPs cannot be spoofed through forwarded headers.

Upload a document as multipart form data:

```powershell
curl.exe -X POST http://localhost:8000/api/v1/documents/upload `
  -H "Authorization: Bearer $env:CITERAG_ACCESS_TOKEN" `
  -F "file=@C:\path\to\document.pdf"
```

Uploads return `202 Accepted` and a `document_id` plus `status_url`. Ask a question with a unique idempotency key:

```powershell
curl.exe -X POST http://localhost:8000/api/v1/chat/ask `
  -H "Authorization: Bearer $env:CITERAG_ACCESS_TOKEN" `
  -H "Content-Type: application/json" `
  -d '{"question":"What is this document about?","top_k":5,"idempotency_key":"<unique-key>"}'
```

The answer includes retrieved passages and citation labels. Ask requests require an 8–128 character `idempotency_key`; reuse the same key only when retrying the same logical request. A successful response is persisted and replayed for that owner without another retrieval or generation call. A different question needs a new key. User message, assistant answer, conversation changes, and replay record are committed together after answer validation. Timeouts, provider errors, and invalid output do not write ask records, so the same key can be retried while existing history remains intact.

Ask bounds default to `LLM_CALL_TIMEOUT_SECONDS=15`, `ASK_TOTAL_TIMEOUT_SECONDS=45`, `LLM_MAX_ATTEMPTS=3`, and `LLM_RETRY_BASE_DELAY_SECONDS=0.25`. Transient provider failures retry with exponential delay and jitter; structured-output parsing gets one repair attempt. Stable error codes are `upstream_timeout` (504), `upstream_rate_limited` (503, with `Retry-After`), `upstream_failure` (502), and `invalid_model_output` (502). Provider diagnostics are not returned to clients.

## Document ingestion and limits

The API validates file extension, content signature or text encoding, and size; it stores upload bytes using a server-generated random name under `UPLOAD_STORAGE_DIR` (default `uploads`). It creates a pending record and processes the job in the API process after responding. PDF parsing/OCR and splitting run in worker threads. Status advances through `pending` and `processing` to `ready` or `failed`. Jobs retry up to `INGESTION_MAX_ATTEMPTS` (default 3), with exponential delay based on `INGESTION_RETRY_DELAY_SECONDS` (default 0.5 seconds). Startup recovery requeues interrupted pending or processing records.

Poll the returned `status_url` or `GET /api/v1/documents/{document_id}/status`. Failed records include a safe `error_code` and `error_reason`; retry an upload still in the spool with `POST /api/v1/documents/{document_id}/retry`. Successful ingestion removes the raw upload file. Keep the spool on a persistent, private volume so restart recovery can access it. The built-in worker is for a single API process; use a shared task queue before running multiple replicas or workers.

Configurable ingestion limits:

| Setting | Default | Purpose |
| --- | ---: | --- |
| `MAX_UPLOAD_BYTES` | 25 MiB | Maximum upload size |
| `MAX_PDF_PAGES` | 500 | Maximum PDF pages |
| `MAX_EXTRACTED_TEXT_CHARS` | 5,000,000 | Maximum extracted text |
| `MAX_CHUNKS_PER_DOCUMENT` | 10,000 | Maximum chunks per document |
| `UPLOAD_STORAGE_DIR` | `uploads` | Private raw upload spool |
| `INGESTION_MAX_ATTEMPTS` | 3 | Attempts before failure |
| `INGESTION_RETRY_DELAY_SECONDS` | 0.5 | Base retry delay; doubles per failure |

PDFs must be valid, unencrypted, and within page/text/chunk limits. Scanned or image-only PDFs require Tesseract OCR and must yield extractable text. Plain text and Markdown must decode as text and cannot match a known non-text file signature.

## Data, privacy, and retention

PostgreSQL stores document metadata, extracted chunks, embeddings, conversations, and messages. Original upload bytes live in the private spool. The application does not encrypt uploads itself; protect the database and spool volume with access controls and encryption at rest, and use TLS in transit. PostgreSQL administrators and the service account can access stored data. Logs exclude question and document text.

Deleting a conversation removes its messages and idempotency records through database cascades. Deleting a document removes chunks and embeddings, attempts to remove the spool file, and clears derived citations and answers; questions remain in their conversations. `DATA_RETENTION_DAYS` defaults to `0` (disabled). Set a positive value to expire conversations by `updated_at` and documents by `created_at`, then schedule `python -m scripts.cleanup_retention` daily. Run it on one instance only. It also removes related messages, chunks, replay data, upload files, and derived citations/answers for expired documents. Validate retention settings against business and legal needs. Deletion from live storage does not erase backups, snapshots, or replicas; those expire under their own retention policies.

Back up the database and `UPLOAD_STORAGE_DIR` together. Store backups in a restricted location and test restoring into a clean disposable database. Database rows alone cannot restore original upload files.

## Database deployment and rollback

Take and verify a backup before migrations. Run migrations before deploying code that depends on the new schema:

```powershell
alembic upgrade head
alembic current
```

Check for model/schema drift with:

```powershell
python scripts/check_migration_drift.py
```

This uses the configured `DATABASE_URL`; do not point it at production from a developer shell unless intended. The PostgreSQL migration lifecycle test can be run with `CITERAG_MIGRATION_TEST_ADMIN_URL` set to an admin connection for a maintenance/test database:

```powershell
python -m unittest tests.test_migrations -v
```

It creates uniquely named disposable databases, migrates from scratch, checks drift, downgrades and upgrades, tests restore when PostgreSQL backup tools are available, then drops only its created databases. It requires permission to create/drop databases and the vector extension; without the admin variable it is skipped. `pg_dump` and `pg_restore` must be installed or configured with `CITERAG_PG_DUMP` / `CITERAG_PG_RESTORE` for backup-restore verification.

For a manual custom-format backup, set `CITERAG_PG_DUMP_URL` and use an existing restricted backup directory:

```powershell
pg_dump --format=custom --file .\backup\citerag-pre-migration.dump "$env:CITERAG_PG_DUMP_URL"
pg_restore --list .\backup\citerag-pre-migration.dump
```

Restore into a clean database with pgvector available:

```powershell
createdb citerag_restore_check
pg_restore --exit-on-error --no-owner --dbname citerag_restore_check .\backup\citerag-pre-migration.dump
```

Rollback application code to a version compatible with the target schema first. Downgrades can discard data: the latest account/session migration removes accounts and sessions; earlier revisions remove ask replay records, ownership fields, ingestion state, or structured answer data. Confirm data loss is acceptable and the backup works before downgrading. Do not downgrade through the initial document/chunk migration as a routine rollback because it drops application tables. Restore a verified backup into a clean database for recovery from data loss or failed rollback.

## Retrieval evaluation and observability

Run the deterministic offline retrieval evaluation from the repository root:

```powershell
python -m scripts.evaluate_retrieval --mode stub
```

It reports retrieval hit rate for answerable cases, top-result citation precision, and not-found accuracy using synthetic fixtures. The stub scorer uses token overlap and makes no API calls. `--mode real` evaluates the same cases using configured Mistral embeddings and requires `MISTRAL_API_KEY`; it does not write fixtures to PostgreSQL. Tune with `RETRIEVAL_TOP_K` (default 5), `RETRIEVAL_SCORE_THRESHOLD` (default 0.0), `CHUNK_SIZE` (default 1000 characters), and optional `CHUNK_OVERLAP`. Request `top_k` can override the default from 1 to 20.

The authenticated `GET /metrics` endpoint returns per-process request/error counts, request/retrieval/LLM/ingestion latency summaries and buckets, retrieval score distribution, and provider token totals when available. Metrics reset when the process restarts and are not combined across replicas. Structured JSON request events go to stderr and include server-generated `X-Request-ID`, route template, status, duration, counts, and scores, but not questions, document text, provider messages, or secrets. The middleware replaces inbound request IDs with its own; match a response to logs using the response `X-Request-ID` header. `/health/details` reports effective retrieval settings.

## Frontend development

The React app is in `frontend/src`. Node.js 20.19 or newer is required. From `frontend/`:

```powershell
npm ci
npm run dev
npm run build
npm run lint
npm run typecheck
npm test
npx playwright install chromium
npm run test:e2e
```

Vite serves `/app/` and proxies `/api` and `/health` to `http://127.0.0.1:8000`; set `VITE_API_PROXY_TARGET` to change the backend target. Tokens stay in module memory; the theme preference is the only frontend setting in `localStorage`. Never put secrets in `VITE_*` variables. Production uses `npm run build`; FastAPI serves `frontend/dist` when it exists and serves the retained vanilla client if no build exists. The build also copies the old client to `/app/legacy/` for comparison. A static host must proxy `/api/v1/*`, `/health*`, and `/openapi.json` to the API on the same origin.

`npm run lint` uses ESLint with React Hooks and accessibility rules; `react/no-danger` is an error. `npm run typecheck` checks JavaScript/JSDoc. Vitest and React Testing Library cover components/hooks, structured answers, citation behavior, malformed sources, history fallback, hostile text, duplicate submissions, keyboard interactions, and axe accessibility checks. Playwright runs browser flows for upload, ask/cite/retry, sidebar navigation, conversation rename/delete, and accessibility. The responsive browser checks include 320px, 375px, and an effective 188px CSS width to model 200% zoom on a 375px viewport. Use NVDA or Narrator for a manual screen-reader check before release. The old client source remains in `frontend/legacy/` until the React UI is accepted; then it and the copy step can be removed and production builds made mandatory.
