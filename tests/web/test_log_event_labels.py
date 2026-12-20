"""Every registered event the portal can show has a label in both languages (ADR 0103 step 5)."""

import pytest

from app.admin.audit_routes import EVENT_LABELS
from app.domain.authorization import ApiScope, Permission
from app.domain.log_events import ENTRIES, LogCategory
from app.i18n import CATALOGUE_DIR, load_catalogues, placeholders
from app.web.log_event_labels import LOG_EVENT_LABELS
from tests.support.locales import REQUIRED_LOCALES

PORTAL = {LogCategory.AUDIT, LogCategory.SYSTEM, LogCategory.SECURITY}
"""The kinds of action that become a row of the audit log: the rest are lines of a destination."""

ELSEWHERE = set(EVENT_LABELS) | {p.value for p in Permission} | {s.value for s in ApiScope}
"""Actions an older home labels: the event keys of before the register, rights and API scopes."""


def test_every_event_of_the_register_has_a_label_the_portal_can_show() -> None:
    """A new audit, system or security action must not reach the audit page as a raw code."""
    needed = {e.action for e in ENTRIES if e.category in PORTAL}

    assert sorted(needed - ELSEWHERE - set(LOG_EVENT_LABELS)) == []


def test_an_action_has_one_label_home() -> None:
    assert sorted(set(LOG_EVENT_LABELS) & ELSEWHERE) == []


def test_only_registered_actions_have_a_label_here() -> None:
    assert sorted(set(LOG_EVENT_LABELS) - {e.action for e in ENTRIES}) == []


@pytest.mark.parametrize("locale", REQUIRED_LOCALES)
def test_every_label_is_translated(locale: str) -> None:
    catalogue = load_catalogues(CATALOGUE_DIR)[locale]

    assert {a: k for a, k in LOG_EVENT_LABELS.items() if not catalogue.get(k)} == {}


def test_a_label_is_named_after_its_action() -> None:
    assert {a: k for a, k in LOG_EVENT_LABELS.items() if k != f"log.event.{a}"} == {}


@pytest.mark.parametrize("locale", REQUIRED_LOCALES)
def test_a_label_carries_no_field_of_the_event(locale: str) -> None:
    """The portal calls `_(key)` without values: a placeholder would show as written."""
    catalogue = load_catalogues(CATALOGUE_DIR)[locale]

    assert {k for k in LOG_EVENT_LABELS.values() if placeholders(catalogue[k]) - {"agent"}} == set()
