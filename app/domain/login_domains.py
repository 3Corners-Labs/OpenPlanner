"""E-mail domains that route a login to an organisation provider (ADR 0083 points 10 to 13).

A provider claims a domain; a TXT record proves the organisation controls it, the way Control
Hub, Entra ID and Google Workspace do. A verified domain also covers its subdomains. One domain
belongs to at most one provider on the installation, verified or not.

The platform suffix of the bundled provider (``bundled_idp_login_suffix``, ADR 0106 point 9) is
reserved: no organisation provider claims it or a subdomain of it, the suffix cannot be set to
a domain a provider claims, and an address on it always goes to the platform provider.

    claim(domain) ──refusal_of_claim──► pending ──TXT found──► verified
    verified ──TXT missing──► failing (still routes) ──grace over──► lapsed (stops routing)
    address ──route──► reserved suffix? platform : longest routing claim : platform

A changed suffix affects new accounts only (point 10): the suffix that was replaced is kept as a
``RetiredSuffix`` and stays reserved and routed to the platform provider, next to the current
one, until no account carries it any more (``accounts_carrying`` counts them).
"""

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from app.domain.errors import DomainError, ErrorCode
from app.domain.identity import PLATFORM

if TYPE_CHECKING:  # ports imports DomainClaim from here
    from app.domain.ports import MailDomainResolver

EMAIL_NOT_VERIFIED = "email_not_verified"
"""Refusal: an organisation provider's ID token lacks ``email_verified: true`` (point 15)."""
EMAIL_DOMAIN_MISMATCH = "email_domain_mismatch"
"""Refusal: the address is not on one of the provider's routing domains (point 15, B3)."""

MAX_DOMAINS_PER_PROVIDER = 20
"""Fixed in ADR 0083 point 11."""
DEFAULT_GRACE = timedelta(days=7)
"""The default of ``idp_domain_grace_days``."""
MAX_DOMAIN_LENGTH = 253
"""The longest domain name DNS allows (RFC 1035)."""
CHALLENGE_LABEL = "_openplanner-challenge"
"""The TXT record sits at ``_openplanner-challenge.<domain>`` (point 10)."""
CHALLENGE_PREFIX = "openplanner-domain-verification="
"""The TXT value starts with this, followed by the claim's token."""

MIN_LABELS = 2
"""A name and a top-level label: a bare ``nl`` or ``internal`` is never claimed."""

TEST_TLDS = frozenset({"test", "example", "invalid", "localhost"})
"""Top-level domains reserved for tests (RFC 2606, RFC 6761): they never resolve in public DNS."""

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")

Suffixes = str | Collection[str]
"""The platform suffix, or the current one with the retired ones that still count."""


class DomainState(StrEnum):
    """Where a claimed domain stands.

    ``FAILING`` is a verified domain whose record went missing: it keeps routing for the grace
    period, then becomes ``LAPSED`` and stops (point 12).
    """

    PENDING = "pending"
    VERIFIED = "verified"
    FAILING = "failing"
    LAPSED = "lapsed"

    @property
    def routes(self) -> bool:
        """Whether a login on this domain goes to the claiming provider."""
        return self in (DomainState.VERIFIED, DomainState.FAILING)


@dataclass(frozen=True)
class DomainClaim:
    """One domain claimed by one organisation provider.

    Attributes:
        id: Database id, ``None`` before it is stored.
        provider: The provider key.
        domain: The domain, normalised (lower case, ASCII, no trailing dot).
        token: The random value the TXT record must carry; not a secret, never personal.
        state: Pending, verified, failing or lapsed.
        created_at: When it was claimed.
        verified_at: When the record was first found.
        checked_at: When the record was last looked up.
        missing_since: When a verified domain's record was first found missing.
    """

    id: int | None
    provider: str
    domain: str
    token: str
    state: DomainState
    created_at: datetime
    verified_at: datetime | None = None
    checked_at: datetime | None = None
    missing_since: datetime | None = None

    @property
    def record_name(self) -> str:
        """Where the TXT record must be published."""
        return f"{CHALLENGE_LABEL}.{self.domain}"

    @property
    def record_value(self) -> str:
        """What the TXT record must say."""
        return f"{CHALLENGE_PREFIX}{self.token}"


