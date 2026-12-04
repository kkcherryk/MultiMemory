"""A human settles what the engine could not. The same audit log, locks and dates as the engine."""

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Decision, Memory, MemoryEdge
from app.schemas.api import Answer
from app.schemas.resolution import Claim, ResolutionLimits
from app.schemas.store import DecisionAction, NewDecision
from app.services.dependencies.service import RELEVANT, refresh_impacts
from app.services.resolution.compare import classify, root, same_context
from app.services.resolution.engine import load_related, lock_entities
from app.services.store.graph import link_memories, record_decision
from app.services.store.memories import get_memory, set_status

ACTIONS: dict[Answer, DecisionAction] = {
    "replace": "REPLACE",
    "correct": "REPLACE",
    "older": "REPLACE",
    "reject": "REJECT",
    "keep_both": "COEXIST",
    "same": "MERGE",
    "restore": "RESTORE",
}
MEANING: dict[Answer, str] = {
    "replace": "it changed, so the old value is history",
    "correct": "the old value was never true",
    "older": "the new text describes an earlier state",
    "reject": "the new text is wrong",
    "keep_both": "both are true",
    "same": "both say the same thing",
    "restore": "it was right after all",
}
FLAG = "A human flagged this as possibly wrong."


class ResolveError(Exception):
    """This answer does not fit the facts. The message is shown."""


class ChangedError(Exception):
    """Somebody or something changed the facts since they were shown."""


@dataclass
class Case:
    new: Claim
    decided: list[Claim]  # what the human answers about
    others: list[Claim]  # also in conflict with it, but the dates say how
    all: list[Claim]
    edges: list[MemoryEdge] = field(default_factory=list)

    @property
    def version(self) -> str:
        seen = [
            f"{c.id} {c.status} {c.valid_to} {c.confidence} {c.trust}"
            for c in [self.new, *self.decided, *self.others]
        ]
        return hashlib.sha256("\n".join(sorted(seen)).encode()).hexdigest()[:32]


async def load_case(
    session: AsyncSession, workspace_id: UUID, memory_id: UUID, limits: ResolutionLimits
) -> Case:
    memory = await get_memory(session, workspace_id, memory_id)
    edges = list(
        await session.scalars(
            select(MemoryEdge)
            .where(
                MemoryEdge.workspace_id == workspace_id,
                MemoryEdge.type.in_(("contradicts", "duplicate_of", "supersedes")),
            )
            # Only edges of this entity's memories.
            .where(
                MemoryEdge.from_memory_id.in_(
                    select(Memory.id).where(
                        Memory.workspace_id == workspace_id,
                        Memory.subject_entity_id == memory.subject_entity_id,
                    )
                )
            )
        )
    )
    claims = await load_related(
        session, workspace_id, memory.subject_entity_id, None, memory.embedding
    )
    by_id = {claim.id: claim for claim in claims}
    if memory.status != "disputed" or memory.id not in by_id:
        raise ChangedError("This conflict is already resolved.")
    new = by_id[memory.id]
    parents = {
        e.from_memory_id: e.to_memory_id
        for e in edges
        if e.type == "duplicate_of"
        and e.from_memory_id in by_id
        and by_id[e.from_memory_id].status == "merged"
    }
    # If what it contradicted was merged since, the question is about what it was merged into.
    linked = {
        root(e.to_memory_id, parents)
        for e in edges
        if e.type == "contradicts" and e.from_memory_id == new.id
    } - {new.id}
    decided = [c for c in claims if c.id in linked and c.status != "merged"]
    others = []
    for claim in claims:
        if claim.id in linked or claim.id == new.id:
            continue
        if claim.status not in ("active", "historical"):
            continue
        if claim.predicate != new.predicate or not same_context(claim.context, new.context):
            continue
        if classify(new, claim, limits) != "conflict":
            continue
        if claim.start == new.start and claim.valid_to != claim.start:
            decided.append(claim)  # the dates cannot tell
        else:
            others.append(claim)
    return Case(new, decided, others, claims, edges)


