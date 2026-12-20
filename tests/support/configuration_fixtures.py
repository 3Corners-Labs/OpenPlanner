"""Shared values for the configuration tests (ADR 0099): passphrases, a source key and a clock."""

from datetime import UTC, datetime

from app.adapters.crypto import SecretBox

PASSPHRASE = "correct horse battery staple"  # noqa: S105 - a test passphrase
"""The passphrase of a document exported through the machine API."""
PACKAGE_PASSPHRASE = "a passphrase of sixteen chars"  # noqa: S105 - a test passphrase
"""The passphrase typed into the portal's export form."""
SOURCE_BOX = SecretBox(b"s" * 32)
"""The settings key of the installation a document is exported from."""
NOW = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
"""When the adapter tests configure an installation."""