@dataclass(frozen=True)
class RetiredSuffix:
    """A platform suffix that was replaced while accounts still carry it (point 10).

    Attributes:
        suffix: The suffix, as ``bundled_idp_login_suffix`` once had it.
        since: When the setting stopped using it.
    """

    suffix: str
    since: datetime


def normalise_domain(text: str) -> str:
    """Return ``text`` as a lower-case ASCII domain of at least two labels.

    An internationalised domain is converted to its ``xn--`` form.

    Raises:
        DomainError: ``idp_domain_invalid`` for anything that is not a domain name.
    """
    value = text.strip().rstrip(".").lower()
    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError:
        raise DomainError(ErrorCode.IDP_DOMAIN_INVALID, "domain") from None
    labels = value.split(".")
    if (
        len(value) > MAX_DOMAIN_LENGTH
        or len(labels) < MIN_LABELS
        or not all(_LABEL.fullmatch(label) for label in labels)
    ):
        raise DomainError(ErrorCode.IDP_DOMAIN_INVALID, "domain")
    return value


def covers(domain: str, candidate: str) -> bool:
    """Return whether ``domain`` covers ``candidate``: the same, or a subdomain of it."""
    return candidate == domain or candidate.endswith(f".{domain}")


def overlaps(first: str, second: str) -> bool:
    """Return whether either domain covers the other."""
    return covers(first, second) or covers(second, first)


def _as_tuple(suffixes: Suffixes) -> tuple[str, ...]:
    """Return one suffix or several as a tuple."""
    return (suffixes,) if isinstance(suffixes, str) else tuple(suffixes)


def reserved(domain: str, suffix: Suffixes) -> bool:
    """Return whether ``domain`` overlaps the platform suffix (ADR 0106 point 9).

    Both directions count: a claim under the suffix would capture platform user names, and a
    claim above it would let the organisation's DNS speak for them. With several suffixes (the
    current one and the retired ones, point 10) overlapping any of them counts.
    """
    return any(overlaps(domain, each) for each in _as_tuple(suffix))


def refusal_of_claim(
    domain: str, provider: str, claims: Collection[DomainClaim], suffix: Suffixes
) -> ErrorCode | None:
    """Return why ``provider`` may not claim ``domain``, or ``None`` (points 10 and 11)."""
    if reserved(domain, suffix):
        return ErrorCode.IDP_DOMAIN_RESERVED
    if any(c.domain == domain for c in claims):
        return ErrorCode.IDP_DOMAIN_TAKEN
    if sum(c.provider == provider for c in claims) >= MAX_DOMAINS_PER_PROVIDER:
        return ErrorCode.IDP_DOMAIN_LIMIT
    return None


def suffix_conflicts(suffix: str, claims: Iterable[DomainClaim]) -> bool:
    """Return whether the suffix may not be set: a provider claims an overlapping domain."""
    return any(overlaps(c.domain, suffix) for c in claims)


def checked(
    claim: DomainClaim, records: Collection[str] | None, now: datetime, grace: timedelta
) -> DomainClaim:
    """Return ``claim`` after one lookup of its TXT record.

    ``records`` is ``None`` when the lookup itself failed (no answer, time-out): the state
    then stays as it was, so a resolver outage never lapses a domain.
    """
    if records is None:
        return replace(claim, checked_at=now)
    if claim.record_value in records:
        return replace(
            claim,
            state=DomainState.VERIFIED,
            verified_at=claim.verified_at or now,
            checked_at=now,
            missing_since=None,
        )
    if claim.state is DomainState.PENDING:
        return replace(claim, checked_at=now)
    since = claim.missing_since or now
    state = DomainState.LAPSED if now - since >= grace else DomainState.FAILING
    return replace(claim, state=state, checked_at=now, missing_since=since)


