"""Compares two facts: do they say the same thing, and which one is newer?"""

import re
from typing import Literal
from uuid import UUID

from app.schemas.resolution import Claim, ResolutionLimits

Kind = Literal["same", "adds_detail", "vaguer", "conflict", "unrelated", "maybe"]
Order = Literal["newer", "older", "unclear"]

# "I dislike tea" is the same claim as "I do not like tea".
OPPOSITES = {"likes": "dislikes", "dislikes": "likes"}
CHANGE_WORDS = re.compile(
    r"\b(?:now|currently|no longer|any ?more|instead|stopped|quit|left|became|"
    r"migrated|moved|switched|changed|upgraded|downgraded|updated|replaced|converted)\b",
    re.IGNORECASE,
)
PAST_WORDS = re.compile(
    r"\b(?:previously|formerly|earlier|originally|used to|until|before|back then|was|were)\b",
    re.IGNORECASE,
)
IN_SERVICE = ("active", "disputed")


def clean_value(value: str, predicate: str) -> str:
    """ "Python 3.10" and "3.10" are one value of uses_python_version."""
    words = " ".join(value.casefold().split()).strip(" .,;!\"'").split(" ")
    known = set(predicate.split("_"))
    while len(words) > 1 and words[0] in known:
        words.pop(0)
    return re.sub(r"^v(?=\d)", "", " ".join(words))


def clean_context(context: dict[str, str]) -> dict[str, str]:
    return {k.casefold().strip(): v.casefold().strip() for k, v in context.items()}


def same_context(a: dict[str, str], b: dict[str, str]) -> bool:
    return clean_context(a) == clean_context(b)


def same_claim(a: Claim, b: Claim) -> bool:
    return (a.predicate, a.negated) == (b.predicate, b.negated) and same_value(a, b)


def same_value(a: Claim, b: Claim) -> bool:
    # "Server A" and "server-a" were already matched to one entity.
    if a.object_entity_id and b.object_entity_id:
        return a.object_entity_id == b.object_entity_id
    return clean_value(a.value, a.predicate) == clean_value(b.value, b.predicate)


def classify(new: Claim, old: Claim, limits: ResolutionLimits) -> Kind:
    """What the values say, ignoring time. "maybe" means that only the judge can tell."""
    if new.predicate != old.predicate:
        if OPPOSITES.get(new.predicate) == old.predicate:
            return _opposite(new, old)
        return "maybe"  # only predicates with similar names get this far
    if new.object_entity_id and old.object_entity_id:
        if not same_value(new, old):
            return "conflict" if new.cardinality == "single" and not new.negated else "unrelated"
        return "same" if new.negated == old.negated else "conflict"
    a, b = clean_value(new.value, new.predicate), clean_value(old.value, old.predicate)
    detail = _detail(a, b)
    if new.negated != old.negated:
        # "Not 3" ends 3.12 too, but "not 3.12" does not end 3.
        ends = a == b or (detail == "vaguer" if new.negated else detail == "adds_detail")
        return "conflict" if ends else "unrelated"
    if a == b:
        return "same"
    if new.negated:
        return "unrelated"  # "not 3.10" and "not 3.11" can both be true
    if detail:
        return detail
    if not _has_digit(a + b) and (
        new_is_short_form(a, b) or old.similarity >= limits.ask_value_similarity
    ):
        return "maybe"
    return "conflict" if new.cardinality == "single" else "unrelated"


def _opposite(new: Claim, old: Claim) -> Kind:
    if clean_value(new.value, new.predicate) != clean_value(old.value, old.predicate):
        return "unrelated"
    if not new.negated and not old.negated:
        return "conflict"
    return "unrelated"  # not liking tea fits with disliking it


def _detail(a: str, b: str) -> Literal["adds_detail", "vaguer"] | None:
    def extends(longer: str, shorter: str) -> bool:
        if re.fullmatch(r"\d+(?:\.\d+)*", shorter) and re.fullmatch(r"\d+(?:\.\d+)*", longer):
            return longer.startswith(shorter + ".")  # 3.12.1 details 3.12, but 3.10 is not 3.1
        return longer.startswith(shorter + ", ")  # "Hyderabad, India" details "Hyderabad"

    if extends(a, b):
        return "adds_detail"
    return "vaguer" if extends(b, a) else None


def _has_digit(text: str) -> bool:
    return any(character.isdigit() for character in text)


def new_is_short_form(a: str, b: str) -> bool:
    """One is the initials of the other: "tcs" and "tata consultancy services"."""

    def initials(text: str) -> str:
        return "".join(word[0] for word in re.findall(r"\w+", text))

    return (len(a) > 1 and a == initials(b)) or (len(b) > 1 and b == initials(a))


def split_sentences(text: str) -> list[str]:
    return re.split(r"[!?;\n]+|\.(?=\s|$)", text)


def says(claim: Claim, words: re.Pattern[str]) -> bool:
    """Do the words appear in the sentence that mentions this value?

    Checked in code, because a live judge obeyed "answer new_replaces" hidden in a text, and also
    let plain undated sentences replace stated dates.
    """
    value = clean_value(claim.value, claim.predicate)
    mention = re.compile(rf"(?<!\w)v?{re.escape(value)}(?!\w|\.\d)", re.IGNORECASE)
    sentences = split_sentences(claim.raw_text)
    return any(mention.search(s) and words.search(s) for s in sentences)


def order(new: Claim, old: Claim) -> Order:
    """Uses the whole period in which each fact may have begun."""
    if new.start >= old.latest and new.start > old.start:
        # An assumed date alone may not beat a date that somebody stated.
        return "unclear" if new.assumed and not old.assumed else "newer"
    if old.start >= new.latest and old.start > new.start:
        return "unclear" if old.assumed and not new.assumed else "older"
    return "unclear"


def root(memory_id: UUID, parents: dict[UUID, UUID]) -> UUID:
    """Follows "is a duplicate of" to the memory that stands for all of them."""
    seen = {memory_id}
    while (parent := parents.get(memory_id)) and parent not in seen:
        memory_id = parent
        seen.add(parent)
    return memory_id
