"""Turns results into a report in Markdown with charts. Failures are listed, also our own."""

from collections.abc import Callable
from pathlib import Path
from statistics import median

from harness.run import InputResult, QuestionResult, Results, ScenarioResult
from harness.score import Rate, compare

OURS = "multimemory"
COLORS = {
    "naive": "#9aa3ad",
    "careful": "#5b8fc9",
    "careful20": "#2f5f9e",
    "multimemory": "#1f9d73",
}
Pick = Callable[[QuestionResult], bool]
Step = InputResult | QuestionResult


def accuracy(results: list[ScenarioResult], pick: Pick = lambda q: True) -> Rate:
    chosen = [q for r in results for q in r.questions if pick(q)]
    return Rate(sum(q.correct for q in chosen), len(chosen))


def detection(results: list[ScenarioResult]) -> tuple[Rate, Rate]:
    """Precision: how many alarms were right. Recall: how many contradictions raised an alarm."""
    inputs = [i for r in results for i in r.inputs]
    right = sum(i.conflict and i.contradicts for i in inputs)
    return (
        Rate(right, sum(i.conflict for i in inputs)),
        Rate(right, sum(i.contradicts for i in inputs)),
    )


def duplicates(results: list[ScenarioResult]) -> Rate:
    """Of the texts that only repeat something, how many were stored as something new."""
    repeats = [i for r in results for i in r.inputs if i.repeats]
    return Rate(sum(i.stored for i in repeats), len(repeats))


def by_system(results: Results) -> dict[str, list[ScenarioResult]]:
    return {name: [r for r in results.results if r.system == name] for name in results.titles}


def table(head: list[str], rows: list[list[str]]) -> str:
    lines = [head, ["---"] * len(head), *rows]
    clean = [[cell.replace("|", "/") for cell in row] for row in lines]
    return "\n".join("| " + " | ".join(row) + " |" for row in clean)


def number(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}"


def seconds(step: Step) -> float:
    return step.llm_seconds + step.own_seconds


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def write_report(results: Results, folder: Path) -> Path:
    groups = by_system(results)
    names = list(groups)
    titles = results.titles
    head = ["", *[titles[n] for n in names]]
    scenarios = len({r.scenario for r in results.results})
    lines = [f"# Evaluation: {results.split} set", ""]
    if results.rehearsal:
        lines += [
            "> **REHEARSAL with a fake LLM, to test the harness. These numbers mean nothing.**",
            "",
        ]
    lines += [
        f"{scenarios} scenarios, model `{results.model}`. In brackets: how many, and the 95% "
        "interval. Answers are scored by code.",
        "",
    ]

    def row(label: str, measure: Callable[[list[ScenarioResult]], Rate]) -> list[str]:
        return [label, *[str(measure(groups[n])) for n in names]]

    lines += [
        "## Answers",
        "",
        table(
            head,
            [
                row("All questions", accuracy),
                row("Current facts", lambda r: accuracy(r, lambda q: q.question.kind == "current")),
                row(
                    "Past facts (as of a date)",
                    lambda r: accuracy(r, lambda q: q.question.kind == "as_of"),
                ),
                row(
                    "Nothing to say",
                    lambda r: accuracy(r, lambda q: q.question.kind == "unknown"),
                ),
            ],
        ),
        "",
        "![Accuracy](" + f"accuracy-{results.split}.svg)",
        "",
        "### By category",
        "",
        table(
            head,
            [
                [c, *[str(accuracy([r for r in groups[n] if r.category == c])) for n in names]]
                for c in sorted({r.category for r in results.results})
            ],
        ),
        "",
        "## Is the difference real?",
        "",
    ]
    for other in names:
        if other == OURS or OURS not in groups:
            continue
        theirs = {r.scenario: r for r in groups[other]}
        paired = [
            [
                (a.correct, b.correct)
                for a, b in zip(r.questions, theirs[r.scenario].questions, strict=True)
            ]
            for r in groups[OURS]
        ]
        c = compare(paired)
        verdict = (
            "The interval does not contain zero, so luck is an unlikely explanation."
            if c.proven
            else "**The interval contains zero, so the difference may be luck.**"
        )
        lines += [
            f"- **MultiMemory and {titles[other]}:** difference {c.difference:+.0%} "
            f"(95% interval {c.low:+.0%} to {c.high:+.0%}). Only MultiMemory was right "
            f"{c.only_first} times, only {titles[other]} {c.only_second} times. {verdict}",
        ]

    def found(which: int) -> list[str]:
        # The baselines have no notion of a contradiction.
        return [str(detection(groups[n])[which]) if n == OURS else "cannot" for n in names]

    everyone = {n: [i for r in groups[n] for i in r.inputs] for n in names}
    asked = {n: [q for r in groups[n] for q in r.questions] for n in names}
    unread = [str(sum(bool(i.error) for i in everyone[n])) for n in names]

    def cost(label: str, pick: Callable[[Step], float], digits: int = 2) -> list[list[str]]:
        return [
            [
                f"{label} per {what}",
                *[number(mean([pick(x) for x in of[n]]), digits) for n in names],
            ]
            for what, of in (("text", everyone), ("question", asked))
        ]

    slow = [median([seconds(q) for q in asked[n]] or [0.0]) for n in names]
    lines += [
        "",
        "## Memory",
        "",
        table(
            head,
            [
                ["Contradictions: precision", *found(0)],
                ["Contradictions: recall", *found(1)],
                row("Repeated texts stored again (lower is better)", duplicates),
                ["Texts that could not be read", *unread],
            ],
        ),
        "",
        "## Cost",
        "",
        table(
            head,
            [
                *cost("LLM calls", lambda x: x.calls),
                *cost("Tokens", lambda x: x.tokens, 0),
                *cost("Seconds, average,", seconds),
                ["Seconds, median, per question", *[number(x, 2) for x in slow]],
            ],
        ),
        "",
        "Seconds of the LLM were measured when it was really asked. The rest is this computer.",
        "",
        "## Every wrong answer",
        "",
    ]
    for name in names:
        wrong = [(r, q) for r in groups[name] for q in r.questions if not q.correct]
        lines += [f"### {titles[name]}: {len(wrong)}", ""]
        for r, q in wrong:
            expected = ", ".join(forms[0] for forms in q.question.expected) or "nothing"
            got = ", ".join(q.values) or "nothing"
            said = " ".join(q.text.split()) or q.error
            lines.append(
                f"- `{r.scenario}` {q.question.text} Expected: **{expected}**. Got: **{got}**. "
                f"Answer: {said}"
            )
        lines.append("")
    if OURS in groups:
        lines += ["### MultiMemory: wrong decisions", ""]
        for r in groups[OURS]:
            for i in r.inputs:
                if i.conflict != i.contradicts:
                    kind = "false alarm" if i.conflict else "missed contradiction"
                    lines.append(f"- `{r.scenario}` {kind}: {i.text} ({', '.join(i.actions)})")
                elif i.repeats and i.stored:
                    lines.append(f"- `{r.scenario}` repeat stored again: {i.text}")
        lines.append("")
    folder.mkdir(parents=True, exist_ok=True)
    chart(results, folder / f"accuracy-{results.split}.svg")
    path = folder / f"report-{results.split}.md"
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8", newline="\n")
    return path


