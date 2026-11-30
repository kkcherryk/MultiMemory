"""Load many events from JSON or CSV. A bad row is reported; the other rows still run."""

import csv
import io
import json
from typing import Any, Protocol
from uuid import UUID

from pydantic import ValidationError

from app.schemas.ingestion import BatchResult, BatchRowResult, ExtractedFact, IngestRequest
from app.services.extraction.extractor import describe
from app.services.llm.provider import LLMOutputError, LLMUnavailableError

MAX_ROWS = 1000
CSV_COLUMNS = {"text", "source_type", "source_name", "timestamp", "timezone", "context"}


class BatchFormatError(ValueError):
    """The whole file is unusable, so nothing was processed."""


class Ingester(Protocol):
    async def ingest(self, workspace_id: UUID, request: IngestRequest) -> list[ExtractedFact]: ...


Row = IngestRequest | str  # a valid request, or the reason the row is invalid


def parse_json(content: str) -> list[Row]:
    try:
        data = json.loads(content)
    except (ValueError, RecursionError) as error:
        raise BatchFormatError("file is not valid JSON") from error
    if not isinstance(data, list):
        raise BatchFormatError("JSON must be a list of events")
    return _check_size([_parse_row(item) for item in data])


def parse_csv(content: str) -> list[Row]:
    # Excel adds an invisible mark at the start of CSV files.
    reader = csv.DictReader(io.StringIO(content.removeprefix("﻿")), strict=True)
    columns = set(reader.fieldnames or [])
    if "text" not in columns:
        raise BatchFormatError("CSV needs a 'text' column")
    if unknown := columns - CSV_COLUMNS:
        raise BatchFormatError(f"unknown CSV columns: {', '.join(sorted(unknown))}")
    try:
        return _check_size([_parse_csv_row(row) for row in reader])
    except csv.Error as error:
        raise BatchFormatError("file is not valid CSV") from error


def _parse_csv_row(row: dict[str | None, Any]) -> Row:
    if None in row or None in row.values():
        return "wrong number of columns"
    item: dict[str, object] = {"text": row["text"]}
    source = {
        field: row[f"source_{field}"] for field in ("type", "name") if row.get(f"source_{field}")
    }
    if source:
        item["source"] = source
    if row.get("timestamp"):
        item["timestamp"] = row["timestamp"]
    if row.get("timezone"):
        item["timezone"] = row["timezone"]
    if row.get("context"):
        try:
            item["context"] = json.loads(row["context"])
        except (ValueError, RecursionError):
            return "context: must be a JSON object"
    return _parse_row(item)


def _parse_row(item: object) -> Row:
    try:
        return IngestRequest.model_validate(item)
    except ValidationError as error:
        return describe(error)


def _check_size(rows: list[Row]) -> list[Row]:
    if not rows:
        raise BatchFormatError("file has no events")
    if len(rows) > MAX_ROWS:
        raise BatchFormatError(f"too many events (limit {MAX_ROWS})")
    return rows


async def ingest_batch(service: Ingester, workspace_id: UUID, rows: list[Row]) -> BatchResult:
    """Runs in file order, because later events may change earlier ones.

    LLMConfigError and database errors are not caught: they would fail every remaining row.
    """
    results = []
    for number, row in enumerate(rows, start=1):
        result = BatchRowResult(row=number)
        if isinstance(row, str):
            result.error = row
        else:
            try:
                result.facts = await service.ingest(workspace_id, row)
            except (LLMOutputError, LLMUnavailableError) as error:
                result.error = str(error)
        results.append(result)
    return BatchResult(results=results)
