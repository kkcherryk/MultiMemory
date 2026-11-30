"""Turns the LLM's proposed time into a period that is no more precise than the text."""

import re
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Protocol

from app.schemas.ingestion import EventTime, Precision

ORDER: list[Precision] = ["exact", "day", "week", "month", "year"]  # finest first

MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b"
)
# Checked in this order. The first match is the finest precision that the words support.
WORDS: list[tuple[Precision, str]] = [
    (
        "exact",
        r"\d:\d\d|\b\d{1,2}\s*[ap]\.?m\b|o'clock|\bnoon\b|\bmidnight\b|\bnow\b"
        r"|\b(?:hours?|minutes?|mins?|seconds?)\s+ago\b",
    ),
    (
        "day",
        r"\b(?:today|yesterday|tomorrow|tonight|morning|afternoon|evening|night|days?)\b"
        r"|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b"
        r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + MONTHS + r"|\b" + MONTHS + r"\.?\s+\d{1,2}"
        r"(?!\d)|\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}",
    ),
    ("week", r"\b(?:weeks?|fortnight|weekend)\b"),
    ("month", r"\bmonths?\b|\b" + MONTHS + r"|\b\d{4}-\d{2}\b"),
    ("year", r"\byears?\b|\b\d{4}\b"),
]
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
DATE_AND_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?"
)
ZONE = re.compile(r"\b(?:UTC|GMT|IST|[ECMP][SD]?T|CEST|BST)\b|\dZ\b|[+-]\d{2}:?\d{2}\b")


NUMBERS = {
    word: number
    for number, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve".split(), start=1
    )
} | {"a": 1, "an": 1}


class TimeFields(Protocol):
    """Facts and questions both have these."""

    @property
    def event_time(self) -> str | None: ...

    @property
    def time_precision(self) -> Precision | None: ...

    @property
    def time_expression(self) -> str | None: ...


class TimeProblem(ValueError):
    """The proposed time is unusable. The message is shown to the LLM so it can correct it."""


def names_time(words: str) -> bool:
    return any(re.search(pattern, words, re.IGNORECASE) for _, pattern in WORDS)


def finest_supported(words: str) -> Precision:
    for precision, pattern in WORDS:
        if re.search(pattern, words, re.IGNORECASE):
            return precision
    return "day"  # for example "on Diwali"


def resolve_time(fact: TimeFields, written_at: datetime, text: str) -> EventTime | None:
    """`written_at` must be on the writer's clock: it decides both "today" and the timezone."""
    if fact.event_time is None:
        return None
    if fact.time_expression is None or _flat(fact.time_expression) not in _flat(text):
        raise TimeProblem(
            "event_time needs a time_expression copied exactly from the text; "
            "use null for both if the text does not say when"
        )
    if fact.time_precision is None:
        raise TimeProblem("event_time needs a time_precision")

    zone = written_at.tzinfo or UTC
    words = fact.time_expression
    try:
        if fact.time_precision == "exact":
            return _exact(fact.event_time, words, zone)
        if not DATE.fullmatch(fact.event_time):
            raise TimeProblem("event_time must be only YYYY-MM-DD unless time_precision is exact")
        # The coarser of what the LLM says and what the words support.
        precision = max(fact.time_precision, finest_supported(words), key=ORDER.index)
        day = date.fromisoformat(fact.event_time)
        # LLMs are bad at calendar arithmetic, so ours wins when we understand the words.
        start, end = _period(relative_day(words, written_at.date(), text) or day, precision)
        return EventTime(
            start=datetime.combine(start, time(), zone).astimezone(UTC),
            end=datetime.combine(end, time(), zone).astimezone(UTC),
            precision=precision,
        )
    except TimeProblem:
        raise
    except (ValueError, OverflowError) as error:
        raise TimeProblem("event_time is not a real date") from error


def relative_day(words: str, today: date, text: str) -> date | None:
    """Some day inside the period that the words mean, or None if we do not know the words."""
    phrase = re.sub(r"^(?:since|from|on|in|during)\s+", "", _flat(words))
    if re.search(rf"\b(?:before|after)\s+{re.escape(_flat(words))}\b", _flat(text)):
        return None  # "before last week" is not last week
    if phrase in ("today", "this morning", "this afternoon", "this evening", "tonight"):
        return today
    if phrase in ("yesterday", "last night"):
        return today - timedelta(days=1)
    if phrase == "tomorrow":
        return today + timedelta(days=1)
    if phrase == "the day before yesterday":
        return today - timedelta(days=2)
    if match := re.fullmatch(r"(this|last|next) (week|month|year)", phrase):
        return _back(today, {"this": 0, "last": 1, "next": -1}[match[1]], match[2])
    if match := re.fullmatch(r"(\d{1,4}|[a-z]+) (day|week|month|year)s? ago", phrase):
        number = NUMBERS.get(match[1], int(match[1]) if match[1].isdecimal() else None)
        return None if number is None else _back(today, number, match[2])
    return None


def _back(today: date, number: int, unit: str) -> date:
    if unit == "day":
        return today - timedelta(days=number)
    if unit == "week":
        return today - timedelta(weeks=number)
    months = today.year * 12 + today.month - 1 - number * (12 if unit == "year" else 1)
    return date(months // 12, months % 12 + 1, 1)  # the 1st exists in every month


def _exact(value: str, words: str, zone: tzinfo) -> EventTime:
    if finest_supported(words) != "exact":
        raise TimeProblem(
            "time_expression has no clock time; use a coarser time_precision and YYYY-MM-DD"
        )
    if not DATE_AND_TIME.fullmatch(value):
        raise TimeProblem("an exact event_time must be YYYY-MM-DDTHH:MM:SS")
    moment = datetime.fromisoformat(value)
    local = moment.replace(tzinfo=zone)
    if moment.tzinfo is None:
        moment = local
    elif moment.utcoffset() != local.utcoffset() and not ZONE.search(words):
        raise TimeProblem("time_expression names no timezone; write event_time without one")
    moment = moment.astimezone(UTC)
    return EventTime(start=moment, end=moment, precision="exact")


def _period(day: date, precision: Precision) -> tuple[date, date]:
    """First day of the period, and the first day after it."""
    if precision == "week":
        start = day - timedelta(days=day.weekday())  # weeks start on Monday
        return start, start + timedelta(days=7)
    if precision == "month":
        start = day.replace(day=1)
        return start, (start + timedelta(days=32)).replace(day=1)
    if precision == "year":
        return date(day.year, 1, 1), date(day.year + 1, 1, 1)
    return day, day + timedelta(days=1)


def _flat(value: str) -> str:
    return " ".join(value.casefold().split())
