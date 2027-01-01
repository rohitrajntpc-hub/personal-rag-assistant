# Architecture — Personal RAG Assistant

**Current architecture (authoritative).** Historical phase notes remain in [ARCHITECTURE_PLAN.md](ARCHITECTURE_PLAN.md); deployment details in [DEPLOYMENT.md](DEPLOYMENT.md); security in [SECURITY.md](SECURITY.md); end-to-end workflows in [WORKFLOWS.md](WORKFLOWS.md).

## 1) Complete file / folder architecture

The source tree below lists 183 files, including configuration, tests and documentation. Local secrets, uploads, dependency caches, build output and machine-specific QA helpers are excluded.

```text
personal-rag-assistant/
├── .dockerignore
├── .env.example
├── .gitignore
├── docker-compose.yml
├── README.md
├── render.yaml
├── .github/
│   └── workflows/
│       └── ci.yml
├── backend/
│   ├── alembic.ini
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── requirements-dev.txt
│   ├── requirements.txt
│   ├── alembic/
│   │   ├── env.py
│   │   ├── script.py.mako
│   │   └── versions/
│   │       ├── 0001_initial.py
│   │       ├── 0002_concurrency_guards.py
│   │       ├── 0003_advanced_platform.py
│   │       ├── 0004_refresh_families.py
│   │       ├── 0005_search_trigram.py
│   │       ├── 0006_chat_summary_cursor.py
│   │       └── __init__.py
│   └── app/
│       ├── __init__.py
│       ├── main.py
│       ├── agents/
│       │   ├── __init__.py
│       │   └── graph.py
│       ├── api/
│       │   ├── __init__.py
│       │   ├── agents.py
│       │   ├── assets.py
│       │   ├── auth.py
│       │   ├── chat.py
│       │   ├── collections.py
│       │   ├── comparisons.py
│       │   ├── conversations.py
│       │   ├── documents.py
│       │   ├── graph.py
│       │   ├── memories.py
│       │   ├── productivity.py
│       │   ├── research.py
│       │   ├── resume.py
│       │   ├── search.py
│       │   ├── security.py
│       │   ├── stats.py
│       │   ├── study.py
│       │   ├── users.py
│       │   ├── verification.py
│       │   └── voice.py
│       ├── core/
│       │   ├── __init__.py
│       │   ├── config.py
│       │   ├── deps.py
│       │   ├── locks.py
│       │   ├── logging.py
│       │   ├── observability.py
│       │   ├── redis.py
│       │   ├── security.py
│       │   └── text_utils.py
│       ├── db/
│       │   ├── __init__.py
│       │   └── base.py
│       ├── models/
│       │   └── __init__.py
│       ├── schemas/
│       │   ├── __init__.py
│       │   ├── auth.py
│       │   ├── chat.py
│       │   ├── documents.py
│       │   ├── memory.py
│       │   └── search.py
│       ├── services/
│       │   ├── __init__.py
│       │   ├── agent_service.py
│       │   ├── chat_service.py
│       │   ├── chunking.py
│       │   ├── comparison_service.py
│       │   ├── document_service.py
│       │   ├── embedding_service.py
│       │   ├── extraction.py
│       │   ├── graph_service.py
│       │   ├── ingestion_service.py
│       │   ├── llm_service.py
│       │   ├── memory_service.py
│       │   ├── multimodal.py
│       │   ├── onnx_embedding.py
│       │   ├── productivity_service.py
│       │   ├── research_service.py
│       │   ├── retrieval_service.py
│       │   └── verification_service.py
│       └── tests/
│           ├── __init__.py
│           ├── conftest.py
│           ├── rag_benchmark.json
│           ├── test_agents.py
│           ├── test_api_validation.py
│           ├── test_auth.py
│           ├── test_auth_extended.py
│           ├── test_chat_conversations.py
│           ├── test_documents.py
│           ├── test_documents_extended.py
│           ├── test_graph.py
│           ├── test_graph_extended.py
│           ├── test_improvements.py
│           ├── test_isolation_privacy.py
│           ├── test_llm_fallback.py
│           ├── test_memory_2.py
│           ├── test_memory_verification.py
│           ├── test_multimodal.py
│           ├── test_platform_features.py
│           ├── test_productivity_study.py
│           ├── test_rag_memory.py
│           ├── test_rag_retrieval.py
│           ├── test_research.py
│           ├── test_research_verification.py
│           ├── test_resilience.py
│           ├── test_resume_intelligence.py
│           ├── test_security_edge_cases.py
│           └── test_voice_extended.py
├── docs/
│   ├── ARCHITECTURE.md
│   ├── ARCHITECTURE_PLAN.md
│   ├── DEPLOYMENT.md
│   ├── SECURITY.md
│   ├── UPGRADE_PLAN.md
│   └── WORKFLOWS.md
├── frontend/
│   ├── .dockerignore
│   ├── Dockerfile
│   ├── index.html
│   ├── nginx.conf
│   ├── package-lock.json
│   ├── package.json
│   ├── playwright.config.ts
│   ├── postcss.config.js
│   ├── tailwind.config.cjs
│   ├── tsconfig.app.json
│   ├── tsconfig.json
│   ├── tsconfig.node.json
│   ├── vercel.json
│   ├── vite.config.ts
│   ├── e2e/
│   │   ├── auth.spec.ts
│   │   ├── chat_fallback.spec.ts
│   │   ├── platform.spec.ts
│   │   ├── rag.spec.ts
│   │   ├── resume.spec.ts
│   │   ├── voice.spec.ts
│   │   └── fixtures/
│   │       ├── contractor-policy.txt
│   │       ├── employee-handbook.txt
│   │       └── network-policy.txt
│   ├── public/
│   │   └── favicon.svg
│   └── src/
│       ├── App.tsx
│       ├── main.tsx
│       ├── vite-env.d.ts
│       ├── api/
│       │   └── client.ts
│       ├── components/
│       │   ├── chat/
│       │   │   ├── CitationPanel.tsx
│       │   │   ├── CodeHighlight.tsx
│       │   │   └── MarkdownContent.tsx
│       │   ├── documents/
│       │   │   └── DocumentPreviewDialog.tsx
│       │   ├── layout/
│       │   │   └── AppShell.tsx
│       │   └── ui/
│       │       ├── avatar.tsx
│       │       ├── badge.tsx
│       │       ├── button.tsx
│       │       ├── card.tsx
│       │       ├── dialog.tsx
│       │       ├── dropdown-menu.tsx
│       │       ├── input.tsx
│       │       ├── select.tsx
│       │       ├── textarea.tsx
│       │       └── toast.tsx
│       ├── lib/
│       │   ├── types.ts
│       │   ├── utils.ts
│       │   └── voice.ts
│       ├── pages/
│       │   ├── AgentsPage.tsx
│       │   ├── AuthPages.tsx
│       │   ├── BriefingPage.tsx
│       │   ├── ChatPage.tsx
│       │   ├── ComparePage.tsx
│       │   ├── GraphPage.tsx
│       │   ├── HomePage.tsx
│       │   ├── LibraryPage.tsx
│       │   ├── MemoryPage.tsx
│       │   ├── ResearchPage.tsx
│       │   ├── ResumeBuilderPage.tsx
│       │   ├── SearchPage.tsx
│       │   ├── SettingsPage.tsx
│       │   ├── StudyPage.tsx
│       │   └── VoicePage.tsx
│       ├── stores/
│       │   ├── authStore.ts
│       │   ├── uiStore.ts
│       │   └── voiceStore.ts
│       └── styles/
│           └── index.css
└── scripts/
    ├── rag_quality.py
    └── rag_quality_cases.json
```

