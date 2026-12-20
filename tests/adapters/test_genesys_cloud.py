"""Genesys Cloud as ADR 0141 step 1 built it: a descriptor in the neutral model, nothing live."""

from app.adapters import contact_centers
from app.adapters.genesys_cloud import DESCRIPTOR, WORKBIN, WORKTYPE
from app.domain.contact_center import (
    INTERACTION_KIND,
    ContactCenterKind,
    uncarried,
)
from app.domain.interaction import InteractionKind

KIND = ContactCenterKind.GENESYS_CLOUD


def test_the_platform_has_its_own_kind_and_descriptor() -> None:
    assert KIND.value == "genesys_cloud"
    assert DESCRIPTOR.kind is KIND
    assert DESCRIPTOR.required == {WORKTYPE, WORKBIN}


def test_it_carries_no_work_until_a_step_declares_it() -> None:
    for interaction in InteractionKind:
        assert uncarried(DESCRIPTOR.capabilities, interaction, True) == INTERACTION_KIND


def test_it_is_not_registered_so_no_form_offers_it_and_no_webhook_answers_for_it() -> None:
    assert KIND not in contact_centers.DESCRIPTORS
    assert KIND not in contact_centers.INBOUND
    assert KIND not in contact_centers.MESSAGES
    assert contact_centers.inbound(KIND.value) is None
    assert contact_centers.messages(KIND.value) is None