def of_kind(results: list[ScenarioResult], kind: str | None) -> Rate:
    return accuracy(results, lambda q: kind is None or q.question.kind == kind)


def chart(results: Results, path: Path) -> None:
    import matplotlib

    matplotlib.use("svg")  # no window needed
    from matplotlib import pyplot

    pyplot.rcParams["svg.hashsalt"] = "multimemory"  # the same numbers give the same file
    groups = by_system(results)
    kinds = {"All": None, "Current": "current", "Past": "as_of", "Nothing to say": "unknown"}
    figure, axes = pyplot.subplots(figsize=(8, 4))
    width = 0.8 / max(len(groups), 1)
    for i, (name, found) in enumerate(groups.items()):
        rates = [of_kind(found, kind) for kind in kinds.values()]
        heights = [r.value or 0 for r in rates]
        spans = [r.interval() or (0, 0) for r in rates]
        below = [max(0.0, h - low) for h, (low, _) in zip(heights, spans, strict=True)]
        above = [max(0.0, high - h) for h, (_, high) in zip(heights, spans, strict=True)]
        places = [k + (i - (len(groups) - 1) / 2) * width for k in range(len(kinds))]
        axes.bar(
            places,
            heights,
            width * 0.92,
            yerr=[below, above],
            capsize=3,
            color=COLORS.get(name, "#888888"),
            ecolor="#444444",
            label=results.titles[name],
        )
    axes.set_xticks(range(len(kinds)), list(kinds))
    axes.set_ylim(0, 1.05)
    axes.yaxis.set_major_formatter(lambda value, _: f"{value:.0%}")
    axes.set_title(
        "REHEARSAL with a fake LLM" if results.rehearsal else "Correct answers, with 95% intervals"
    )
    axes.spines[["top", "right"]].set_visible(False)
    figure.legend(loc="lower center", ncols=3, frameon=False)
    figure.subplots_adjust(bottom=0.2)
    figure.savefig(path, metadata={"Date": None})
    pyplot.close(figure)
    # matplotlib leaves spaces at the ends of lines, which the commit hook would remove.
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(x.rstrip() for x in lines) + "\n", encoding="utf-8", newline="\n")
