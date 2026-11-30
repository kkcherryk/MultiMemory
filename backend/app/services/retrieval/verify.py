"""Checks a sentence written by an LLM against the one fact it cites. Pure logic.

A citation proves nothing by itself: a model can cite [1] and still write the wrong version. So the
sentence may contain only the fact, its dates and a fixed list of harmless words. A good sentence
with an unusual word is refused too. That is fine, because the fallback is a correct sentence of
our own.
"""

import re
from datetime import datetime, tzinfo

from app.schemas.retrieval import Evidence, ProposedAnswer, ProposedClaim
from app.services.resolution.compare import clean_value

MONTH_NAMES = "jan feb mar apr may jun jul aug sep oct nov dec".split()
MONTH = (
    r"(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
DATES = [
    re.compile(r"\b(?P<year>\d{4})-(?P<month>\d\d)-(?P<day>\d\d)\b"),
    re.compile(rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)? (?:of )?{MONTH}(?:,? (?P<year>\d{{4}})\b)?"),
    re.compile(rf"\b{MONTH} (?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (?P<year>\d{{4}})\b)?"),
    re.compile(rf"\b{MONTH},? (?P<year>\d{{4}})\b"),
    re.compile(r"\b(?P<year>(?:19|20)\d\d)\b"),
]
# What stands before a date says whether it is the beginning or the end.
BEGIN = re.compile(r"\b(?:since|from|began|started|starting|recorded(?: on| in)?)(?: about)? *$")
END = re.compile(r"\b(?:until|till|to|through|ended(?: on| in)?|and)(?: about| and)? *$")

HARMLESS = frozenset(
    """a an the this that it its they their you your user s is are be been being has have does do
    of on in at to for from since until and as with which about according source sources
    version value using use uses used runs run running currently current now still presently today
    was were had did previously formerly earlier before ended began started starting ran
    not no longer never true will planned scheduled going possibly probably perhaps may might
    could disputed unconfirmed conflicting first recorded known time some between there because
    stated says reported valid both also week""".split()
)
NOW_WORDS = re.compile(r"\b(?:currently|current|now|still|presently|today)\b")
PAST_WORDS = re.compile(
    r"\b(?:was|were|had|did|previously|formerly|earlier|before|used|until|ended|ran|no longer"
    r"|lived|worked|liked|disliked|knew|depended)\b"
)
NEGATION = re.compile(r"\b(?:not|never|no)\b|n't\b")
PLAN = re.compile(r"\b(?:will|planned|scheduled|going to)\b")
DOUBT = re.compile(r"\b(?:possibly|probably|perhaps|may|might|could)\b")
DISPUTE = re.compile(r"\b(?:disputed|unconfirmed|conflicting)\b")
REVERSED = re.compile(r"\b(?:affects|affecting)\b")


def check_answer(answer: ProposedAnswer, evidence: list[Evidence], zone: tzinfo) -> str | None:
    """None means that everything is right. Otherwise what is wrong, written for the model."""
    if not answer.answerable:
        return None
    if not answer.claims:
        return "answerable is true but there are no claims"
    by_number = {item.number: item for item in evidence}
    for index, claim in enumerate(answer.claims):
        item = by_number.get(claim.evidence)
        if item is None:
            return f"claims.{index}: there is no evidence {claim.evidence}"
        if problem := check_claim(claim, item, zone):
            return f"claims.{index}: {problem}"
    cited = {claim.evidence for claim in answer.claims}
    for item in evidence:
        # Leaving out the current value, or the other side of a conflict, would mislead.
        if item.role == "answer" and item.exact and item.number not in cited:
            return f"evidence {item.number} belongs to the answer but has no claim"
    return None


def check_claim(claim: ProposedClaim, item: Evidence, zone: tzinfo) -> str | None:
    text = " ".join(claim.text.casefold().replace("’", "'").split())
    name = _find(text, [item.entity, "user's", "your", "you"] if _is_user(item) else [item.entity])
    if name is None:
        return f'name "{item.entity}" in the sentence'
    value = _find(text, [item.value, clean_value(item.value, item.predicate)])
    if value is None:
        return f'the value must be written exactly as "{item.value}"'
    if value.start() < name.end():
        return "write the subject before the value"
    # Only what is around the name and the value is free text.
    rest = f"{text[: name.start()]} {text[name.end() : value.start()]} {text[value.end() :]}"
    for setting in item.context.values():
        if not _find(rest, [setting]):
            return f'it holds only for "{setting}", so say that'
    for detail in [*item.context.values(), item.source, *item.path]:
        if found := _find(rest, [detail]):
            rest = f"{rest[: found.start()]} {rest[found.end() :]}"
    if item.assumed_start and not item.planned and re.search(r"\b(?:since|from)\b", rest):
        return "the beginning is not known, so say first recorded instead of since"
    rest, problem = _check_dates(rest, item, zone)
    return problem or _check_meaning(rest, item) or _check_words(rest, item)


def _is_user(item: Evidence) -> bool:
    return item.entity.casefold() == "user"


def _find(text: str, options: list[str]) -> re.Match[str] | None:
    for option in options:
        words = " ".join(option.casefold().split())
        if not words:
            continue
        # 3.1 must not be found in 3.12 or in 13.1.
        pattern = rf"(?<![\w.]){re.escape(words)}(?!\w|\.\d)"
        if found := re.search(pattern, text):
            return found
    return None


Date = tuple[int | None, int | None, int]


def _dates_of(moment: datetime | None, zone: tzinfo) -> set[Date]:
    """Also the coarser forms: if it was 14 November 2026, "November 2026" is right as well."""
    if moment is None:
        return set()
    local = moment.astimezone(zone)
    return {
        (local.day, local.month, local.year),
        (None, local.month, local.year),
        (None, None, local.year),
    }


def _starts(item: Evidence, zone: tzinfo) -> set[Date]:
    dates = _dates_of(item.start, zone)
    if item.precision in ("month", "year"):
        dates = {date for date in dates if date[0] is None}
    if item.precision == "year":
        dates = {date for date in dates if date[1] is None}
    return dates


def _check_dates(text: str, item: Evidence, zone: tzinfo) -> tuple[str, str | None]:
    has_dates = not item.path or item.predicate == "affected_by"
    starts = _starts(item, zone) if has_dates else set()
    ends = _dates_of(item.end, zone) | _dates_of(item.end_latest, zone)
    for pattern in DATES:
        while found := pattern.search(text):
            parts = found.groupdict()
            day = int(parts["day"]) if parts.get("day") else None
            month = _month(parts["month"]) if parts.get("month") else None
            year = int(parts["year"]) if parts.get("year") else None
            before = text[: found.start()]
            allowed = starts | ends
            if BEGIN.search(before):
                allowed = starts
            elif END.search(before):
                allowed = ends
            if not any(
                (day, month) == (d, m) and (year is None or year == y) for d, m, y in allowed
            ):
                return text, f'"{found.group()}" is not a date of this evidence, or is misplaced'
            text = f"{before} {text[found.end() :]}"
    return text, None


def _month(text: str) -> int:
    return int(text) if text.isdecimal() else MONTH_NAMES.index(text[:3]) + 1


def _check_meaning(text: str, item: Evidence) -> str | None:
    text = re.sub(r"\bwas (first )?recorded\b", "recorded", text)
    says_now, says_past = bool(NOW_WORDS.search(text)), bool(PAST_WORDS.search(text))
    denies = bool(NEGATION.search(text))
    if item.disputed != bool(DISPUTE.search(text)):
        return "say that it is disputed" if item.disputed else "it is not disputed"
    if item.possible and not DOUBT.search(text):
        return "it is only possible, so say so with may or possibly"
    if item.predicate == "affected_by" and REVERSED.search(text):
        return "the direction is reversed"
    if item.planned:
        if not PLAN.search(text) or says_now or says_past:
            return "it is only planned, so say that it will or is planned to be so"
    elif not item.present:
        if says_now or re.search(r"\bsince\b", text) or not says_past:
            return "it is no longer true, so use the past tense and no words for the present"
    else:
        if item.end is not None:
            text = re.sub(r"\buntil\b", "", text)  # it is already known when it will end
        if not item.negated:
            if PAST_WORDS.search(text):
                return "it is true at present, so use the present tense"
        else:
            # "No longer" and "not" are both fine for a denial.
            if PAST_WORDS.search(re.sub(r"\bno longer\b", "", text)):
                return "it is true at present, so use the present tense"
        if PLAN.search(text):
            return "it is true already, not planned"
    if item.negated and not denies:
        return "it is denied, so the sentence needs not"
    if not item.negated and denies:
        allowed = re.sub(r"\bno longer\b", "", text) if not item.present else text
        if NEGATION.search(allowed):
            return "it is not denied"
    return None


def _check_words(text: str, item: Evidence) -> str | None:
    allowed = {_stem(w) for w in _words(item.predicate.replace("_", " "))}
    allowed |= {_stem(w) for w in _words(" ".join(item.context))}
    if item.path:
        allowed |= set("directly indirectly through via out".split())
        allowed |= {_stem("affected"), _stem("depends"), _stem("service")}
    for word in _words(text):
        if word not in HARMLESS and _stem(word) not in allowed:
            return f'leave out "{word}", which is not in the evidence'
    return None


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", re.sub(r"n't\b", " not", text.replace("_", " ")))


def _stem(word: str) -> str:
    for ending in ("ing", "ed", "es", "s", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word
