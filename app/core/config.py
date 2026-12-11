from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5433/pilot_ops"
    cors_origins: list[str] = ["http://localhost:3000"]

    # Auth is stubbed: GET /me returns this user until JWT is added.
    stub_user_id: str = "usr_admin"
    stub_user_name: str = "Admin"
    stub_user_role: str = "admin"

    # Shown as "current company" for internal employees in talent matches.
    company_name: str = "VantrixTech"

    upload_dir: str = "uploads"
    public_base_url: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
