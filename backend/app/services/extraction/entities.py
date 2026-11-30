"""Decides which known entity a name refers to: exact, then alias, then embedding, else new."""

from typing import Literal
from uuid import UUID

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Entity
from app.services.extraction.embeddings import Embedder
from app.services.extraction.names import could_be_same_name, normalize_name

MatchMethod = Literal["exact", "alias", "embedding", "new"]

# Measured on MiniLM: "auth server" / "authentication server" is 0.876.
# No threshold is safe alone, so could_be_same_name must agree as well.
MIN_SIMILARITY = 0.85


async def resolve_entity(
    session: AsyncSession, embedder: Embedder, workspace_id: UUID, name: str, entity_type: str
) -> tuple[Entity, MatchMethod]:
    normalized = normalize_name(name)
    if found := await _find_exact(session, workspace_id, normalized):
        return found, "exact"
    if found := await _find_alias(session, workspace_id, normalized):
        return found, "alias"

    embedding = await embedder.embed(normalized)
    # Two people with similar names are usually two people.
    if entity_type != "person":
        found = await _find_similar(session, workspace_id, normalized, entity_type, embedding)
        if found:
            return found, "embedding"

    created = await session.scalar(
        insert(Entity)
        .values(
            workspace_id=workspace_id,
            name=name.strip(),
            normalized_name=normalized,
            type=entity_type,
            embedding=embedding,
        )
        .on_conflict_do_nothing()
        .returning(Entity)
    )
    if created is not None:
        return created, "new"
    found = await _find_exact(session, workspace_id, normalized)
    assert found is not None  # the conflict proves that the row exists
    return found, "exact"


async def find_entity(
    session: AsyncSession, embedder: Embedder, workspace_id: UUID, name: str
) -> Entity | None:
    """For questions: the same matching, but nothing is ever created."""
    normalized = normalize_name(name)
    if not normalized:
        return None
    if found := await _find_exact(session, workspace_id, normalized):
        return found
    if found := await _find_alias(session, workspace_id, normalized):
        return found
    embedding = await embedder.embed(normalized)
    return await _find_similar(session, workspace_id, normalized, "other", embedding)


async def entities_in_text(session: AsyncSession, workspace_id: UUID, text: str) -> list[Entity]:
    """Known entities whose name is in the text, longest name first."""
    words = literal(f" {normalize_name(text)} ")
    query = (
        select(Entity)
        .where(
            Entity.workspace_id == workspace_id,
            func.length(Entity.normalized_name) >= 2,  # "a" is in almost every sentence
            func.strpos(words, func.concat(" ", Entity.normalized_name, " ")) > 0,
        )
        .order_by(func.length(Entity.normalized_name).desc(), Entity.normalized_name)
    )
    found: list[Entity] = []
    for entity in await session.scalars(query):
        # "Server A" inside "Server A Backup" is not a second entity.
        if not any(f" {entity.normalized_name} " in f" {f.normalized_name} " for f in found):
            found.append(entity)
    return found


async def _find_exact(session: AsyncSession, workspace_id: UUID, name: str) -> Entity | None:
    query = select(Entity).where(
        Entity.workspace_id == workspace_id, Entity.normalized_name == name
    )
    found: Entity | None = await session.scalar(query)
    return found


async def _find_alias(session: AsyncSession, workspace_id: UUID, name: str) -> Entity | None:
    """Aliases are stored normalized. If two entities share an alias, choose neither."""
    query = select(Entity).where(
        Entity.workspace_id == workspace_id, Entity.aliases.contains([name])
    )
    matches = list(await session.scalars(query))
    return matches[0] if len(matches) == 1 else None


async def _find_similar(
    session: AsyncSession, workspace_id: UUID, name: str, entity_type: str, embedding: list[float]
) -> Entity | None:
    distance = Entity.embedding.cosine_distance(embedding)
    query = (
        select(Entity)
        .where(
            Entity.workspace_id == workspace_id,
            Entity.status == "active",
            Entity.type != "person",
            distance <= 1 - MIN_SIMILARITY,
        )
        .order_by(distance)
    )
    if entity_type != "other":
        query = query.where(Entity.type.in_([entity_type, "other"]))
    matches = [
        entity
        for entity in await session.scalars(query)
        if could_be_same_name(name, entity.normalized_name)
    ]
    return matches[0] if len(matches) == 1 else None  # unsure means a separate entity