## 2) System context & deployment topology

```mermaid
flowchart LR
  subgraph Client["Browser"]
    SPA["React SPA (Vite)"]
    V["Web Speech API (STT/TTS)"]
  end
  subgraph Edge["Edge / Proxy"]
    NG["nginx (Docker) or Vercel Edge"]
    CF["CORS + X-Forwarded-For (trusted proxy only)"]
  end
  subgraph App["FastAPI backend (Docker / Render)"]
    API["20 API routers + /health + /api/health/ready"]
    SSE["SSE chat stream"]
    ING["Ingestion worker (startup recovery)"]
    LLM["llm_service: Groq primary, optional backup model and optional Gemini"]
    EMB["local sentence-transformers or ONNX (384 dims)"]
  end
  subgraph Data["State"]
    PG[("PostgreSQL 16 + pgvector<br/>29 tables, 6 Alembic migrations")]
    RD[("Redis<br/>rate limits + coordination")]
    FS[("Persistent disk<br/>UPLOAD_DIR + HF_HOME")]
  end
  EXT["Configured LLM API"]

  SPA --> NG --> CF --> API
  API --> SSE
  SPA --> V
  API --> PG
  API --> RD
  API --> FS
  ING --> EMB
  ING --> PG
  ING --> FS
  API --> LLM --> EXT
  API -. extractive fallback uses retrieved chunks .-> PG
```

