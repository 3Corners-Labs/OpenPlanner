"""Which dispatcher serves an organisation, and whether any can (ADR 0032 points 9 and 11)."""

from app.domain.contact_center_dispatch import DispatcherChoice
from tests.fakes.integrations import FakeDispatcher, FakeOrganisationDispatchers, webex_cc

ORGANISATION = 7


async def test_an_organisation_with_its_own_connection_can_dispatch() -> None:
    own = FakeOrganisationDispatchers({ORGANISATION: FakeDispatcher()})

    assert await DispatcherChoice({}, own).available(ORGANISATION)


async def test_a_connection_that_cannot_dispatch_yet_still_counts_as_a_connection() -> None:
    """Its tasks wait (point 13); that is a state of the connection, not a missing one."""
    own = FakeOrganisationDispatchers({ORGANISATION: None})

    assert await DispatcherChoice({}, own).available(ORGANISATION)


async def test_the_installation_dispatcher_is_the_fallback_of_an_organisation_without_one() -> None:
    assert await DispatcherChoice(
        webex_cc(FakeDispatcher()), FakeOrganisationDispatchers()
    ).available(ORGANISATION)


async def test_nothing_can_dispatch_without_a_connection_and_without_the_installation() -> None:
    assert not await DispatcherChoice({}, FakeOrganisationDispatchers()).available(ORGANISATION)
    assert not await DispatcherChoice({}, None).available(ORGANISATION)
    assert not await DispatcherChoice(
        {}, FakeOrganisationDispatchers({8: FakeDispatcher()})
    ).available(ORGANISATION)