async def list_conflicts(
    session: AsyncSession, workspace_id: UUID, limit: int, offset: int
) -> tuple[list[Memory], int]:
    """Oldest first: they have waited longest."""
    rules = [Memory.workspace_id == workspace_id, Memory.status == "disputed"]
    total = await session.scalar(select(func.count()).select_from(Memory).where(*rules))
    page = select(Memory).where(*rules).order_by(Memory.recorded_at, Memory.id)
    return list(await session.scalars(page.limit(limit).offset(offset))), total or 0


async def resolve(
    session: AsyncSession,
    workspace_id: UUID,
    memory_id: UUID,
    answer: Answer,
    reason: str,
    version: str,
    limits: ResolutionLimits,
    *,
    same_as: UUID | None = None,
) -> Decision:
    memory = await get_memory(session, workspace_id, memory_id)
    # The same lock as ingestion, so no text can arrive between the check and the change.
    await lock_entities(session, workspace_id, {memory.subject_entity_id})
    await session.refresh(memory)
    case = await load_case(session, workspace_id, memory_id, limits)
    if case.version != version:
        raise ChangedError("The facts have changed since you looked. Please look again.")

    work = Work(session, workspace_id, case)
    if answer == "restore":
        before = await last_flag(session, workspace_id, memory_id)
        if before is None:
            raise ResolveError("Only a fact that a human flagged can be restored.")
        await restore(session, workspace_id, memory, before)
    elif answer == "reject":
        await set_status(session, workspace_id, memory_id, "rejected")
    elif answer == "keep_both":
        await work.set_new(case.others)  # both, until a later fact ends them
        for claim in case.decided:
            await link_memories(session, workspace_id, memory_id, claim.id, "coexists_with")
    elif answer == "same":
        await work.merge(same_as, limits)
    elif answer == "older":
        await work.make_older()
    else:
        await work.put_in_force(correct=answer == "correct")

    decision = await record_decision(
        session,
        workspace_id,
        NewDecision(
            new_memory_id=memory_id,
            candidate_memory_ids=[c.id for c in case.decided],
            action=ACTIONS[answer],
            method="human",
            explanation=f"A human decided: {MEANING[answer]}. Reason: {reason}",
            signals={"answer": answer, "reason": reason},
        ),
    )
    if case.new.predicate in RELEVANT:
        await refresh_impacts(session, workspace_id, {memory.subject_entity_id})
    return decision


async def flag(session: AsyncSession, workspace_id: UUID, memory_id: UUID, reason: str) -> Decision:
    """ "This is wrong": the fact leaves service and waits in the inbox. Nothing is deleted, and
    what it was before is kept, so that it can be restored."""
    memory = await get_memory(session, workspace_id, memory_id)
    await lock_entities(session, workspace_id, {memory.subject_entity_id})
    await session.refresh(memory)
    if memory.status not in ("active", "historical"):
        raise ResolveError(f"A {memory.status} fact cannot be flagged.")
    before = {
        "status": memory.status,
        "valid_to": memory.valid_to.isoformat() if memory.valid_to else None,
    }
    await set_status(session, workspace_id, memory_id, "disputed")
    decision = await record_decision(
        session,
        workspace_id,
        NewDecision(
            new_memory_id=memory_id,
            action="FLAG_FOR_REVIEW",
            method="human",
            explanation=f"{FLAG} Reason: {reason}",
            signals={"flagged": True, "reason": reason, "before": before},
        ),
    )
    if memory.predicate in RELEVANT:
        await refresh_impacts(session, workspace_id, {memory.subject_entity_id})
    return decision


async def last_flag(
    session: AsyncSession, workspace_id: UUID, memory_id: UUID
) -> dict[str, Any] | None:
    """What the fact was before a human flagged it, if the latest decision about it was that."""
    latest = await session.scalar(
        select(Decision)
        .where(
            Decision.workspace_id == workspace_id,
            Decision.new_memory_id == memory_id,
            # A flag can make the system log a cascade or an impact. Those are not answers.
            Decision.action.not_in(("CASCADE", "IMPACT")),
        )
        .order_by(Decision.created_at.desc(), Decision.id.desc())
        .limit(1)
    )
    if latest is None or not latest.signals.get("flagged"):
        return None
    before: dict[str, Any] = latest.signals["before"]
    return before