## 3) Document ingestion & embedding workflow

```mermaid
flowchart TD
  A["POST /api/documents (multipart)"] --> B["Validate extension/MIME/size<br/>MAX_UPLOAD_SIZE"]
  B --> C["Randomized storage name -> UPLOAD_DIR"]
  C --> D["Document row status=queued"]
  D --> E["Redis/Postgres advisory lock<br/>(leader-gated startup recovery)"]
  E --> F["Extract text: PDF/DOCX/TXT/MD/CSV/XLSX<br/>PyMuPDF / Tesseract OCR"]
  F --> G["Clean + configurable chunking"]
  G --> H["Local multilingual embeddings<br/>paraphrase-multilingual-MiniLM-L12-v2 (384)"]
  H --> I["Insert chunks + embeddings (vector(384))<br/>HNSW cosine + GIN FTS indexes"]
  I --> J["Document status=ready"]
  F -.error.-> K["status=error + auditable reason"]
```

## 4) RAG chat SSE flow with honest fallback

```mermaid
sequenceDiagram
  autonumber
  participant U as Browser (ChatPage)
  participant A as /api/chat/stream
  participant S as chat_service
  participant R as retrieval_service (hybrid pgvector+FTS)
  participant M as memory_service / graph_service
  participant L as llm_service
  participant P as Postgres

  U->>A: POST message, conversation_id?, document_ids?, provider?
  A->>S: stream_rag_chat()
  S->>P: create/load conversation + user message
  S->>M: retrieve memories + graph facts
  S->>R: hybrid search (user-scoped)
  R-->>S: ranked chunks + numbered citations
  S-->>U: SSE meta + citations + progress
  alt LLM ready and configured
    S->>L: stream_chat(messages, system, provider)
    L->>L: Retry-After-aware capped backoff (<=10s) + cooldown
    alt Provider fails before any tokens
      L->>L: try a configured backup model or provider
    end
    L-->>S: tokens and model, or terminal failure
  end
  alt No configured provider completes and no tokens were sent
    S->>S: Answer from retrieved passages and explain the fallback reason
  else Provider fails after sending tokens
    S->>S: Keep partial text and append an interruption notice
  end
  S-->>U: SSE token deltas (no duplicates)
  S->>P: persist assistant Message(model, citations)
  S->>P: store verification and schedule derived memory updates when applicable
  S-->>U: SSE verification + done(message_id, model,<br/>used_fallback, fallback_reason, follow_ups)
  U->>U: render "Extractive fallback" badge<br/>(data-testid=fallback-badge) + reason banner
  Note over U,P: used_fallback is per-response; after reload the badge<br/>is derived from persisted model == 'retrieval-only'
```

