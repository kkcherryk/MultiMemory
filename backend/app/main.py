import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Depends, FastAPI

from app.api.ask import router as ask_router
from app.api.auth import router as auth_router
from app.api.billing import router as billing_router
from app.api.deps import build_services, get_caller, rate_limit
from app.api.errors import add_error_handlers
from app.api.guard import Guard
from app.api.health import router as health_router
from app.api.read import router as read_router
from app.api.review import router as review_router
from app.api.webhooks import router as webhooks_router
from app.core.config import get_settings
from app.core.db import create_engine
from app.core.logging import setup_logging
from app.schemas.api import ErrorResponse
from app.services.webhooks.sender import run_forever


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup code runs before `yield`, shutdown code after it."""
    settings = get_settings()  # raises immediately if a required setting is missing
    setup_logging(settings.log_level)
    app.state.engine = create_engine(settings)
    async with httpx.AsyncClient(timeout=60) as client:
        app.state.services = build_services(settings, app.state.engine, client)
        worker = None
        if settings.webhook_worker:
            sending = run_forever(app.state.services.sessions, settings.webhook_allow_private)
            worker = asyncio.create_task(sending)
        yield
        if worker:
            worker.cancel()
    await app.state.engine.dispose()


app = FastAPI(title="MultiMemory API", version="0.1.0", lifespan=lifespan)
add_error_handlers(app)
app.add_middleware(Guard, hosts=set(get_settings().allowed_hosts))
app.include_router(health_router)
ERRORS: dict[int | str, dict[str, Any]] = {"4XX": {"model": ErrorResponse}}
app.include_router(auth_router, responses=ERRORS)
# Its own logins per route: Razorpay's webhook has none, and is checked by signature instead.
app.include_router(billing_router, responses=ERRORS)
# Everything about memories needs a login. Checked first, before any database work for the route.
for router in (ask_router, read_router, review_router, webhooks_router):
    app.include_router(
        router, responses=ERRORS, dependencies=[Depends(get_caller), Depends(rate_limit)]
    )
