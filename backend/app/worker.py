"""The background worker: runs queued jobs and sends webhook events.

Start it with `python -m app.worker`. On a free host where a second process costs money, set
WORKER_IN_API=true instead and the API runs the same loops itself.
"""

import asyncio
import logging
import signal
from contextlib import suppress

import httpx

from app.api.deps import Services, build_services
from app.core.config import Settings, get_settings
from app.core.db import create_engine
from app.core.logging import setup_logging
from app.core.monitoring import setup_sentry
from app.services import jobs
from app.services.webhooks.sender import run_forever as send_webhooks

logger = logging.getLogger(__name__)


def start_background(services: Services, settings: Settings) -> list[asyncio.Task[None]]:
    tasks = [asyncio.create_task(send_webhooks(services.sessions, settings.webhook_allow_private))]
    if services.memory is not None:  # without an LLM key, jobs wait until one is set
        tasks.append(asyncio.create_task(jobs.run_forever(services.sessions, services.memory)))
    return tasks


async def stop_background(tasks: list[asyncio.Task[None]]) -> None:
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    setup_sentry(settings, "worker")
    engine = create_engine(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in ("SIGTERM", "SIGINT"):  # hosts send SIGTERM before stopping a container
        with suppress(NotImplementedError, AttributeError):  # Windows has no SIGTERM handler
            loop.add_signal_handler(getattr(signal, name), stop.set)
    async with httpx.AsyncClient(timeout=60) as client:
        services = build_services(settings, engine, client)
        tasks = start_background(services, settings)
        logger.info("Worker started")
        try:
            await stop.wait()
        finally:
            await stop_background(tasks)
            logger.info("Worker stopped")
    await engine.dispose()


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        asyncio.run(main())
