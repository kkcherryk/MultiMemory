"""Where facts come from, and how far we trust each place."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Source
from app.schemas.ingestion import SourceInfo
from app.schemas.store import TrustDefaults
from app.services.store.errors import RecordNotFoundError


async def get_or_create_source(
    session: AsyncSession, workspace_id: UUID, info: SourceInfo, defaults: TrustDefaults
) -> Source:
    """The default trust is used only on creation, so a score edited by a human is kept."""
    # Another request may insert the same source right now, so let the unique rule decide.
    created = await session.scalar(
        insert(Source)
        .values(
            workspace_id=workspace_id,
            type=info.type,
            name=info.name,
            trust_score=defaults.for_type(info.type),
        )
        .on_conflict_do_nothing()
        .returning(Source)
    )
    if created is not None:
        return created
    query = select(Source).where(
        Source.workspace_id == workspace_id, Source.type == info.type, Source.name == info.name
    )
    return (await session.scalars(query)).one()


async def list_sources(session: AsyncSession, workspace_id: UUID) -> list[Source]:
    query = select(Source).where(Source.workspace_id == workspace_id)
    return list(await session.scalars(query.order_by(Source.type, Source.name)))


async def set_trust(
    session: AsyncSession, workspace_id: UUID, source_id: UUID, trust_score: float
) -> Source:
    if not 0 <= trust_score <= 1:
        raise ValueError("trust_score must be between 0 and 1")
    query = select(Source).where(Source.workspace_id == workspace_id, Source.id == source_id)
    source = await session.scalar(query.with_for_update())
    if source is None:
        raise RecordNotFoundError("source not found")
    source.trust_score = trust_score
    await session.flush()
    return source
