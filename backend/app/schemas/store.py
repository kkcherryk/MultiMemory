"""Data shapes for the memory store."""

from typing import Annotated

from pydantic import BaseModel, Field

from app.schemas.ingestion import SourceType

Score = Annotated[float, Field(ge=0, le=1)]


class TrustDefaults(BaseModel):
    """Starting trust for a new source. A machine log is less likely to be wrong than a chat."""

    system_log: Score
    api: Score
    document: Score
    user_chat: Score
    web: Score

    def for_type(self, source_type: SourceType) -> float:
        return float(getattr(self, source_type))
