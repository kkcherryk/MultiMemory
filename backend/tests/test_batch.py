import json
from uuid import UUID, uuid4

import pytest

from app.schemas.ingestion import ExtractedFact, IngestRequest
from app.services.extraction.batch import (
    BatchFormatError,
    Row,
    ingest_batch,
    parse_csv,
    parse_json,
)
from app.services.llm.provider import LLMConfigError, LLMOutputError, LLMUnavailableError


def request(row: Row) -> IngestRequest:
    assert isinstance(row, IngestRequest), row
    return row


class FakeService:
    def __init__(self, errors: dict[str, Exception] | None = None) -> None:
        self.seen: list[str] = []
        self.errors = errors or {}

    async def ingest(self, workspace_id: UUID, request: IngestRequest) -> list[ExtractedFact]:
        self.seen.append(request.text)
        if request.text in self.errors:
            raise self.errors[request.text]
        return []


def test_json_reports_bad_rows_and_keeps_good_ones() -> None:
    rows = parse_json(json.dumps([{"text": "ok"}, {"text": ""}, 5, {"txt": "typo"}]))
    assert [isinstance(row, IngestRequest) for row in rows] == [True, False, False, False]


def test_csv_reads_every_column() -> None:
    content = (
        "﻿text,source_type,source_name,timestamp,timezone,context\r\n"
        '"Uses Python, at work",system_log,cron,2026-11-14T09:00:00+05:30,Asia/Kolkata,'
        '"{""setting"": ""work""}"'
        "\r\n"
    )
    row = request(parse_csv(content)[0])
    assert row.text == "Uses Python, at work"
    assert (row.source.type, row.source.name) == ("system_log", "cron")
    assert row.timestamp.isoformat() == "2026-11-14T09:00:00+05:30"
    assert row.timezone == "Asia/Kolkata"
    assert row.context == {"setting": "work"}


def test_csv_empty_optional_cells_use_defaults() -> None:
    row = request(parse_csv("text,source_type,timestamp,context\nhello,,,\n")[0])
    assert row.source.type == "user_chat"
    assert row.context == {}


@pytest.mark.parametrize(
    "line", ["hello,{bad", "hello,[]", "hello", "hello,{},extra", ",{}", '"x","{""a"": 1}"']
)
def test_csv_bad_row_is_reported_and_next_row_survives(line: str) -> None:
    rows = parse_csv(f"text,context\n{line}\nnext,\n")
    assert isinstance(rows[0], str)
    assert request(rows[1]).text == "next"


@pytest.mark.parametrize("content", ["", "{", "{}", "[]", "null"])
def test_unusable_json(content: str) -> None:
    with pytest.raises(BatchFormatError):
        parse_json(content)


@pytest.mark.parametrize("content", ["", "name\nx\n", "text\n", "text,colour\nx,red\n", 'text\n"x'])
def test_unusable_csv(content: str) -> None:
    with pytest.raises(BatchFormatError):
        parse_csv(content)


def test_row_limit() -> None:
    with pytest.raises(BatchFormatError, match="limit"):
        parse_json(json.dumps([{"text": "x"}] * 1001))


@pytest.mark.anyio
async def test_batch_keeps_order_and_continues_after_failures() -> None:
    service = FakeService({"b": LLMOutputError("bad output"), "c": LLMUnavailableError("busy")})
    rows = parse_json(json.dumps([{"text": t} for t in ("a", "b", "", "c", "d")]))
    result = await ingest_batch(service, uuid4(), rows)
    assert service.seen == ["a", "b", "c", "d"]
    assert [r.row for r in result.results if r.error] == [2, 3, 4]
    assert result.failed == 3


@pytest.mark.anyio
async def test_wrong_key_stops_the_whole_batch() -> None:
    service = FakeService({"a": LLMConfigError("bad key")})
    with pytest.raises(LLMConfigError):
        await ingest_batch(service, uuid4(), parse_json('[{"text": "a"}, {"text": "b"}]'))
    assert service.seen == ["a"]
