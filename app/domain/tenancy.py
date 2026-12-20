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

import re
from enum import StrEnum

COUNTRY_PATTERN = re.compile(r"[A-Z]{2}")
"""An ISO 3166-1 alpha-2 code in upper case, as ``HOSTING_COUNTRY`` holds it."""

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

OPEN_STEPS: tuple[int, ...] = (2, 3, 4, 5, 6, 7, 8, 9)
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


def valid_country(value: str) -> bool:
    """Return whether ``value`` is written as an ISO 3166-1 alpha-2 code in upper case."""
    return COUNTRY_PATTERN.fullmatch(value) is not None


def hosting_allows_shared(country: str | None) -> bool:
    """Return whether an installation hosted in ``country`` may run in shared mode.

    Args:
        country: The ``HOSTING_COUNTRY`` of the installation, or ``None`` when not stated.

    Returns:
        ``True`` only for a member state of the European Union (ADR 0138 point 21).
    """
    return country is not None and country in EU_MEMBER_STATES
