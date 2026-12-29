"""Tests for scripts/attacks.py: the register, its overview and the weekly watch (ADR 0163)."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from scripts import attacks
from scripts.adr_issues import Issue
from tests.fakes.gh import FakeGh

TODAY = date(2027, 6, 1)
ATTACK = attacks.Attack(
    "scan", "outsider", "Look", "Scan", "Little", "Alert", ("pyproject.toml",), ("A1",)
)
TRIED = attacks.Attempt("scan", TODAY, "team", "held")


def register(**changes: Any) -> attacks.Register:
    norm = attacks.Norm("top10", "Top 10", "2025", TODAY, "Why", ("A1 One", "A2 Two"))
    whole = attacks.Register(
        actors={"outsider": "Outsider"},
        testers={"team": "Team"},
        lists=(norm,),
        attacks=(ATTACK,),
        excluded=(attacks.Excluded("top10", ("A2",), "No such thing"),),
        tried=(TRIED,),
    )
    return replace(whole, **changes)


def sources(folder: Path, versions: tuple[str, ...] = ("9.1", "20.2")) -> Path:
    index = {
        "collections": [
            {"name": "Enterprise ATT&CK", "versions": [{"version": v} for v in versions]}
        ]
    }
    (folder / "attack.json").write_text(json.dumps(index))
    (folder / "top10.html").write_text('<a href="2021/">x</a><a href="2025/">x</a>')
    (folder / "api.html").write_text('<a href="/editions/2019"><a href="/editions/2023">')
    return folder


def test_every_item_of_every_list_has_an_attack_or_a_reason() -> None:
    assert attacks.problems(attacks.load()) == []


def test_the_lists_are_whole() -> None:
    counts = {norm.id: len(norm.items) for norm in attacks.load().lists}

    assert counts == {
        "attack": 15,
        "top10": 10,
        "api": 10,
        "oat": 21,
        "agentic": 10,
        "linddun": 7,
    }


def test_the_overview_is_generated_from_the_register() -> None:
    written = (attacks.REGISTER.parent / "coverage.md").read_text()

    assert written == attacks.doc(attacks.load()), (
        "run: uv run python -m scripts.attacks doc > docs/attacks/coverage.md"
    )


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"excluded": ()}, "A2 Two (Top 10) has no attack"),
        ({"attacks": (replace(ATTACK, covers=("A1", "A2")),)}, "A2 is covered and said not to"),
        ({"attacks": (replace(ATTACK, covers=("A1", "A9")),)}, "A9 is in no list"),
        ({"attacks": (ATTACK, ATTACK)}, "scan is listed twice"),
        ({"attacks": (replace(ATTACK, actor="ghost"),)}, "no actor is called ghost"),
        ({"attacks": (replace(ATTACK, checks=()),)}, "no test holds it"),
        ({"attacks": (replace(ATTACK, checks=("gone.py",)),)}, "gone.py does not exist"),
        ({"tried": (replace(TRIED, attack="ghost"),)}, "names ghost, which is not listed"),
        ({"tried": (replace(TRIED, result="fine"),)}, "unknown tester or result"),
    ],
)
def test_what_is_wrong_in_the_register_is_named(changes: dict[str, Any], expected: str) -> None:
    assert any(expected in problem for problem in attacks.problems(register(**changes)))


def test_the_latest_published_editions_are_read(tmp_path: Path) -> None:
    now = attacks.published(sources(tmp_path))

    assert now == {"attack": "20.2", "top10": "2025", "api": "2023"}


@pytest.mark.parametrize(
    ("changes", "now", "expected"),
    [
        ({}, {"top10": "2025"}, []),
        ({}, {"top10": "2029"}, ["New edition"]),
        ({"tried": ()}, {}, ["Never tried"]),
        ({"tried": (replace(TRIED, date=date(2026, 1, 1)),)}, {}, ["Try again"]),
        (
            {"lists": (replace(register().lists[0], checked=date(2026, 6, 1)),)},
            {},
            ["Read again"],
        ),
    ],
)
def test_what_a_person_has_to_do_is_listed(
    changes: dict[str, Any], now: dict[str, str], expected: list[str]
) -> None:
    found = attacks.due(register(**changes), now, TODAY)

    assert len(found) == len(expected)
    assert all(words in line for words, line in zip(expected, found, strict=True))


def test_the_watch_keeps_one_issue(tmp_path: Path) -> None:
    gh = FakeGh(issues=[Issue(7, "Attack watch 2027-05-25", "OPEN", (attacks.LABEL,))])
    folder = str(sources(tmp_path, ("99.0",)))

    assert attacks.main(["watch", folder, "--today", "2027-06-01"], gh) == 0
    (edited,) = [call for call in gh.calls if call[:2] == ["issue", "edit"]]
    assert "99.0 is published" in " ".join(edited)


def test_a_source_that_cannot_be_read_compares_nothing(tmp_path: Path) -> None:
    gh = FakeGh()
    folder = sources(tmp_path)
    (folder / "api.html").write_text("moved")

    assert attacks.main(["watch", str(folder)], gh) == 2
    assert gh.calls == []


def test_an_assignment_names_the_attack_and_where_findings_go(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert attacks.main(["brief", "remove-witness"]) == 0
    text = capsys.readouterr().out
    assert "test_configuration_witness.py" in text
    assert "SECURITY.md" in text
    assert attacks.main(["brief", "ghost"]) == 2
    refused = capsys.readouterr().err
    assert "no attack is called ghost" in refused
    assert "compared" not in refused  # that is the watch's message


def test_doc_prints_the_overview(capsys: pytest.CaptureFixture[str]) -> None:
    assert attacks.main(["doc"]) == 0
    assert capsys.readouterr().out == attacks.doc(attacks.load())
