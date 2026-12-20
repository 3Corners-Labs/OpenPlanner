"""The shape of ``CHANGELOG.md``: split into sections, the unreleased one released."""

from datetime import date

import pytest

from app.domain.changelog import UNRELEASED, Section, heading, release, split, with_notes
from app.domain.updates import Version

TEXT = """# Changelog

All notable changes are listed here.

## Unreleased

- Something new.

## 0.6.0 (2026-11-14)

### Features

- Reporting on use.

```text
## 9.9.9 (2026-01-01)
~~~
## 9.9.8
```

## Notes that name no release

- Kept in the section above.

## 0.5.1 (2026-11-07)

## 0.5.0 (not a date)

## v0.4.0 (2026-11-04)

## 0.1.0
"""


def _versions(sections: tuple[Section, ...]) -> list[str | None]:
    return [str(s.version) if s.version else None for s in sections]


def test_every_release_heading_opens_a_section_and_nothing_is_dropped() -> None:
    head, sections = split(TEXT)

    assert head == "# Changelog\n\nAll notable changes are listed here.\n\n"
    assert _versions(sections) == [None, "0.6.0", "0.5.1", "0.5.0", "0.1.0"]
    assert head + "".join(s.text for s in sections) == TEXT


def test_dates_are_read_when_valid() -> None:
    sections = split(TEXT)[1]

    assert [s.released for s in sections] == [
        None,
        date(2026, 11, 14),
        date(2026, 11, 7),
        None,
        None,
    ]


def test_a_code_block_and_another_heading_stay_in_the_section_above() -> None:
    feature = split(TEXT)[1][1]

    assert "## 9.9.9 (2026-01-01)" in feature.body
    assert "## 9.9.8" in feature.body  # a ~~~ line does not close a ``` block
    assert "Kept in the section above" in feature.body
    assert "## v0.4.0" in split(TEXT)[1][3].body  # a tag is not a release heading
    assert feature.body.startswith("### Features")


def test_the_body_is_empty_for_a_release_without_notes() -> None:
    assert split("## 0.5.1 (2026-11-07)\n\n")[1][0].body == ""
    assert split("")[1] == ()


def test_the_heading_is_what_split_reads() -> None:
    assert heading("1.2.3", "2026-12-19") == "## 1.2.3 (2026-12-19)"
    section = split(f"{UNRELEASED}\n\n{heading('1.2.3', '2026-12-19')}\n")[1][1]

    assert section.version == Version(1, 2, 3)
    assert section.released == date(2026, 12, 19)


def test_release_turns_the_unreleased_section_into_the_release() -> None:
    text = (
        "# Changelog\n\n## Unreleased \n\n- New.\n\n"
        "```\n## Unreleased\n```\n\n## 0.6.0 (2026-11-14)\n"
    )

    released = release(text, "0.7.0", "2026-12-19")

    assert released.startswith("# Changelog\n\n## Unreleased\n\n## 0.7.0 (2026-12-19)\n\n- New.")
    assert released.count("## Unreleased") == 2  # the fresh one, and the line in the code block
    assert released.endswith("## 0.6.0 (2026-11-14)\n")
    assert split(released)[1][1].version == Version(0, 7, 0)


def test_a_release_prepared_again_adds_to_its_section() -> None:
    """A second release PR for the same version: one section, the new lines at its end."""
    text = (
        "# Changelog\n\n## Unreleased\n\n### Fixed\n\n- Late.\n\n"
        "## 0.7.0 (2026-12-19)\n\n### New\n\n- First.\n\n## 0.6.0 (2026-11-14)\n\n- Old.\n"
    )

    released = release(text, "0.7.0", "2026-12-21")

    assert released == (
        "# Changelog\n\n## Unreleased\n\n"
        "## 0.7.0 (2026-12-21)\n\n### New\n\n- First.\n\n### Fixed\n\n- Late.\n\n"
        "## 0.6.0 (2026-11-14)\n\n- Old.\n"
    )
    assert [s.version for s in split(released)[1]] == [None, Version(0, 7, 0), Version(0, 6, 0)]


def test_release_needs_an_unreleased_section() -> None:
    with pytest.raises(ValueError, match="no `## Unreleased`"):
        release("# Changelog\n\n## 0.6.0 (2026-11-14)\n", "0.7.0", "2026-12-19")


@pytest.mark.parametrize(
    "fence",
    [
        "```\n```python\n## 9.9.9 (2026-01-01)\n```\n",  # an info string does not close
        "````\n```\n## 9.9.9 (2026-01-01)\n````\n",  # nor does a shorter fence
    ],
)
def test_a_block_closes_only_on_its_own_fence(fence: str) -> None:
    sections = split(f"## 0.6.0 (2026-11-14)\n\n{fence}\n## 0.5.1 (2026-11-07)\n")[1]

    assert _versions(sections) == ["0.6.0", "0.5.1"]
    assert "## 9.9.9" in sections[0].body


def test_a_changelog_with_crlf_line_ends_is_split_the_same() -> None:
    text = "## Unreleased\r\n\r\n## 0.6.0 (2026-11-14)\r\n\r\n- Reporting.\r\n"

    sections = split(text)[1]

    assert _versions(sections) == [None, "0.6.0"]
    assert sections[1].released == date(2026, 11, 14)


def test_the_notes_join_the_end_of_the_unreleased_section() -> None:
    text = "# Changelog\n\n## Unreleased\n\nBy hand.\n\n## 0.6.0 (2026-11-14)\n\n- Old.\n"

    noted = with_notes(text, "### New\n\n- A thing.")

    assert noted == (
        "# Changelog\n\n## Unreleased\n\nBy hand.\n\n### New\n\n- A thing.\n\n"
        "## 0.6.0 (2026-11-14)\n\n- Old.\n"
    )
    assert release(noted, "0.7.0", "2026-12-23").startswith(
        "# Changelog\n\n## Unreleased\n\n## 0.7.0 (2026-12-23)\n\n"
        "By hand.\n\n### New\n\n- A thing.\n\n## 0.6.0"
    )


def test_an_empty_unreleased_section_takes_the_notes_as_its_whole_body() -> None:
    noted = with_notes("## Unreleased\n\n## 0.6.0 (2026-11-14)\n", "### Fixed\n\n- A fault.")

    assert noted == "## Unreleased\n\n### Fixed\n\n- A fault.\n\n## 0.6.0 (2026-11-14)\n"


def test_without_notes_the_changelog_stays_as_it_is() -> None:
    assert with_notes("anything, even without sections", "") == "anything, even without sections"


def test_notes_need_an_unreleased_section() -> None:
    with pytest.raises(ValueError, match="no `## Unreleased`"):
        with_notes("## 0.6.0 (2026-11-14)\n", "### New\n\n- A thing.")
