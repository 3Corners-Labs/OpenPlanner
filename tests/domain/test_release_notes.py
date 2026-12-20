"""The release notes for readers: the file's shape, the page's order, what a release writes."""

import json
import re
from datetime import date

import pytest

from app.domain.release_notes import (
    FORMAT,
    HEADINGS,
    MAX_BLOCK,
    MAX_NOTES,
    MAX_TEXT,
    Entry,
    Kind,
    Library,
    Note,
    NoteError,
    Notes,
    Stamp,
    announcement,
    changelog,
    dump,
    entries,
    heading_address,
    heading_anchor,
    library,
    parse,
)
from app.domain.updates import Version

FRAGMENT = """
[[note]]
kind = "fixed"
nl = "De auditpagina toont een leesbare naam."
en = "The audit page shows a readable name."

[[note]]
kind = "new"
nl = " Nieuw scherm. "
en = "New screen."
pr = 12
since = "0.7.0-rc.3"
date = 2026-12-20
"""

RELEASE = """
version = "0.6.0"
released = 2026-11-14

[[note]]
kind = "security"
nl = "Strenger."
en = "Stricter."
"""


def _note(kind: Kind = Kind.FIXED, since: str | None = None, pr: int | None = None) -> Note:
    version = Version.parse(since) if since else None
    return Note(kind, f"nl {kind} {since}", f"en {kind} {since}", pr, version)


# Reading a file.


def test_a_fragment_is_its_notes_in_the_order_written() -> None:
    found = parse(FRAGMENT)

    assert found.version is None
    assert found.released is None
    assert found.notes == (
        Note(
            Kind.FIXED,
            "De auditpagina toont een leesbare naam.",
            "The audit page shows a readable name.",
        ),
        Note(
            Kind.NEW,
            "Nieuw scherm.",
            "New screen.",
            12,
            Version(0, 7, 0, 3),
            date(2026, 12, 20),
        ),
    )


def test_a_release_file_names_its_version_and_its_day() -> None:
    found = parse(RELEASE)

    assert found.version == Version(0, 6, 0)
    assert found.released == date(2026, 11, 14)
    assert [note.kind for note in found.notes] == [Kind.SECURITY]


def test_a_date_may_be_written_as_text() -> None:
    assert parse(RELEASE.replace("2026-11-14", '"2026-11-14"')).released == date(2026, 11, 14)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("kind = ", "not TOML"),
        ('title = "x"\n' + FRAGMENT, "unknown key: title"),
        ('version = "0.6.0"\n', "at least one"),
        ("note = 3\n", "at least one"),
        ('version = "v0.6.0"\n' + FRAGMENT, "version must be a release"),
        ('version = "0.6.0-rc.1"\n' + FRAGMENT, "version must be a release"),
        ("version = 6\n" + FRAGMENT, "version must be a release"),
        ('released = "soon"\n' + FRAGMENT, "released must be a date"),
        ("released = 2026-11-14T10:00:00\n" + FRAGMENT, "released must be a date"),
        ("released = 20261114\n" + FRAGMENT, "released must be a date"),
        ('note = ["x"]\n', "note 1 must be a"),
        (
            '[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\nlink = "x"\n',
            "note 1 has an unknown key: link",
        ),
        (
            '[[note]]\nkind = "bug"\nnl = "a"\nen = "b"\n',
            "note 1: kind must be one of upgrade, new",
        ),
        ('[[note]]\nnl = "a"\nen = "b"\n', "kind must be one of"),
        ('[[note]]\nkind = ["new"]\nnl = "a"\nen = "b"\n', "kind must be one of"),
        ('[[note]]\nkind = "fixed"\nen = "b"\n', "note 1: nl is missing"),
        ('[[note]]\nkind = "fixed"\nnl = "a"\nen = "  "\n', "note 1: en is missing"),
        ('[[note]]\nkind = "fixed"\nnl = 4\nen = "b"\n', "note 1: nl is missing"),
        ('[[note]]\nkind = "fixed"\nnl = "a\\nb"\nen = "b"\n', "nl must be one line"),
        ('[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\npr = 0\n', "pr must be the number"),
        ('[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\npr = true\n', "pr must be the number"),
        ('[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\npr = "12"\n', "pr must be the number"),
        (
            '[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\nsince = "rc.3"\n',
            "since must be a version",
        ),
        ('[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\nsince = "v0.7.0"\n', "since must be"),
        ('[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\nsince = 7\n', "since must be a version"),
        (
            '[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\ndate = "x"\n',
            "note 1: date must be a date",
        ),
    ],
)
def test_a_file_this_module_does_not_know_is_refused(text: str, reason: str) -> None:
    with pytest.raises(NoteError, match=re.escape(reason)):
        parse(text)


