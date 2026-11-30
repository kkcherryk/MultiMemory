from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.schemas.ingestion import EventTime, IngestRequest, Precision, ProposedFact
from app.services.extraction.times import TimeProblem, finest_supported, relative_day, resolve_time
from tests.fakes import fact

INDIA = timezone(timedelta(hours=5, minutes=30))


def resolve(
    value: str, precision: str | None, words: str | None, zone: tzinfo = UTC, text: str = ""
) -> EventTime | None:
    proposed = ProposedFact.model_validate(
        fact(event_time=value, time_precision=precision, time_expression=words)
    )
    written_at = datetime(2026, 11, 30, 12, tzinfo=zone)  # a Monday
    return resolve_time(proposed, written_at, text or words or "")


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("at 10:30 yesterday", "exact"),
        ("at 5 pm", "exact"),
        ("two hours ago", "exact"),
        ("now", "exact"),
        ("yesterday", "day"),
        ("this morning", "day"),
        ("3 days ago", "day"),
        ("last Monday", "day"),
        ("14 November 2026", "day"),
        ("On Nov 14", "day"),
        ("the 2nd of May", "day"),
        ("2026-11-14", "day"),
        ("14 November last year", "day"),
        ("on Diwali", "day"),
        ("last week", "week"),
        ("two weeks ago", "week"),
        ("last month", "month"),
        ("in October", "month"),
        ("November 2026", "month"),
        ("2026-10", "month"),
        ("last year", "year"),
        ("since 2024", "year"),
    ],
)
def test_finest_precision_the_words_support(words: str, expected: Precision) -> None:
    assert finest_supported(words) == expected


@pytest.mark.parametrize(
    ("value", "precision", "words", "start", "end", "expected"),
    [
        ("2026-11-29", "day", "yesterday", (2026, 11, 29), (2026, 11, 30), "day"),
        ("2026-11-25", "week", "last week", (2026, 11, 23), (2026, 11, 30), "week"),
        ("2026-10-31", "month", "last month", (2026, 10, 1), (2026, 11, 1), "month"),
        ("2026-12-15", "month", "December", (2026, 12, 1), (2027, 1, 1), "month"),
        ("2025-06-01", "year", "last year", (2025, 1, 1), (2026, 1, 1), "year"),
        # The LLM claims more than the words say, so the words win.
        ("2026-10-01", "day", "last month", (2026, 10, 1), (2026, 11, 1), "month"),
        # The LLM claims less, so the LLM wins.
        ("2026-10-09", "month", "on Diwali", (2026, 10, 1), (2026, 11, 1), "month"),
    ],
)
def test_rounds_to_the_whole_period(
    value: str,
    precision: str,
    words: str,
    start: tuple[int, int, int],
    end: tuple[int, int, int],
    expected: str,
) -> None:
    assert resolve(value, precision, words) == EventTime(
        start=datetime(*start, tzinfo=UTC), end=datetime(*end, tzinfo=UTC), precision=expected
    )


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("today", date(2026, 3, 31)),
        ("since yesterday", date(2026, 3, 30)),
        ("the day before yesterday", date(2026, 3, 29)),
        ("Last  Week", date(2026, 3, 24)),
        ("this month", date(2026, 3, 1)),
        ("last month", date(2026, 2, 1)),  # 31 February does not exist
        ("three months ago", date(2025, 12, 1)),
        ("3 days ago", date(2026, 3, 28)),
        ("a year ago", date(2025, 3, 1)),
        ("several days ago", None),
        ("in October", None),
    ],
)
def test_relative_day(words: str, expected: date | None) -> None:
    assert relative_day(words, date(2026, 3, 31), words) == expected


def test_before_last_week_is_left_to_the_llm() -> None:
    assert relative_day("last week", date(2026, 3, 31), "It moved before last week") is None


def test_our_calendar_beats_the_llms() -> None:
    # A real model answered 16 to 22 November for "last week", written on Monday 30 November.
    result = resolve("2026-11-18", "week", "last week")
    assert result is not None
    assert result.start == datetime(2026, 11, 23, tzinfo=UTC)
    assert result.end == datetime(2026, 11, 30, tzinfo=UTC)


def test_a_day_is_the_users_day() -> None:
    result = resolve("2026-11-29", "day", "yesterday", INDIA)
    assert result is not None
    assert result.start == datetime(2026, 11, 28, 18, 30, tzinfo=UTC)
    assert result.start.utcoffset() == timedelta(0)


def test_clock_change_day_is_23_hours_long() -> None:
    result = resolve("2026-03-08", "day", "8 March", ZoneInfo("America/New_York"))
    assert result is not None
    assert result.end - result.start == timedelta(hours=23)


@pytest.mark.parametrize(
    ("value", "words"),
    [
        ("2026-11-29T10:30:00", "at 10:30"),
        ("2026-11-29T10:30:00+05:30", "at 10:30"),
        ("2026-11-29T05:00:00Z", "at 05:00 UTC"),
    ],
)
def test_exact_time(value: str, words: str) -> None:
    result = resolve(value, "exact", words, INDIA)
    moment = datetime(2026, 11, 29, 5, tzinfo=UTC)
    assert result == EventTime(start=moment, end=moment, precision="exact")


@pytest.mark.parametrize(
    ("value", "precision", "words", "message"),
    [
        ("2026-11-29T10:22:40Z", "exact", "yesterday", "no clock time"),
        ("2026-11-29T10:30:00Z", "exact", "at 10:30", "names no timezone"),
        ("2026-11-29", "exact", "at 10:30", "must be YYYY-MM-DDTHH"),
        ("2026-11-29T00:00:00", "day", "yesterday", "only YYYY-MM-DD"),
        ("2026-02-30", "day", "yesterday", "not a real date"),
        ("2026-11-29T25:00:00", "exact", "at 25:00", "not a real date"),
        ("9999-12-31", "year", "year 9999", "not a real date"),
        ("2026-11-29", None, "yesterday", "needs a time_precision"),
        ("2026-11-29", "day", None, "time_expression"),
    ],
)
def test_bad_times(value: str, precision: str | None, words: str | None, message: str) -> None:
    with pytest.raises(TimeProblem, match=message):
        resolve(value, precision, words, INDIA)


def test_quote_must_be_in_the_text() -> None:
    with pytest.raises(TimeProblem, match="copied exactly"):
        resolve("2026-11-29", "day", "yesterday", text="Server A uses Python 3.12")


def test_no_time() -> None:
    assert resolve_time(ProposedFact.model_validate(fact()), datetime.now(UTC), "x") is None


def test_timezone_moves_the_local_date() -> None:
    # 20:30 UTC on the 29th is already 02:00 on the 30th in India.
    request = IngestRequest(
        text="x", timestamp=datetime(2026, 11, 29, 20, 30, tzinfo=UTC), timezone="Asia/Kolkata"
    )
    assert request.local_timestamp.isoformat() == "2026-11-30T02:00:00+05:30"
    assert request.timestamp.utcoffset() == timedelta(0)


def test_without_timezone_the_timestamps_offset_is_used() -> None:
    request = IngestRequest(text="x", timestamp=datetime(2026, 11, 30, 2, tzinfo=INDIA))
    assert request.local_timestamp.utcoffset() == timedelta(hours=5, minutes=30)


@pytest.mark.parametrize("name", ["Mars/Base", "", "../secret", "/etc/passwd", "Asia", "x" * 5000])
def test_unknown_timezone(name: str) -> None:
    with pytest.raises(ValidationError):
        IngestRequest(text="x", timezone=name)
