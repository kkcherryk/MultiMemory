"""Loads the three demo stories into a running MultiMemory, through its API.

    docker compose up                                        (first, in another terminal)
    backend/.venv/Scripts/python scripts/seed_demo.py        (all stories)
    backend/.venv/Scripts/python scripts/seed_demo.py --story late-log
    backend/.venv/Scripts/python scripts/seed_demo.py --check    (only checks the stories)

It needs an API key with write access in MULTIMEMORY_API_KEY (Settings in the dashboard).
It goes through the API like any user, so the demo shows what users really get. Every text costs one
or two LLM calls. The stories are in scripts/demo_stories.json; docs/DEMO.md says what to show.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
# The backend's own data shapes check the stories, so the path comes before the import.
sys.path.insert(0, str(HERE.parent / "backend"))

from app.schemas.ingestion import IngestRequest  # noqa: E402

STORIES = HERE / "demo_stories.json"
DEFAULT_API = "http://127.0.0.1:8000"
TIMEOUT = 600.0  # a story is one batch, and each text asks the LLM


def load(path: Path = STORIES) -> list[dict[str, Any]]:
    """Every event must be a valid request, so a typo is found before any LLM is asked."""
    stories: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    names = [story["name"] for story in stories]
    if len(set(names)) != len(names):
        raise ValueError("two stories have the same name")
    for story in stories:
        for event in story["events"]:
            IngestRequest.model_validate(event)
        times = [IngestRequest.model_validate(e).timestamp for e in story["events"]]
        if len(set(times)) != len(times):
            raise ValueError(f"{story['name']}: two texts at the same time")
    return stories


def report(story: dict[str, Any], result: dict[str, Any]) -> list[str]:
    """One line per text, and one per fact with what was decided."""
    lines = [f"== {story['title']}"]
    for event, row in zip(story["events"], result["results"], strict=True):
        lines.append(f"> {event['text']}")
        if row.get("error"):
            lines.append(f"    FAILED: {row['error']}")
        for fact in row.get("facts", []):
            lines.append(f"    {fact.get('action')}: {fact.get('explanation')}")
    return lines


def seed(client: httpx.Client, stories: list[dict[str, Any]]) -> tuple[list[str], int]:
    """Returns the report and how many texts failed."""
    lines: list[str] = []
    failed = 0
    for story in stories:
        response = client.post("/ingest/batch", json=story["events"])
        if response.status_code != 200:
            message = response.json().get("error", {}).get("message", response.text[:200])
            raise RuntimeError(f"{story['name']}: the API refused the story: {message}")
        result = response.json()
        failed += sum(bool(row.get("error")) for row in result["results"])
        lines += report(story, result)
    return lines, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--story", help="only this story, by name")
    parser.add_argument("--check", action="store_true", help="only check the stories")
    args = parser.parse_args()
    stories = [s for s in load() if args.story in (None, s["name"])]
    if not stories:
        print(f"No story is called {args.story}.")
        return 2
    if args.check:
        print(f"{len(stories)} stories, {sum(len(s['events']) for s in stories)} texts: all valid.")
        return 0
    api = os.environ.get("MULTIMEMORY_API_URL", DEFAULT_API).rstrip("/")
    key = os.environ.get("MULTIMEMORY_API_KEY", "")
    if not key:
        print(
            "Set MULTIMEMORY_API_KEY to an API key with write access (Settings in the dashboard)."
        )
        return 2
    headers = {"authorization": f"Bearer {key}"}
    try:
        with httpx.Client(base_url=api, timeout=TIMEOUT, headers=headers) as client:
            lines, failed = seed(client, stories)
    except httpx.HTTPError as error:
        print(f"MultiMemory cannot be reached at {api} ({type(error).__name__}).")
        print("Start it with docker compose up, or set MULTIMEMORY_API_URL.")
        return 1
    except RuntimeError as error:
        print(error)
        return 1
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))
    if failed:
        print(f"{failed} texts failed, see above. Run the same story again later.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
