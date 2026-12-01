"""Chooses and ranks what an answer may use. Pure logic: no database and no clock."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from app.schemas.retrieval import Evidence, Kind, Moment, RetrievalLimits, Role
from app.schemas.temporal import FactState
from app.services.extraction.names import normalize_name
from app.services.temporal.logic import certainty, decayed


@dataclass(frozen=True)
class Hit:
    """How well a memory matches the words of the question. Rank 1 is the best."""

    similarity: float
    vector_rank: int | None = None
    keyword_rank: int | None = None


EMPTY_WORDS = frozenset("the my our a an work job life setting environment context".split())
NO_HIT = Hit(similarity=0.0)
Build = Callable[[str, FactState, Role], Evidence]


@dataclass
class Question:
    moment: Moment
    now: datetime
    kind: Kind
    predicates: set[str]  # registered names, opposites included
    context: dict[str, str] = field(default_factory=dict)
    # The question named only a thing, so every fact about it may matter.
    open: bool = False


@dataclass
class Selection:
    evidence: list[Evidence]
    context_fallback: bool = False  # a general fact answers a question about one setting
    cut: bool = False  # there was more than fits


def during(fact: FactState, moment: Moment) -> Literal["definite", "possible"] | None:
    """Was the fact true at some time in the period? For an instant this is `certainty`."""
    if moment.instant:
        return certainty(fact, moment.start)
    latest_end = max((e for e in (fact.end, fact.end_latest) if e), default=None)
    if fact.start >= moment.end or (latest_end is not None and latest_end <= moment.start):
        return None
    if fact.end is not None and latest_end is not None and latest_end <= fact.start:
        return None  # it was never true
    surely = fact.start_latest < moment.end and (fact.end is None or fact.end > moment.start)
    surely = surely and (fact.end is None or fact.start_latest < fact.end)
    return "definite" if surely else "possible"


def satisfies(fact: FactState, asked: dict[str, str]) -> bool:
    """A fact for a limited setting fits only a question about that setting.

    Values are compared and keys are not, because one text may say setting=work and another
    place=work. A question without a setting sees everything, with the setting shown.
    """
    if not asked:
        return True
    return all(
        any(same_setting(known, said) for said in asked.values()) for known in fact.context.values()
    )


def same_setting(known: str, said: str) -> bool:
    """ "freelance" is meant by "freelance work" and "office" by "the office". But "work" is not
    meant by "freelance work": only words that say nothing may be too many."""
    a, b = normalize_name(known).split(), normalize_name(said).split()
    return a == b or (bool(a) and set(a) <= set(b) and set(b) - set(a) <= EMPTY_WORDS)


def score(
    fact: FactState, hit: Hit, *, exact: bool, trust: float, now: datetime, limits: RetrievalLimits
) -> float:
    """Reciprocal rank fusion. Vector and keyword scores have different scales, so only the
    positions in the lists are added. Quality then moves the result a little."""
    ranks = [hit.vector_rank, hit.keyword_rank, 1 if exact else None]
    fused = sum(1 / (limits.rrf_k + rank) for rank in ranks if rank is not None)
    age_years = abs((now - fact.start).total_seconds()) / (365 * 86400)
    quality = (
        1
        + limits.weight_confidence * decayed(fact, now)
        + limits.weight_trust * trust
        + limits.weight_recency / (1 + age_years)
    )
    return fused * quality


def select(
    facts: list[tuple[str, FactState]],  # entity name and fact
    question: Question,
    hits: dict[UUID, Hit],
    single: set[str],  # single-valued predicates
    limits: RetrievalLimits,
) -> Selection:
    usable = [(name, fact) for name, fact in facts if satisfies(fact, question.context)]
    exact = [pair for pair in usable if pair[1].predicate in question.predicates]
    if exact:
        chosen = _gather(exact, usable, question, hits, single, limits, exact=True)
        if chosen.evidence:
            return chosen
    # Nothing about the asked relation, but something closely related may still answer.
    related = [
        pair
        for pair in usable
        if question.open or _relevant(hits.get(pair[1].memory_id, NO_HIT), limits)
    ]
    return _gather(related, usable, question, hits, single, limits, exact=question.open)


def _relevant(hit: Hit, limits: RetrievalLimits) -> bool:
    return hit.keyword_rank is not None or hit.similarity >= limits.min_similarity


def _gather(
    pairs: list[tuple[str, FactState]],
    everything: list[tuple[str, FactState]],
    question: Question,
    hits: dict[UUID, Hit],
    single: set[str],
    limits: RetrievalLimits,
    *,
    exact: bool,
) -> Selection:
    def build(name: str, fact: FactState, role: Role) -> Evidence:
        how_sure = during(fact, question.moment) if question.kind != "history" else "definite"
        return Evidence(
            memory_ids=[fact.memory_id],
            entity=name,
            predicate=fact.predicate,
            value=fact.value,
            negated=fact.negated,
            context=fact.context,
            role=role,
            present=certainty(fact, question.now) is not None,
            planned=fact.start > question.now,
            possible=role == "answer" and how_sure != "definite",
            disputed=fact.status == "disputed",
            start=fact.start,
            precision=fact.precision,
            assumed_start=fact.assumed,
            end=fact.end,
            end_latest=fact.end_latest,
            confidence=decayed(fact, min(question.now, fact.end) if fact.end else question.now),
            trust=fact.trust,
            source=fact.source,
            ended_by=fact.ended_by,
            exact=exact,
            score=score(
                fact,
                hits.get(fact.memory_id, NO_HIT),
                exact=exact,
                trust=fact.trust,
                now=question.now,
                limits=limits,
            ),
        )

    if question.kind == "history":
        ordered = sorted(pairs, key=lambda p: (p[1].start, p[1].start_latest, str(p[1].memory_id)))
        ordered = [p for p in ordered if p[1].end is None or _lasted(p[1])]
        limit = 2 * limits.max_facts
        kept = ordered[-limit:]  # the latest
        evidence = [build(name, fact, "answer") for name, fact in kept]
        _add_endings(evidence, everything, build)
        return Selection(_number(evidence), cut=len(ordered) > limit)

    answers = [(n, f) for n, f in pairs if during(f, question.moment)]
    answers, fell_back = _most_specific(answers, question, single)
    found = [build(name, fact, "answer") for name, fact in answers]
    found.sort(key=lambda e: (e.disputed, -e.score, str(e.memory_ids[0])))
    cut = len(found) > limits.max_facts
    found = found[: limits.max_facts]
    shown = {e.memory_ids[0] for e in found}

    extra: list[Evidence] = []
    for name, fact in pairs:
        if during(fact, question.moment):
            continue
        if fact.start > question.moment.end:
            # A plan matters only for questions about now.
            if question.moment.is_now and fact.status != "disputed" and _lasted(fact):
                if exact or _same_relation(name, fact, found):
                    extra.append(build(name, fact, "planned"))
        elif fact.status != "disputed" and shown & set(fact.replaced_by):
            extra.append(build(name, fact, "past"))
    extra += _last_known(pairs, found, question, build, exact=exact)
    extra.sort(key=lambda e: (e.role, -e.score, -e.start.timestamp(), str(e.memory_ids[0])))
    result = [*found, *extra[: limits.max_facts]]
    _add_endings(result, everything, build)
    return Selection(_number(result), context_fallback=fell_back, cut=cut)


def _lasted(fact: FactState) -> bool:
    ends = [end for end in (fact.end, fact.end_latest) if end is not None]
    return fact.end is None or max(ends) > fact.start


def _same_relation(name: str, fact: FactState, found: list[Evidence]) -> bool:
    return any((e.entity, e.predicate) == (name, fact.predicate) for e in found)


def _most_specific(
    answers: list[tuple[str, FactState]], question: Question, single: set[str]
) -> tuple[list[tuple[str, FactState]], bool]:
    """ "Python at work": a fact about work beats the general one, if only one can be true."""
    if not question.context:
        return answers, False
    best: dict[tuple[str, str], int] = {}
    for name, fact in answers:
        key = (name, fact.predicate)
        best[key] = max(best.get(key, 0), len(fact.context))
    kept = [
        (name, fact)
        for name, fact in answers
        if fact.predicate not in single or len(fact.context) == best[(name, fact.predicate)]
    ]
    return kept, bool(kept) and not any(fact.context for _, fact in kept)


def _last_known(
    pairs: list[tuple[str, FactState]],
    found: list[Evidence],
    question: Question,
    build: Build,
    *,
    exact: bool,
) -> list[Evidence]:
    """When nothing is true any more, the last thing that was true explains it."""
    if not exact and not question.open:
        return []
    answered = {(e.entity, e.predicate) for e in found}
    last: dict[tuple[str, str], FactState] = {}
    for name, fact in pairs:
        key = (name, fact.predicate)
        if key in answered or fact.status == "disputed" or not _lasted(fact):
            continue
        if fact.start > question.moment.start or during(fact, question.moment):
            continue
        if key not in last or (fact.start, str(fact.memory_id)) > (
            last[key].start,
            str(last[key].memory_id),
        ):
            last[key] = fact
    return [build(name, fact, "past") for (name, _), fact in sorted(last.items(), key=_by_key)]


def _by_key(item: tuple[tuple[str, str], FactState]) -> tuple[str, str]:
    return item[0]


def _add_endings(
    evidence: list[Evidence], everything: list[tuple[str, FactState]], build: Build
) -> None:
    """If a fact ended because the entity was retired, that status belongs to the answer."""
    causes = {e.ended_by for e in evidence if e.ended_by}
    present = {e.memory_ids[0] for e in evidence}
    for name, fact in everything:
        if fact.memory_id in causes - present:
            evidence.append(build(name, fact, "past"))
            evidence[-1].possible = False
            present.add(fact.memory_id)


def _number(evidence: list[Evidence]) -> list[Evidence]:
    for number, item in enumerate(evidence, start=1):
        item.number = number
    return evidence