def on_suffix(domain: str, suffix: Suffixes) -> bool:
    """Return whether ``domain`` is a reserved suffix or a subdomain of one."""
    return any(covers(each, domain) for each in _as_tuple(suffix))


def retiring(old: str, new: str) -> str | None:
    """Return the suffix to remember when the setting moves from ``old`` to ``new``, if any."""
    return old if old and old != new else None


class SuffixLedger(Protocol):
    """Where replaced platform suffixes are remembered; a transaction or a session adapter."""

    async def retire_login_suffix(self, suffix: str, since: datetime) -> None:
        """Remember a replaced suffix."""
        ...

    async def forget_login_suffix(self, suffix: str) -> bool:
        """Stop remembering ``suffix``; ``False`` if it was not remembered."""
        ...


async def record_suffix_move(ledger: SuffixLedger, old: str, new: str, now: datetime) -> None:
    """Remember the suffix a change replaces and forget one that is current again (point 10).

    The one rule for every writer of ``bundled_idp_login_suffix``: the portal, the host CLI,
    taking over an environment value and a configuration document.
    """
    replaced = retiring(old, new)
    if replaced is not None:
        await ledger.retire_login_suffix(replaced, now)
    await ledger.forget_login_suffix(new)


def accounts_carrying(user_names: Iterable[str], suffix: str, current: str) -> int:
    """Count the accounts whose user name is on ``suffix`` and not on the ``current`` one."""
    count = 0
    for name in user_names:
        domain = domain_of(name)
        if domain and covers(suffix, domain) and not covers(current, domain):
            count += 1
    return count


def domain_of(address: str) -> str:
    """Return the domain part of an address or user name, lower case ('' without one)."""
    _, at, domain = address.strip().rpartition("@")
    return domain.rstrip(".").lower() if at else ""


def route(address: str, claims: Iterable[DomainClaim], suffix: Suffixes) -> str:
    """Return the key of the provider a login with ``address`` goes to (point 13).

    A reserved suffix (the current one or a retired one) goes to the platform provider first;
    otherwise the longest routing claim that covers the domain wins; no match is the platform
    provider.
    """
    domain = domain_of(address)
    if not domain or on_suffix(domain, suffix):
        return PLATFORM
    matches = [c for c in claims if c.state.routes and covers(c.domain, domain)]
    if not matches:
        return PLATFORM
    return max(matches, key=lambda c: len(c.domain)).provider


def refusal_of_identity(
    email: str | None, verified: bool | None, provider: str, claims: Iterable[DomainClaim]
) -> str | None:
    """Return why an organisation provider may not sign this person in, or ``None``.

    The ID token must carry ``email`` with ``email_verified`` true, on a domain the provider
    itself routes (point 15): no provider speaks for a domain it does not own.
    """
    if verified is not True:
        return EMAIL_NOT_VERIFIED
    domain = domain_of(email or "")
    owned = any(
        c.provider == provider and c.state.routes and covers(c.domain, domain) for c in claims
    )
    return None if domain and owned else EMAIL_DOMAIN_MISMATCH


def proven_without_dns(domain: str, *, production: bool) -> bool:
    """Return whether ``domain`` counts as verified without a TXT lookup (point 12).

    Only outside production, and only under a top-level domain reserved for tests, which can
    never be registered by anyone: a lab or an end-to-end test with ``.test`` addresses works,
    and no real domain ever skips the proof.
    """
    return not production and domain.rsplit(".", 1)[-1] in TEST_TLDS


async def lookup_record(
    claim: DomainClaim, resolver: "MailDomainResolver | None", *, production: bool
) -> tuple[str, ...] | None:
    """Return the TXT records that prove ``claim``, or ``None`` when the lookup failed.

    A domain under a test TLD outside production answers with its own expected record
    (``proven_without_dns``); without a resolver nothing is known.
    """
    if proven_without_dns(claim.domain, production=production):
        return (claim.record_value,)
    return None if resolver is None else await resolver.txt_records(claim.record_name)
