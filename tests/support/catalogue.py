"""The shipped Dutch catalogue, for the rules that check a platform text against it."""

from app.i18n import load_catalogues

SOURCE_TEXTS = load_catalogues()["nl"]
"""Every key with its Dutch text, as ``RuleContext.source_texts`` holds it in an installation."""
