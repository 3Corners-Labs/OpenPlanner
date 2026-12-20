"""Why the video platform refuses to schedule a meeting on behalf of a host (ADR 0065).

The platform answers a refused "schedule on behalf of" with one sentence for every cause (a
missing scope, a missing authorisation, a host it may not act for), and it hands out no list of
the scopes a token carries. The cause is therefore worked out from reads that change nothing,
asked only after a refusal. ``refusal_cause`` is the one rule for what their answers mean:

    read meetings ── refused ──► NOT_AUTHORISED   no scope, or no administrator authorised it
        │ ok
    read the host's meetings ── no clear answer ──► UNKNOWN
        │ ok or refused
    the host's account
        ├─ no such user ──► HOST_NOT_IN_ORGANISATION
        ├─ no host account on a meeting site ──► HOST_NO_LICENCE
        └─ a host on a site, or not readable
              ├─ the host's meetings were read ──► WRITE_SCOPE   only writing fails
              ├─ refused, account not readable ──► HOST        not which part of the host
              └─ refused, a host on a site ──► HOST_SITE       the administrator's site role

The account is asked for whenever the platform answered about the host, also when it read the
host's meetings: what a read on behalf of an address it may not act for answers is not
documented, so an account that says the address is no user, or no host, wins over that read.
``reads_host`` and ``reads_account`` say which read is worth asking after which answer, so the
adapter asks no more than the rule uses.

An answer to one of the first two reads that is no clear yes or no (busy, unreachable, an
unexpected status) leaves the cause ``UNKNOWN``: the finding then says what it said before,
never a guess. The account only refines what the host read showed. It is read only when the
application holds the scope for it, which is optional (``docs/runbook.md``), and an account
that cannot be read, for want of that scope or of a clear answer, leaves the cause at what
the host read showed (``WRITE_SCOPE`` or ``HOST``), never at ``UNKNOWN``: the platform did
answer about the host. The causes are what the answers make most likely, not proof: the texts
say so.
"""

from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus

APP_REFUSED = frozenset({HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN})
"""Answers to a plain read that mean the application itself is refused."""

HOST_REFUSED = frozenset({HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND})
"""Answers to a read on behalf of the host that mean the platform will not act for that host."""

HOST_ANSWERED = HOST_REFUSED | {HTTPStatus.OK}
"""Answers to a read on behalf of the host that are a clear yes or no."""


class RefusalCause(StrEnum):
    """What stands between the application and a meeting for the host."""

    NOT_AUTHORISED = "not_authorised"
    WRITE_SCOPE = "write_scope"
    HOST = "host"
    HOST_NOT_IN_ORGANISATION = "host_not_in_organisation"
    HOST_NO_LICENCE = "host_no_licence"
    HOST_SITE = "host_site"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class HostAccount:
    """What the platform lists for the host's address.

    Attributes:
        found: Whether the address is a user of the application's organisation.
        host_sites: The meeting sites on which that user is a host (not an attendee).
    """

    found: bool
    host_sites: tuple[str, ...] = ()


def reads_host(app_read: int | None) -> bool:
    """Return whether the host's meetings are worth asking for: the application itself reads."""
    return app_read == HTTPStatus.OK


def reads_account(host_read: int | None) -> bool:
    """Return whether the host's account is worth asking for: the host read was answered."""
    return host_read in HOST_ANSWERED


def refusal_cause(
    app_read: int | None, host_read: int | None, account: HostAccount | None
) -> RefusalCause:
    """Return the cause of a refused meeting from the answers to the follow-up reads.

    Args:
        app_read: Status of reading meetings without a host; ``None`` without an answer.
        host_read: Status of reading the host's meetings; ``None`` when not asked or unanswered.
        account: The host's account; ``None`` when it was not asked for, the application may
            not read accounts, or the platform gave no clear answer about it.
    """
    if app_read in APP_REFUSED:
        return RefusalCause.NOT_AUTHORISED
    if not reads_host(app_read) or not reads_account(host_read):
        return RefusalCause.UNKNOWN
    if account is not None and not account.found:
        return RefusalCause.HOST_NOT_IN_ORGANISATION
    if account is not None and not account.host_sites:
        return RefusalCause.HOST_NO_LICENCE
    if host_read == HTTPStatus.OK:
        return RefusalCause.WRITE_SCOPE
    return RefusalCause.HOST if account is None else RefusalCause.HOST_SITE