async def restore(
    session: AsyncSession, workspace_id: UUID, memory: Memory, before: dict[str, Any]
) -> None:
    ended = before.get("valid_to")
    valid_to = datetime.fromisoformat(ended) if ended else None
    if before["status"] == "historical" and valid_to is not None:
        await set_status(session, workspace_id, memory.id, "historical", valid_to=valid_to)
        return
    await set_status(session, workspace_id, memory.id, "active")
    memory.valid_to = valid_to  # a stated end ("until Friday") comes back too
    await session.flush()


@dataclass
class Work:
    session: AsyncSession
    workspace_id: UUID
    case: Case

    async def put_in_force(self, *, correct: bool) -> None:
        """The new fact counts from its own start. Facts before it end there, unless they were
        never true. A fact after it (known from the dates) ends it."""
        new, case = self.case.new, self.case
        if not correct:
            for old in case.decided:
                if old.start >= new.start:
                    raise ResolveError(
                        f'"{old.value}" did not begin before "{new.value}", so it cannot be what '
                        "came before it. Please choose another answer."
                    )
        else:
            for old in case.decided:
                await self._never_true(old)
        before = [c for c in case.others if c.start < new.start]
        if not correct:
            before += case.decided
        for old in before:
            if old.valid_to is None or old.valid_to > new.start:
                await self._end(old, new.start)
        await self.set_new(case.others)

    async def make_older(self) -> None:
        new, case = self.case.new, self.case
        if not case.decided:
            raise ResolveError("There is no existing fact that could come after it.")
        for later in case.decided:
            if later.start <= new.start:
                raise ResolveError(
                    f'"{later.value}" did not begin after "{new.value}", so the new text cannot be '
                    "about an earlier time. Please choose another answer."
                )
        for old in case.others:
            if old.start < new.start and (old.valid_to is None or old.valid_to > new.start):
                await self._end(old, new.start)
        await self.set_new([*case.others, *case.decided])

    async def merge(self, same_as: UUID | None, limits: ResolutionLimits) -> None:
        new = self.case.new
        # What has ended since can still be the same, if it was true when the new one began.
        options = [c for c in self.case.decided if c.valid_to is None or c.valid_to > new.start]
        if same_as is not None:
            options = [c for c in options if c.id == same_as]
        if len(options) != 1:
            raise ResolveError("Choose with same_as which existing fact says the same.")
        old = options[0]
        if old.negated != new.negated:
            raise ResolveError("One of the two denies the other, so they cannot be the same.")
        await set_status(self.session, self.workspace_id, new.id, "merged")
        await link_memories(self.session, self.workspace_id, new.id, old.id, "duplicate_of")
        if new.source_id != old.source_id and new.source_id not in old.supporters:
            target = await get_memory(self.session, self.workspace_id, old.id, lock=True)
            doubt = 1 - target.confidence
            target.confidence += doubt * limits.merge_boost * new.trust * new.confidence

    async def _end(self, old: Claim, when: datetime) -> None:
        await set_status(self.session, self.workspace_id, old.id, "historical", valid_to=when)
        await link_memories(self.session, self.workspace_id, self.case.new.id, old.id, "supersedes")

    async def _never_true(self, old: Claim) -> None:
        """Takes it out. What it had replaced then lasted until the new fact."""
        new = self.case.new
        replaced = {
            e.to_memory_id
            for e in self.case.edges
            if e.type == "supersedes" and e.from_memory_id == old.id
        }
        await set_status(self.session, self.workspace_id, old.id, "rejected")
        for claim in self.case.others:
            if claim.id not in replaced or claim.valid_to != old.start:
                continue
            if claim.start >= new.start:
                raise ResolveError("The dates do not fit together. Reject one of the facts.")
            await self._end(claim, new.start)

    async def set_new(self, possible: list[Claim]) -> None:
        new = self.case.new
        later = [c for c in possible if c.start > new.start]
        # A fact that was rejected a moment ago cannot end the new one.
        if not later:
            await set_status(self.session, self.workspace_id, new.id, "active")
            return
        end = min(c.start for c in later)
        await set_status(self.session, self.workspace_id, new.id, "historical", valid_to=end)
        for claim in later:
            if claim.start == end:
                await link_memories(self.session, self.workspace_id, claim.id, new.id, "supersedes")
