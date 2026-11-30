"""Retirement and impact rules. Pure logic: no database and no clock."""

import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from app.schemas.temporal import FactState
from app.services.resolution.compare import split_sentences

# "Stopped" and "offline" are missing on purpose: they are temporary.
RETIRED = re.compile(r"\b(?:decommissioned|retired|deleted|destroyed|terminated)\b", re.IGNORECASE)
NOT_YET = re.compile(
    r"\b(?:not|never|un|partially|almost|nearly|soon|being|scheduled|pending|planned|to be|"
    r"will be|marked)\b",
    re.IGNORECASE,
)
MAX_AFFECTED = 1000


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime | None = None  # not part of the window; None means no end

    def overlap(self, other: "Window") -> "Window | None":
        start = max(self.start, other.start)
        ends = [end for end in (self.end, other.end) if end is not None]
        end = min(ends, default=None)
        return Window(start, end) if end is None or start < end else None


def merge(windows: list[Window]) -> list[Window]:
    merged: list[Window] = []
    for window in sorted(windows, key=lambda w: w.start):
        last = merged[-1] if merged else None
        if last and (last.end is None or window.start <= last.end):
            ends = [last.end, window.end]
            end = None if None in ends else max(e for e in ends if e is not None)
            merged[-1] = Window(last.start, end)
        else:
            merged.append(window)
    return merged


def without(window: Window, holes: list[Window]) -> list[Window]:
    parts = [window]
    for hole in holes:
        next_parts = []
        for part in parts:
            common = part.overlap(hole)
            if common is None:
                next_parts.append(part)
                continue
            if part.start < common.start:
                next_parts.append(Window(part.start, common.start))
            if common.end is not None and (part.end is None or common.end < part.end):
                next_parts.append(Window(common.end, part.end))
        parts = next_parts
    return parts


@dataclass(frozen=True)
class Retirement:
    memory_id: UUID
    window: Window
    start_latest: datetime  # it may have happened as late as this


def is_retired(value: str) -> bool:
    return bool(RETIRED.search(value)) and not NOT_YET.search(value)


def only_planned(fact: FactState) -> bool:
    """A live LLM shortened "scheduled to be decommissioned" to "decommissioned".

    With a date this is fine: it begins on that date. Without one it would begin at once.
    """
    if not fact.assumed:
        return False
    sentences = split_sentences(fact.raw_text)
    return any(RETIRED.search(text) and NOT_YET.search(text) for text in sentences)


def retirements(facts: list[FactState], entity_type: str) -> list[Retirement]:
    """When the entity was out of service, according to statuses that M3 accepted."""
    if entity_type == "person":
        return []
    found = []
    for fact in facts:
        if (
            fact.predicate == "has_status"
            and not fact.negated
            and not fact.context  # retired in one setting is not retired everywhere
            and fact.trusted
            and fact.status in ("active", "historical")
            and is_retired(fact.value)
            and not only_planned(fact)
            and (fact.end is None or fact.start < fact.end)
        ):
            found.append(
                Retirement(fact.memory_id, Window(fact.start, fact.end), fact.start_latest)
            )
    return sorted(found, key=lambda r: (r.window.start, str(r.memory_id)))


def end_facts(facts: list[FactState], retired: list[Retirement]) -> list[FactState]:
    """Ends the entity's facts while it is retired. Stored data is not changed."""
    for retirement in retired:
        facts = [part for fact in facts for part in _split(fact, retirement)]
    return facts


def _split(fact: FactState, retired: Retirement) -> list[FactState]:
    window = retired.window
    if fact.predicate == "has_status":
        return [fact]
    if fact.end is not None and fact.end <= window.start:
        return [fact]
    if window.end is not None and fact.start >= window.end:
        return [fact]
    parts = []
    if fact.start < window.start or fact.start < retired.start_latest:
        parts.append(
            fact.model_copy(
                update={
                    "end": max(window.start, fact.start),
                    "end_latest": retired.start_latest,
                    "ended_by": retired.memory_id,
                    "replaced_by": [],
                }
            )
        )
    else:
        # Something new about a retired entity: one of the two texts is probably wrong.
        ends = [end for end in (fact.end, window.end) if end is not None]
        update = {"status": "disputed", "end": min(ends, default=None)}
        parts.append(fact.model_copy(update=update))
    if window.end is not None and (fact.end is None or window.end < fact.end):
        start = {"start": window.end, "start_latest": window.end}
        parts.append(fact.model_copy(update=start))
    return parts


@dataclass(frozen=True)
class Dependency:
    memory_id: UUID
    dependent: UUID
    target: UUID
    windows: tuple[Window, ...]


@dataclass
class Affected:
    entity_id: UUID
    path: list[UUID]  # from the retired entity to this one
    memory_ids: list[UUID]  # the depends_on memories along the path
    windows: list[Window] = field(default_factory=list)


def spread(root: UUID, window: Window, edges: list[Dependency]) -> tuple[list[Affected], bool]:
    """Everything that depends on `root` during `window`, directly or not, nearest first.

    The second value says whether the list was cut. Loops end, because an entity is visited again
    only if the new path adds time during which it is affected.
    """
    by_target: dict[UUID, list[Dependency]] = {}
    for edge in sorted(edges, key=lambda e: (str(e.dependent), str(e.memory_id))):
        by_target.setdefault(edge.target, []).append(edge)
    found: dict[UUID, Affected] = {root: Affected(root, [root], [], [window])}
    queue = deque([(root, window)])
    cut = False
    while queue:
        target, during = queue.popleft()
        for edge in by_target.get(target, []):
            common = [c for w in edge.windows if (c := w.overlap(during))]
            if not common:
                continue
            known = found.get(edge.dependent)
            if known is None:
                if len(found) > MAX_AFFECTED:
                    cut = True
                    continue
                before = found[target]
                known = Affected(
                    edge.dependent,
                    [*before.path, edge.dependent],
                    [*before.memory_ids, edge.memory_id],
                )
                found[edge.dependent] = known
            grown = merge([*known.windows, *common])
            if grown != known.windows:
                known.windows = grown
                queue.extend((edge.dependent, part) for part in common)
    del found[root]
    return list(found.values()), cut
