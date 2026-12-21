"""The minimum per critical module of the mutation run (ADR 0152)."""

import importlib.util
import json
import subprocess
import sys

import pytest

from scripts.check_mutation_score import FLOORS, outcomes, problems, score, table

LINES = [
    "    app.domain.purge.x_purge_booking__mutmut_1: killed",
    "    app.domain.purge.x_purge_booking__mutmut_2: survived",
    "    app.domain.tokens.x_derive_token__mutmut_1: timeout",
    "    app.domain.login_service.xǁLoginServiceǁcomplete_login__mutmut_5: no tests",
    "mutmut says something else",
]


def test_the_outcomes_are_counted_per_module() -> None:
    assert outcomes(LINES) == {
        "app.domain.purge": {"killed": 1, "survived": 1},
        "app.domain.tokens": {"timeout": 1},
        "app.domain.login_service": {"no tests": 1},
    }


def test_killed_and_timed_out_mutants_count_as_noticed() -> None:
    assert score({"killed": 7, "timeout": 1, "survived": 2}) == 80.0


def test_a_mutant_without_a_test_counts_as_survived() -> None:
    assert score({"killed": 1, "no tests": 1}) == 50.0


def test_skipped_mutants_are_not_judged() -> None:
    assert score({"killed": 4, "skipped": 5}) == 100.0


def test_no_judged_mutant_gives_no_score() -> None:
    assert score({"skipped": 3}) is None


def test_one_weak_module_fails_however_strong_the_others_are() -> None:
    results = {"strong": {"killed": 1000}, "weak": {"killed": 89, "survived": 11}}

    assert problems(results, ["strong", "weak"], 90) == ["weak: 89.0% is under the minimum of 90%"]


def test_the_minimum_itself_is_enough() -> None:
    assert problems({"exact": {"killed": 9, "survived": 1}}, ["exact"], 90) == []


def test_a_listed_module_without_mutants_fails() -> None:
    assert problems({}, ["renamed"], 90) == [
        "renamed: no mutants in this run (renamed or left out?)"
    ]


def test_a_module_that_was_not_judged_whole_fails() -> None:
    results = {"half": {"killed": 99, "not checked": 1}}

    assert problems(results, ["half"], 90) == ["half: 1 mutants were not judged"]


def test_the_table_shows_the_weakest_module_first() -> None:
    results = {"strong": {"killed": 2}, "weak": {"killed": 1, "survived": 1}}

    assert table(results, ["strong", "weak"]).splitlines()[2:] == [
        "| `weak` | 50.0% | 2 | 1 |",
        "| `strong` | 100.0% | 2 | 0 |",
    ]


def test_every_listed_module_exists_and_says_why_it_is_listed() -> None:
    floors = json.loads(FLOORS.read_text(encoding="utf-8"))

    missing = [name for name in floors["modules"] if importlib.util.find_spec(name) is None]

    assert missing == []
    assert all(floors["modules"].values())


@pytest.mark.parametrize(
    ("option", "code"),
    [([], 1), (["--overview"], 0)],
    ids=["the minimum fails the run", "the overview only reports"],
)
def test_only_the_minimum_fails_a_run(option: list[str], code: int) -> None:
    done = subprocess.run(  # noqa: S603 - our own script
        [sys.executable, "scripts/check_mutation_score.py", *option],
        input="\n".join(LINES),
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == code
    assert "app.domain.purge" in done.stdout


def test_an_overview_of_a_run_that_judged_nothing_fails() -> None:
    done = subprocess.run(
        [sys.executable, "scripts/check_mutation_score.py", "--overview"],
        input="",
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 1
