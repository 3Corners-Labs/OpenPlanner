"""Load the shipped gettext catalogues (``app/i18n/locales/<locale>.po``).

Catalogues are read from ``.po`` at startup, so no compile step or writable filesystem is
needed. Fuzzy and untranslated entries are skipped and fall back to the default locale.

Parsing takes about 20 ms, and every app start (each admin test starts one) used to repeat it.
The result is kept per directory and the files' modification times, so a changed file is read
again; every caller gets its own copy.
"""

from collections.abc import Mapping
from functools import cache
from io import BytesIO
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.pofile import PoFileError, read_po, write_po

from app.i18n.negotiation import normalise_locale

CATALOGUE_DIR = Path(__file__).parent / "locales"
"""Directory with one ``<locale>.po`` file per shipped locale."""


def load_catalogues(directory: Path = CATALOGUE_DIR) -> dict[str, dict[str, str]]:
    """Return ``{locale: {key: text}}`` for every ``.po`` file in ``directory``.

    Raises:
        ValueError: If a file name is not a locale code, the file is malformed, or it
            contains plural entries (not supported yet).
    """
    files = tuple((path.name, path.stat().st_mtime_ns) for path in sorted(directory.glob("*.po")))
    return {locale: dict(messages) for locale, messages in _parse(directory, files).items()}


@cache
def _parse(directory: Path, files: tuple[tuple[str, int], ...]) -> dict[str, dict[str, str]]:
    """Parse the ``.po`` files of ``directory``; ``files`` (names, mtimes) keys the cache."""
    catalogues: dict[str, dict[str, str]] = {}
    for path in (directory / name for name, _ in files):
        locale = normalise_locale(path.stem)
        if locale is None or locale != path.stem:
            raise ValueError(f"{path.name}: file name must be a lower-case locale code")
        try:
            catalogues[locale] = parse_po(path.read_bytes(), path.name)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    return catalogues


def parse_po(data: bytes, name: str = "file") -> dict[str, str]:
    """Return ``{key: text}`` of the translated entries of one ``.po`` file's bytes.

    The header entry, fuzzy entries and entries without a translation are left out, which is
    how the shipped catalogues and an uploaded file (ADR 0004 §7) are both read.

    Raises:
        ValueError: If the bytes are not a well-formed catalogue or contain plural entries.
    """
    try:
        catalogue = read_po(BytesIO(data), abort_invalid=True)
    except (PoFileError, UnicodeDecodeError, IndexError, LookupError) as exc:
        raise ValueError(f"{name}: not a gettext catalogue ({type(exc).__name__})") from exc
    messages: dict[str, str] = {}
    for message in catalogue:
        if not message.id:
            continue  # header entry
        if not isinstance(message.id, str):
            raise ValueError(f"{name}: plural entries are not supported yet")
        if message.fuzzy or not message.string:
            continue
        messages[message.id] = str(message.string)
    return messages


def render_po(
    locale: str, source: Mapping[str, str], current: Mapping[str, str], source_locale: str = "nl"
) -> bytes:
    """Return a ``.po`` file of ``locale`` for a translator: every key of ``source``.

    The text in effect (``current``) is the translation; a key without one is written empty.
    The ``source`` text goes in a translator comment unless the file is for the source locale
    itself. The file reads back with ``parse_po``.
    """
    catalogue = Catalog(locale=locale, charset="utf-8", fuzzy=False)
    for key, text in source.items():
        comment = [] if locale == source_locale else [f"{source_locale}: {text}"]
        catalogue.add(key, current.get(key, ""), auto_comments=comment)
    out = BytesIO()
    write_po(out, catalogue, width=0, include_lineno=False, omit_header=False)
    return out.getvalue()
