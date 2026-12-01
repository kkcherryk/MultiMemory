"""Runs the evaluation.

    cd backend
    .venv/Scripts/python ../eval/run.py --split dev          (asks the LLM, saves every reply)
    .venv/Scripts/python ../eval/run.py --split test
    .venv/Scripts/python ../eval/run.py --split test --offline   (only saved replies)

If the daily quota is empty, run the same command tomorrow. It continues where it stopped.
"""

import time
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from harness.data import Category, Question, Scenario
from harness.replies import Meter
from harness.score import is_correct
from harness.systems import System

# One model per reported table. Development is not reported, so it may use another free quota.
PROVIDERS = {"dev": "gemini", "test": "groq", "long": "groq"}


class InputResult(BaseModel):
    contradicts: bool
    repeats: bool
    text: str
    actions: list[str]
    stored: bool
    conflict: bool
    error: str
    calls: int
    tokens: int
    llm_seconds: float
    own_seconds: float


class QuestionResult(BaseModel):
    question: Question
    text: str
    values: list[str]
    correct: bool
    error: str
    calls: int
    tokens: int
    llm_seconds: float
    own_seconds: float


class ScenarioResult(BaseModel):
    scenario: str
    category: Category
    system: str
    inputs: list[InputResult]
    questions: list[QuestionResult]


class Results(BaseModel):
    split: str
    model: str
    rehearsal: bool  # made with a fake LLM, so the numbers mean nothing
    titles: dict[str, str]
    results: list[ScenarioResult]


class Watch:
    """How much one step cost. The time of the LLM is the one that was measured when it was really
    asked, so a run from saved replies shows the same latency."""

    def __init__(self, meter: Meter) -> None:
        self._meter = meter
        self._started = time.perf_counter()
        self._waited = meter.waited
        self._before = (meter.calls, meter.tokens, meter.seconds)

    def stop(self) -> dict[str, float]:
        passed = time.perf_counter() - self._started
        calls, tokens, seconds = self._before
        waited = self._meter.waited - self._waited
        return {
            "calls": self._meter.calls - calls,
            "tokens": self._meter.tokens - tokens,
            "llm_seconds": round(self._meter.seconds - seconds, 4),
            "own_seconds": round(max(0.0, passed - waited), 4),
        }


async def run_scenario(system: System, scenario: Scenario, meter: Meter) -> ScenarioResult:
    await system.start()
    inputs = []
    for item in scenario.inputs:
        watch = Watch(meter)
        told = await system.tell(item)
        inputs.append(
            InputResult.model_validate(
                {
                    "contradicts": item.contradicts,
                    "repeats": item.repeats,
                    "text": item.text,
                    "actions": told.actions,
                    "stored": told.stored,
                    "conflict": told.conflict,
                    "error": told.error,
                    **watch.stop(),
                }
            )
        )
    questions = []
    for question in scenario.questions:
        watch = Watch(meter)
        answer = await system.ask(question)
        questions.append(
            QuestionResult.model_validate(
                {
                    "question": question,
                    "text": answer.text,
                    "values": answer.values,
                    "correct": is_correct(question, answer.values),
                    "error": answer.error,
                    **watch.stop(),
                }
            )
        )
    return ScenarioResult(
        scenario=scenario.id,
        category=scenario.category,
        system=system.name,
        inputs=inputs,
        questions=questions,
    )


async def run_all(
    systems: Sequence[System], scenarios: list[Scenario], meter: Meter
) -> list[ScenarioResult]:
    results = []
    for number, scenario in enumerate(scenarios, start=1):
        for system in systems:
            results.append(await run_scenario(system, scenario, meter))
        print(f"{number}/{len(scenarios)} {scenario.id}", flush=True)
    return results


def save(results: Results, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"results-{results.split}.json"
    path.write_text(results.model_dump_json(indent=1) + "\n", encoding="utf-8", newline="\n")
    return path
