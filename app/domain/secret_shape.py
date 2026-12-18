"""What a typed secret may look like before it is stored (ADR 0008): the common rule.

A write-only secret is kept exactly as the admin typed it: a provider may issue a password that
starts or ends with a space, and trimming it would store another password. One kind of secret is
the exception: one that travels as an HTTP header value, such as an API key or a bearer token,
cannot carry white space at either end (RFC 9110 section 5.5). Such a secret is refused with a
field error instead of being stored in a form that fails every call. The channel, setting,
identity-provider and log-destination secrets check it here and raise their own field error; a
secret with a provider's own format (the contact center's, a bot token) keeps that stricter rule.
"""

import re

MAX_SECRET_LENGTH = 512
"""The longest secret any form takes; a fixed input rule, not a setting."""

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def fits_a_header(secret: str) -> bool:
    """Return whether ``secret`` can travel as an HTTP header value: no white space at its ends."""
    return secret == secret.strip()


def acceptable(secret: str, *, header_value: bool) -> bool:
    """Return whether ``secret`` may be stored as typed.

    Args:
        secret: The secret exactly as typed.
        header_value: Whether it travels as an HTTP header value (``fits_a_header``).

    Returns:
        False for a blank or white-space-only secret, one over ``MAX_SECRET_LENGTH``, one with a
        control character (a line break included), or a header value with outer white space.
    """
    return (
        bool(secret.strip())
        and len(secret) <= MAX_SECRET_LENGTH
        and not _CONTROL_CHARS.search(secret)
        and (fits_a_header(secret) or not header_value)
    )
