from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    database: Literal["up", "down"]
    pgvector: Literal["installed", "missing", "unknown"]
