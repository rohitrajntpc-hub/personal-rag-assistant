# Deployment guide

This app has three runtime parts: **PostgreSQL 16 + pgvector**, the **FastAPI backend** (which also serves background ingestion and SSE chat), and the **Vite React frontend** (static SPA).

## Required environment variables

| Variable | Example | Notes |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+asyncpg://user:pass@host:5432/rag_assistant` | Async Postgres URL (required) |
| `DATABASE_URL_SYNC` | `postgresql+psycopg://user:pass@host:5432/rag_assistant` | Sync URL for Alembic migrations (required) |
| `REDIS_URL` | `redis://host:6379/0` | Shared rate limiting with an in-process fallback. Ingestion and summary locks use PostgreSQL. |
| `JWT_SECRET` | 64+ random chars | Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `GEMINI_API_KEY` | `AIza...` | Primary LLM; enables synthesized answers |
| `GROQ_API_KEY` | `gsk_...` | Automatic fallback when Gemini fails |
| `EMBEDDING_PROVIDER` | `local` | `local` (sentence-transformers, 384 dims) or `gemini` |
| `EMBEDDING_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | Local multilingual model (English ↔ Hindi, 384 dims) |
| `EMBEDDING_DIM` | `384` | pgvector column dimension; set **before** first migration |
| `LLM_PROVIDER` | `gemini` | `gemini` (primary) or `groq` (primary; the other is fallback) |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Generation model |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | Primary model for Groq |
| `GROQ_BACKUP_MODEL` | `qwen/qwen3.8-27b` | Optional model tried with the same Groq key if the primary model fails before streaming an answer |
| `CORS_ORIGINS` | `https://your-frontend.vercel.app` | Comma-separated allowed origins (no trailing slash) |
| `UPLOAD_DIR` | `/var/data/uploads` | Persistent writable path for uploaded files |
| `MAX_UPLOAD_SIZE` | `25` | Max upload size in MB (also accepts `MAX_UPLOAD_SIZE_MB`) |
| `APP_BASE_URL` | `https://app.example.com` | Public frontend URL used in password-reset emails |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS` | `smtp.example.com`, `587`, … | Optional SMTP server for password-reset emails; **required when `ENVIRONMENT=production`**, otherwise `/api/auth/forgot-password` returns `503` instead of claiming an email was sent |
| `TRUSTED_PROXY_IPS` | `127.0.0.1/32,10.0.0.0/8` | Comma-separated proxy IPs/CIDRs allowed to set `X-Forwarded-For` for IP rate limiting; empty by default |
| `OCR_PROVIDER`, `OCR_TESSDATA_DIR` | `pymupdf`, `/app/tessdata` | Uses PyMuPDF OCR with English and Hindi language data. The existing pytesseract option uses a system Tesseract executable. |
| `WEB_RESEARCH_ENABLED` | `false` | Off by default; when enabled, `web_research` agent still requires explicit approval before querying Wikipedia's public API |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT` | `10`, `20`, `30` | Async PostgreSQL pool sizing; keep `workers × (pool_size + max_overflow)` below the database `max_connections` |
| `RESEARCH_MAX_STEPS`, `RESEARCH_MAX_TOOL_CALLS`, `RESEARCH_TIMEOUT_SECONDS` | `12`, `16`, `90` | Hard caps on autonomous research execution |
| `AUDIT_LOGGING_ENABLED` | `true` | Persist user-scoped audit events and LLM token/cost telemetry |
| `VOICE_STT_PROVIDER`, `VOICE_TTS_PROVIDER` | `browser` | `browser` uses the free Web Speech API (no audio stored); `gemini` requires an API key |

Never commit real secrets. `.env` is gitignored; `.env.example` contains placeholders only.

> **Embedding dimension is fixed at migration time.** The `embeddings.vector` column is created as `vector(EMBEDDING_DIM)`. Keep `EMBEDDING_DIM=384` for the default multilingual local model. If switching to Gemini embeddings on a **fresh** database, set `EMBEDDING_PROVIDER=gemini` and `EMBEDDING_DIM=768` before running migrations; changing dimension on an existing database requires a migration and re-embedding all documents.
>
> **Changing `EMBEDDING_MODEL` on an existing database:** vectors from different models are not comparable, so ask users to run **Settings → Re-embed my documents** (`POST /api/documents/reembed`) after switching. That rebuilds derived chunks/embeddings in the background without touching original uploaded files. On startup the backend also automatically re-queues any uploads interrupted by a restart.

## Option A: Render (backend) + Vercel (frontend)

`render.yaml` in the repository root defines the backend web service, PostgreSQL database (with the `pgvector` extension), and Redis.

