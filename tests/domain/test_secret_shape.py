"""The one rule for a typed secret (ADR 0008): as typed; a header value has no outer spaces."""

import pytest

from app.domain.secret_shape import MAX_SECRET_LENGTH, acceptable, fits_a_header


@pytest.mark.parametrize("secret", ["s3cret", " pass word ", "x" * MAX_SECRET_LENGTH])
def test_a_password_is_acceptable_as_typed(secret: str) -> None:
    assert acceptable(secret, header_value=False)


@pytest.mark.parametrize("secret", ["", "   ", "x" * (MAX_SECRET_LENGTH + 1), "a\nb", "a\x7f"])
def test_blank_long_or_control_secrets_are_refused_either_way(secret: str) -> None:
    assert not acceptable(secret, header_value=False)
    assert not acceptable(secret, header_value=True)


@pytest.mark.parametrize("secret", [" key", "key ", "\tkey"])
def test_a_header_value_refuses_outer_white_space(secret: str) -> None:
    assert not fits_a_header(secret)
    assert not acceptable(secret, header_value=True)


def test_a_header_value_may_hold_an_inner_space() -> None:
    assert acceptable("Bearer key", header_value=True)
