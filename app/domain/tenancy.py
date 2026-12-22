"""The tenancy of an installation (ADR 0138): one data controller, or several sharing it.

An installation runs in one of two modes. ``single`` is the installation of one data controller
(the threat model's BP-4, the Enterprise variant); ``shared`` lets organisations of different
controllers share it under the conditions of ADR 0138 (the SaaS variant). The mode is the
host's (class B): it moves the trust boundary of the whole installation.

Production refuses ``shared`` while a build step that shared mode needs is open
(``OPEN_STEPS``) and outside a member state of the European Union (``EU_MEMBER_STATES``,
ADR 0138 point 21). Both are fixed on purpose: the first is the state of the build, the second
a requirement of the variant.
"""

from enum import StrEnum

EU_MEMBER_STATES = frozenset(
    {
        "AT",
        "BE",
        "BG",
        "CY",
        "CZ",
        "DE",
        "DK",
        "EE",
        "ES",
        "FI",
        "FR",
        "GR",
        "HR",
        "HU",
        "IE",
        "IT",
        "LT",
        "LU",
        "LV",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SE",
        "SI",
        "SK",
    }
)
"""The member states of the European Union by ISO 3166-1 alpha-2 code (Greece is ``GR``)."""

OPEN_STEPS: tuple[int, ...] = (3, 4, 5, 6, 7, 8, 9)
"""The build steps of ADR 0138 that shared mode needs and that have not landed.

The pull request that builds a step removes its number here and marks its row ``merged`` in
the ADR's *Build status*; a test keeps the two in step. While any is open, production refuses
``shared`` (``tenancy_shared_unfinished``).
"""


class TenancyMode(StrEnum):
    """Whether an installation serves one data controller or several (ADR 0138 point 3)."""

    SINGLE = "single"
    """One controller: today's installation and the Enterprise variant; BP-4 holds."""
    SHARED = "shared"
    """Several controllers, one tenant per organisation, under the conditions of ADR 0138."""


class TenantState(StrEnum):
    """The four states of a tenant (ADR 0138 point 18, fixed on purpose).

    They are the contract between the tenancy and the billing of ADR 0146: billing derives
    which one a tenant in billing mode ``psp`` is in, and ADR 0138 step 5 stores and applies it.

    Declared from the least to the most restricted.
    """

    ACTIVE = "active"
    RESTRICTED = "restricted"
    """No new bookings, the portal read-only, booked appointments go ahead."""
    SUSPENDED = "suspended"
    """Logins refused, participant pages answer 404."""
    TERMINATED = "terminated"
    """Suspended, and erased after the grace period; a tenant never leaves it."""

    def stricter(self, other: "TenantState") -> "TenantState":
        """Return the more restricted of this state and ``other``."""
        order = list(TenantState)
        # The values happen to sort in the order of declaration too, so a mutation that drops the
        # key changes no answer; the key keeps the declared order the rule when a state is added.
        return max(self, other, key=order.index)  # pragma: no mutate


def hosting_allows_shared(country: str | None) -> bool:
    """Return whether an installation hosted in ``country`` may run in shared mode.

    Args:
        country: The ``HOSTING_COUNTRY`` of the installation, or ``None`` when not stated.

    Returns:
        ``True`` only for a member state of the European Union (ADR 0138 point 21).
    """
    return country in EU_MEMBER_STATES
