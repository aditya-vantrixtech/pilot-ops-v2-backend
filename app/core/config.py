from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "development" relaxes the production guards below (default secret / initial password).
    env: str = "development"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5433/pilot_ops"
    cors_origins: list[str] = ["http://localhost:3000"]

    # Auth. JWT (HS256) with sub=userId.
    jwt_secret: str = DEV_JWT_SECRET
    jwt_expire_minutes: int = 15  # short-lived access token; the refresh cookie renews it
    refresh_token_days: int = 7
    # Session cookies. `cookie_secure=None` means "on unless ENV=development".
    cookie_secure: bool | None = None
    cookie_samesite: str = "lax"  # lax | strict | none (none requires secure)
    cookie_domain: str | None = None  # e.g. ".example.com" to share with the frontend host
    # Failed-login lockout (per username, in-process): N failures within the window lock it.
    login_max_failures: int = 5
    login_lockout_minutes: int = 15
    # Seed password for the "superadmin" user. The default is for local dev only.
    superadmin_initial_password: str = "admin123"

    # Shown as "current company" for internal employees in talent matches.
    company_name: str = "VantrixTech"

    upload_dir: str = "uploads"
    public_base_url: str = ""

    @property
    def is_development(self) -> bool:
        return self.env.lower() == "development"

    @property
    def cookies_secure(self) -> bool:
        return (not self.is_development) if self.cookie_secure is None else self.cookie_secure


@lru_cache
def get_settings() -> Settings:
    return Settings()
