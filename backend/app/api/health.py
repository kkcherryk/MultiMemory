import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings, get_settings
from app.core.monitoring import METRICS_TYPE, metrics_text
from app.schemas.health import HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


def get_engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


@router.get("/health", responses={503: {"model": HealthResponse}})
async def health(
    response: Response,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """200 only when the database answers and pgvector is installed, otherwise 503."""
    try:
        async with engine.connect() as connection:
            has_vector = await connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
            )
    except (SQLAlchemyError, OSError) as error:
        # Log only the type: driver messages can contain connection details.
        logger.error("Database health check failed: %s", type(error).__name__)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(
            status="degraded", app=settings.app_name, database="down", pgvector="unknown"
        )

    if not has_vector:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(
            status="degraded", app=settings.app_name, database="up", pgvector="missing"
        )
    return HealthResponse(status="ok", app=settings.app_name, database="up", pgvector="installed")


@router.get("/metrics", include_in_schema=False)
async def metrics(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str, Header()] = "",
) -> Response:
    """Numbers for Prometheus or Grafana: requests by route and status, and how long they took.

    Off unless METRICS_TOKEN is set, and then only with that token: route names and counts tell
    an attacker which parts of the API exist and how busy they are.
    """
    token = settings.metrics_token
    expected = f"Bearer {token.get_secret_value()}" if token else None
    if expected is None or not hmac.compare_digest(authorization.encode(), expected.encode()):
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    return Response(metrics_text(), media_type=METRICS_TYPE)
