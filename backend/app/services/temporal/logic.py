"""Time rules. Pure logic: no database and no clock, because the caller passes every time."""

from datetime import datetime
from typing import Literal

from app.schemas.temporal import FactAt, FactState, Period, Timeline
from app.services.resolution.compare import clean_context


def decayed(fact: FactState, at: datetime) -> float:
    """Confidence halves every half-life that passes without a trusted source confirming it."""
    if fact.half_life_days is None:
        return fact.confidence
    confirmed = max((moment for moment in fact.last_confirmed if moment <= at), default=at)
    age_days = (at - confirmed).total_seconds() / 86400
    return float(fact.confidence * 0.5 ** (age_days / fact.half_life_days))


def certainty(fact: FactState, at: datetime) -> Literal["definite", "possible"] | None:
    """None means that the fact was not true then. An end is not part of the period."""
    if at < fact.start:
        return None
    if fact.end is not None and at >= fact.end:
        still_possible = fact.end_latest is not None and at < fact.end_latest
        return "possible" if still_possible else None
    return "possible" if at < fact.start_latest else "definite"


def facts_at(facts: list[FactState], at: datetime) -> list[FactAt]:
    found = []
    for fact in facts:
        how_sure = certainty(fact, at)
        if how_sure is None:
            continue
        disputed = fact.status == "disputed"
        found.append(
            FactAt(
                memory_id=fact.memory_id,
                predicate=fact.predicate,
                value=fact.value,
                negated=fact.negated,
                context=fact.context,
                certainty="possible" if disputed else how_sure,
                disputed=disputed,
                start=fact.start,
                end=fact.end,
                assumed_start=fact.assumed,
                confidence=fact.confidence,
                current_confidence=decayed(fact, at),
                source=fact.source,
            )
        )
    found.sort(key=lambda f: (f.predicate, f.disputed, f.certainty, f.start, str(f.memory_id)))
    return found


def timelines(facts: list[FactState], at: datetime) -> list[Timeline]:
    groups: dict[tuple[str, tuple[tuple[str, str], ...]], list[FactState]] = {}
    for fact in facts:
        key = (fact.predicate, tuple(sorted(clean_context(fact.context).items())))
        groups.setdefault(key, []).append(fact)
    result = []
    for (predicate, _), members in sorted(groups.items(), key=lambda item: item[0]):
        members.sort(key=lambda f: (f.start, f.start_latest, str(f.memory_id)))
        result.append(
            Timeline(
                predicate=predicate,
                context=members[0].context,
                periods=[period(fact, at) for fact in members],
            )
        )
    return result


def period(fact: FactState, at: datetime) -> Period:
    state: Literal["past", "present", "future", "disputed"]
    if fact.status == "disputed":
        state = "disputed"
    elif at < fact.start:
        state = "future"
    elif fact.end is not None and at >= fact.end:
        state = "past"
    else:
        state = "present"
    # A finished period stopped ageing when it ended.
    moment = min(at, fact.end) if fact.end else at
    return Period(
        memory_id=fact.memory_id,
        value=fact.value,
        negated=fact.negated,
        start=fact.start,
        start_latest=fact.start_latest,
        precision=fact.precision,
        assumed_start=fact.assumed,
        end=fact.end,
        end_latest=fact.end_latest,
        state=state,
        replaced_by=fact.replaced_by,
        ended_by=fact.ended_by,
        confidence=fact.confidence,
        current_confidence=decayed(fact, moment),
        source=fact.source,
        raw_text=fact.raw_text,
    )
