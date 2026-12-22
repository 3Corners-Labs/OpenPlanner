"""The minimum per critical module of the mutation run (ADR 0152)."""

import importlib.util
import json
import subprocess
import sys
from collections import Counter

import pytest

from scripts.check_mutation_score import (
    FLOORS,
    ModuleResult,
    Outcome,
    UnknownOutcomeError,
    outcomes,
    problems,
    table,
)

LINES = [
    "    app.domain.purge.x_purge_booking__mutmut_1: killed",
    "    app.domain.purge.x_purge_booking__mutmut_2: survived",
    "    app.domain.tokens.x_derive_token__mutmut_1: timeout",
    "    app.domain.login_service.xǁLoginServiceǁcomplete_login__mutmut_5: no tests",
    "mutmut says something else",
]


def result(**counts: int) -> ModuleResult:
    """Return a module's result from outcome names written with underscores."""
    return ModuleResult(Counter({Outcome(name.replace("_", " ")): n for name, n in counts.items()}))


def test_the_outcomes_are_counted_per_module() -> None:
    assert outcomes(LINES) == {
        "app.domain.purge": result(killed=1, survived=1),
        "app.domain.tokens": result(timeout=1),
        "app.domain.login_service": result(no_tests=1),
    }


def test_an_outcome_this_script_does_not_know_stops_the_count() -> None:
    """A new version of mutmut must not turn a failure into a pass unnoticed."""
    with pytest.raises(UnknownOutcomeError, match="vanished"):
        outcomes(["    app.domain.purge.x_purge_booking__mutmut_1: vanished"])


def test_killed_timed_out_crashed_and_type_checked_mutants_count_as_noticed() -> None:
    assert result(killed=5, timeout=1, segfault=1, caught_by_type_check=1, survived=2).score == 80.0


def test_a_mutant_without_a_test_counts_as_survived() -> None:
    assert result(killed=1, no_tests=1).score == 50.0


def test_skipped_mutants_are_not_judged() -> None:
    assert result(killed=4, skipped=5).score == 100.0


def test_no_judged_mutant_gives_no_score() -> None:
    assert result(skipped=3).score is None


def test_one_weak_module_fails_however_strong_the_others_are() -> None:
    results = {"strong": result(killed=1000), "weak": result(killed=89, survived=11)}

    assert problems(results, ["strong", "weak"], 90) == ["weak: 89.0% is under the minimum of 90%"]


def test_the_minimum_itself_is_enough() -> None:
    assert problems({"exact": result(killed=9, survived=1)}, ["exact"], 90) == []


def test_a_listed_module_without_mutants_fails() -> None:
    assert problems({}, ["renamed"], 90) == [
        "renamed: no mutants in this run (renamed or left out?)"
    ]


def test_a_module_that_was_not_judged_whole_fails() -> None:
    results = {"half": result(killed=99, not_checked=1)}

    assert problems(results, ["half"], 90) == ["half: 1 mutants were not judged"]


def test_the_table_shows_the_weakest_module_first() -> None:
    results = {"strong": result(killed=2), "weak": result(killed=1, survived=1)}

    assert table(results, ["strong", "weak"]).splitlines()[2:] == [
        "| `weak` | 50.0% | 2 | 1 |",
        "| `strong` | 100.0% | 2 | 0 |",
    ]


def test_every_listed_module_exists_and_says_why_it_is_listed() -> None:
    floors = json.loads(FLOORS.read_text(encoding="utf-8"))

    missing = [name for name in floors["modules"] if importlib.util.find_spec(name) is None]

    assert missing == []
    assert all(floors["modules"].values())


def run(lines: list[str], *option: str) -> subprocess.CompletedProcess[str]:
    """Run the script as make does, with ``lines`` on its standard input."""
    return subprocess.run(  # noqa: S603 - our own script
        [sys.executable, "scripts/check_mutation_score.py", *option],
        input="\n".join(lines),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("lines", "option", "code", "says"),
    [
        (LINES, [], 1, "app.domain.purge"),
        (LINES, ["--overview"], 0, "app.domain.purge"),
        ([], ["--overview"], 1, "| Module |"),
        (["    app.domain.purge.x_a__mutmut_1: vanished"], [], 1, "unknown outcome vanished"),
        (
            [
                "    app.domain.purge.x_a__mutmut_1: killed",
                "    app.domain.tokens.x_b__mutmut_1: not checked",
            ],
            ["--overview"],
            0,
            "app.domain.tokens: 1 mutants not judged",
        ),
    ],
    ids=[
        "the minimum fails the run",
        "the overview only reports",
        "an overview that judged nothing fails",
        "an unknown outcome fails the run",
        "the overview names what it could not judge",
    ],
)
def test_the_exit_code_and_what_the_run_says(
    lines: list[str], option: list[str], code: int, says: str
) -> None:
    done = run(lines, *option)

    assert done.returncode == code
    assert says in done.stdout
