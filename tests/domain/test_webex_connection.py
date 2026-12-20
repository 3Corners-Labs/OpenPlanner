"""An organisation's own Webex connection: its shapes and its state (ADR 0131 points 1, 10)."""

import pytest

from app.domain.contact_center import ContactCenterKind
from app.domain.errors import DomainError, ErrorCode
from app.domain.webex_connection import (
    ConnectionState,
    MeetingsVia,
    WebexConnection,
    WebexConnectionChange,
    meetings_via,
    meets_through_own,
    signs_in_with_webex,
    state_of,
)


def test_the_host_is_optional_and_loses_a_trailing_slash() -> None:
    assert WebexConnectionChange("client").api_base_url is None
    assert WebexConnectionChange("client", "").api_base_url is None
    assert WebexConnectionChange("client", "https://webexapis.com/").api_base_url == (
        "https://webexapis.com"
    )


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("api_base_url", {"api_base_url": "http://webexapis.com"}),
        ("api_base_url", {"api_base_url": "https://webexapis.com/v1"}),  # a host, no path
        ("api_base_url", {"api_base_url": "https://127.0.0.1"}),  # never an internal host
        ("client_id", {"client_id": "with space"}),
        ("client_secret", {"client_secret": "two words"}),
        ("refresh_token", {"refresh_token": "x" * 4097}),
    ],
)
def test_a_field_of_the_wrong_shape_is_refused_by_its_name(
    field: str, values: dict[str, str]
) -> None:
    arguments = {"client_id": "client", **values}

    with pytest.raises(DomainError) as refused:
        WebexConnectionChange(**arguments)  # type: ignore[arg-type]

    assert refused.value.code is ErrorCode.INVALID_CONFIGURATION
    assert refused.value.field == f"webex_connection.{field}"


def test_the_audit_names_the_secrets_sent_never_their_values() -> None:
    change = WebexConnectionChange("client", client_secret="s3cret", refresh_token=None)

    assert change.secrets_sent == ("client_secret",)


@pytest.mark.parametrize(
    ("connection", "installation", "state"),
    [
        (WebexConnection("c", None, True, True), False, ConnectionState.OWN),
        (WebexConnection("c", None, True, False), True, ConnectionState.INCOMPLETE),
        (None, True, ConnectionState.FALLBACK),  # the lasting default (point 4, 2026-12-20)
        (None, False, ConnectionState.UNUSED),
    ],
)
def test_the_card_says_whose_connection_is_used(
    connection: WebexConnection | None, installation: bool, state: ConnectionState
) -> None:
    assert state_of(connection, installation) is state


def test_the_secrets_never_show_in_a_repr() -> None:
    change = WebexConnectionChange("client", client_secret="s3cret", refresh_token="t0ken")

    assert "s3cret" not in repr(change)
    assert "t0ken" not in repr(change)


@pytest.mark.parametrize(
    ("kind", "connection", "signs_in"),
    [
        (ContactCenterKind.WEBEX_CC, WebexConnection("c", None, True, True), True),
        (ContactCenterKind.WEBEX_CC, WebexConnection("c", None, True, False), False),
        (ContactCenterKind.WEBEX_CC, None, False),
    ],
)
def test_a_contact_center_signs_in_with_a_complete_connection_only(
    kind: ContactCenterKind, connection: WebexConnection | None, signs_in: bool
) -> None:
    assert signs_in_with_webex(kind, connection) is signs_in


def test_another_client_or_host_is_another_service_app() -> None:
    stored = WebexConnection("client", None, True, True)

    assert not WebexConnectionChange("client").moves(stored)
    assert WebexConnectionChange("other").moves(stored)
    assert WebexConnectionChange("client", "https://webex.voorbeeld.nl").moves(stored)


@pytest.mark.parametrize(
    ("connection", "own"),
    [
        (None, False),
        (WebexConnection("c", None, has_client_secret=True, has_refresh_token=False), False),
        (WebexConnection("c", None, has_client_secret=False, has_refresh_token=True), False),
        (WebexConnection("c", None, has_client_secret=True, has_refresh_token=True), True),
    ],
)
def test_meetings_go_through_the_own_connection_once_it_is_complete(
    connection: WebexConnection | None, own: bool
) -> None:
    """ADR 0131 point 4: the one rule the meetings, the card and the call page's gate follow."""
    assert meets_through_own(connection) is own
    assert (meetings_via(connection, True) is MeetingsVia.OWN) is own
