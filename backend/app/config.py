"""App settings, read from environment variables (or a .env file)."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings, read from environment variables or a `.env` file.

    Each field maps to an upper-case env var, e.g. `s3_bucket` -> S3_BUCKET.
    """
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://memoory:change-me-locally@localhost:5432/memoory"

    # Any S3-compatible store: SeaweedFS locally, a cloud object store in production.
    s3_endpoint: str | None = "http://localhost:8333"  # None = real AWS S3
    s3_access_key: str = "memoory"
    s3_secret_key: str = "change-me-locally"
    s3_bucket: str = "documents"
    s3_region: str = "us-east-1"

    # Auth: Google ID token in, our own session JWT (httpOnly cookie) out.
    google_client_id: str = ""
    jwt_secret: str = "change-me-locally-at-least-32-characters"  # set a long random value in production
    session_ttl_minutes: int = 60 * 24 * 7
    cookie_secure: bool = False  # True in production (HTTPS only)

    # LLM Gateway. Claude Haiku reads bills and answers questions.
    anthropic_api_key: str = ""  # secret: only in your local .env / a k8s Secret
    llm_model: str = "claude-haiku-5-5"
    llm_timeout_seconds: float = 30

    # Fallback when Claude fails: a small open model served by Ollama.
    # Empty URL = no fallback. Locally: docker compose --profile ollama up.
    ollama_url: str = ""                 # e.g. http://ollama:11434
    ollama_model: str = "qwen2.5:3b"     # ~2 GB, runs on CPU, good at JSON output
    ollama_timeout_seconds: float = 180  # CPU-only: a full bill takes 1-2 minutes

    # RAG: local embedding model (ONNX via fastembed, runs on CPU, no API cost).
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    model_cache_dir: str | None = None   # Docker sets /opt/models (model baked into the image)
    embedding_warmup: bool = True        # load the model in the background at startup
    rag_top_k: int = 6                   # document chunks sent to the LLM per question

    # Dates ("today", expiry) and the worker's schedule use this time zone.
    timezone: str = "Asia/Kolkata"
    notify_hour: int = 8                  # the worker runs daily at this local hour
    rules_file: str = "rules/notifications.yaml"

    # Uploads: largest bill file we accept.
    max_upload_mb: int = 10

    # React dev server, allowed to call the API with cookies.
    cors_origins: list[str] = ["http://localhost:5173"]

    # A2A agents (app/agents/). Public: the API's address as other agents see it,
    # written into the agent cards. Internal: how the Advisor reaches the Bill
    # Reader inside the same pod, without going out to the internet and back.
    public_api_url: str = "http://localhost:8000"     # production: https://<domain>/api
    internal_api_url: str = "http://127.0.0.1:8000"


settings = Settings()
