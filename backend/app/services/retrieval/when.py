"""Turns the time words of a question into a moment. Pure logic: no database and no clock."""

import re
from datetime import UTC, datetime, timedelta

from app.schemas.ingestion import EventTime
from app.schemas.retrieval import Moment, ParsedQuery, QueryRequest
from app.schemas.temporal import FactState
from app.services.extraction.times import TimeProblem, resolve_time
from app.services.resolution.compare import clean_value

INSTANT = timedelta(microseconds=1)  # the smallest step that the database can store
NOW_WORDS = re.compile(r"(?:right |just )?now|today|currently|at the moment", re.IGNORECASE)


class UnclearTimeError(Exception):
    """The message is shown to the user."""


def asked_period(parsed: ParsedQuery, request: QueryRequest) -> EventTime | None:
    """The date or period that the question names. Raises TimeProblem if it makes no sense."""
    words = parsed.time_expression
    if words is None:
        if parsed.event_time is not None:
            raise TimeProblem("event_time needs a time_expression copied from the question")
        return None
    if _flat(words) not in _flat(request.text):
        raise TimeProblem("time_expression must be copied exactly from the question")
    if NOW_WORDS.fullmatch(words.strip()):
        now = request.timestamp.astimezone(UTC)
        return EventTime(start=now, end=now, precision="exact")
    if parsed.event_time is None:
        raise TimeProblem("time_expression needs an event_time")
    # "before" is in `when` already, so only the date itself is passed on.
    words = re.sub(r"^(?:before|after|until|by)\s+", "", _flat(words))
    fields = parsed.model_copy(update={"time_expression": words})
    return resolve_time(fields, request.local_timestamp, words)


def named_moment(parsed: ParsedQuery, request: QueryRequest) -> Moment | None:
    """None means that the time depends on a change, which needs the stored facts."""
    now = request.timestamp.astimezone(UTC)
    if parsed.when == "now":
        return Moment(start=now, end=now, is_now=True)
    period = asked_period(parsed, request)
    if period is None:
        return None
    if parsed.when == "before":
        return Moment(start=period.start - INSTANT, end=period.start - INSTANT)
    if parsed.when == "after":
        return Moment(start=period.end, end=period.end)
    is_now = period.start == period.end == now
    return Moment(start=period.start, end=period.end, is_now=is_now)


def change_moment(
    parsed: ParsedQuery,
    facts: list[FactState],
    asked: set[str],
    change_predicate: str | None,
    now: datetime,
) -> tuple[Moment, str]:
    """When the change happened, such as the migration in "before the migration".

    Also returns a sentence that says which change was used.
    """
    wanted = {change_predicate} if change_predicate else asked
    replaced = {memory_id for fact in facts for memory_id in fact.replaced_by}
    changes = []
    for fact in facts:
        if fact.status == "disputed" or (wanted and fact.predicate not in wanted):
            continue
        if fact.end is not None and fact.end <= fact.start:
            continue
        if parsed.change_value is not None:
            value = clean_value(parsed.change_value, fact.predicate)
            if not fact.negated and clean_value(fact.value, fact.predicate) == value:
                changes.append(fact)
        elif fact.memory_id in replaced:
            changes.append(fact)
    # A change that has already happened is more likely to be meant than a planned one.
    past = [fact for fact in changes if fact.start <= now]
    if not (past or changes):
        raise UnclearTimeError("I know no such change, so I cannot tell which time you mean.")
    change = (
        max(past, key=lambda f: (f.start, str(f.memory_id)))
        if past
        else min(changes, key=lambda f: (f.start, str(f.memory_id)))
    )
    others = {f.start for f in changes} - {change.start}
    name = change.predicate.replace("_", " ")
    note = f"I took the change to mean: {name} became {change.value}."
    if others:
        note += " There were other changes too."
    if parsed.when == "after":
        # If it began some time in October, it is only certain at the end of October.
        moment = change.start_latest
    else:
        moment = change.start - INSTANT
    return Moment(start=moment, end=moment), note


def _flat(value: str) -> str:
    return " ".join(value.casefold().split())
