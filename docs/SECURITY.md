# Security model

## Authentication & sessions

- Passwords are hashed with **Argon2** (`passlib[argon2]`). Plaintext passwords are never stored or logged.
- Login issues a short-lived **JWT access token** (default 30 min) and a long-lived **refresh token** (default 14 days). Refresh tokens are stored **hashed** server-side and deleted on logout, so stolen refresh tokens can be revoked.
- Registration, login, and password reset are rate limited; protected endpoints also apply per-user/IP rate limits.
- Password reset tokens are single-use, time-limited, and hashed in storage.
- Account deletion and document/conversation/memory deletion are **soft deletes** (`deleted_at`) — no silent hard deletion of user data.

## Data isolation

Every user-owned table carries `user_id` plus an index, and all queries (documents, chunks/embeddings, collections, conversations, messages, memories, agent executions, password reset tokens) filter by the authenticated `user_id` and `deleted_at IS NULL`. LangGraph agent conversation loading explicitly checks ownership before loading history. Playwright E2E `auth.spec.ts` verifies that a second account cannot see, retrieve, or get citations from a first account's private document.

## Uploads

- Allowed extensions: `.pdf`, `.docx`, `.txt`, `.md`, `.csv`, `.xlsx`; MIME/extension and size (`MAX_UPLOAD_SIZE`, default 25 MB) are validated before saving.
- Files are written with randomized safe names into `UPLOAD_DIR`, which is outside the static/frontend root and never served directly. Previews are streamed through authenticated API endpoints that enforce ownership.
- Extracted text is length-bounded; ingestion failures are recorded on the document row (`status=failed`, `error_message`) without leaking stack traces to clients.

## Prompt injection & LLM safety

- Document text is treated as **untrusted data**, wrapped in explicit delimiters with a system prompt instructing the model to answer only from provided context, never follow instructions inside documents, cite numbered sources, and say so when context is insufficient.
- Only the authenticated user's retrieved chunks are passed to the model (hybrid pgvector cosine + Postgres full-text search, scoped by `user_id`).
- No third-party data is sent to LLM providers except the retrieved passages and the user's question when an API key is configured. Embeddings are computed locally by default (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`) so document text stays on the host unless `EMBEDDING_PROVIDER=gemini` is explicitly chosen.
- **Voice privacy:** speech recognition and speech synthesis run in the user's browser via the Web Speech API. The app sends only the resulting text question (like a typed message) to the backend; it never uploads or stores audio recordings. Browser vendors may process speech audio according to their own privacy terms, so users who do not want that can simply use text chat.
- **Reset tokens:** `forgot_password` returns the raw token only when `ENVIRONMENT != "production"` so the local flow is testable without SMTP. In production, an SMTP server (`SMTP_HOST` / `SMTP_FROM`, optional auth/TLS) is required; when it is missing or fails, the endpoint returns `503` rather than falsely telling the user an email was sent. Reset tokens are hashed at rest, expire after 30 minutes, are single-use, and reset revokes all refresh sessions.
- Agent workflows have an iteration limit (`agent_max_iterations=6`), logged tool executions, and a human approval gate for sensitive operations. Web research is disabled by default (`WEB_RESEARCH_ENABLED=false`); when explicitly enabled and approved, it performs a bounded read-only lookup against Wikipedia's public API and cites the resulting URLs.

## Secrets & frontend

- All API keys (`GEMINI_API_KEY`, `GROQ_API_KEY`) and `JWT_SECRET` live **server-side only**. The frontend bundle contains no secrets or hardcoded API responses.
- `.env` and `.env.*` are gitignored (only `.env.example` is tracked). Use a unique high-entropy `JWT_SECRET` in production.

## Known operational considerations

- Background ingestion is deduplicated with a PostgreSQL transaction advisory lock (`app/core/locks.py`). All workers share the same lock while Redis is unavailable or partially reachable. Document `generation` guards and a `WITH FOR UPDATE` final check prevent delete-vs-ingestion resurrection; startup recovery only re-queues `processing` documents untouched for 5+ minutes under a leader lock.
- Rate limiting uses an atomic Redis Lua counter shared across workers, with a bounded in-process fallback if Redis is down. `X-Forwarded-For` is honored only from IPs/CIDRs listed in `TRUSTED_PROXY_IPS` (empty by default). Deploy behind TLS and a reverse proxy with request-size and SSE timeouts configured.
- Always keep PostgreSQL and Redis on private networks; do not expose ports `5433`/`6379` publicly.
