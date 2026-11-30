"""Hybrid search in Postgres: vectors find the same meaning, full-text finds the same words."""

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from sqlalchemy import ColumnElement, Text, cast, func, literal_column, or_, select
from sqlalchemy.dialects.postgresql import TSQUERY, TSVECTOR
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Memory
from app.schemas.retrieval import Moment
from app.services.retrieval.select import NO_HIT, Hit
from app.services.temporal.queries import SHOWN

# Filled by Postgres (migration 0007). Not in the model, because only searching needs it and it
# should not be loaded with every memory.
SEARCH_TEXT = literal_column("memories.search_text", TSVECTOR)


async def search(
    session: AsyncSession,
    workspace_id: UUID,
    text: str,
    embedding: Sequence[float],
    limit: int,
    *,
    entity_ids: list[UUID] | None = None,
    moment: Moment | None = None,
) -> dict[UUID, Hit]:
    """`moment` removes facts of other times inside the database. Otherwise many old versions
    could fill the list and push the current one out."""
    conditions: list[ColumnElement[bool]] = [
        Memory.workspace_id == workspace_id,
        Memory.status.in_(SHOWN),
    ]
    if entity_ids is not None:
        conditions.append(Memory.subject_entity_id.in_(entity_ids))
    if moment is not None:
        conditions.append(Memory.valid_from <= moment.end)
        conditions.append(or_(Memory.valid_to.is_(None), Memory.valid_to > moment.start))

    distance = Memory.embedding.cosine_distance(list(embedding))
    nearest = await session.execute(
        select(Memory.id, distance).where(*conditions).order_by(distance, Memory.id).limit(limit)
    )
    found = {
        memory_id: Hit(similarity=1 - float(far), vector_rank=rank)
        for rank, (memory_id, far) in enumerate(nearest.all(), start=1)
    }

    # Postgres would ask for every word, but a question has words that no fact has. So: any word.
    every_word = cast(func.plainto_tsquery("english", text), Text)
    any_word = cast(func.replace(every_word, "&", "|"), TSQUERY)
    matching = await session.scalars(
        select(Memory.id)
        .where(*conditions, SEARCH_TEXT.op("@@")(any_word))
        .order_by(func.ts_rank(SEARCH_TEXT, any_word).desc(), Memory.id)
        .limit(limit)
    )
    for rank, memory_id in enumerate(matching.all(), start=1):
        found[memory_id] = replace(found.get(memory_id, NO_HIT), keyword_rank=rank)
    return found
