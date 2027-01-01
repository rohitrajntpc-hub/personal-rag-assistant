"""Application configuration loaded from environment variables / .env."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Personal AI RAG Assistant"
    environment: str = "development"
    debug: bool = False

    database_url: str = Field(
        default="postgresql+asyncpg://rag:rag@127.0.0.1:5433/rag_assistant"
    )
    database_url_sync: str = Field(
        default="postgresql+psycopg://rag:rag@127.0.0.1:5433/rag_assistant"
    )
    redis_url: str = "redis://127.0.0.1:6379/0"
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1, le=120)

    jwt_secret: str = "change-me-in-dev-only-change-me-in-dev-only"
    allow_debug_reset_token: bool = False
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 14

    gemini_api_key: str = ""
    gemini_chat_enabled: bool = True
    groq_api_key: str = ""
    llm_provider: Literal["gemini", "groq"] = "gemini"
    gemini_model: str = "gemini-2.5-flash"
    groq_model: str = "openai/gpt-oss-20b"
    groq_backup_model: str = ""
    llm_timeout_seconds: float = 45.0

    embedding_provider: Literal["local", "gemini"] = "local"
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    gemini_embedding_model: str = "models/text-embedding-004"
    embedding_dim: int = 384
    embedding_onnx_path: str = ""

    cors_origins: str | list[str] = "http://localhost:5173,http://127.0.0.1:5173"

    upload_dir: str = "D:/personal-rag-assistant/uploads"
    max_upload_size: int | None = None  # MAX_UPLOAD_SIZE (MB); overrides MAX_UPLOAD_SIZE_MB when set
    max_upload_size_mb: int = 25
    allowed_extensions: list[str] = [".pdf", ".docx", ".txt", ".md", ".csv", ".xlsx"]

    default_chunk_size: int = 1000
    default_chunk_overlap: int = 150
    retrieval_top_k: int = 6
    retrieval_fetch_k: int = 20

    memory_extraction_enabled: bool = True
    memory_require_approval: bool = False
    agent_max_iterations: int = 6
    web_research_enabled: bool = False

    # Advanced platform provider toggles & safety caps
    research_max_steps: int = 12
    research_max_tool_calls: int = 16
    research_timeout_seconds: float = 90.0
    ocr_provider: Literal["pytesseract", "pymupdf", "none"] = "pytesseract"
    ocr_tessdata_dir: str | None = None
    vision_provider: Literal["none", "gemini"] = "none"
    voice_stt_provider: Literal["browser", "gemini"] = "browser"
    voice_tts_provider: Literal["browser", "gemini"] = "browser"
    voice_enabled: bool = True
    voice_max_transcript_chars: int = 2000
    study_spaced_repetition_enabled: bool = True
    briefing_max_items: int = 20
    audit_logging_enabled: bool = True

    rate_limit_requests: int = 60
    rate_limit_window_seconds: int = 60
    # Union with str first prevents pydantic-settings from JSON-decoding env strings
    # before parse_trusted_proxies can split comma-separated IPs/CIDRs.
    trusted_proxy_ips: str | list[str] = []

    # Optional SMTP for password-reset emails (use any SMTP server you control)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True
    app_base_url: str = "http://localhost:5173"
    # Optional news API key for fetching recent news (set in production dashboard; empty = disabled).
    news_api_key: str = ""

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_async_db_url(cls, v: str) -> str:
        # Managed Postgres providers (e.g. Render) supply `postgres://...`
        if isinstance(v, str) and v.startswith(("postgres://", "postgresql://")):
            return "postgresql+asyncpg://" + v.split("://", 1)[1]
        return v

    @field_validator("database_url_sync", mode="before")
    @classmethod
    def normalize_sync_db_url(cls, v: str) -> str:
        if isinstance(v, str) and v.startswith("postgres://"):
            return "postgresql+psycopg://" + v[len("postgres://") :]
        if isinstance(v, str) and v.startswith("postgresql+asyncpg://"):
            return "postgresql+psycopg://" + v[len("postgresql+asyncpg://") :]
        if isinstance(v, str) and v.startswith("postgresql://"):
            return "postgresql+psycopg://" + v[len("postgresql://") :]
        return v

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if self.environment.lower() == "production":
            secret = self.jwt_secret.strip()
            if len(secret) < 32 or secret == "change-me-in-dev-only-change-me-in-dev-only":
                raise ValueError("JWT_SECRET must be a unique 32+ character secret in production")
        return self

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors(cls, v):
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @field_validator("trusted_proxy_ips", mode="before")
    @classmethod
    def parse_trusted_proxies(cls, v):
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def cors_origin_list(self) -> list[str]:
        if isinstance(self.cors_origins, list):
            return self.cors_origins
        return [s.strip() for s in str(self.cors_origins).split(",") if s.strip()]

    @property
    def effective_max_upload_mb(self) -> float:
        return float(self.max_upload_size if self.max_upload_size is not None else self.max_upload_size_mb)

    @property
    def max_upload_size_bytes(self) -> int:
        return int(self.effective_max_upload_mb * 1024 * 1024)

    def ensure_upload_dir(self) -> Path:
        path = Path(self.upload_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

# Keep Hugging Face model caches on D drive when available (Windows only)
if os.name == "nt":
    dev_cache = r"D:\dev-cache\huggingface"
    if os.path.exists(dev_cache):
        os.environ.setdefault("HF_HOME", dev_cache)
        os.environ.setdefault("HUGGINGFACE_HUB_CACHE", os.path.join(dev_cache, "hub"))
