import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url, text

# Configure test environment BEFORE importing application modules
TEST_DB = make_url(os.getenv(
    "RAG_TEST_DATABASE_URL", "postgresql+asyncpg://rag:rag@localhost:5433/rag_assistant_test"
))
if TEST_DB.get_backend_name() != "postgresql" or not (
    TEST_DB.database and (
        TEST_DB.database == "rag_assistant_test" or TEST_DB.database.startswith("rag_assistant_test_")
    )
):
    raise RuntimeError("Use a dedicated rag_assistant_test database for pytest")

_test_upload_root = tempfile.TemporaryDirectory(prefix="rag-pytest-")
TEST_UPLOAD_DIR = Path(_test_upload_root.name)
os.environ["DATABASE_URL"] = TEST_DB.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
os.environ["DATABASE_URL_SYNC"] = TEST_DB.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
os.environ["UPLOAD_DIR"] = str(TEST_UPLOAD_DIR)
os.environ["ENVIRONMENT"] = "development"
os.environ["ALLOW_DEBUG_RESET_TOKEN"] = "true"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-pytest-only-32chars-min"
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["GROQ_BACKUP_MODEL"] = ""
os.environ["EMBEDDING_PROVIDER"] = "local"
os.environ["LLM_PROVIDER"] = "gemini"

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.db.base import get_db  # noqa: E402
from app.main import app  # noqa: E402

TEST_DB_URL = os.environ["DATABASE_URL"]
test_engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
# Match production AsyncSessionLocal (autoflush=False) so tests catch
# flush-ordering / FK dependency bugs that autoflush would otherwise hide.
TestSessionLocal = async_sessionmaker(
    test_engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)


@pytest.fixture(scope="session", autouse=True)
def apply_migrations_and_patch_sessions():
    # Run real Alembic migrations against dedicated test database
    backend_dir = Path(__file__).resolve().parents[2]
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        env={**os.environ, "DATABASE_URL": TEST_DB_URL, "DATABASE_URL_SYNC": os.environ["DATABASE_URL_SYNC"]},
        check=True,
    )
    TEST_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    # Redirect module-level AsyncSessionLocal references (background tasks, agents) to test DB
    import app.agents.graph as agent_graph
    import app.db.base as db_base
    import app.services.chat_service as chat_service
    import app.services.ingestion_service as ingestion_service

    db_base.engine = test_engine
    db_base.AsyncSessionLocal = TestSessionLocal
    agent_graph.AsyncSessionLocal = TestSessionLocal
    chat_service.AsyncSessionLocal = TestSessionLocal
    ingestion_service.AsyncSessionLocal = TestSessionLocal

    yield

    _test_upload_root.cleanup()


@pytest_asyncio.fixture(autouse=True)
async def clean_database(apply_migrations_and_patch_sessions):
    tables = [
        "llm_usage_logs", "audit_logs", "voice_sessions", "briefings", "action_items",
        "study_progress", "study_decks", "document_comparisons", "research_reports",
        "graph_relationship_sources", "graph_relationships", "graph_entities",
        "document_assets", "answer_verifications", "memory_history",
        "usage_logs", "agent_executions", "memories", "messages", "conversations",
        "embeddings", "document_chunks", "collection_documents", "documents",
        "collections", "password_reset_tokens", "refresh_tokens", "user_profiles", "users",
    ]
    async with test_engine.begin() as conn:
        await conn.execute(text("TRUNCATE TABLE " + ", ".join(tables) + " CASCADE"))
    from app.core.deps import rate_limiter
    from app.core.redis import close_redis

    rate_limiter.use_redis = False
    rate_limiter._hits.clear()
    # Fresh upload directory per test
    if TEST_UPLOAD_DIR.exists():
        shutil.rmtree(TEST_UPLOAD_DIR, ignore_errors=True)
    TEST_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    yield
    from app.services.chat_service import drain_background_tasks

    await drain_background_tasks()
    await close_redis()


@pytest_asyncio.fixture
async def db_session():
    async with TestSessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def client():
    async def override_get_db():
        async with TestSessionLocal() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def user(client: AsyncClient) -> dict:
    """Register and authenticate a default test user."""
    data = await register_and_login(client)
    profile = data.get("user") or {}
    return {**profile, **data, "email": data.get("email") or profile.get("email")}


@pytest_asyncio.fixture
async def uploaded_document(client: AsyncClient, user: dict) -> dict:
    """Upload a small document for the authenticated test user."""
    resp = await client.post(
        "/api/documents/upload",
        files={"file": ("sample.txt", b"Project Orion deadline is 15 March 2026.", "text/plain")},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest_asyncio.fixture
async def another_collection(client: AsyncClient, user: dict) -> dict:
    """Create a second collection for the authenticated test user."""
    resp = await client.post(
        "/api/collections",
        json={"name": "Another Collection"},
        headers={"Authorization": f"Bearer {user['access_token']}"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture(autouse=True)
def deterministic_embeddings(monkeypatch):
    # Prevent fire-and-forget background ingestion tasks during tests; tests call process_document() explicitly.
    monkeypatch.setattr("app.api.documents.schedule_ingestion", lambda document_id: None)
    """Fast deterministic 384-d vectors for unit/integration tests (production uses real models)."""
    import hashlib
    import math
    import re

    from app.services import embedding_service as es_module

    def _vec(text: str) -> list[float]:
        words = re.findall(r"[a-zA-Z\u0900-\u097F]{2,}", text.lower())
        arr = [0.0] * 384
        for w in set(words):
            h = int(hashlib.md5(w.encode()).hexdigest(), 16)
            idx = h % 384
            arr[idx] += 1.0
        norm = math.sqrt(sum(x * x for x in arr)) or 1.0
        return [x / norm for x in arr]

    async def fake_embed_texts(texts):
        return [_vec(t) for t in texts]

    async def fake_embed_query(text):
        return _vec(text)

    monkeypatch.setattr(es_module.embedding_service, "embed_texts", fake_embed_texts)
    monkeypatch.setattr(es_module.embedding_service, "embed_query", fake_embed_query)
    return fake_embed_texts


async def register_and_login(client: AsyncClient, email: str = "alice@example.com", password: str = "Password123!"):
    resp = await client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "display_name": email.split("@")[0], "locale": "en"},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    client.headers["Authorization"] = f"Bearer {data['access_token']}"
    return data
