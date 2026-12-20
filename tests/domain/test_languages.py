"""The rules for a language code and a language's own name (ADR 0004 §7, step 4b)."""

import pytest

from app.domain.errors import DomainError, ErrorCode
from app.domain.languages import MAX_AUTONYM_LENGTH, clean_autonym, clean_code


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("de", "de"), (" DE ", "de"), ("pt_BR", "pt-br"), ("fil", "fil"), ("zh-hant", "zh-hant")],
)
def test_a_language_code_is_normalised_like_the_one_a_browser_sends(
    raw: str, expected: str
) -> None:
    assert clean_code(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "d", "deutsch", "../etc", "de/x", "de-", "en-gb-x-foo", "de-123456", "d3", "ünï"]
)
def test_anything_else_is_refused_with_the_field_code(raw: str) -> None:
    with pytest.raises(DomainError) as refused:
        clean_code(raw)

    assert refused.value.code is ErrorCode.INVALID_CONFIGURATION
    assert refused.value.field == "code"


def test_an_autonym_is_trimmed_plain_text() -> None:
    assert clean_autonym("  Deutsch ") == "Deutsch"
    assert clean_autonym("Français (Belgique)") == "Français (Belgique)"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "x" * (MAX_AUTONYM_LENGTH + 1),
        "Deutsch\nEnglish",
        "{agent}",
        "Deu}tsch",
        "a\x00b",
    ],
)
def test_an_autonym_that_is_empty_long_multiline_or_has_braces_is_refused(raw: str) -> None:
    with pytest.raises(DomainError) as refused:
        clean_autonym(raw)

    assert refused.value.field == "autonym"
