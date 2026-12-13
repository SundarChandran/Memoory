"""App settings, read from environment variables (or a .env file)."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://memoory:change-me-locally@localhost:5432/memoory"

    # Any S3-compatible store: SeaweedFS locally, a cloud object store in production.
    s3_endpoint: str | None = "http://localhost:8333"  # None = real AWS S3
    s3_access_key: str = "memoory"
    s3_secret_key: str = "change-me-locally"
    s3_bucket: str = "documents"
    s3_region: str = "us-east-1"


settings = Settings()
