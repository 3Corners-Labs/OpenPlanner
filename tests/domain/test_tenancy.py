"""Tests for the tenancy of an installation (ADR 0138)."""

from pathlib import Path

import pytest

from app.domain.settings_registry import PHONE_REGIONS
from app.domain.tenancy import (
    EU_MEMBER_STATES,
    OPEN_STEPS,
    TenancyMode,
    TenantState,
    hosting_allows_shared,
)
from scripts.adr_tables import state_of, table_rows

ADR = next(Path(__file__).parents[2].glob("docs/adr/0138-*.md"))


def test_single_is_the_mode_of_today_and_shared_the_other() -> None:
    assert [mode.value for mode in TenancyMode] == ["single", "shared"]


def test_the_union_has_twenty_seven_member_states() -> None:
    assert len(EU_MEMBER_STATES) == 27
    assert set(PHONE_REGIONS) >= EU_MEMBER_STATES  # a typo is no known region


@pytest.mark.parametrize(
    ("country", "allowed"),
    [
        ("NL", True),
        ("DE", True),
        ("GR", True),
        ("AT", True),
        ("BE", True),
        ("BG", True),
        ("CY", True),
        ("CZ", True),
        ("DK", True),
        ("EE", True),
        ("ES", True),
        ("FI", True),
        ("FR", True),
        ("HR", True),
        ("HU", True),
        ("IE", True),
        ("IT", True),
        ("LT", True),
        ("LU", True),
        ("LV", True),
        ("MT", True),
        ("PL", True),
        ("PT", True),
        ("RO", True),
        ("SE", True),
        ("SI", True),
        ("SK", True),
        ("CH", False),
        ("GB", False),
        ("NO", False),
        ("IS", False),
        ("LI", False),
        (None, False),
        ("", False),
        ("ZZ", False),
    ],
)
def test_shared_mode_needs_hosting_inside_the_union(country: str | None, allowed: bool) -> None:
    """ADR 0138 point 21: SaaS runs in the EU; a country outside it, or none, is refused."""
    assert hosting_allows_shared(country) is allowed


def test_the_open_steps_are_the_planned_rows_of_the_adr() -> None:
    """Every step PR removes its number from ``OPEN_STEPS`` and marks its row merged."""
    rows = table_rows(ADR.read_text(encoding="utf-8"))
    assert rows is not None
    assert tuple(int(cells[0]) for cells in rows if state_of(cells) == "planned") == OPEN_STEPS


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("active", "active", "active"),
        ("active", "restricted", "restricted"),
        ("active", "suspended", "suspended"),
        ("active", "terminated", "terminated"),
        ("restricted", "active", "restricted"),
        ("restricted", "restricted", "restricted"),
        ("restricted", "suspended", "suspended"),
        ("restricted", "terminated", "terminated"),
        ("suspended", "active", "suspended"),
        ("suspended", "restricted", "suspended"),
        ("suspended", "suspended", "suspended"),
        ("suspended", "terminated", "terminated"),
        ("terminated", "active", "terminated"),
        ("terminated", "restricted", "terminated"),
        ("terminated", "suspended", "terminated"),
        ("terminated", "terminated", "terminated"),
    ],
)
def test_combining_tenant_states_never_relaxes_either_restriction(
    left: str, right: str, expected: str
) -> None:
    """The lifecycle ordering of ADR 0138 point 18 must win in either operand order."""
    assert TenantState(left).stricter(TenantState(right)).value == expected
