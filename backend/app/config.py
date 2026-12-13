"""App settings, read from environment variables (or a .env file)."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://memoory:change-me-locally@localhost:5432/memoory"

    minio_endpoint: str = "localhost:9000"
    minio_root_user: str = "memoory"
    minio_root_password: str = "change-me-locally"
    minio_bucket: str = "documents"
    minio_secure: bool = False


settings = Settings()