1. Push this repo to GitHub/GitLab.
2. In Render, create a **Blueprint** from `render.yaml`. Set `JWT_SECRET`, `GEMINI_API_KEY`, and `GROQ_API_KEY` as secret environment values in the Render dashboard (do not put them in `render.yaml`).
3. Render runs `alembic upgrade head` then `uvicorn app.main:app --host 0.0.0.0 --port $PORT` on backend start.
4. Note the backend URL (e.g. `https://personal-rag-api.onrender.com`). Update `CORS_ORIGINS` on the backend to the Vercel frontend origin.
5. In Vercel, import the repository with **Root Directory = `frontend`** (Vite preset). Set build command `npm run build` and output directory `dist` (`frontend/vercel.json` handles SPA routing). Set the environment variable `VITE_API_URL=https://<your-render-backend>`; `frontend/src/api/client.ts` prepends it to all `/api/...` calls. If unset, the client uses relative `/api` URLs, which requires a reverse-proxy rewrite to the backend.
6. Enable persistent disk on the Render web service mounted at the `UPLOAD_DIR` path so uploaded files survive deploys/restarts.
7. On first boot, allow ~30 s for the local embedding model download/load before `/health` responds. Alternatively use a larger Render plan or `EMBEDDING_PROVIDER=gemini` to avoid loading PyTorch in a memory-constrained instance.

## Option B: Docker / self-hosted (single host)

```bash
# Set a unique JWT_SECRET in .env and optionally configure an LLM API key.
docker compose --profile app up -d --build --wait
docker compose --profile app ps
```

Open `http://127.0.0.1:8081`. Set `RAG_ENVIRONMENT=production` to enable production secret validation in Compose. Set the provider model and keys in the Compose environment and configure SMTP if password-reset delivery is needed. Nginx serves the production frontend and proxies `/api` to FastAPI on the Docker network with SSE buffering disabled. The API applies migrations at startup. Named volumes persist database records, Redis data, uploads, and the embedding model cache.

Set `RAG_WEB_PORT` and `RAG_APP_BASE_URL` when changing the frontend address. Host PostgreSQL and Redis ports default to 5433 and 6379 and can be changed with `RAG_POSTGRES_PORT` and `RAG_REDIS_PORT`. The services use their Docker DNS names internally.

If the Windows development stack already has uploaded documents, run the containerized app
under a separate Compose project with its own volumes. Windows and Linux uploads use different
disk paths. For example, start the Docker app alongside Vite and Uvicorn in PowerShell:

```powershell
$env:RAG_POSTGRES_CONTAINER = 'rag-app-postgres'
$env:RAG_REDIS_CONTAINER = 'rag-app-redis'
$env:RAG_POSTGRES_PORT = '15433'
$env:RAG_REDIS_PORT = '16379'
docker compose -p personal-rag-docker --profile app up -d --build --wait
```

`/health` checks API liveness. `/api/health/ready` returns 503 when PostgreSQL is unavailable. Redis status is reported separately and the API remains ready while using its in-process rate limiter.

## Local development (Windows)

```powershell
cd D:\personal-rag-assistant
docker compose up -d
# .venv (Python 3.11.9), pip install -e ./backend[dev]
cd backend
..\.venv\Scripts\alembic.exe upgrade head
..\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# second terminal
cd frontend
npm install
npm run dev
```

Host port `5433` is used for Postgres because local PostgreSQL 18 occupies `5432`.

## Production checklist

- [ ] Unique, high-entropy `JWT_SECRET`; rotate if ever leaked.
- [ ] SMTP configured + `APP_BASE_URL` set so password-reset emails actually reach users (and `debug_token` is never exposed in production).
- [ ] Real `GEMINI_API_KEY` and/or `GROQ_API_KEY` (retrieval-only mode otherwise).
- [ ] `CORS_ORIGINS` restricted to exact frontend origin(s).
- [ ] HTTPS/TLS terminated at the proxy/load balancer; `ENVIRONMENT=production`, `DEBUG=False`.
- [ ] Persistent volume for `UPLOAD_DIR`; regular backups of PostgreSQL (documents, chunks, embeddings, conversations, memories).
- [ ] Rate limits and reverse-proxy timeouts allow SSE streams (disable response buffering: `X-Accel-Buffering: no` is already set by the API).
- [ ] Run `alembic upgrade head` as a release step before switching traffic.
- [ ] Verify `/health` returns `200` and that a test upload reaches `status=ready` and returns numbered citations.
- [ ] Size `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` for the number of Uvicorn workers so total connections stay below Postgres `max_connections`.
- [ ] Monitor `X-Response-Time-Ms` and `GET /api/security/provider-health` for provider failure rates, latency and estimated spend.

## Backup, restore and privacy operations

- Back up PostgreSQL (`pg_dump --no-owner --no-privileges`) on a schedule; keep `UPLOAD_DIR` (original uploaded files) in sync with the database snapshot, since chunks/embeddings can be rebuilt from originals but originals cannot.
- Restore by provisioning an empty database with the `vector` extension, running `alembic upgrade head`, then `pg_restore`, and pointing `DATABASE_URL` / `DATABASE_URL_SYNC` at the restored database.
- **User data export:** `GET /api/security/export` (also available in Settings) returns every record owned by the signed-in user as JSON.
- **Derived-data purge:** `DELETE /api/security/derived-data` removes chunks, embeddings, assets and derived graph/verification/voice records while keeping original uploads; Settings then re-indexes originals via `/api/documents/{id}/reprocess`.
- **Audit trail:** `GET /api/security/audit?limit=50` lists user-scoped actions; prompt-injection screening for external text is available via `POST /api/security/screen`.
