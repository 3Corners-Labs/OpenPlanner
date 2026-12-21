"""The languages the platform serves beyond the shipped ones (ADR 0004 §7, step 4b).

``nl`` and ``en`` have a shipped catalogue and are always served. The superuser adds more: a
language is a code and its own name (``de``, ``Deutsch``), and has no catalogue of its own. Its
texts are the platform's global texts of that language (ADR 0004 §4, step 4a), and everything
it lacks falls back to Dutch, so a language can be served from the first day and grow.

Plain values and the rules for them; ``LanguageService`` stores them.
"""

import re
from dataclasses import dataclass

from app.domain.errors import DomainError, ErrorCode
from app.domain.message_texts import check_text

MAX_CODE_LENGTH = 8
"""The width of the locale columns (``global_texts``, ``languages``)."""
MAX_AUTONYM_LENGTH = 64
"""The width of the name column; a language's own name is a word or two."""

_CODE = re.compile(r"[a-z]{2,3}(-[a-z0-9]{2,5})?")
"""A language, optionally with a region (``de``, ``pt-br``): what a browser sends and Babel
reads. The same shape as ``app.i18n.normalise_locale``, which the domain may not import."""


@dataclass(frozen=True)
class Language:
    """A language added in the portal.

    Attributes:
        code: Normalised locale code (``de``, ``pt-br``).
        autonym: The language's name in itself, shown in the language switcher.
        enabled: Whether visitors may be served in it.
    """

    code: str
    autonym: str
    enabled: bool


def clean_code(raw: str) -> str:
    """Return ``raw`` as a locale code: trimmed, lower case, ``_`` as ``-``.

    Raises:
        DomainError: ``invalid_configuration`` with field ``code`` for anything that is not a
            language code of the shape a browser sends.
    """
    code = raw.strip().lower().replace("_", "-")
    if len(code) > MAX_CODE_LENGTH or not _CODE.fullmatch(code):
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "code")
    return code


def clean_autonym(raw: str) -> str:
    """Return the trimmed name of a language: one line of plain text without braces.

    It is shown as it is, never filled in like a catalogue text, so a brace is refused.

    Raises:
        DomainError: ``invalid_configuration`` with field ``autonym``.
    """
    autonym = check_text("autonym", raw, frozenset(), MAX_AUTONYM_LENGTH, single_line=True)
    if "{" in autonym or "}" in autonym:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "autonym")
    return autonym
