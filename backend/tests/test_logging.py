import json
import logging
import sys

from app.core.logging import JsonFormatter


def test_log_line_is_json() -> None:
    record = logging.LogRecord("test", logging.INFO, "f.py", 1, "hello %s", ("world",), None)
    entry = json.loads(JsonFormatter().format(record))
    assert entry["message"] == "hello world"
    assert entry["level"] == "INFO"


def test_exception_is_included() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, "f.py", 1, "bad", (), sys.exc_info())
    assert "boom" in json.loads(JsonFormatter().format(record))["exception"]
