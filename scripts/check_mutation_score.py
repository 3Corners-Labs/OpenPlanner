"""Judge a mutation run per module (ADR 0152).

mutmut changes the code in small ways and runs the tests: a change no test notices is a gap in
the tests. One average over all of ``app/domain`` hides such gaps, because a weak module that
guards rights disappears behind strong ones that guard nothing. So the modules where a silent
mistake hurts most each have to reach a minimum of their own; the list, with the reason of every
module, is ``scripts/mutation_floors.json``.

Score of a module = noticed / (mutants - skipped), where a mutant is noticed when a test failed,
timed out or crashed on it, or the type check refused it. A mutant without a covering test counts
as survived. A listed module fails too when the run has no mutant of it or did not judge every
one: a rename must not switch its check off. An outcome this script does not know (a new version
of mutmut) fails the run instead of being counted as anything.

    python scripts/check_mutation_score.py --patterns   # the mutants to run: `mutmut run $(...)`
    mutmut results --all true | python scripts/check_mutation_score.py [--overview]

Without an option: judge the listed modules and exit 1 when one is under the minimum. With
``--overview``: report every module of a full run, weakest first, name the ones it could not
judge, and exit 1 only when the run judged nothing. Standard library only.
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

FLOORS = Path(__file__).with_name("mutation_floors.json")
RESULT = re.compile(r"^\s*(?P<module>[\w.]+)\.(?:x_|xǁ)\S*: (?P<outcome>.+?)\s*$")
"""One line of ``mutmut results``: ``app.domain.purge.x_purge_booking__mutmut_12: survived``."""


class Outcome(StrEnum):
    """What mutmut 3 says of one mutant (``mutmut.stats.status_by_exit_code``)."""

    KILLED = "killed"
    TIMEOUT = "timeout"
    SEGFAULT = "segfault"
    CAUGHT_BY_TYPE_CHECK = "caught by type check"
    SURVIVED = "survived"
    NO_TESTS = "no tests"
    SUSPICIOUS = "suspicious"
    SKIPPED = "skipped"
    NOT_CHECKED = "not checked"
    INTERRUPTED = "check was interrupted by user"


NOTICED = frozenset(
    {Outcome.KILLED, Outcome.TIMEOUT, Outcome.SEGFAULT, Outcome.CAUGHT_BY_TYPE_CHECK}
)
UNJUDGED = frozenset({Outcome.NOT_CHECKED, Outcome.INTERRUPTED})


class UnknownOutcomeError(ValueError):
    """mutmut printed an outcome this script does not know."""


@dataclass
class ModuleResult:
    """The outcomes of one module's mutants."""

    counts: Counter[Outcome] = field(default_factory=Counter)

    @property
    def total(self) -> int:
        """All mutants of the module."""
        return sum(self.counts.values())

    @property
    def judged(self) -> int:
        """The mutants that count: all but the skipped ones."""
        return self.total - self.counts[Outcome.SKIPPED]

    @property
    def noticed(self) -> int:
        """The mutants a test (or the type check) noticed."""
        return sum(self.counts[outcome] for outcome in NOTICED)

    @property
    def unjudged(self) -> int:
        """The mutants the run did not get to."""
        return sum(self.counts[outcome] for outcome in UNJUDGED)

    @property
    def score(self) -> float | None:
        """The share of judged mutants that was noticed, in percent; ``None`` without any."""
        return 100.0 * self.noticed / self.judged if self.judged > 0 else None


def outcomes(lines: Iterable[str]) -> dict[str, ModuleResult]:
    """Count the outcomes of the mutants per module; lines that name no mutant are ignored.

    Raises:
        UnknownOutcomeError: a mutant's outcome is not one of ``Outcome``.
    """
    results: dict[str, ModuleResult] = {}
    for line in lines:
        if match := RESULT.match(line):
            try:
                outcome = Outcome(match["outcome"])
            except ValueError:
                raise UnknownOutcomeError(match["outcome"]) from None
            results.setdefault(match["module"], ModuleResult()).counts[outcome] += 1
    return results


def problems(
    results: Mapping[str, ModuleResult], modules: Iterable[str], minimum: float
) -> list[str]:
    """Return one line per listed module that misses the minimum or was not judged whole."""
    found = []
    for module in modules:
        result = results.get(module, ModuleResult())
        if result.score is None:
            found.append(f"{module}: no mutants in this run (renamed or left out?)")
        elif result.unjudged:
            found.append(f"{module}: {result.unjudged} mutants were not judged")
        elif result.score < minimum:
            found.append(f"{module}: {result.score:.1f}% is under the minimum of {minimum:.0f}%")
    return found


def table(results: Mapping[str, ModuleResult], modules: Iterable[str]) -> str:
    """Return the scores of ``modules`` as a Markdown table, weakest first."""
    rows = []
    for module in modules:
        result = results.get(module, ModuleResult())
        if result.score is not None:
            rows.append((result.score, module, result.total, result.judged - result.noticed))
    lines = ["| Module | Score | Mutants | Not noticed |", "|---|---|---|---|"]
    lines += [
        f"| `{name}` | {part:.1f}% | {total} | {miss} |" for part, name, total, miss in sorted(rows)
    ]
    return "\n".join(lines)


def main() -> int:
    """Read the arguments and the results, print the scores and return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--patterns", action="store_true", help="print the mutants to run")
    choice.add_argument("--overview", action="store_true", help="report every module, no minimum")
    args = parser.parse_args()

    floors = json.loads(FLOORS.read_text(encoding="utf-8"))
    listed = list(floors["modules"])
    if args.patterns:
        print("\n".join(f"{module}.*" for module in listed))
        return 0
    try:
        results = outcomes(sys.stdin)
    except UnknownOutcomeError as unknown:
        print(
            f"::error::mutation: unknown outcome {unknown}: update scripts/check_mutation_score.py"
        )
        return 1
    if args.overview:
        judged = {module: result for module, result in results.items() if not result.unjudged}
        print(table(judged, judged))
        for module in sorted(results.keys() - judged.keys()):
            print(f"::warning::mutation: {module}: {results[module].unjudged} mutants not judged")
        return 0 if judged else 1
    print(table(results, listed))
    found = problems(results, listed, floors["minimum_percent"])
    for problem in found:
        print(f"::error::mutation: {problem}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
