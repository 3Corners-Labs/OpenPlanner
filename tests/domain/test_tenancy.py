"""Tests for the tenancy of an installation (ADR 0138)."""

import re
from pathlib import Path

import pytest

from app.domain.tenancy import (
    EU_MEMBER_STATES,
    OPEN_STEPS,
    TenancyMode,
    hosting_allows_shared,
    valid_country,
)

ADR = next(Path(__file__).parents[2].glob("docs/adr/0138-*.md"))


def test_single_is_the_mode_of_today_and_shared_the_other() -> None:
    assert [mode.value for mode in TenancyMode] == ["single", "shared"]


def test_the_union_has_twenty_seven_member_states() -> None:
    assert len(EU_MEMBER_STATES) == 27
    assert all(valid_country(code) for code in EU_MEMBER_STATES)


@pytest.mark.parametrize(
    ("country", "allowed"),
    [("NL", True), ("DE", True), ("GR", True), ("CH", False), ("GB", False), (None, False)],
)
def test_shared_mode_needs_hosting_inside_the_union(country: str | None, allowed: bool) -> None:
    """ADR 0138 point 21: SaaS runs in the EU; a country outside it, or none, is refused."""
    assert hosting_allows_shared(country) is allowed


@pytest.mark.parametrize("value", ["nl", "NLD", "N", "", "N1"])
def test_a_country_is_two_upper_case_letters(value: str) -> None:
    assert not valid_country(value)


def test_the_open_steps_are_the_planned_rows_of_the_adr() -> None:
    """Every step PR removes its number from ``OPEN_STEPS`` and marks its row merged."""
    text = ADR.read_text(encoding="utf-8")
    table = text.split("## Build status", 1)[1].split("## Consequences", 1)[0]
    planned = tuple(
        int(match.group(1))
        for match in re.finditer(r"^\| (\d+) \|.*\| planned \|$", table, flags=re.MULTILINE)
    )
    assert planned == OPEN_STEPS
