"""Maps the many ways to phrase a relation onto one registered predicate."""

from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Predicate
from app.services.extraction.names import normalize_predicate

Cardinality = Literal["single", "multi"]

# (name, cardinality, synonyms). Single values conflict; multi values live side by side.
STARTER_PREDICATES: list[tuple[str, Cardinality, list[str]]] = [
    ("uses_python_version", "single", ["python_version", "runs_python", "has_python_version"]),
    ("runs_os", "single", ["operating_system", "os", "uses_os"]),
    ("has_ip_address", "single", ["ip", "ip_address"]),
    ("has_status", "single", ["status", "state", "is_status"]),
    ("located_in", "single", ["location", "hosted_in", "is_located_in"]),
    ("lives_in", "single", ["resides_in", "home_city", "lives_at"]),
    ("works_at", "single", ["employer", "employed_by", "works_for"]),
    ("has_role", "single", ["job_title", "role"]),
    ("has_email", "single", ["email", "email_address"]),
    ("born_on", "single", ["birthday", "date_of_birth"]),
    ("likes", "multi", ["enjoys", "loves", "is_fond_of"]),
    ("dislikes", "multi", ["hates", "does_not_like"]),
    ("knows_language", "multi", ["speaks", "speaks_language"]),
    ("uses_technology", "multi", ["uses", "uses_tool", "uses_language"]),
    ("depends_on", "multi", ["requires", "relies_on"]),
    ("has_skill", "multi", ["skill", "skilled_in"]),
]

# The value of these is another entity, so it is linked to the real one.
ENTITY_PREDICATES = {"depends_on"}

# After this many days without confirmation, we are half as sure. The rest never fade.
HALF_LIFE_DAYS: dict[str, float] = {
    "has_status": 30,
    "has_ip_address": 180,
    "uses_python_version": 365,
    "works_at": 730,
    "has_role": 730,
    "lives_in": 1095,
}


async def ensure_starter_predicates(session: AsyncSession, workspace_id: UUID) -> None:
    rows = [
        {
            "workspace_id": workspace_id,
            "name": name,
            "cardinality": cardinality,
            "synonyms": synonyms,
            "reviewed": True,
            "default_decay": HALF_LIFE_DAYS.get(name),
        }
        for name, cardinality, synonyms in STARTER_PREDICATES
    ]
    await session.execute(insert(Predicate).values(rows).on_conflict_do_nothing())


async def list_predicates(session: AsyncSession, workspace_id: UUID) -> list[Predicate]:
    query = select(Predicate).where(Predicate.workspace_id == workspace_id)
    return list(await session.scalars(query.order_by(Predicate.name)))


async def resolve_predicate(
    session: AsyncSession, workspace_id: UUID, raw: str, cardinality: Cardinality
) -> tuple[Predicate, bool]:
    """Return (predicate, is_new). `cardinality` is only used when creating a new one."""
    name = normalize_predicate(raw)
    if found := await _find(session, workspace_id, name):
        return found, False

    # Another request may insert the same name right now, so let the unique rule decide.
    created = await session.scalar(
        insert(Predicate)
        .values(workspace_id=workspace_id, name=name, cardinality=cardinality)
        .on_conflict_do_nothing()
        .returning(Predicate)
    )
    if created is not None:
        return created, True
    found = await _find(session, workspace_id, name)
    assert found is not None  # the conflict proves that the row exists
    return found, False


async def find_predicate(session: AsyncSession, workspace_id: UUID, raw: str) -> Predicate | None:
    """For questions: nothing is ever created."""
    return await _find(session, workspace_id, normalize_predicate(raw))


async def _find(session: AsyncSession, workspace_id: UUID, name: str) -> Predicate | None:
    mine = Predicate.workspace_id == workspace_id
    if exact := await session.scalar(select(Predicate).where(mine, Predicate.name == name)):
        return exact
    matches = list(
        await session.scalars(select(Predicate).where(mine, Predicate.synonyms.contains([name])))
    )
    return matches[0] if len(matches) == 1 else None  # an ambiguous synonym proves nothing