def test_the_second_note_is_named_in_its_error() -> None:
    with pytest.raises(NoteError, match="note 2: kind"):
        parse(FRAGMENT.replace('kind = "new"', 'kind = "newer"'))


def test_a_text_has_a_longest_length() -> None:
    longest = "a" * MAX_TEXT
    text = f'[[note]]\nkind = "fixed"\nnl = "{longest}"\nen = "b"\n'

    assert parse(text).notes[0].nl == longest
    with pytest.raises(NoteError, match=f"nl is longer than {MAX_TEXT}"):
        parse(text.replace(longest, longest + "a"))


def test_a_file_has_a_largest_number_of_notes() -> None:
    one = '[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\n'

    assert len(parse(one * MAX_NOTES).notes) == MAX_NOTES
    with pytest.raises(NoteError, match=f"more than {MAX_NOTES} notes"):
        parse(one * (MAX_NOTES + 1))


def test_a_release_since_is_a_release_or_a_candidate() -> None:
    text = '[[note]]\nkind = "fixed"\nnl = "a"\nen = "b"\nsince = "0.7.1"\n'

    assert parse(text).notes[0].since == Version(0, 7, 1)


# One note.


def test_a_note_reads_in_dutch_or_else_in_english() -> None:
    note = Note(Kind.NEW, "Nieuw.", "New.")

    assert note.text("nl") == "Nieuw."
    assert note.text("en") == "New."
    assert note.text("de") == "New."


def test_a_stamp_fills_what_the_note_does_not_say() -> None:
    stamp = Stamp(Version(0, 7, 0, 4), date(2026, 12, 20), 31)
    bare = Note(Kind.NEW, "a", "b")
    own = Note(Kind.NEW, "a", "b", 7, Version(0, 7, 0, 2), date(2026, 12, 1))

    assert bare.stamped(stamp) == Note(
        Kind.NEW, "a", "b", 31, Version(0, 7, 0, 4), date(2026, 12, 20)
    )
    assert own.stamped(stamp) == own
    assert bare.stamped(None) is bare
    assert bare.stamped(Stamp(Version(0, 7, 0, 4), date(2026, 12, 20))).pr is None


def test_a_stamp_goes_to_json_and_back() -> None:
    stamp = Stamp(Version(0, 7, 0, 4), date(2026, 12, 20), 31)

    assert stamp.plain() == {"version": "0.7.0-rc.4", "date": "2026-12-20", "pr": 31}
    assert Stamp.read(json.loads(json.dumps(stamp.plain()))) == stamp
    assert Stamp.read({"version": "0.7.0", "date": "2026-12-20"}) == Stamp(
        Version(0, 7, 0), date(2026, 12, 20)
    )


@pytest.mark.parametrize(
    "data",
    [
        None,
        "0.7.0",
        {},
        {"version": "main", "date": "2026-12-20"},
        {"version": "0.7.0", "date": "soon"},
        {"version": "0.7.0"},
        {"version": "0.7.0", "date": "2026-12-20", "pr": "31"},
        {"version": "0.7.0", "date": "2026-12-20", "pr": True},
    ],
)
def test_anything_else_is_no_stamp(data: object) -> None:
    assert Stamp.read(data) is None


# What a page shows.


def test_an_entry_groups_its_notes_in_the_order_of_the_kinds() -> None:
    fixed, new, also_fixed, upgrade = (
        _note(Kind.FIXED, pr=1),
        _note(Kind.NEW),
        _note(Kind.FIXED, pr=2),
        _note(Kind.UPGRADE),
    )

    groups = Entry(None, None, (fixed, new, also_fixed, upgrade)).groups

    assert groups == (
        (Kind.UPGRADE, (upgrade,)),
        (Kind.NEW, (new,)),
        (Kind.FIXED, (fixed, also_fixed)),
    )
    assert list(Kind) == [
        Kind.UPGRADE,
        Kind.NEW,
        Kind.IMPROVED,
        Kind.FIXED,
        Kind.SECURITY,
        Kind.KNOWN,
    ]


