"""Text rules for comparing names. No database and no AI, so they are easy to test."""

import re
import unicodedata


def normalize_name(name: str) -> str:
    """'The Server-A' and 'server a' become the same text. Keeps + and # (C++ is not C#)."""
    text = unicodedata.normalize("NFKC", name).casefold()
    # Spaces for separators, and between letters and digits: server1 -> server 1.
    words = re.findall(r"\d+|[^\W\d_]+[+#]*|[^\w\s.,:;/()\[\]{}'\"!?&@_-]+", text)
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def normalize_predicate(predicate: str) -> str:
    """'Uses Python Version' and 'usesPythonVersion' become 'uses_python_version'."""
    text = unicodedata.normalize("NFKC", predicate)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return "_".join(re.findall(r"[^\W_]+", text.casefold()))


def could_be_same_name(left: str, right: str) -> bool:
    """Second opinion on an embedding match. Takes normalized names.

    Every word must be equal or a longer/shorter form (auth/authentication, api/apis).
    Embeddings alone are not safe: 'inbound gateway' and 'outbound gateway' score 0.946.
    """
    left_words, right_words = left.split(), right.split()
    if len(left_words) != len(right_words):
        return False
    return all(_same_word(a, b) for a, b in zip(left_words, right_words, strict=True))


def _same_word(left: str, right: str) -> bool:
    if left == right:
        return True
    short, long = sorted((left, right), key=len)
    # Numbers and short identifiers (a, b, eu, us, 1, 2) must match exactly.
    return len(short) >= 3 and short.isalpha() and long.isalpha() and long.startswith(short)
