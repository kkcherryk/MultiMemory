"""What the job endpoints return."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class JobOut(BaseModel):
    id: UUID
    kind: str
    status: str  # queued, running, done or failed
    attempts: int
    rows: int
    result: dict[str, Any] | None  # for a batch: what /ingest/batch would have answered
    error: str | None
    created_at: datetime
    finished_at: datetime | None