def test_the_page_is_newest_first_with_what_no_version_carries_on_top() -> None:
    waiting = _note()
    third = Note(Kind.NEW, "a", "b", None, Version(0, 7, 0, 3), date(2026, 12, 20))
    third_too = _note(Kind.FIXED, "0.7.0-rc.3")
    tenth = _note(Kind.NEW, "0.7.0-rc.10")
    old = Notes(Version(0, 5, 1), date(2026, 11, 7), (_note(),))
    older = Notes(Version(0, 5, 0), None, (_note(Kind.NEW),))
    fragment = Notes(None, None, (_note(),))

    found = entries([older, fragment, old], [third_too, waiting, tenth, third])

    assert [str(e.version) if e.version else None for e in found] == [
        None,
        "0.7.0-rc.10",
        "0.7.0-rc.3",
        "0.5.1",
        "0.5.0",
    ]
    assert found[0] == Entry(None, None, (waiting,))
    assert found[2] == Entry(Version(0, 7, 0, 3), date(2026, 12, 20), (third_too, third))
    assert found[1].day is None
    assert found[3] == Entry(Version(0, 5, 1), date(2026, 11, 7), old.notes)


def test_a_page_without_unreleased_notes_starts_at_the_newest_release() -> None:
    release = Notes(Version(0, 6, 0), date(2026, 11, 14), (_note(),))

    assert entries([release], []) == (Entry(Version(0, 6, 0), date(2026, 11, 14), release.notes),)
    assert entries([], []) == ()


# A folder of files.


def test_a_folder_is_its_releases_and_its_stamped_unreleased_notes() -> None:
    stamp = Stamp(Version(0, 7, 0, 5), date(2026, 12, 21), 40)

    found = library(
        {"0.6.0.toml": RELEASE},
        {"b-second.toml": FRAGMENT, "a-first.toml": FRAGMENT},
        {"a-first.toml": stamp},
    )

    assert [file.version for file in found.released] == [Version(0, 6, 0)]
    assert len(found.unreleased) == 4
    assert [note.since for note in found.unreleased] == [
        Version(0, 7, 0, 5),  # a-first, stamped
        Version(0, 7, 0, 3),  # a-first, said by the note itself
        None,  # b-second, no stamp
        Version(0, 7, 0, 3),
    ]
    assert found.unreleased[0].pr == 40
    assert [str(e.version) if e.version else None for e in found.entries] == [
        None,
        "0.7.0-rc.5",
        "0.7.0-rc.3",
        "0.6.0",
    ]
    assert [note.kind for note in found.of(Version(0, 7, 0, 3))] == [Kind.NEW, Kind.NEW]
    assert found.of(Version(0, 6, 0)) == found.released[0].notes
    assert found.of(Version(0, 9, 0)) == ()


def test_an_empty_folder_has_nothing_to_show() -> None:
    assert library({}, {}) == Library()
    assert Library().entries == ()


@pytest.mark.parametrize(
    ("released", "unreleased", "reason"),
    [
        ({"0.6.1.toml": RELEASE}, {}, "0.6.1.toml: a release file is named after"),
        ({"0.6.0.toml": FRAGMENT}, {}, "0.6.0.toml: a release file is named after"),
        ({"0.6.0.toml": "x = 1\n" + RELEASE}, {}, "0.6.0.toml: unknown key: x"),
        ({}, {"a.toml": RELEASE}, "a.toml: an unreleased file has no"),
        (
            {},
            {"a.toml": "released = 2026-11-14\n" + FRAGMENT},
            "a.toml: an unreleased file has no",
        ),
        ({}, {"A.toml": FRAGMENT}, "A.toml: name the file in lower case"),
        ({}, {"-a.toml": FRAGMENT}, "-a.toml: name the file"),
        ({}, {"a_b.toml": FRAGMENT}, "a_b.toml: name the file"),
        ({}, {"a.toml.bak": FRAGMENT}, "a.toml.bak: name the file"),
        ({}, {"a.toml": "kind = 1"}, "a.toml: unknown key: kind"),
    ],
)
def test_a_file_in_the_wrong_place_is_refused_by_name(
    released: dict[str, str], unreleased: dict[str, str], reason: str
) -> None:
    with pytest.raises(NoteError, match=re.escape(reason)):
        library(released, unreleased)


# What a release writes.


