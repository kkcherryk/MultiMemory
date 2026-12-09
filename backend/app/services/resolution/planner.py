"""The rules of the contradiction engine. Pure logic: no database, no LLM, no clock."""

from collections.abc import Callable
from datetime import datetime, tzinfo

from pydantic import JsonValue

from app.schemas.resolution import (
    Action,
    Claim,
    Ending,
    Link,
    Plan,
    ResolutionLimits,
    Revival,
    Verdict,
)
from app.services.resolution.compare import (
    CHANGE_WORDS,
    IN_SERVICE,
    OPPOSITES,
    PAST_WORDS,
    Kind,
    classify,
    order,
    same_claim,
    same_value,
    says,
)
from app.services.resolution.compare import same_context as contexts_match

MAX_QUESTIONS = 3  # per fact, so one busy entity cannot cause many LLM calls
MAX_COEXIST_LINKS = 5  # otherwise 100 likes would need thousands of edges

Ask = Callable[[Claim], Verdict]  # raises if the judge must be asked first

FROM_VERDICT: dict[str, Kind] = {
    "same": "same",
    "new_adds_detail": "adds_detail",
    "new_is_vaguer": "vaguer",
    "conflict": "conflict",
    "unrelated": "unrelated",
}


class Planner:
    """Plans one new fact. Order of the rules: duplicate, context, multi-value, trust, time."""

    def __init__(
        self, new: Claim, candidates: list[Claim], limits: ResolutionLimits, ask: Ask
    ) -> None:
        self.new = new
        self.limits = limits
        self._ask = ask
        self._verdicts: dict[str, Verdict] = {}
        # Merged memories take no part, but they prove that a fact was still true later.
        self.evidence = [
            c for c in candidates if c.status == "merged" and contexts_match(new.context, c.context)
        ]
        candidates = [c for c in candidates if c.status != "merged"]
        self.same_context = [c for c in candidates if contexts_match(new.context, c.context)]
        self.other_context = [
            c
            for c in candidates
            if c not in self.same_context and c.predicate == new.predicate and live(c)
        ]
        self.kinds: dict[int, Kind] = {
            index: classify(new, c, limits) for index, c in enumerate(self.same_context)
        }

    def plan(self) -> Plan:
        # An exact duplicate needs no judge, so look for one before asking anything.
        if target := self._merge_target():
            return self._merge(target)
        if doubtful := self._settle_maybes():
            return self._flag(doubtful, "it is unclear whether they mean the same thing")
        if target := self._merge_target():
            return self._merge(target)
        if strong := self._protected():
            return self._reject(strong)
        return self._by_time()

    def _day(self, moment: datetime) -> str:
        return day(moment, self.new.observed_at.tzinfo)

    def _of(self, *kinds: Kind) -> list[Claim]:
        return [c for i, c in enumerate(self.same_context) if self.kinds[i] in kinds]

    # --- What the values mean ---

    def _settle_maybes(self) -> list[Claim]:
        """Asks the judge about unclear pairs. Returns those that stay unclear and matter."""
        unclear = [i for i, kind in self.kinds.items() if kind == "maybe"]
        unclear.sort(key=lambda i: -self.same_context[i].similarity)
        doubtful = []
        for position, i in enumerate(unclear):
            old = self.same_context[i]
            comparable = old.predicate == self.new.predicate
            # Without an answer, two single values might conflict, so a human should look.
            both_single = self.new.cardinality == old.cardinality == "single"
            fallback: Kind = "conflict" if both_single else "unrelated"
            self.kinds[i] = fallback
            if not live(old):
                continue
            if position >= MAX_QUESTIONS:
                if fallback == "conflict":
                    doubtful.append(old)
                continue
            verdict = self._judge(old)
            if verdict.relation != "unsure" and self._sure(verdict):
                kind = FROM_VERDICT[verdict.relation]
                # A live judge called "lives in Delhi" and "home is in Chennai" the same. Across
                # two predicates, only equal values may be merged. Otherwise a fact would be lost.
                if not comparable and kind in ("same", "vaguer", "adds_detail"):
                    if not same_value(self.new, old):
                        doubtful.append(old)
                        continue
                    kind = "same"
                # Values of a multi-valued predicate live side by side whatever the judge says.
                if kind == "conflict" and comparable and self.new.cardinality == "multi":
                    kind = "unrelated"
                # Never let wording alone merge a claim with its denial.
                if self.new.negated != old.negated and kind != "unrelated":
                    kind = "conflict"
                self.kinds[i] = kind
            elif fallback == "conflict":
                doubtful.append(old)
        return doubtful

    def _judge(self, old: Claim) -> Verdict:
        verdict = self._ask(old)
        self._verdicts[str(old.id)] = verdict
        return verdict

    def _sure(self, verdict: Verdict) -> bool:
        return verdict.confidence >= self.limits.judge_min_confidence

    # --- Duplicates ---

    def _merge_target(self) -> Claim | None:
        targets = [c for c in self._of("same", "vaguer") if self._covers(c)]
        targets.sort(key=lambda c: (not live(c), c.status != "active", -c.similarity))
        return targets[0] if targets else None

    def _covers(self, old: Claim) -> bool:
        """Are the two one unbroken period, with nothing different known in between?"""
        new = self.new
        if old.valid_to is not None:
            if new.start >= old.valid_to or new.latest > old.valid_to:
                return False
        elif not live(old):
            return False
        # 3.12, then 3.10, then 3.12 again: the first 3.12 is a separate period.
        denials = [c for c in self._of("conflict") if c.status in ("active", "historical")]
        denials += [
            c
            for c in self.evidence
            if c.trust > self.limits.reject_max_trust
            and classify(new, c, self.limits) == "conflict"
        ]
        first, last = min(new.start, old.start), max(new.start, old.start)
        return not any(first <= c.start <= last for c in denials if c.id != old.id)

    def _merge(self, old: Claim) -> Plan:
        new = self.new
        independent = new.source_id != old.source_id and new.source_id not in old.supporters
        why = f'Merged: "{new.value}" says the same as the existing "{old.value}". '
        if independent:
            why += f"Confidence raised, because {new.source} is a different source."
        else:
            why += "Confidence not raised, because this source had already said it."

        # Normally the new memory is folded into the old one. If it proves an earlier start, it
        # takes the lead instead. Starts are never rewritten, so no evidence is lost.
        leads = (
            self.kinds[self.same_context.index(old)] == "same"
            and old.status != "disputed"
            and new.start < old.start
            and not (new.assumed and not old.assumed)
            and new.trust > self.limits.reject_max_trust
        )
        if not leads:
            return self._result(
                "MERGE",
                why,
                "merged",
                [old],
                links=[Link(start=new.id, end=old.id, type="duplicate_of")],
                boost=old.id if independent else None,
            )
        why += (
            f" The new memory takes the lead, because it shows a start on {self._day(new.start)}."
        )
        # Whatever the old memory replaced must now end at the earlier start.
        replaced = [
            c for c in self._of("conflict") if c.valid_to == old.start and c.start <= new.start
        ]
        links = [Link(start=old.id, end=new.id, type="duplicate_of")]
        links += [Link(start=new.id, end=c.id, type="supersedes") for c in replaced]
        return self._result(
            "MERGE",
            why,
            old.status,
            [old],
            links=links,
            endings=[Ending(memory_id=c.id, valid_to=new.start) for c in replaced],
            valid_to=old.valid_to,
            boost=new.id if independent else None,
            absorbed=old.id,
        )

    # --- Trust ---

    def _touches(self, old: Claim) -> bool:
        """Would the new fact change when the old one was true?"""
        if live(old):
            return order(self.new, old) != "older"
        return (
            old.valid_to is not None
            and self.new.start < old.valid_to
            and order(self.new, old) != "older"
        )

    def _protected(self) -> Claim | None:
        limits = self.limits
        if self.new.trust > limits.reject_max_trust:
            return None
        strong = [
            c
            for c in self._of("conflict")
            if c.trust >= limits.protect_min_trust
            and c.confidence >= limits.protect_min_confidence
            and c.status != "disputed"
            and self._touches(c)
        ]
        return max(strong, key=lambda c: c.trust * c.confidence, default=None)

    def _reject(self, old: Claim) -> Plan:
        why = (
            f"Rejected: {self.new.source} (trust {self.new.trust:.2f}) is too weak to contradict "
            f'"{old.value}" from {old.source} (trust {old.trust:.2f}, '
            f"confidence {old.confidence:.2f}). Kept for audit."
        )
        links = [Link(start=self.new.id, end=old.id, type="contradicts")]
        return self._result("REJECT", why, "rejected", [old], links=links)

    # --- Time ---

    def _by_time(self) -> Plan:
        new = self.new
        ended: list[Claim] = []  # the new fact comes after these
        successors: list[Claim] = []  # these come after the new fact
        unclear: list[Claim] = []
        for old in self._of("conflict"):
            if old.valid_to is not None and new.start >= old.valid_to:
                continue  # it ended before the new fact began, so there is no conflict
            if not live(old) and old.valid_to is None:
                continue
            match order(new, old):
                case "newer":
                    ended.append(old)
                case "older":
                    successors.append(old)
                case "unclear":
                    unclear.append(old)
        if (ended or unclear) and new.confidence < self.limits.replace_min_confidence:
            return self._flag(
                ended + unclear, f"the text is not sure (confidence {new.confidence:.2f})"
            )
        for old in unclear:
            problem = self._judge_time(old, ended, successors)
            if problem:
                return self._flag(unclear, problem)

        # Only a human settles a dispute. A newer fact that ended it would make it accepted history,
        # and as a successor it would end a fact although nobody has accepted it.
        waiting = [c for c in ended + successors if c.status == "disputed"]
        ended = [c for c in ended if c.status != "disputed"]
        successors = [c for c in successors if c.status != "disputed"]

        # 3.12, then 3.12 again (merged), then news of 3.10 in between: 3.12 came back.
        revived = [
            Revival(memory_id=c.id, status=old.status, valid_to=old.valid_to)
            for old in ended
            if (c := self._proof_of_return(old))
        ]
        successors += [c for c in self.evidence if c.id in {r.memory_id for r in revived}]
        # A stated end ("until Friday") counts too, if nothing else ends it earlier.
        ends = [c.start for c in successors] + ([new.valid_to] if new.valid_to else [])
        valid_to = min(ends, default=None)
        if valid_to is not None and valid_to < new.start:
            return self._flag(successors, "their dates do not fit together")
        refined = [c for c in self._of("adds_detail") if live(c)]
        links = [Link(start=new.id, end=c.id, type="supersedes") for c in ended]
        links += [
            Link(start=c.id, end=new.id, type="supersedes")
            for c in successors
            if c.start == valid_to
        ]
        links += [Link(start=new.id, end=c.id, type="refines") for c in refined]
        endings = [Ending(memory_id=c.id, valid_to=max(new.start, c.start)) for c in ended]
        if successors and valid_to != new.valid_to:
            first = next(c for c in successors if c.start == valid_to)
            since, until = self._day(new.start), self._day(first.start)
            why = (
                f"Stored as history: {phrase(new)} from {since} was later replaced by "
                f"{phrase(first)} on {until}. It arrived late."
                f"{still_waiting(waiting)}"
            )
            return self._result(
                "REPLACE",
                why,
                "historical",
                ended + successors,
                links=links,
                endings=endings,
                revived=revived,
                valid_to=valid_to,
            )
        if ended:
            why = "Replaced: " + "; ".join(self._reason(c) for c in ended) + "."
            why += still_waiting(waiting)
            return self._result(
                "REPLACE", why, "active", ended + refined, links=links, endings=endings
            )
        if refined:
            names = ", ".join(f'"{c.value}"' for c in refined)
            why = f'Updated: "{new.value}" adds detail to {names} without contradicting it.'
            why += still_waiting(waiting)
            return self._result("UPDATE", why, "active", refined, links=links)
        return self._coexist(waiting)

    def _judge_time(self, old: Claim, ended: list[Claim], successors: list[Claim]) -> str | None:
        """Sorts `old` into ended or successors, or returns why a human must decide."""
        new = self.new
        if not live(old):
            return "the dates do not show which came first"
        change, past = says(new, CHANGE_WORDS), says(new, PAST_WORDS)
        if not (change or past):
            return "neither the dates nor the words show which came first"
        verdict = self._judge(old)
        if not self._sure(verdict):
            return f"the judge was not sure. {verdict.reason}"
        if verdict.order == "new_replaces" and change:
            if old.trust - new.trust > self.limits.judge_max_trust_gap:
                return f"{old.source} is much more trusted than {new.source}"
            if new.latest < old.start:
                return "the judge's answer does not fit the dates"
            ended.append(old)
            return None
        if verdict.order == "new_is_older" and past and new.start <= old.start:
            successors.append(old)
            return None
        return f"the dates do not show which came first. {verdict.reason}"

    def _proof_of_return(self, old: Claim) -> Claim | None:
        """The first merged repeat of `old` that is later than the new fact."""
        repeats = [
            c
            for c in self.evidence
            if (c.merged_into == old.id or same_claim(c, old))
            and c.trust > self.limits.reject_max_trust
            and order(self.new, c) == "older"
            and (old.valid_to is None or c.start < old.valid_to)
        ]
        return min(repeats, key=lambda c: c.start, default=None)

    def _reason(self, old: Claim) -> str:
        new = self.new
        days = (new.start - old.start).days
        if verdict := self._verdicts.get(str(old.id)):
            why = f"the judge found that it is newer ({verdict.reason.rstrip('.')})"
        elif days >= 1:
            why = f"it is {days} day{'s' if days > 1 else ''} newer"
        else:
            why = "it is newer"
        return (
            f"{phrase(old)} gave way to {phrase(new)}, because {why}. "
            f"New source: {new.source} (trust {new.trust:.2f}), "
            f"old source: {old.source} (trust {old.trust:.2f})"
        )

    # --- Outcomes ---

    def _flag(self, others: list[Claim], reason: str) -> Plan:
        names = ", ".join(phrase(c) for c in others)
        links = [Link(start=self.new.id, end=c.id, type="contradicts") for c in others]
        why = f"Needs review: {phrase(self.new)} may contradict {names}, and {reason}."
        return self._result("FLAG_FOR_REVIEW", why, "disputed", others, links=links)

    def _coexist(self, waiting: list[Claim]) -> Plan:
        new = self.new
        friends = [
            c
            for c in self._of("unrelated")
            if live(c) and c.predicate in (new.predicate, OPPOSITES.get(new.predicate))
        ]
        if friends:
            why = f"Coexists: {phrase(new)} can be true together with what is already known."
        elif self.other_context:
            why = f"Coexists: {phrase(new)} applies in a different context, so both can be true."
        elif waiting:
            why = f"Stored: nothing accepted conflicts with {phrase(new)}."
        else:
            why = f"Stored: nothing already known conflicts with {phrase(new)}."
        why += still_waiting(waiting)
        near = sorted(friends + self.other_context, key=lambda c: -c.similarity)[:MAX_COEXIST_LINKS]
        links = [Link(start=new.id, end=c.id, type="coexists_with") for c in near]
        return self._result("COEXIST", why, "active", near, links=links)

    def _result(
        self,
        action: Action,
        explanation: str,
        status: str,
        involved: list[Claim],
        *,
        links: list[Link],
        endings: list[Ending] | None = None,
        valid_to: datetime | None = None,
        **extra: object,
    ) -> Plan:
        new = self.new
        signals: dict[str, JsonValue] = {
            "cardinality": new.cardinality,
            "new": {"trust": new.trust, "confidence": new.confidence, "assumed_date": new.assumed},
            "candidates": [
                {
                    "id": str(c.id),
                    "trust": c.trust,
                    "confidence": c.confidence,
                    "similarity": round(c.similarity, 3),
                    "newer_by_days": (new.start - c.start).days,
                    "assumed_date": c.assumed,
                }
                for c in involved
            ],
            "judge": {key: v.model_dump(mode="json") for key, v in self._verdicts.items()},
        }
        return Plan.model_validate(
            {
                "action": action,
                "method": "llm" if self._verdicts else "rule",
                "explanation": explanation,
                "status": status,
                "valid_to": valid_to,
                "links": links,
                "endings": endings or [],
                "candidate_ids": [c.id for c in involved],
                "signals": signals,
                **extra,
            }
        )


def live(claim: Claim) -> bool:
    return claim.status in IN_SERVICE


def still_waiting(claims: list[Claim]) -> str:
    if not claims:
        return ""
    return f" Disputed and still waiting for a human: {', '.join(phrase(c) for c in claims)}."


def day(moment: datetime, zone: tzinfo | None = None) -> str:
    """On the writer's calendar: midnight of 5 February in India is still 4 February in UTC."""
    return f"{moment.astimezone(zone) if zone else moment:%d %b %Y}"


def phrase(claim: Claim) -> str:
    return f'{"not " if claim.negated else ""}"{claim.value}"'
