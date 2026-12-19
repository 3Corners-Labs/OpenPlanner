"""The one rule for a typed secret (ADR 0008): as typed; a header value has no outer spaces."""

import pytest

from app.domain.secret_shape import MAX_SECRET_LENGTH, acceptable, fits_a_header


@pytest.mark.parametrize("secret", ["s3cret", " pass word ", "x" * MAX_SECRET_LENGTH])
def test_a_password_is_acceptable_as_typed(secret: str) -> None:
    assert acceptable(secret, header_value=False)


@pytest.mark.parametrize(
    "secret",
    # blank, too long, an ASCII or C1 control, a Unicode line or paragraph separator
    ["", "   ", "x" * (MAX_SECRET_LENGTH + 1), "a\nb", "a\x7f", "a\x85b", "a\u2028b", "a\u2029b"],
)
def test_blank_long_or_control_secrets_are_refused_either_way(secret: str) -> None:
    assert not acceptable(secret, header_value=False)
    assert not acceptable(secret, header_value=True)


@pytest.mark.parametrize("secret", [" key", "key ", "\tkey"])
def test_a_header_value_refuses_outer_white_space(secret: str) -> None:
    assert not fits_a_header(secret)
    assert not acceptable(secret, header_value=True)


def test_a_header_value_may_hold_an_inner_space() -> None:
    assert acceptable("Bearer key", header_value=True)


@pytest.mark.parametrize("secret", ["\u00a0key", "k\u00e9y", "key\u3000"])
def test_a_header_value_is_ascii_as_the_http_client_sends_it(secret: str) -> None:
    # httpx encodes a header value as ASCII: any other character fails every call.
    assert not fits_a_header(secret)
    assert not acceptable(secret, header_value=True)
    assert acceptable(secret, header_value=False)  # a password may hold it


def test_only_space_and_tab_count_as_outer_white_space_of_a_header() -> None:
    # RFC 9110 section 5.5: optional white space is SP and HTAB; nothing else is stripped.
    assert fits_a_header("key\x0b") is True  # not outer white space (it is a control: refused)
    assert not acceptable("key\x0b", header_value=True)
