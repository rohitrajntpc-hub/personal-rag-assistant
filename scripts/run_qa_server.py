import os, json, sys
sys.path.insert(0, os.getcwd())
os.environ["DATABASE_URL"]="postgresql+asyncpg://rag:rag@127.0.0.1:5433/rag_assistant_qa_test"
os.environ["DATABASE_URL_SYNC"]="postgresql+psycopg://rag:rag@127.0.0.1:5433/rag_assistant_qa_test"
os.environ["REDIS_URL"]="redis://127.0.0.1:6379/15"
os.environ["ENVIRONMENT"]="test"
os.environ["DEBUG"]="false"
os.environ["ALLOW_DEBUG_RESET_TOKEN"]="true"
os.environ["JWT_SECRET"]="qa-test-jwt-secret-key-at-least-32-chars-long"
os.environ["GROQ_API_KEY"]=""
os.environ["GEMINI_API_KEY"]=""
os.environ["GROQ_BACKUP_MODEL"]=""
os.environ["GEMINI_CHAT_ENABLED"]="false"
os.environ["UPLOAD_DIR"]="D:/personal-rag-assistant/uploads/qa_manual"
os.environ["CORS_ORIGINS"]="http://127.0.0.1:5174"
os.environ["APP_BASE_URL"]="http://127.0.0.1:5174"
os.environ["TRUSTED_PROXY_IPS"]=""
os.environ["RATE_LIMIT_REQUESTS"]="1000"
os.environ["RATE_LIMIT_WINDOW_SECONDS"]="60"
os.environ["WEB_RESEARCH_ENABLED"]="false"

from app.core.config import get_settings, Settings
get_settings.cache_clear()
s = Settings(_env_file=None)
import app.core.config as cfg
cfg.settings = s
get_settings.cache_clear()
cfg.get_settings = lambda: s

import app.main as main_mod
main_mod.settings = s
import app.db.base as db_base
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
engine = create_async_engine(s.database_url, pool_pre_ping=True, pool_size=s.db_pool_size, max_overflow=s.db_max_overflow, pool_timeout=s.db_pool_timeout)
SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
db_base.engine = engine
db_base.AsyncSessionLocal = SessionLocal
import app.services.chat_service as chat_service
import app.services.ingestion_service as ingestion_service
import app.agents.graph as agent_graph
chat_service.AsyncSessionLocal = SessionLocal
ingestion_service.AsyncSessionLocal = SessionLocal
agent_graph.AsyncSessionLocal = SessionLocal

from app.services.llm_service import llm_service
class _MockLLM:
    def is_configured(self): return False
    async def stream_chat(self, messages, system=None, temperature=0.2, max_tokens=1200, preferred_provider=None):
        async def _gen():
            yield {"type":"error","message":"mock llm should not be used"}
        return _gen(), "mock", "mock-model", False
    async def complete(self, *a, **k):
        return "mock", "mock-model", False
llm_service.is_configured = _MockLLM().is_configured
llm_service.stream_chat = _MockLLM().stream_chat
llm_service.complete = _MockLLM().complete

# Test-only runtime override (no app code changes): allow load-test throughput when requested.
if os.environ.get('QA_DISABLE_RATE_LIMIT') == '1':
    from app.core.deps import rate_limiter
    async def _always_ok(*a, **k): return True
    rate_limiter.check_async = _always_ok
    rate_limiter.check = lambda *a, **k: True


from urllib.parse import urlsplit
u=urlsplit(s.database_url); ru=urlsplit(s.redis_url)
proof = {
  "env": s.environment,
  "db_host": u.hostname, "db_port": u.port, "db_name": u.path.lstrip('/'),
  "redis_host": ru.hostname, "redis_port": ru.port, "redis_db": (ru.path or '/').lstrip('/'),
  "llm_configured": llm_service.is_configured(),
  "groq_key_set": bool(s.groq_api_key), "gemini_key_set": bool(s.gemini_api_key),
  "upload_dir": s.upload_dir,
  "cors": s.cors_origin_list,
  "app_base_url": s.app_base_url,
}
print("QA_CONFIG_PROOF " + json.dumps(proof), flush=True)
import uvicorn
uvicorn.run(main_mod.app, host="127.0.0.1", port=8001, log_level="warning")
