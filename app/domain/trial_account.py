"""The separate account an organisation holds its trial calls on (ADR 0164).

A trial call is entered without a host and without the lobby; an appointment never is. One site
at the video platform cannot hold both rules (ADR 0045, ADR 0075 finding 5), so an organisation may
name an account, and the site it hosts on, that is used for trial calls only:

    trial_call_host_email   the licensed host account of the trial calls (class D)
    trial_call_site         the meeting site they are held on (class D); empty is the account's own

Without the account a trial call stays on the group's own host (ADR 0071). With it there is no way
back to that host: a trial call the account cannot hold is refused. This module holds the rules
of both values; nothing here is about a participant.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.domain.scheduling import valid_host_account

MAX_SITE_LENGTH = 253
_SITE = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+webex\.com")


@dataclass(frozen=True)
class TrialAccount:
    """Where an organisation's trial calls are held.

    Attributes:
        host_email: The licensed host account; never the group's own by falling back.
        site_url: The meeting site, a host name; ``None`` is the account's preferred site.
    """

    host_email: str
    site_url: str | None = None


class TrialAccountValues(Protocol):
    """The two settings, as an organisation's settings hold them."""

    @property
    def trial_call_host_email(self) -> str | None:
        """The host account, or nothing."""

    @property
    def trial_call_site(self) -> str | None:
        """The meeting site, or nothing."""


TrialAccountOf = Callable[[int], TrialAccount | None]
"""Returns the trial account of an organisation (by id), or ``None`` without one."""


def no_trial_account(_: int) -> TrialAccount | None:
    """Return no account: every trial call stays on its group's own host."""
    return None


def trial_account(values: TrialAccountValues) -> TrialAccount | None:
    """Return the account the settings name; a site without an account names none."""
    if not values.trial_call_host_email:
        return None
    return TrialAccount(values.trial_call_host_email, values.trial_call_site or None)


def valid_trial_host(value: str) -> bool:
    """Whether ``value`` is empty or has the shape of an account's email address."""
    return value == "" or valid_host_account(value)


def valid_trial_site(value: str) -> bool:
    """Whether ``value`` is empty or a site's host name in lower case, without ``https://``."""
    return value == "" or (len(value) <= MAX_SITE_LENGTH and _SITE.fullmatch(value) is not None)
