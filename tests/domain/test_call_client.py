"""Which client a participant gets into the call, and whether that is our page (ADR 0123)."""

import itertools

import pytest

from app.domain.call_client import (
    DEFAULT_JOIN_CLIENT,
    EmbeddedBlocker,
    allows_other_way,
    call_client,
    chosen_client,
    embedded_blocker,
    other_way_offer,
    redirect_client,
    uses_call_page,
)
from app.domain.call_page import OtherWayOffer
from app.domain.calls import RedirectClient, join_link
from app.domain.guest_access import GuestCheck
from app.domain.scheduling import JoinClient
from app.domain.service_flows import FlowRevision
from tests.support.domain import make_group
from tests.support.service_flows import video_flow

CLIENTS = [*JoinClient, None]
LINK = "https://acme.webex.com/meet/abc?x=1"


def _flow(client: JoinClient | None) -> FlowRevision:
    """Return a video flow revision with ``client`` of its own (``None``: as the service)."""
    return video_flow(join_client=client)


@pytest.mark.parametrize(
    ("service", "flow", "enabled"), list(itertools.product(JoinClient, CLIENTS, (True, False)))
)
def test_the_flow_wins_over_the_service_and_embedded_acts_only_with_the_switch_on(
    service: JoinClient, flow: JoinClient | None, enabled: bool
) -> None:
    group = make_group(join_client=service)
    chosen = flow or service

    got = call_client(group, _flow(flow), platform_enabled=enabled)

    if chosen is JoinClient.EMBEDDED and not enabled:
        assert got is DEFAULT_JOIN_CLIENT is JoinClient.BROWSER
    else:
        assert got is chosen
    assert uses_call_page(group, _flow(flow), platform_enabled=enabled) is (
        enabled and chosen is JoinClient.EMBEDDED
    )


def test_a_service_that_chose_nothing_is_the_default_client() -> None:
    group = make_group()

    assert group.join_client is JoinClient.BROWSER
    assert call_client(group, platform_enabled=True) is JoinClient.BROWSER
    assert not uses_call_page(group, platform_enabled=True)


def test_the_switch_is_the_kill_switch_whatever_the_service_says() -> None:
    group = make_group(join_client=JoinClient.EMBEDDED)

    assert uses_call_page(group, platform_enabled=True)
    assert not uses_call_page(group, platform_enabled=False)
    assert not uses_call_page(group, _flow(JoinClient.EMBEDDED), platform_enabled=False)


@pytest.mark.parametrize("service", JoinClient)
def test_every_client_has_a_redirect_shape_the_link_builder_knows(service: JoinClient) -> None:
    shape = redirect_client(make_group(join_client=service))
    shaped = join_link(LINK, shape)

    assert shaped is not None
    if service is JoinClient.CHOICE:
        assert shape is RedirectClient.CHOICE
        assert shaped == LINK
    else:  # browser, and embedded as its way around our page
        assert shape is RedirectClient.BROWSER
        assert shaped.endswith("x=1&launchApp=true")


def test_a_redirect_has_no_embedded_shape_and_the_flow_wins_over_the_service() -> None:
    assert {shape.value for shape in RedirectClient} == {"browser", "choice"}
    group = make_group(join_client=JoinClient.CHOICE)
    assert redirect_client(group, _flow(JoinClient.EMBEDDED)) is RedirectClient.BROWSER
    assert redirect_client(
        make_group(join_client=JoinClient.EMBEDDED), _flow(JoinClient.CHOICE)
    ) is (RedirectClient.CHOICE)


@pytest.mark.parametrize(("service", "flow"), list(itertools.product(JoinClient, CLIENTS)))
def test_what_was_chosen_is_the_flows_else_the_services_whatever_the_switch(
    service: JoinClient, flow: JoinClient | None
) -> None:
    assert chosen_client(make_group(join_client=service), _flow(flow)) is (flow or service)


@pytest.mark.parametrize(
    ("own", "default", "expected"),
    [
        (None, "hidden", OtherWayOffer.HIDDEN),
        (None, "always", OtherWayOffer.ALWAYS),
        (None, "nonsense", OtherWayOffer.HIDDEN),
        (OtherWayOffer.ON_FAILURE, "always", OtherWayOffer.ON_FAILURE),
        (OtherWayOffer.HIDDEN, "always", OtherWayOffer.HIDDEN),
    ],
)
def test_the_services_option_wins_and_none_follows_the_organisation(
    own: OtherWayOffer | None, default: str, expected: OtherWayOffer
) -> None:
    assert other_way_offer(make_group(embedded_call_webex_option=own), default) is expected


def test_only_hidden_keeps_the_platforms_address_closed() -> None:
    assert [allows_other_way(offer) for offer in OtherWayOffer] == [False, True, True]


@pytest.mark.parametrize(
    ("enabled", "own", "passed", "expected"),
    [
        (False, False, False, EmbeddedBlocker.PLATFORM_SWITCH),
        (False, False, True, EmbeddedBlocker.PLATFORM_SWITCH),
        (False, True, True, EmbeddedBlocker.PLATFORM_SWITCH),
        (True, False, False, EmbeddedBlocker.GUEST_CHECK),
        (True, True, False, EmbeddedBlocker.OWN_GUEST_CHECK),
        (True, False, True, None),
        (True, True, True, None),
    ],
)
def test_embedded_needs_the_switch_and_a_guest_the_counted_check_minted(
    enabled: bool, own: bool, passed: bool, expected: EmbeddedBlocker | None
) -> None:
    """The reason names whose check failed, so the refusal points at the page where it runs."""
    check = GuestCheck(own=own, passed=passed)

    assert embedded_blocker(platform_enabled=enabled, guest_check=check) is expected
