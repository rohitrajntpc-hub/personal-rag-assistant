# Personal AI RAG Assistant

A private, production-oriented personal AI knowledge and productivity platform: upload documents, chat with numbered citations (hybrid RAG), persist cross-chat memory with provenance and source verification, explore a relational knowledge graph, run autonomous research and agent workflows, study with spaced repetition, get action-item briefings, use the browser voice assistant, compare documents, and manage privacy/observability from Settings.

## Stack

- **Frontend:** React + TypeScript + Vite + Tailwind CSS + shadcn-style UI primitives + Zustand + React Query + React Router
- **Backend:** FastAPI (async) + SQLAlchemy + Alembic + Pydantic + JWT (Argon2) + SSE streaming
- **AI/RAG:** LangChain text splitting, LangGraph agent graphs, Gemini primary + Groq automatic fallback, local multilingual `sentence-transformers` embeddings (English ↔ Hindi cross-lingual retrieval; optional Gemini embeddings), pgvector cosine + Postgres full-text hybrid retrieval
- **Voice assistant:** free browser-native speech-to-text (English / हिंदी) and read-aloud answers via Web Speech API, with settings for language, speed, auto-send, and auto-speak
- **Data:** PostgreSQL 16 + pgvector and advisory locks, Redis for shared rate limiting
- **Document formats:** PDF, DOCX, TXT, MD, CSV, XLSX (PyMuPDF, python-docx, openpyxl)

## Prerequisites

- **Python 3.11.9** (tested; `numpy==1.26.4` is pinned for `langchain==0.3.18` compatibility)
- **Node.js 20.19+, 22.12+, or a newer LTS release**
- **Docker Desktop** for PostgreSQL + pgvector and Redis

> Docker's default WSL2 data root is on C:. This project does not change Docker settings; check Docker disk usage before pulling images. On this Windows host, local PostgreSQL 18 already uses port `5432`, so the compose stack maps the container to host port **`5433`**.

## Run the full app with Docker

