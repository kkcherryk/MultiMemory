"""The demo seed script, with the API answered by a fake."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import httpx
import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("seed_demo", SCRIPTS / "seed_demo.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_three_stories_are_valid() -> None:
    stories = script().load()
    assert [s["name"] for s in stories] == ["server-ops", "assistant", "late-log"]
    assert sum(len(s["events"]) for s in stories) == 15


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda s: s[0]["events"][0].update(text=""), "text"),
        (lambda s: s[0]["events"][0].update(timestamp="2026-03-02T10:00:00"), "timestamp"),
        (lambda s: s.append(dict(s[0])), "same name"),
        (lambda s: s[0]["events"][1].update(timestamp=s[0]["events"][0]["timestamp"]), "same time"),
    ],
)
def test_mistakes_are_found_before_any_llm_is_asked(
    tmp_path: Path, change: object, problem: str
) -> None:
    stories = json.loads((SCRIPTS / "demo_stories.json").read_text(encoding="utf-8"))
    change(stories)  # type: ignore[operator]
    path = tmp_path / "stories.json"
    path.write_text(json.dumps(stories), encoding="utf-8")
    with pytest.raises(ValueError, match=problem):
        script().load(path)


def test_each_story_is_one_batch_and_each_decision_is_reported() -> None:
    sent: list[list[dict[str, object]]] = []

    def api(request: httpx.Request) -> httpx.Response:
        events = json.loads(request.content)
        sent.append(events)
        rows = [
            {"row": i + 1, "facts": [{"action": "COEXIST", "explanation": f"fact {i + 1}"}]}
            for i in range(len(events))
        ]
        rows[-1] = {"row": len(events), "facts": [], "error": "busy"}
        return httpx.Response(200, json={"results": rows})

    module = script()
    stories = module.load()[:1]
    with httpx.Client(transport=httpx.MockTransport(api), base_url="http://api") as client:
        lines, failed = module.seed(client, stories)
    assert len(sent) == 1 and len(sent[0]) == 7
    assert failed == 1
    assert lines[0].startswith("== Server ops")
    assert lines[1:3] == ["> Server A uses Python 3.10", "    COEXIST: fact 1"]
    assert lines[-1] == "    FAILED: busy"


def test_a_refused_story_stops_with_the_apis_message() -> None:
    def api(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "usage limit is reached"}})

    module = script()
    with httpx.Client(transport=httpx.MockTransport(api), base_url="http://api") as client:
        with pytest.raises(RuntimeError, match="usage limit is reached"):
            module.seed(client, module.load()[:1])
