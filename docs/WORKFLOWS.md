# Workflows — Personal RAG Assistant

Companion to [ARCHITECTURE.md](ARCHITECTURE.md) (tree + diagrams), [DEPLOYMENT.md](DEPLOYMENT.md) (env reference) and [SECURITY.md](SECURITY.md).

## 1) Local development workflow

```powershell
cd <path-to-clone>
docker compose up -d                         # pgvector Postgres (5433) + Redis (6379)
# .venv: Python 3.11 with backend[dev]; frontend: npm ci
cd backend
..\.venv\Scripts\alembic.exe upgrade head
..\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
# second terminal
cd ..\frontend; npm run dev                  # http://127.0.0.1:5173
```

`.env` stays local-only; start from `.env.example` (dummy values, `ENVIRONMENT=development`, `GEMINI_CHAT_ENABLED=false`).

## 2) Test / QA workflow (isolated only)

All QA runs must use `rag_assistant_test*` databases, Redis DB `15`, and empty LLM keys / disabled Gemini.

```powershell
# Backend lint + full pytest
cd <path-to-clone>\backend
& ..\.venv\Scripts\python.exe -m ruff check app alembic
$env:RAG_TEST_DATABASE_URL='postgresql+asyncpg://rag:rag@127.0.0.1:5433/rag_assistant_test_qa'
$env:REDIS_URL='redis://127.0.0.1:6379/15'
& ..\.venv\Scripts\python.exe -m pytest app/tests -q --tb=short

# Frontend typecheck + production build + isolated Playwright
cd ..\frontend
npm run -s typecheck
npm run -s build
npx playwright test --reporter=line
```

Guardrails: pytest `conftest.py` and `playwright.config.ts` refuse non-test DB names. Playwright defaults to `8101`/`5176`, `rag_assistant_test_e2e`, `uploads/qa_e2e`, `reuseExistingServer: false`. Playwright uses a separate `node_modules/.vite-e2e` cache so the dev server on `5173` can stay running. It uses the project virtual environment by default, or the interpreter specified by `E2E_PYTHON`. Install Chromium with `npx playwright install chromium` on a fresh checkout.

`pip-audit --requirement requirements.txt` and `npm audit --omit=dev` are additional dependency checks; CI runs them (pip-audit advisory until known transitive advisories are resolved).

## 3) Migration workflow

Migrations live in `backend/alembic/versions/0001_initial.py` .. `0006_chat_summary_cursor.py`. `0001_initial` creates `CREATE EXTENSION IF NOT EXISTS vector` and `vector(EMBEDDING_DIM)` (default 384) + HNSW and GIN indexes. `EMBEDDING_DIM` must be set **before** the first migration.

**Fresh database from an older commit's migrations, then upgrade with new code:**
1. Create an empty test DB, e.g. `CREATE DATABASE rag_assistant_test_migration;`
2. Apply only the old revision set (`0001..0003`) using that commit's migration files from a separate checkout of that revision with its complete Alembic configuration and migration files and `DATABASE_URL_SYNC=... alembic upgrade 0003_advanced_platform`.
3. With the **current** code, run `DATABASE_URL_SYNC=... alembic upgrade head` (applies `0004`, `0005`, `0006`).
4. Verify schema vs models: `alembic check` (autogenerate diff detection) or compare `alembic_version` + `\dt` / information_schema columns with `backend/app/models/__init__.py`.

**How to check the live DB's Alembic version (read-only, safe):**
```powershell
cd <path-to-clone>\backend
# Option A — with the live DATABASE_URL_SYNC exported (no .env edit needed):
$env:DATABASE_URL_SYNC='postgresql+psycopg://<user>:<password>@<host>:5432/<db>'
& ..\.venv\Scripts\alembic.exe current

# Option B — direct SQL (works from psql or any SQL client):
# SELECT version_num FROM alembic_version;
```
Never run `alembic upgrade head` against a live DB without explicit approval and a fresh backup.

## 4) Release / deployment workflow

**Hosting:** GitHub `https://github.com/rohitrajntpc-hub/personal-rag-assistant` → **Render Blueprint** (`render.yaml`) for backend + PostgreSQL 16 + Redis, optional **Vercel** for frontend (`frontend/vercel.json`, `VITE_API_URL`). Self-hosted alternative: `docker compose --profile app up -d --build --wait` (nginx frontend proxies `/api` to `api:8000`).