def test_a_release_file_reads_back_as_the_same_notes() -> None:
    notes = Notes(
        Version(0, 7, 0),
        date(2026, 12, 22),
        (
            Note(Kind.NEW, 'Met "aanhaling" en \\ teken.', "Plain.", 12, Version(0, 7, 0, 3)),
            Note(Kind.FIXED, "Zonder.", "Without.", None, None, date(2026, 12, 20)),
        ),
    )

    text = dump(notes)

    assert parse(text) == notes
    assert text.startswith('version = "0.7.0"\nreleased = 2026-12-22\n\n[[note]]\nkind = "new"\n')
    assert 'pr = 12\nsince = "0.7.0-rc.3"\n\n[[note]]' in text
    assert text.endswith('en = "Without."\ndate = 2026-12-20\n')


def test_a_file_without_a_version_is_written_without_one() -> None:
    notes = Notes(None, None, (Note(Kind.KNOWN, "a", "b"),))

    assert dump(notes) == '[[note]]\nkind = "known"\nnl = "a"\nen = "b"\n'
    assert parse(dump(notes)) == notes


def test_the_changelog_section_is_english_with_a_heading_per_kind() -> None:
    notes = [
        Note(Kind.FIXED, "nl", "A fault is gone.", 12),
        Note(Kind.UPGRADE, "nl", "Set the switch first."),
        Note(Kind.FIXED, "nl", "Another one."),
    ]

    assert changelog(notes) == (
        "### Before you update\n\n- Set the switch first.\n\n"
        "### Fixed\n\n- A fault is gone. (#12)\n- Another one."
    )
    assert changelog([]) == ""
    assert set(HEADINGS) == set(Kind)


def test_the_announcement_carries_every_note_as_data_and_as_english_lines() -> None:
    notes = [
        Note(
            Kind.FIXED, "Opgelost <b> & meer -->", "Fixed <b> & more -->", 12, Version(0, 7, 0, 3)
        ),
        Note(Kind.NEW, "Nieuw.", "New."),
    ]

    text = announcement(notes)

    first, _, rest = text.partition("\n")
    assert first.startswith(f"<!-- {FORMAT} ")
    assert first.endswith(" -->")
    packed = first.removeprefix(f"<!-- {FORMAT} ").removesuffix(" -->")
    assert "<" not in packed
    assert ">" not in packed
    assert "&" not in packed
    assert json.loads(packed) == {
        "notes": [
            {
                "kind": "fixed",
                "nl": "Opgelost <b> & meer -->",
                "en": "Fixed <b> & more -->",
                "pr": 12,
            },
            {"kind": "new", "nl": "Nieuw.", "en": "New.", "pr": None},
        ]
    }
    assert rest == "## Release notes\n\n- **New:** New.\n- **Fixed:** Fixed <b> & more --> (#12)\n"


def test_a_version_without_notes_announces_nothing() -> None:
    assert announcement([]) == ""


# Where a version's notes are on the public page.


def test_the_address_of_a_version_is_its_heading_on_the_page() -> None:
    page = "https://openplanner.nl/release-notes/"

    assert heading_address(page, Version(0, 7, 0, 86)) == f"{page}#v0.7.0-rc.86"
    assert heading_address(page + "#top", Version(0, 7, 0)) == f"{page}#v0.7.0"
    assert heading_address(page) == page
    assert heading_address(None, Version(0, 7, 0)) == ""
    assert heading_address("", Version(0, 7, 0)) == ""
    assert heading_address("") == ""
    # Only an https address is a page: the portal's bound, held here for a value from env.
    assert heading_address("javascript:alert(1)", Version(0, 7, 0)) == ""
    assert heading_address("http://intranet.example/notes/") == ""


def test_the_anchor_of_a_heading_has_one_home() -> None:
    assert heading_anchor(Version(0, 7, 0, 86)) == "v0.7.0-rc.86"
    assert heading_anchor(None) == "unreleased"
    assert Entry(Version(0, 7, 0), None, ()).anchor == "v0.7.0"


def test_an_announcement_too_long_for_github_leaves_the_data_out() -> None:
    notes = [Note(Kind.FIXED, "n" * 400, "e" * 400, number) for number in range(1, 101)]

    text = announcement(notes)

    assert text.startswith("## Release notes\n\n- **Fixed:** eee")
    assert "<!--" not in text
    # The reader's lines stop at their own limit too; the last line counts what is left out.
    shown = text.count("\n- **Fixed:**")
    assert 0 < shown < 100
    assert text.endswith(f"\n- and {100 - shown} more, in `docs/release-notes/`\n")
    assert len(text) < MAX_BLOCK
