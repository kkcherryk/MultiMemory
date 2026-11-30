import pytest

from app.services.extraction.names import could_be_same_name, normalize_name, normalize_predicate


@pytest.mark.parametrize("name", ["Server A", "server-a", "SERVER_A", "  the  Server A. "])
def test_spellings_of_one_server(name: str) -> None:
    assert normalize_name(name) == "server a"


@pytest.mark.parametrize(
    ("left", "right"),
    [("C++", "C#"), ("C", "C++"), ("Server A", "Server B"), ("v1.2", "v12"), ("Zoë", "Zo")],
)
def test_different_names_stay_different(left: str, right: str) -> None:
    assert normalize_name(left) != normalize_name(right)


def test_digits_are_split_from_letters() -> None:
    assert normalize_name("server1") == normalize_name("Server 1")


@pytest.mark.parametrize("name", ["", "   ", "---", "..."])
def test_names_without_content_become_empty(name: str) -> None:
    assert normalize_name(name) == ""


@pytest.mark.parametrize("name", ["తెలుగు సర్వర్", "हिन्दी", "サーバー"])
def test_other_scripts_survive(name: str) -> None:
    assert normalize_name(name) != ""


def test_indian_scripts_keep_vowel_signs() -> None:
    assert normalize_name("कि") != normalize_name("की")


@pytest.mark.parametrize("raw", ["Uses Python Version", "uses-python-version", "usesPythonVersion"])
def test_predicates(raw: str) -> None:
    assert normalize_predicate(raw) == "uses_python_version"


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("payment service", "payments service"),
        ("auth server", "authentication server"),
        ("prod database", "production database"),
    ],
)
def test_word_forms_may_match(left: str, right: str) -> None:
    assert could_be_same_name(left, right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("server a", "server b"),
        ("server 1", "server 12"),
        ("inbound gateway", "outbound gateway"),
        ("east cluster", "west cluster"),
        ("cluster eu", "cluster europe"),
        ("internal api", "external api"),
        ("server", "server a"),
    ],
)
def test_risky_lookalikes_never_match(left: str, right: str) -> None:
    assert not could_be_same_name(left, right)