**Deployment trigger:** GitHub Actions runs tests only. Render and Vercel deploy a push only if the repo, branch and automatic deployment are configured in their dashboards. Check those settings before pushing `main`.

**Migrations run at container start:** `backend/Dockerfile` CMD is `alembic upgrade head && exec uvicorn ...`; Render health check is `/api/health/ready`. For zero-downtime releases, run `alembic upgrade head` as a release step before switching traffic and keep migrations backward-compatible for one release.

**Uploads & model cache persistence:** Render persistent disk `/var/data` (`UPLOAD_DIR=/var/data/uploads`, `HF_HOME=/var/data/hf-cache`, `HUGGINGFACE_HUB_CACHE=/var/data/hf-cache/hub`, 5 GB); Docker named volumes `rag_uploads` and `rag_models`. The local sentence-transformers model is downloaded to `HF_HOME` on first boot (~30–180 s) — allow a long health-check `start_period` (`180s` in Compose).

**Required manual setup on Render (dashboard, never in `render.yaml`):** `JWT_SECRET` (unique 32+ chars), `GROQ_API_KEY`, `CORS_ORIGINS` (exact frontend origin), `APP_BASE_URL`, SMTP vars (`SMTP_HOST`, `SMTP_FROM`, …), `TRUSTED_PROXY_IPS` (Render proxy CIDRs), `GEMINI_API_KEY` only if enabling Gemini. `render.yaml` does **not** set `GEMINI_CHAT_ENABLED`, whose default is `true`; explicitly set `GEMINI_CHAT_ENABLED=false` in the dashboard to keep Gemini chat disabled unless approved.

```mermaid
flowchart LR
  DEV["Developer branch"] --> PR["Pull Request"] --> CI[".github/workflows/ci.yml<br/>ruff / pytest / typecheck / build / Playwright"]
  CI --> REVIEW["Manual review + approval"]
  REVIEW --> MAIN["push to main (approved only)"]
  MAIN --> RENDER["Render Blueprint if connected and auto-deploy is enabled"]
  RENDER --> MIG["backend CMD: alembic upgrade head"]
  MIG --> API["uvicorn + /api/health/ready"]
  API --> VER["Manual smoke: health/signup/login/upload/chat/logout"]
  MAIN -. optional .-> VERCEL["Vercel frontend (VITE_API_URL = Render backend)"]
```

## 5) Rollback plan (code + DB)

**Code:**
- Render: use **Manual Deploy → Deploy an earlier commit** (or revert commit on `main` and push — requires approval).
- Docker self-host: redeploy the previous image tag / compose revision; keep the previous `rag_uploads`, `rag_models`, `rag_pgdata` volumes intact.
- Frontend (Vercel): promote the previous deployment in Vercel dashboard.

**Database:**
- Pre-deploy: `pg_dump --no-owner --no-privileges` plus a snapshot of `UPLOAD_DIR` (originals cannot be rebuilt from chunks).
- For a bad migration: `cd backend && alembic downgrade <previous_revision>` (only if the migration is reversible and no incompatible data was written), or restore the pre-deploy `pg_dump` into a fresh `vector`-enabled DB and point `DATABASE_URL` / `DATABASE_URL_SYNC` at it.
- Never delete QA databases (`rag_assistant_qa_test`, `rag_assistant_test_qa`, `rag_assistant_test_e2e`) or live data without explicit approval.

## 6) Live post-deploy smoke test (dummy account + dummy doc only)

After your explicit "deploy karo" approval:
1. `GET <backend>/api/health/ready` → `200`, `database: ok`.
2. `POST /api/auth/register` with a disposable dummy email → `201` + tokens.
3. `POST /api/auth/login` with the same credentials → `200`.
4. `POST /api/documents` with a small made-up `.txt` → `201`, poll until `status=ready`.
5. `POST /api/chat/stream` with a question answerable from that dummy doc → SSE tokens + numbered citations/sources.
6. `POST /api/auth/logout` → `200`, old refresh token rejected.
7. Report exactly what passed; no real user data, no real emails, no payments.
