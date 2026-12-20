"""The descriptor registry and the stored attributes of a group routing (ADR 0032)."""

import pytest

from app.adapters import contact_centers
from app.adapters.contact_centers import (
    DESCRIPTORS,
    attributes_from_json,
    attributes_json,
    routing,
)
from app.adapters.genesys_cloud import DESCRIPTOR as GENESYS_CLOUD
from app.adapters.webex_calling import DESCRIPTOR as WEBEX_CALLING_CUSTOMER_ASSIST
from app.adapters.wxcc import DESCRIPTOR
from app.domain.contact_center import (
    INTERACTION_KIND,
    ContactCenterKind,
    ProviderDescriptor,
    uncarried,
)
from app.domain.interaction import InteractionKind

FOUNDATION_ONLY = {
    ContactCenterKind.GENESYS_CLOUD: GENESYS_CLOUD,
    ContactCenterKind.WEBEX_CALLING_CUSTOMER_ASSIST: WEBEX_CALLING_CUSTOMER_ASSIST,
}
"""The platforms that have a kind and a descriptor but no adapter yet (ADR 0141, ADR 0145): the
next one adds one entry here, and its step 3 removes the entry when it registers the descriptor."""


def test_every_kind_with_an_adapter_has_its_descriptor() -> None:
    assert set(DESCRIPTORS) == set(ContactCenterKind) - set(FOUNDATION_ONLY)
    assert DESCRIPTORS[ContactCenterKind.WEBEX_CC] is DESCRIPTOR


@pytest.mark.parametrize(("kind", "descriptor"), FOUNDATION_ONLY.items())
def test_a_foundation_only_platform_carries_no_work_and_answers_nothing(
    kind: ContactCenterKind, descriptor: ProviderDescriptor
) -> None:
    """No form offers it, no webhook answers for it, no flow on it is ready."""
    assert descriptor.kind is kind
    for interaction in InteractionKind:
        assert uncarried(descriptor.capabilities, interaction, True) == INTERACTION_KIND
    assert kind not in contact_centers.DESCRIPTORS
    assert kind not in contact_centers.INBOUND
    assert kind not in contact_centers.MESSAGES
    assert contact_centers.inbound(kind.value) is None
    assert contact_centers.messages(kind.value) is None


def test_attributes_round_trip_as_a_sorted_object() -> None:
    text = attributes_json({"channel": "c", "business_address": "a"})

    assert text == '{"business_address":"a","channel":"c"}'
    assert attributes_from_json(text) == {"business_address": "a", "channel": "c"}


@pytest.mark.parametrize("text", ["not json", "[]", '{"channel": 1}', '"text"'])
def test_stored_attributes_are_parsed_strictly(text: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - JSONDecodeError or our own refusal
        attributes_from_json(text)


def test_empty_values_make_no_routing() -> None:
    assert routing(ContactCenterKind.WEBEX_CC, None, {"channel": None}) is None


def test_every_platform_has_a_descriptor_and_a_webhook_handling() -> None:
    """Adding a platform adds both; one without the other is a broken registration."""
    assert set(contact_centers.INBOUND) == set(contact_centers.DESCRIPTORS)
    for kind, handling in contact_centers.INBOUND.items():
        assert handling.kind is kind
        assert handling.path == f"/webhooks/contact-center/{kind.value}"
        assert contact_centers.inbound(kind.value) is handling


def test_wxcc_keeps_its_old_address_and_its_event_source() -> None:
    """ADR 0032: event keys stored before the neutral route still match; the alias is ours."""
    wxcc = contact_centers.INBOUND[ContactCenterKind.WEBEX_CC]
    assert wxcc.source == "wxcc"
    assert wxcc.registered_path == "/webhooks/wxcc"
    assert wxcc.paths == ("/webhooks/contact-center/webex_cc", "/webhooks/wxcc")


def test_an_unknown_or_malformed_kind_has_no_handling() -> None:
    assert contact_centers.inbound("genesys") is None
    assert contact_centers.inbound("WEBEX_CC") is None
    assert contact_centers.inbound("") is None
