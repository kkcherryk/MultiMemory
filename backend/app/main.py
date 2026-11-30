from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.health import router as health_router
from app.core.config import get_settings
from app.core.db import create_engine
from app.core.logging import setup_logging


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup code runs before `yield`, shutdown code after it."""
    settings = get_settings()  # raises immediately if a required setting is missing
    setup_logging(settings.log_level)
    app.state.engine = create_engine(settings)
    yield
    await app.state.engine.dispose()


app = FastAPI(title="MultiMemory API", version="0.1.0", lifespan=lifespan)
app.include_router(health_router)
