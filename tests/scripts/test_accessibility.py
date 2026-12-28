"""Tests for scripts/accessibility.py: the register, its report and the weekly watch (ADR 0161)."""

import json
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from scripts import accessibility as a11y
from scripts.adr_issues import Issue
from tests.fakes.gh import FakeGh

TODAY = date(2027, 6, 1)
NORMS = {"wcag": "WCAG22", "wcag_edition": "1", "wcag_em": "1", "en_301_549": "4.1.1"}
ETSI = (
    '<A HREF="/301549/03.02.01_60/">x</A><A HREF="/301549/04.01.01_60/">x</A>'
    '<A HREF="/301549/05.00.00_20/">a draft</A>'
)


def _register(**changes: Any) -> a11y.Register:
    register = a11y.Register(
        norms=NORMS,
        law=a11y.Law(TODAY, "3.2.1", "Note."),
        surfaces={"booking": "Booking pages"},
        setups=("NVDA", "VoiceOver"),
        evidence={"axe": "pyproject.toml"},
        criteria=(a11y.Requirement("1.4.3", "Contrast", ("booking",), ("axe",), "Look?", "AA"),),
        clauses=(),
        examinations=(TODAY,),
        passes=(_pass(TODAY),),
    )
    return replace(register, **changes)


def _pass(day: date, *failed: str, setup: str = "NVDA") -> a11y.Pass:
    return a11y.Pass("booking", day, setup, "2026.4", failed)


GAP = a11y.Gap("booking", ("1.4.3",), "Faint.", "Fix.")


def _sources(folder: Path, etsi: str = ETSI, series: str = "WCAG22") -> Path:
    def links(name: str, link: str, href: str) -> None:
        (folder / name).write_text(json.dumps({"_links": {link: {"href": href}}}))

    api = "https://api.w3.org/specifications"
    links("series.json", "current-specification", f"{api}/{series}")
    links("wcag.json", "self", f"{api}/WCAG22/versions/20241212")
    links("wcag-em.json", "self", f"{api}/wcag-em-2/versions/20260723")
    (folder / "etsi.html").write_text(etsi)
    return folder


def test_the_register_is_sound() -> None:
    assert a11y.problems(a11y.load()) == []


def test_the_register_lists_every_a_and_aa_criterion_of_wcag_2_2_once() -> None:
    criteria = a11y.load().criteria

    assert len({c.id for c in criteria}) == len(criteria)
    assert Counter(c.level for c in criteria) == {"A": 31, "AA": 24}
    assert "4.1.1" not in {c.id for c in criteria}, "removed in WCAG 2.2"


def test_the_report_is_generated_from_the_register() -> None:
    written = (a11y.REGISTER.parent / "conformance.md").read_text()

    assert written == a11y.doc(a11y.load()), (
        "run: uv run python -m scripts.accessibility doc > docs/accessibility/conformance.md"
    )


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"evidence": {"axe": "gone.ts"}}, "evidence axe: gone.ts does not exist"),
        ({"evidence": {}}, "1.4.3: no evidence is called axe"),
        ({"gaps": (replace(GAP, criteria=("9.9.9",)),)}, "a gap names 9.9.9, which is not listed"),
        ({"gaps": (replace(GAP, surface="x"),)}, "a gap names the surface x, which is not listed"),
        (
            {"passes": (_pass(TODAY, "1.4.3"),)},
            "1.4.3 failed in the last pass of booking and has no gap",
        ),
    ],
)
def test_what_is_wrong_in_the_register_is_named(changes: dict[str, Any], expected: str) -> None:
    assert a11y.problems(_register(**changes)) == [expected]


def test_a_failure_with_a_gap_or_a_later_pass_is_followed() -> None:
    failed = _pass(date(2027, 1, 1), "1.4.3")

    assert a11y.problems(_register(passes=(failed,), gaps=(GAP,))) == []
    assert a11y.problems(_register(passes=(_pass(TODAY), failed))) == []


@pytest.mark.parametrize(
    ("changes", "state"),
    [
        ({}, "passed"),
        ({"passes": ()}, "not judged"),
        ({"gaps": (GAP,)}, "gap"),
        ({"passes": (_pass(TODAY, "1.4.3"),)}, "failed"),
        ({"passes": (replace(_pass(TODAY), not_applicable=("1.4.3",)),)}, "does not apply"),
    ],
)
def test_the_report_never_says_passed_without_a_person(changes: dict[str, Any], state: str) -> None:
    row = next(
        x for x in a11y.doc(_register(**changes)).splitlines() if x.startswith("| 1.4.3 | Con")
    )

    assert row.endswith(f"| {state} |")


