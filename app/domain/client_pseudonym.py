"""Pseudonyms of callers for security events (ADR 0053 point 2).

A security event says which caller it came from, so the security team can tell one scanner
from many visitors, but an IP address is personal data and never stored. The event carries
an HMAC of the address under a server key instead: the same address gives the same pseudonym
on every event of this installation, and without the key nobody can turn it back.

    203.0.113.7            ─► HMAC-SHA256(key, "203.0.113.7")[:16 hex]
    2001:db8:1:2::1        ─► HMAC-SHA256(key, "2001:db8:1:2::/64")[:16 hex]
    None, "testclient"     ─► "unknown"

IPv6 addresses count by their /64 prefix: one host owns a whole /64 and can rotate within it.
"""

import hashlib
import hmac
from collections.abc import Callable

from app.domain import networks
from app.domain.networks import UNKNOWN_CALLER

PSEUDONYM_HEX = 16
"""Length of a pseudonym in hex characters (64 bits): fixed, a crypto parameter."""

MANY_CLIENTS = "many"
"""Client under which events count once ``SecurityLog`` tracks its maximum of callers."""


def admit[K, V](table: dict[K, V], key: K, many: K, limit: int, expired: Callable[[V], bool]) -> K:
    """Return the key a caller's entry goes under in a table of at most ``limit`` callers.

    A caller already in the table keeps its key. A new one gets its own while there is room;
    at the limit the expired entries are forgotten first, and if the table is still full the
    caller counts together with the others under ``many``. So a flood from many addresses
    costs bounded memory and still counts (``SecurityLog``, ``WafBurstWatch``).

    Args:
        table: The entries per key; expired entries are deleted from it.
        key: The caller's own key.
        many: The key of every caller beyond the limit.
        limit: How many keys the table holds at most.
        expired: Whether an entry may be forgotten.
    """
    if key in table or len(table) < limit:
        return key
    for old in [k for k, entry in table.items() if expired(entry)]:
        del table[old]
    return key if len(table) < limit else many


class ClientPseudonyms:
    """Turns caller addresses into stable pseudonyms.

    Args:
        key: Server key; ``app.keys.client_pseudonym_key`` derives it.
    """

    def __init__(self, key: bytes) -> None:
        """Store the key."""
        self._key = key

    def of(self, address: str | None) -> str:
        """Return the pseudonym of ``address``, or ``unknown`` if it is not an IP address."""
        ip = networks.address_of(address)
        if ip is None:
            return UNKNOWN_CALLER
        canonical = networks.caller_key(address)
        digest = hmac.new(self._key, canonical.encode(), hashlib.sha256).hexdigest()
        return digest[:PSEUDONYM_HEX]
