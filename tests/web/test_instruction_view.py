"""The paragraphs of a transcript for the test call page (ADR 0136 step 2)."""

import pytest

from app.web.instruction_view import split_paragraphs


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"])
def test_paragraphs_split_on_a_blank_line_whatever_the_line_ending(ending: str) -> None:
    text = f"First paragraph.{ending}{ending}Second paragraph.{ending}"
    assert split_paragraphs(text) == ("First paragraph.", "Second paragraph.")


def test_empty_paragraphs_are_dropped() -> None:
    assert split_paragraphs("\n\n\n\n") == ()