def test_a_surface_that_nobody_tested_is_counted() -> None:
    both = a11y.Requirement("1.4.3", "Contrast", ("booking", "admin"), (), "Look?", "AA")
    report = a11y.doc(_register(surfaces={"booking": "B", "admin": "A"}, criteria=(both,)))

    assert "| judged on 1 of 2 |" in report


def test_a_pass_with_one_screen_reader_does_not_hide_what_another_found() -> None:
    older = _pass(date(2027, 5, 1), "1.4.3", setup="NVDA")
    register = _register(passes=(older, _pass(TODAY, setup="VoiceOver")))

    assert a11y.problems(register) == ["1.4.3 failed in the last pass of booking and has no gap"]
    assert "| Booking pages | 2027-05-01 | NVDA (2026.4) | 1.4.3 |" in a11y.doc(register)
    assert "| 1.4.3 | Contrast | AA | axe | Look? | failed |" in a11y.doc(register)


def test_the_latest_published_editions_are_read(tmp_path: Path) -> None:
    assert a11y.published(_sources(tmp_path)) == {
        "wcag": "WCAG22",
        "wcag_edition": "20241212",
        "wcag_em": "20260723",
        "en_301_549": "4.1.1",
    }


def test_nothing_is_due_when_everything_is_recent() -> None:
    assert a11y.due(_register(), NORMS, TODAY) == []


@pytest.mark.parametrize(
    ("changes", "now", "expected"),
    [
        ({}, {"wcag": "wcag-3.0"}, "**New edition.** WCAG, the current recommendation"),
        ({}, {"en_301_549": "4.2.1"}, "**New edition.** EN 301 549: 4.2.1"),
        ({"law": a11y.Law(date(2027, 1, 1), "", "")}, {}, "**The law.**"),
        ({"law": a11y.Law(date(2072, 5, 1), "", "")}, {}, "**The law.**"),
        ({"passes": ()}, {}, "**Never tested by a person.** Booking pages"),
        ({"passes": (_pass(date(2026, 5, 1)),)}, {}, "**Test again.** Booking pages"),
        ({"examinations": ()}, {}, "**No examination**"),
        ({"examinations": (date(2024, 5, 1),)}, {}, "**Examination too old.**"),
    ],
)
def test_what_a_person_has_to_do_is_listed(
    changes: dict[str, Any], now: dict[str, str], expected: str
) -> None:
    (finding,) = a11y.due(_register(**changes), NORMS | now, TODAY)

    assert finding.startswith(expected)


def test_the_watch_keeps_one_issue(tmp_path: Path) -> None:
    gh = FakeGh(issues=[Issue(7, "Accessibility watch 2027-05-25", "OPEN", (a11y.LABEL,))])
    summary = tmp_path / "summary.md"
    arguments = ["watch", str(_sources(tmp_path)), "--today", "2040-01-01"]

    assert a11y.main([*arguments, "--summary", str(summary)], gh) == 0

    (edit,) = [call for call in gh.calls if call[:2] == ["issue", "edit"]]
    assert edit[2] == "7"
    assert "**The law.**" in summary.read_text()


@pytest.mark.parametrize("sources", [{"etsi": "<html></html>"}, {"series": ""}])
def test_a_source_that_cannot_be_read_compares_nothing(
    tmp_path: Path, sources: dict[str, str]
) -> None:
    gh = FakeGh()

    assert a11y.main(["watch", str(_sources(tmp_path, **sources))], gh) == 2
    assert gh.calls == []


def test_doc_prints_the_report(capsys: pytest.CaptureFixture[str]) -> None:
    assert a11y.main(["doc"]) == 0
    assert capsys.readouterr().out == a11y.doc(a11y.load())


def test_a_setup_comes_from_the_list() -> None:
    register = _register(passes=(_pass(TODAY, setup="NVDA 2026.4 with Firefox"),))

    assert [p for p in a11y.problems(register) if "names the set-up NVDA 2026.4 with Firefox" in p]
