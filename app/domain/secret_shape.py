"""What a typed secret may look like where it leaves this service (ADR 0008).

A write-only secret is kept exactly as the admin typed it: a provider may issue a password that
starts or ends with a space, and trimming it would store another password. One kind of secret is
the exception: one that travels as an HTTP header value, such as an API key or a bearer token,
cannot carry white space at either end (RFC 9110 section 5.5). Such a secret is refused with a
field error instead of being stored in a form that fails every call.
"""


def fits_a_header(secret: str) -> bool:
    """Return whether ``secret`` can travel as an HTTP header value: no white space at its ends."""
    return secret == secret.strip()
