"""Ready-made rows for database tests."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import EMBEDDING_DIMENSIONS, Entity, Memory, Predicate, Source

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)
VECTOR = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


@dataclass
class Ids:
    workspace: UUID
    entity: UUID
    source: UUID


async def seed(sessions: async_sessionmaker[AsyncSession], workspace: UUID | None = None) -> Ids:
    """A workspace with one entity, one predicate and one source."""
    ids = Ids(workspace or uuid4(), uuid4(), uuid4())
    async with sessions.begin() as session:
        session.add_all(
            [
                Entity(
                    id=ids.entity,
                    workspace_id=ids.workspace,
                    name="Server A",
                    normalized_name="server a",
                    embedding=VECTOR,
                ),
                Predicate(
                    workspace_id=ids.workspace, name="uses_python_version", cardinality="single"
                ),
                Source(
                    id=ids.source,
                    workspace_id=ids.workspace,
                    type="system_log",
                    name="cron",
                    trust_score=0.9,
                ),
            ]
        )
    return ids


def stored_memory(ids: Ids, **changes: object) -> Memory:
    values: dict[str, object] = {
        "workspace_id": ids.workspace,
        "subject_entity_id": ids.entity,
        "predicate": "uses_python_version",
        "object_value": "3.12",
        "raw_text": "Server A uses Python 3.12",
        "valid_from": NOW,
        "valid_from_latest": NOW,
        "valid_from_precision": "exact",
        "valid_from_basis": "stated",
        "observed_at": NOW,
        "source_id": ids.source,
        "confidence": 0.9,
        "embedding": VECTOR,
    }
    return Memory(**{**values, **changes})