Set a unique `JWT_SECRET` in `.env`, then run `docker compose --profile app up -d --build --wait`. Open [the containerized app](http://127.0.0.1:8081). The API applies migrations at startup, and the frontend proxies API and streaming requests on the same origin. The hosts running Vite and Uvicorn can still use ports 5173 and 8000 independently. See [the deployment guide](docs/DEPLOYMENT.md) for ports and configuration.

## Run in VS Code

After setting up the Python environment, frontend dependencies, and local environment file, start Docker Desktop. Open the project folder in VS Code and choose Tasks: Run Task → RAG: Run local stack. The backend task starts PostgreSQL and Redis and applies migrations. Uvicorn and Vite stay in their own integrated terminals.

## Local setup (PowerShell)

### 1. Start infrastructure

```powershell
cd D:\personal-rag-assistant
docker compose up -d
docker ps --filter name=rag-
```

Creates `rag-postgres` (`pgvector/pgvector:pg16`, host port `5433`) and `rag-redis` (host port `6379`). Apply Alembic migrations through `head` before first run. Infrastructure ports bind to loopback.

### 2. Backend

```powershell
cd D:\personal-rag-assistant
$env:PIP_CACHE_DIR = 'D:\dev-cache\pip'
$env:HF_HOME = 'D:\dev-cache\huggingface'
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ./backend[dev]
Copy-Item .env.example .env   # edit JWT_SECRET and add GEMINI_API_KEY or GROQ_API_KEY
cd backend
..\.venv\Scripts\alembic.exe upgrade head
..\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

The backend warms the local multilingual embedding model in the background at startup and resumes interrupted uploads. The frontend and API are available during warmup. The first retrieval or document ingestion that needs embeddings waits for the model to load.

For the default multilingual MiniLM model, the optional fast-embeddings extra enables ONNX inference. Install it with pip install -e ./backend[fast-embeddings], cache onnx/model.onnx in the same Hugging Face model snapshot as tokenizer.json, and set EMBEDDING_ONNX_PATH to the full graph path. The app uses the regular local embedding engine when the optional export is unavailable.

> **Voice assistant:** Click the microphone icon in chat to speak in English or हिंदी (Chrome/Edge recommended; microphone permission required). Click **Listen** under any answer to hear it read aloud, or enable **Read answers aloud automatically** in Settings. Speech runs in your browser via the Web Speech API — no recordings are sent to the backend or stored.

### 3. Frontend

```powershell
cd D:\personal-rag-assistant\frontend
$env:npm_config_cache = 'D:\dev-cache\npm'
npm install
npm run dev
```

- Frontend: http://127.0.0.1:5173
- Backend API docs: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/health

## Environment variables

Copy `.env.example` to `.env`; see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for the full reference and production secrets guidance. Required keys: `DATABASE_URL`, `DATABASE_URL_SYNC`, `REDIS_URL`, `JWT_SECRET`, `GEMINI_API_KEY` / `GROQ_API_KEY` (at least one for synthesized answers), `EMBEDDING_PROVIDER`, `LLM_PROVIDER`, `CORS_ORIGINS`, `UPLOAD_DIR`, `MAX_UPLOAD_SIZE`.

Keep `.env` local-only (it is gitignored) with dummy dev values and `ENVIRONMENT=development`. For production, inject secrets from a secret manager, use a unique 32+ char `JWT_SECRET`, set `ALLOW_DEBUG_RESET_TOKEN=false`, configure SMTP, and rotate any key that was ever committed or exposed. Never run browser/API QA against a database containing real user data; the Playwright config refuses non-`rag_assistant_test*` databases.

**Without LLM keys:** the app still works honestly in *retrieval-only* mode — it streams the actual top retrieved passages with numbered citations and displays a clear notice asking you to add an API key. It never fabricates an answer. Memory extraction falls back to a labelled heuristic extractor and agents use labelled extractive runs.

## Verification

```powershell
cd D:\personal-rag-assistant\backend
& ..\.venv\Scripts\python.exe -m pytest app/tests -q --tb=short
& ..\.venv\Scripts\ruff.exe check app

cd ..\frontend
$env:PLAYWRIGHT_BROWSERS_PATH = 'D:\dev-cache\playwright'
npm run typecheck
npm run build
npm run test:e2e
```

Pytest applies Alembic migrations to `rag_assistant_test` and uses deterministic embeddings. Set `RAG_TEST_DATABASE_URL` to a dedicated `rag_assistant_test_*` database to run against an isolated copy.

Playwright starts its own isolated uvicorn and Vite servers (never reuses `8000`/`5173`) on `E2E_API_PORT=8101` and `E2E_WEB_PORT=5176` by default, against `rag_assistant_test_e2e`, Redis DB `15`, `uploads/qa_e2e`, and empty LLM keys. It requires test database names for both the async and synchronous connections. Its own Vite cache lets the local dev server stay running. Set `E2E_*` env vars to target another isolated test DB. For password-reset coverage, the test backend runs with `ENVIRONMENT=test` and `ALLOW_DEBUG_RESET_TOKEN=true`. The suite covers auth, isolation, document upload and search, cited chat, fallback signals, agents, resume export, and voice interactions using a mocked Web Speech API.

## RAG quality benchmark

The benchmark runs 42 answerable and eight missing-information cases in English, Hindi and Hinglish. It uses page-labelled PDFs and notes based on this project's documentation. It also profiles text extraction from a 100-page PDF and first-token latency with a 180-message chat and a controlled provider.

Set DATABASE_URL and DATABASE_URL_SYNC to an isolated database named rag_assistant_quality_* and apply the migrations before running. Set UPLOAD_DIR to a separate test folder.

~~~powershell
.\.venv\Scripts\python.exe scripts\rag_quality.py --output quality-results.json
~~~

Add --live to send the benchmark notes to the configured LLM for citation and missing-information checks. The runner paces live calls and uses its own test account.

## Platform capabilities

| Area | Where | Backend |
| --- | --- | --- |
| Cited hybrid chat + source verification | Chat (`/chat`) | `/api/chat/stream`, `/api/verification/*` |
| Memory 2.0 (importance, approval, archive, history, contradictions) | Advanced Memory (`/memory`) | `/api/memories/*` |
| Provenance-backed knowledge graph | Knowledge Graph (`/graph`) | `/api/graph/*` |
| Bounded autonomous research agent | Research Agent (`/research`) | `/api/research/*` |
| Document-grounded decks, quizzes, flashcards, spaced review | Study Mode (`/study`) | `/api/study/*` |
| Resume formatting, PDF/DOCX parsing and job keyword comparison | Resume Builder (`/resume`) | `/api/resume/*` |
| Daily/weekly briefings & action items | Daily Briefing (`/briefing`) | `/api/productivity/*` |
| Voice commands, transcription and read-aloud | Voice Assistant (`/voice`) | `/api/voice/*` |
| Side-by-side comparison with contradictions + Markdown export | Document Compare (`/compare`) | `/api/comparisons/*` |
| Audit logs, provider health, data export, derived-data purge | Settings | `/api/security/*` |

All content is user-scoped, soft-deleted where user-facing, and works with deterministic, source-backed fallbacks when no LLM API key is configured. No audio recordings are stored; voice uses the browser Web Speech API by default.

## Documentation

- [Architecture: complete file tree + Mermaid diagrams + module map](docs/ARCHITECTURE.md)
- [Workflows: dev, test, migration, release, rollback, live smoke](docs/WORKFLOWS.md)
- [Architecture & implementation plan (historical)](docs/ARCHITECTURE_PLAN.md)
- [Deployment (Render + Vercel / Docker)](docs/DEPLOYMENT.md)
- [Security model](docs/SECURITY.md)
- CI: [`.github/workflows/ci.yml`](.github/workflows/ci.yml) (tests only; optional deployment is configured in the hosting dashboard)

## Security notes

- Argon2 password hashing; short-lived JWT access tokens + revocable hashed refresh tokens
- User isolation enforced on every document, chunk, conversation, message, memory, and agent query; soft deletes only
- Upload validation (extension, MIME, size) + safe randomized storage names outside static serving
- Retrieved document text treated as untrusted data (delimited context, prompt-injection instructions)
- No secrets in frontend or git; `.env` is gitignored
- Production password reset requires SMTP (`SMTP_HOST` / `SMTP_FROM`) and returns `503` if mail delivery is unavailable; local development shows a one-time `debug_token` instead
- Redis-backed rate limits (in-process fallback when Redis is unavailable): `POST /api/auth/register` 10/min/IP, `POST /api/auth/login` 20/min/IP, `POST /api/auth/forgot-password` 10/min/IP, `POST /api/comparisons` 10/min/user, and default protected-endpoint limit from `RATE_LIMIT_REQUESTS`/`RATE_LIMIT_WINDOW_SECONDS`. Exceeding a limit returns `429`; bulk signup/load tests from one IP will be throttled by design (create test users in a paced manner or via a test-only runner override; do not weaken production limits). Only IPs/CIDRs listed in `TRUSTED_PROXY_IPS` can influence `X-Forwarded-For`.
