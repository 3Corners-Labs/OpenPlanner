"""The shape of ``CHANGELOG.md``: split into sections, the running one found."""

from datetime import date

import pytest

from app.domain.changelog import UNRELEASED, Section, heading, release, section_of, split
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


@pytest.mark.parametrize(
    ("running", "expected"),
    [
        ("0.6.0", "0.6.0"),
        ("0.5.1", "0.5.1"),
        ("0.6.0-rc.4", "0.6.0"),  # the release PR wrote the candidate's section
        ("0.7.0-rc.2", None),  # before that: what merged after the last release
    ],
)
def test_the_running_version_is_its_own_section(running: str, expected: str | None) -> None:
    found = section_of(split(TEXT)[1], Version.parse(running))

    assert found is not None
    assert (str(found.version) if found.version else None) == expected


@pytest.mark.parametrize("running", [None, Version(0, 4, 0), Version(0, 4, 0, 1)])
def test_a_build_without_a_version_or_an_unlisted_release_has_no_section(
    running: Version | None,
) -> None:
    assert section_of(split("## 0.6.0 (2026-11-14)\n")[1], running) is None


def test_a_candidate_has_no_section_while_the_unreleased_one_is_empty() -> None:
    sections = split(f"{UNRELEASED}\n\n## 0.6.0 (2026-11-14)\n")[1]

    assert section_of(sections, Version(0, 7, 0, 1)) is None


def test_release_turns_the_unreleased_section_into_the_release() -> None:
    text = (
        "# Changelog\n\n## Unreleased \n\n- New.\n\n"
        "```\n## Unreleased\n```\n\n## 0.6.0 (2026-11-14)\n"
    )

    released = release(text, "0.7.0", "2026-12-19")

    assert released.startswith("# Changelog\n\n## Unreleased\n\n## 0.7.0 (2026-12-19)\n\n- New.")
    assert released.count("## Unreleased") == 2  # the fresh one, and the line in the code block
    assert released.endswith("## 0.6.0 (2026-11-14)\n")
    assert section_of(split(released)[1], Version(0, 7, 0)) is not None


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
