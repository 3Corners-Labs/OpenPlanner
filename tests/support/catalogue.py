"""A rule context with the shipped catalogue and language data, as an installation has them."""

from typing import Any

from app.domain.configuration_changes import RuleContext
from app.i18n import language_name, load_catalogues


def installation_context(**overrides: Any) -> RuleContext:
    """Return a ``RuleContext`` that knows the Dutch catalogue and the languages Babel knows.

    The rules of a platform text and a language need both (ADR 0004 step 4c); a context without
    them refuses every one. ``overrides`` are the other fields of the context.
    """
    return RuleContext(
        source_texts=load_catalogues()["nl"], language_name=language_name, **overrides
    )