## 5) Auth, token refresh & rate limiting

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant G as Rate limiter (Redis / in-process fallback)
  participant A as /api/auth/*
  participant P as Postgres

  C->>G: register / login / forgot-password
  G-->>A: IP limit (register 10/min, login 20/min, forgot 10/min)
  A->>P: Argon2 hash, user row, hashed refresh token family
  A-->>C: JWT access (short-lived) + refresh token
  C->>A: API request with Bearer access
  alt access expired
    A-->>C: 401
    C->>A: POST /api/auth/refresh
    A->>P: rotate refresh token within its family
    A-->>C: new access + refresh
    Note over A,P: Reuse of a rotated token revokes the family
  end
  Note over A,P: Every document/chunk/conversation/message/memory/agent<br/>query is filtered by user_id (IDOR isolation tests in pytest)
```

## 6) Data model

Foreign keys and cardinalities for all 29 application tables. The diagram excludes the Alembic bookkeeping table.

```mermaid
erDiagram
  users ||..o| user_profiles : user_id
  users ||..o{ refresh_tokens : user_id
  users ||..o{ password_reset_tokens : user_id
  users ||..o{ collections : user_id
  users ||..o{ documents : user_id
  collections |o..o{ documents : collection_id
  collections ||..o{ collection_documents : collection_id
  documents ||..o{ collection_documents : document_id
  documents ||..o{ document_chunks : document_id
  users ||..o{ document_chunks : user_id
  document_chunks ||..o| embeddings : chunk_id
  documents ||..o{ embeddings : document_id
  users ||..o{ embeddings : user_id
  users ||..o{ conversations : user_id
  conversations ||..o{ messages : conversation_id
  users ||..o{ messages : user_id
  users ||..o{ memories : user_id
  users ||..o{ memory_history : user_id
  memories ||..o{ memory_history : memory_id
  users ||..o{ answer_verifications : user_id
  messages ||..o| answer_verifications : message_id
  documents ||..o{ document_assets : document_id
  users ||..o{ document_assets : user_id
  users ||..o{ graph_entities : user_id
  graph_entities |o..o{ graph_entities : merged_into_id
  users ||..o{ graph_relationships : user_id
  graph_entities ||..o{ graph_relationships : source_entity_id
  graph_entities ||..o{ graph_relationships : target_entity_id
  graph_relationships ||..o{ graph_relationship_sources : relationship_id
  users ||..o{ graph_relationship_sources : user_id
  users ||..o{ research_reports : user_id
  agent_executions |o..o{ research_reports : execution_id
  users ||..o{ study_decks : user_id
  users ||..o{ study_progress : user_id
  study_decks ||..o{ study_progress : deck_id
  users ||..o{ action_items : user_id
  users ||..o{ briefings : user_id
  users ||..o{ document_comparisons : user_id
  users ||..o{ voice_sessions : user_id
  users |o..o{ audit_logs : user_id
  users |o..o{ llm_usage_logs : user_id
  users ||..o{ agent_executions : user_id
  users ||..o{ usage_logs : user_id
```

## 7) Module responsibility map

| Layer | Key files | Responsibility |
|---|---|---|
| Entrypoint | `backend/app/main.py` | FastAPI app, CORS, 20 routers, lifespan, startup recovery |
| Config | `backend/app/core/config.py` | Env settings, production secret validation (`JWT_SECRET` >=32) |
| Auth/safety | `core/security.py`, `core/deps.py`, `api/auth.py` | Argon2, JWT rotation, rate limits, user scoping |
| Coordination | `core/locks.py`, `core/redis.py` | Redis + Postgres advisory locks, bounded fallback |
| Ingest | `services/document_service.py`, `ingestion_service.py`, `extraction.py`, `chunking.py`, `multimodal.py` | Upload validation, extraction/OCR, chunking, status |
| Embeddings | `services/embedding_service.py`, `onnx_embedding.py` | Local sentence-transformers / ONNX (384 dims) |
| Retrieval | `services/retrieval_service.py` | pgvector cosine + Postgres FTS hybrid search |
| Chat | `api/chat.py`, `services/chat_service.py`, `services/llm_service.py`, `services/verification_service.py` | SSE streaming, citations, Retry-After backoff, extractive fallback, verification |
| Memory/Graph | `services/memory_service.py`, `graph_service.py` | Durable facts with provenance, contradiction history, entity/relation graph |
| Agents/Platform | `agents/graph.py`, `services/{agent,research,comparison,productivity}_service.py`, `api/{resume,study,voice,stats,security}.py` | Bounded LangGraph workflows, approval gates, study/briefings/resume/voice/privacy |
| Frontend | `frontend/src/api/client.ts`, `pages/*`, `stores/*`, `components/*` | SPA, SSE consumption, fallback banner/badge, i18n (EN/HI), themes |
| Migrations | `backend/alembic/versions/0001..0006` | Schema, pgvector extension, trigram/HNSW indexes, refresh families, chat cursor |

## 8) Guardrails encoded in the repo

- **Test DB safety:** `backend/app/tests/conftest.py` refuses DBs not named `rag_assistant_test*`; `frontend/playwright.config.ts` `assertSafeE2EDatabase()` refuses non-`rag_assistant_test*` DBs, uses isolated `8101`/`5176`, `reuseExistingServer: false`, empty LLM keys, `GEMINI_CHAT_ENABLED=false`, Redis DB `15`, `uploads/qa_e2e` locally, and a dedicated Vite E2E cache.
- **Gemini chat is disabled** in `.env.example`, Playwright and CI. It is optional in deployments.
- **No secrets in repo:** `.env` is gitignored; `.env.example` contains placeholders only.
