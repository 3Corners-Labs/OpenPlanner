import os
from pathlib import Path
from typing import Any

import pytest

from app.i18n import po
from app.i18n.po import load_catalogues

PO = """\
msgid ""
msgstr ""
"Language: {locale}\\n"
"Content-Type: text/plain; charset=UTF-8\\n"

msgid "home.title"
msgstr "{title}"

#, fuzzy
msgid "draft.key"
msgstr "Not reviewed yet"

msgid "untranslated.key"
msgstr ""

msgid "home.intro"
msgstr "Intro"
"""


def _write(directory: Path, locale: str, title: str) -> None:
    (directory / f"{locale}.po").write_text(PO.format(locale=locale, title=title))


def test_loads_one_catalogue_per_po_file(tmp_path: Path) -> None:
    _write(tmp_path, "nl", "Afspraak maken")
    _write(tmp_path, "en", "Make an appointment")

    catalogues = load_catalogues(tmp_path)

    assert catalogues == {
        "nl": {"home.title": "Afspraak maken", "home.intro": "Intro"},
        "en": {"home.title": "Make an appointment", "home.intro": "Intro"},
    }


def test_skips_fuzzy_and_untranslated_entries(tmp_path: Path) -> None:
    _write(tmp_path, "nl", "Titel")

    assert set(load_catalogues(tmp_path)["nl"]) == {"home.title", "home.intro"}


@pytest.mark.parametrize("name", ["not a locale", "NL"])
def test_rejects_file_names_that_are_not_lower_case_locales(tmp_path: Path, name: str) -> None:
    _write(tmp_path, name, "x")

    with pytest.raises(ValueError, match="locale"):
        load_catalogues(tmp_path)


def test_empty_directory_gives_no_catalogues(tmp_path: Path) -> None:
    assert load_catalogues(tmp_path) == {}


def test_rejects_plural_entries(tmp_path: Path) -> None:
    (tmp_path / "nl.po").write_text(
        'msgid "slot"\nmsgid_plural "slots"\nmsgstr[0] "slot"\nmsgstr[1] "slots"\n'
    )

    with pytest.raises(ValueError, match="plural"):
        load_catalogues(tmp_path)


def test_rejects_malformed_files(tmp_path: Path) -> None:
    (tmp_path / "nl.po").write_text('garbage line\nmsgid "home.title"\nmsgstr "x"\n')

    with pytest.raises(ValueError, match=r"nl\.po"):
        load_catalogues(tmp_path)


def test_an_unchanged_directory_is_parsed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, "nl", "Welkom")
    calls: list[object] = []
    real = po.read_po

    def counting(handle: Any, **kwargs: Any) -> Any:
        calls.append(handle)
        return real(handle, **kwargs)

    monkeypatch.setattr(po, "read_po", counting)
    first = load_catalogues(tmp_path)
    second = load_catalogues(tmp_path)

    assert first == second
    assert first["nl"]["home.title"] == "Welkom"
    assert len(calls) == 1


def test_each_caller_gets_its_own_copy(tmp_path: Path) -> None:
    _write(tmp_path, "nl", "Welkom")
    load_catalogues(tmp_path)["nl"]["home.title"] = "changed"

    assert load_catalogues(tmp_path)["nl"]["home.title"] == "Welkom"


def test_a_changed_file_is_read_again(tmp_path: Path) -> None:
    _write(tmp_path, "nl", "Welkom")
    load_catalogues(tmp_path)
    _write(tmp_path, "nl", "Hallo")
    path = tmp_path / "nl.po"
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 1_000_000))

    assert load_catalogues(tmp_path)["nl"]["home.title"] == "Hallo"


def test_parse_po_returns_the_translated_entries_of_an_uploaded_file() -> None:
    data = PO.format(locale="de", title="Termin").encode()

    assert po.parse_po(data) == {"home.title": "Termin", "home.intro": "Intro"}


@pytest.mark.parametrize(
    "data",
    [
        b'garbage line\nmsgid "a"\nmsgstr "x"\n',
        b"\xff\xfe not a catalogue",
        b'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=bogus\\n"\n\n'
        b'msgid "a"\nmsgstr "x"\n',
        b'msgid "a"\nmsgid_plural "b"\nmsgstr[0] "x"\nmsgstr[1] "y"\n',
    ],
)
def test_parse_po_refuses_a_malformed_or_plural_file(data: bytes) -> None:
    with pytest.raises(ValueError, match="uploaded"):
        po.parse_po(data, "uploaded")


def test_render_po_writes_the_effective_text_with_the_source_as_a_comment_and_reads_back() -> None:
    source = {"a.key": "Bron {name}", "b.key": "Tweede", "c.key": "Derde"}
    current = {"a.key": "Quelle {name}", "c.key": "Dritte\nregel"}

    data = po.render_po("de", source, current)
    text = data.decode()

    assert '"Language: de\\n"' in text
    assert "#. nl: Bron {name}" in text
    assert po.parse_po(data) == current  # an empty msgstr is "not translated" and not read back


def test_render_po_leaves_the_comment_out_for_the_default_locale() -> None:
    data = po.render_po("nl", {"a.key": "Bron"}, {"a.key": "Bron"}).decode()

    assert "#. nl:" not in data
