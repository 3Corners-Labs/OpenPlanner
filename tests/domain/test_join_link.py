"""The link a participant is sent into the Webex meeting, per group (ADR 0075)."""

from urllib.parse import parse_qs, urlsplit

import pytest

from app.domain.calls import (
    BROWSER_LINK_PARAMS,
    RedirectClient,
    join_link,
    keeps_browser_params,
)
from app.domain.scheduling import JoinClient
from tests.support.domain import make_group

SHORT = "https://acmevideotest.webex.com/acmevideotest/j.php?MTID=m142bcf67f73207da1acdf0c757ae77ca"


def test_a_group_opens_the_browser_unless_it_says_otherwise() -> None:
    assert make_group().join_client is JoinClient.BROWSER
    assert make_group(join_client=JoinClient.CHOICE).join_client is JoinClient.CHOICE


def test_the_choice_link_is_the_stored_link_unchanged() -> None:
    assert join_link(SHORT, RedirectClient.CHOICE) == SHORT


def test_the_browser_link_adds_the_parameter_and_keeps_the_rest() -> None:
    link = join_link(SHORT, RedirectClient.BROWSER)

    parts = urlsplit(link)
    assert (parts.scheme, parts.netloc, parts.path) == (
        "https",
        "acmevideotest.webex.com",
        "/acmevideotest/j.php",
    )
    assert parse_qs(parts.query) == {
        "MTID": ["m142bcf67f73207da1acdf0c757ae77ca"],
        **{name: [value] for name, value in BROWSER_LINK_PARAMS},
    }


def test_the_browser_link_is_the_same_when_applied_twice() -> None:
    once = join_link(SHORT, RedirectClient.BROWSER)

    assert join_link(once, RedirectClient.BROWSER) == once


def test_the_browser_link_replaces_a_parameter_that_says_the_opposite() -> None:
    link = join_link(SHORT + "&launchApp=false", RedirectClient.BROWSER)

    assert parse_qs(urlsplit(link).query)["launchApp"] == ["true"]


def test_the_browser_link_works_on_a_link_without_a_query() -> None:
    link = join_link("https://example.webex.com/meet/room", RedirectClient.BROWSER)

    assert link == "https://example.webex.com/meet/room?launchApp=true"


@pytest.mark.parametrize("client", list(RedirectClient))
def test_a_link_that_is_not_https_is_never_handed_out(client: RedirectClient) -> None:
    assert join_link("http://evil.example/j.php?MTID=x", client) is None
    assert join_link("javascript:alert(1)", client) is None
    assert join_link(None, client) is None
    assert join_link("", client) is None


@pytest.mark.parametrize(
    ("location", "kept"),
    [
        ("https://x.webex.com/meet/a?launchApp=true", True),
        ("https://x.webex.com/meet/a?x=1&launchApp=true", True),
        ("https://x.webex.com/meet/a?launchApp=false", False),
        ("https://x.webex.com/meet/a", False),
        ("/b/m/abc/call", False),
    ],
)
def test_the_browser_parameter_must_survive_the_redirect(location: str, kept: bool) -> None:
    assert keeps_browser_params(location) is kept
