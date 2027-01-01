# Personal AI Knowledge & Productivity Platform — Upgrade Architecture & Migration Plan

## Baseline (inspected 2026-12-30)

- Backend: FastAPI + SQLAlchemy 2 async + Alembic `0002_concurrency_guards (head)`, 14 tables in `backend/app/models/__init__.py`, 11 routers / 46 endpoints, LangGraph graphs in `app/agents/graph.py`.
- Retrieval: pgvector HNSW cosine (384-d local multilingual MiniLM) + PostgreSQL FTS `ts_rank_cd` RRF hybrid, user-scoped on every query.
- LLM: direct `httpx` Gemini primary / Groq fallback, honest retrieval-only mode when no key is configured.
- Frontend: React + TS + Vite + Tailwind (HSL tokens, accent `#0F766E` / `#2DD4BF`), 9 pages, Zustand stores, React Query + SSE client, 4 Playwright E2E tests.
- Storage: PostgreSQL 16 + pgvector on host 5433, Redis 6379, local `sentence-transformers` cache on D.

## Guiding constraints

1. No graph database: PostgreSQL relational tables (`graph_entities`, `graph_relationships`, `graph_relationship_sources`) cover every stated graph requirement with provenance, user isolation and transactional integrity.
2. Every new table has `user_id` with FK `ON DELETE CASCADE` and every query filters by the authenticated user. Deletes remain soft for user-facing entities; derived data is cleaned on owner delete.
3. No LLM key → deterministic, honest, source-backed fallbacks (extractive evidence checks, heuristic entity/action extraction, rule-based comparisons). With a key → structured LLM generation with JSON validation and the same provenance rules.
4. Zero new paid dependencies: optional OCR via existing `pytesseract` (already referenced by `extraction.py`), optional vision via configured Gemini key, browser Web Speech API default for voice.
5. Every new UI section is backed by real endpoints; no fake buttons, placeholders or hardcoded responses.

## Migration `0003_advanced_platform` (upgrade head)

| Group | Schema changes |
|---|---|
| Memory 2.0 | `memories`: `importance`, `status`, `source_type`, `superseded_by`; new `memory_history` (approval/edit/archive audit) |
| Verification | `answer_verifications` (per-message claims, coverage, confidence, unsupported claims, conflicts, evidence) |
| Multimodal | `document_assets` (images, tables, charts: page, bbox, description, structured rows, storage path) |
| Knowledge graph | `graph_entities` (canonicalization, aliases, merges), `graph_relationships`, `graph_relationship_sources` (per-edge document/memory provenance) |
| Research & comparison | `research_reports`, `document_comparisons` |
| Study & productivity | `study_decks`, `study_progress` (Leitner boxes + SM-2 ease), `action_items`, `briefings` |
| Voice privacy | `voice_sessions` (transcript opt-in; audio never stored) |
| Security & observability | `audit_logs`, `llm_usage_logs` (token + estimated cost + provider failure monitoring) |

## Platform core (cross-cutting)

- `app/core/observability.py`: `audit()` and `record_llm_usage()` helpers, `provider_status()` aggregating `llm_usage_logs`, plus response-time middleware metrics.
- `app/core/config.py`: provider toggles and safety caps (`RESEARCH_MAX_STEPS`, `RESEARCH_MAX_TOOL_CALLS`, `RESEARCH_TIMEOUT_SECONDS`, `MEMORY_REQUIRE_APPROVAL`, `VOICE_STT_PROVIDER`, `VOICE_TTS_PROVIDER`, `OCR_PROVIDER`, `VISION_PROVIDER`, `AUDIT_LOGGING_ENABLED`).
- `app/core/security.py` + new `/api/security/*`: prompt-injection screening for external/untrusted text, full user data export, secure deletion of derived data, backup/restore docs & script.

## Phase-by-phase delivery

1. **Phase 1 — Memory 2.0**: categories `preference|project|learning|note|personal_knowledge`, importance/confidence, contradiction detection (supersede + history), approval/archive/delete, question-relevance scoring, `memory_ids` on SSE `done` explaining which memories influenced an answer, separate short-term conversation window from long-term store.
2. **Phase 2 — Source Verification**: claim extraction + passage grounding, exact document/page/snippet evidence, unsupported and conflicting claim detection, coverage & retrieval confidence, stored per answer and exposed via `/api/verification/*`.
3. **Phase 3 — Multimodal RAG**: extend `extraction.py` with OCR for scanned PDFs, image/diagram/table/chart extraction into `document_assets`, structured table rows, asset-aware chunk metadata, async ingestion, graceful corruption handling, and `/api/documents/{id}/assets` + `/api/search` asset hits.
4. **Phase 4 — Knowledge Graph**: entity/relationship extraction from ready documents and approved memories, canonical duplicate detection, merge/correction endpoints, source provenance per relationship, `/api/graph/*`.
5. **Phase 5 — Autonomous Research Agent**: new LangGraph `research` topology (plan → retrieve → compare → gaps → report), step/tool/time caps, retries, execution logging, optional approval-gated web research, `/api/research/*`.
6. **Phase 6 — Study Mode**: document-grounded summaries, MCQs, descriptive questions, flashcards, quizzes with difficulty, explanations with citations, progress + spaced repetition, Hindi/English, `/api/study/*`.
7. **Phase 7 — Productivity**: daily/weekly briefings, action-item extraction, knowledge-gap detection, research progress summaries, configurable reports, `/api/productivity/*`.
8. **Phase 8 — Voice AI**: configurable STT/TTS providers via env, Hinglish/Hindi/English language handling, interruptible streaming chat, voice document queries, transcript privacy controls, `/api/voice/*`.
9. **Phase 9 — Document Intelligence**: side-by-side comparison, differences/similarities/contradictions, fact extraction, scoped collection search with source highlighting, `/api/comparisons/*`.
10. **Phase 10 — Security & Observability**: audit logs, per-user memory/doc isolation tests, injection screening, secure derived-data deletion, data export, rate limits, token/cost tracking, provider failure monitoring, backup/restore runbook.

## UI additions (same design system)

Sidebar sections: Knowledge Graph (`/graph`), Research Agent (`/research`), Study Mode (`/study`), Daily Briefing (`/briefing`), Advanced Memory (`/memory` enhanced), Voice Assistant (`/voice`), Document Compare (`/compare`). Existing routes and E2E selectors remain unchanged for backward compatibility.

## Verification after each phase

`ruff check app`, `pytest app/tests -q`, `npm run typecheck`, `npm run build`, `npm run test:e2e`, plus targeted new unit/integration/API/isolation/security tests and live browser preview check.
