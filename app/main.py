import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import ProgrammingError

from app.api.v1 import api_router
from app.core.config import DEV_JWT_SECRET, get_settings
from app.core.db import SessionLocal
from app.core.errors import register_error_handlers
from app.services.seed import seed_auth, warn_if_default_credentials


def _configure_logging() -> None:
    """Make `audit` / `app.*` INFO lines visible (uvicorn only configures its own loggers)."""
    for name in ("audit", "app"):
        lg = logging.getLogger(name)
        if not lg.handlers:
            h = logging.StreamHandler()
            h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
            lg.addHandler(h)
            lg.setLevel(logging.INFO)
            lg.propagate = False


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if not settings.is_development and settings.jwt_secret == DEV_JWT_SECRET:
        raise RuntimeError("JWT_SECRET must be set to a private value when ENV is not 'development'")
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    try:
        async with SessionLocal() as db:
            await seed_auth(db)
            await warn_if_default_credentials(db)
    except ProgrammingError as exc:  # tables missing: migrations not applied
        raise RuntimeError(
            "Database schema is missing or outdated. Run `alembic upgrade head` and restart."
        ) from exc
    yield


def create_app() -> FastAPI:
    _configure_logging()
    settings = get_settings()
    app = FastAPI(title="Ops Pilot API", version="0.1.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        # explicit: a "*" wildcard never covers Authorization in credentialed CORS requests
        allow_headers=["Authorization", "Content-Type", "Accept", "X-CSRF-Token", "X-Requested-With"],
        expose_headers=["Content-Disposition"],
    )
    register_error_handlers(app)

    @app.get("/health", tags=["meta"])
    async def health():
        return {"status": "ok"}

    app.include_router(api_router, prefix="/api/v1")

    return app


app = create_app()
