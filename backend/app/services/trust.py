"""What else must change when a source gets another trust score."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Memory
from app.services.dependencies.service import refresh_impacts


async def refresh_after_trust(session: AsyncSession, workspace_id: UUID, source_id: UUID) -> None:
    """A status from a weak source starts no cascade. So the alerts of every entity whose status
    this source told or confirmed are calculated again, in the same transaction."""
    entities = await session.scalars(
        select(Memory.subject_entity_id)
        .where(
            Memory.workspace_id == workspace_id,
            Memory.source_id == source_id,
            Memory.predicate == "has_status",
        )
        .distinct()
    )
    if changed := set(entities):
        await refresh_impacts(session, workspace_id, changed)
