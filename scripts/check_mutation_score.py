"""Judge a mutation run per module (ADR 0152).

mutmut changes the code in small ways and runs the tests: a change no test notices is a gap in
the tests. One average over all of ``app/domain`` hides such gaps, because a weak module that
guards rights disappears behind strong ones that guard nothing. So the modules where a silent
mistake hurts most each have to reach a minimum of their own; the list, with the reason of every
module, is ``scripts/mutation_floors.json``.

Score of a module = (killed + timeout) / (mutants - skipped). A mutant without a covering test
counts as survived. A listed module fails too when the run has no mutant of it or did not judge
every one: a rename must not switch its check off.

    python scripts/check_mutation_score.py --patterns   # the mutants to run: `mutmut run $(...)`
    mutmut results --all true | python scripts/check_mutation_score.py [--overview]

Without an option: judge the listed modules and exit 1 when one is under the minimum. With
``--overview``: report every module of a full run, weakest first, and exit 1 only when the run
judged nothing. Standard library only.
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path

FLOORS = Path(__file__).with_name("mutation_floors.json")
NOTICED = ("killed", "timeout")
UNJUDGED = ("not checked", "check was interrupted by user")
RESULT = re.compile(r"^\s*(?P<module>[\w.]+)\.(?:x_|xǁ)\S*: (?P<outcome>.+?)\s*$")
"""One line of ``mutmut results``: ``app.domain.purge.x_purge_booking__mutmut_12: survived``."""


def outcomes(lines: Iterable[str]) -> dict[str, Counter[str]]:
    """Count the outcomes of the mutants per module; other lines are ignored."""
    counted: dict[str, Counter[str]] = {}
    for line in lines:
        if match := RESULT.match(line):
            counted.setdefault(match["module"], Counter())[match["outcome"]] += 1
    return counted


def score(counts: Mapping[str, int]) -> float | None:
    """Return the share of judged mutants a test noticed, in percent; ``None`` without any."""
    judged = sum(counts.values()) - counts.get("skipped", 0)
    if judged <= 0:
        return None
    return 100.0 * sum(counts.get(outcome, 0) for outcome in NOTICED) / judged


def problems(
    results: Mapping[str, Mapping[str, int]], modules: Iterable[str], minimum: float
) -> list[str]:
    """Return one line per listed module that misses the minimum or was not judged whole."""
    found = []
    for module in modules:
        counts = results.get(module, {})
        reached = score(counts)
        open_mutants = sum(counts.get(outcome, 0) for outcome in UNJUDGED)
        if reached is None:
            found.append(f"{module}: no mutants in this run (renamed or left out?)")
        elif open_mutants:
            found.append(f"{module}: {open_mutants} mutants were not judged")
        elif reached < minimum:
            found.append(f"{module}: {reached:.1f}% is under the minimum of {minimum:.0f}%")
    return found


def table(results: Mapping[str, Mapping[str, int]], modules: Iterable[str]) -> str:
    """Return the scores of ``modules`` as a Markdown table, weakest first."""
    rows = []
    for module in modules:
        counts = results.get(module, {})
        reached = score(counts)
        if reached is not None:
            missed = sum(counts.values()) - counts.get("skipped", 0)
            missed -= sum(counts.get(outcome, 0) for outcome in NOTICED)
            rows.append((reached, module, sum(counts.values()), missed))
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
    results = outcomes(sys.stdin)
    if args.overview:
        judged = {
            module: counts
            for module, counts in results.items()
            if not any(counts.get(outcome, 0) for outcome in UNJUDGED)
        }
        print(table(judged, judged))
        return 0 if judged else 1
    print(table(results, listed))
    found = problems(results, listed, floors["minimum_percent"])
    for problem in found:
        print(f"::error::mutation: {problem}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
