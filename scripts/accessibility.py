"""The register of accessibility requirements and the weekly look at whether it holds (ADR 0161).

``docs/accessibility/criteria.toml`` lists every WCAG 2.2 A and AA criterion and the clauses of
EN 301 549 that apply to a web service with a video call: which automated check covers a part of
it, what only a person can judge, the passes people did and the gaps we know.

- ``doc`` prints the conformance report made from it (``docs/accessibility/conformance.md``; a
  test fails when the two differ).
- ``watch`` compares the editions in the register with what W3C and ETSI publish and lists what a
  person has to do again; it keeps one open issue (``scripts/report_issue.py``). Exit code 2 when
  a source could not be read, so that a silent source never looks like "nothing changed".
"""

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.report_issue import IssueTracker, Runner, keep_report, run_gh

ROOT = Path(__file__).resolve().parents[1]
REGISTER = ROOT / "docs" / "accessibility" / "criteria.toml"

PASS_VALID = timedelta(days=365)
"""How long a person's pass of a surface counts: a Dutch accessibility statement is brought up to
date every year. Fixed on purpose: it is the rhythm of a rule outside this project."""

EXAMINATION_VALID = timedelta(days=3 * 365)
"""How old an examination may be under an accessibility statement (three years)."""

LAW_VALID = timedelta(days=92)
"""How long a person's reading of the Official Journal counts: a quarter."""

PREFIX = "Accessibility watch"
LABEL = "accessibility-watch"
LABEL_DESCRIPTION = "Accessibility: a new edition, or a check by a person that is due (ADR 0161)"
CLOSED = "No new edition and no check by a person is due"

Register = dict[str, Any]
"""The parsed register."""


@dataclass(frozen=True)
class Requirement:
    """One WCAG criterion or EN 301 549 clause of the register."""

    id: str
    title: str
    level: str
    surfaces: tuple[str, ...]
    checks: tuple[str, ...]
    person: str


def load(path: Path = REGISTER) -> Register:
    """Return the parsed register."""
    return tomllib.loads(path.read_text(encoding="utf-8"))


def requirements(register: Register) -> list[Requirement]:
    """Return every requirement: the WCAG criteria (for every surface), then the clauses."""
    everywhere = tuple(register["surfaces"])
    return [
        Requirement(
            row["id"],
            row["title"],
            row.get("level", "EN"),
            tuple(row.get("surfaces", everywhere)),
            tuple(row["checks"]),
            row["person"],
        )
        for row in (*register["criterion"], *register["clause"])
    ]


def problems(register: Register, root: Path = ROOT) -> list[str]:
    """Return what is wrong inside the register: a name that means nothing, or a failure unfollowed.

    Args:
        register: The parsed register.
        root: Where the paths of the evidence start.

    Returns:
        One sentence per problem; empty when the register is sound.
    """
    known = {r.id for r in requirements(register)}
    surfaces = set(register["surfaces"])
    evidence = register["evidence"]
    found = [
        f"evidence {name}: {path} does not exist"
        for name, path in evidence.items()
        if not (root / path).is_file()
    ]
    for r in requirements(register):
        found += [f"{r.id}: no evidence is called {c}" for c in r.checks if c not in evidence]
        found += [f"{r.id}: no surface is called {s}" for s in r.surfaces if s not in surfaces]
    gaps = register.get("gap", [])
    for kind, rows in (("gap", gaps), ("pass", register.get("pass", []))):
        for row in rows:
            ids = {*row.get("criteria", ()), *row.get("failed", ()), *row.get("not_applicable", ())}
            found += [f"a {kind} names {i}, which is not listed" for i in sorted(ids - known)]
            if row["surface"] not in surfaces:
                found.append(f"a {kind} names the surface {row['surface']}, which is not listed")
    open_gaps = {(i, gap["surface"]) for gap in gaps for i in gap["criteria"]}
    for surface, last in last_passes(register).items():
        found += [
            f"{i} failed in the last pass of {surface} and has no gap"
            for i in last["failed"]
            if (i, surface) not in open_gaps
        ]
    return found


def last_passes(register: Register) -> dict[str, Register]:
    """Return the latest pass per surface; a surface nobody tested is absent."""
    latest: dict[str, Register] = {}
    for row in sorted(register.get("pass", []), key=lambda p: p["date"]):
        latest[row["surface"]] = row
    return latest


def doc(register: Register) -> str:
    """Return the conformance report as Markdown.

    It says "not judged" where no person looked: an automated check covers a part of a criterion
    and never shows that the criterion is met.
    """
    norms, law, passes = register["norms"], register["law"], last_passes(register)
    every = requirements(register)
    gaps = register.get("gap", [])
    lines = [
        "# Accessibility: where we stand",
        "",
        "Generated from `criteria.toml` by `python -m scripts.accessibility doc` (ADR 0161). Do",
        "not edit by hand. This is our own working record, not an accessibility statement and not",
        "an examination by an auditor.",
        "",
        f"Held against: {norms['wcag']} of {norms['wcag_edition']}, EN 301 549 "
        f"V{norms['en_301_549']}, WCAG-EM of {norms['wcag_em']}. The law points at EN 301 549 "
        f"V{law['en_301_549']} (read on {law['checked']}). {law['note']}",
        "",
        "## Tested by a person",
        "",
        "| Surface | Last pass | With | Did not pass |",
        "|---|---|---|---|",
    ]
    for key, name in register["surfaces"].items():
        row = passes.get(key)
        if row is None:
            lines.append(f"| {name} | never | | not judged |")
        else:
            failed = ", ".join(row["failed"]) or "–"
            lines.append(f"| {name} | {row['date']} | {row['setup']} | {failed} |")
    examinations = sorted(e["date"] for e in register.get("examination", []))
    last = examinations[-1] if examinations else "none yet"
    lines += ["", f"Last examination by an outside auditor: {last}.", ""]
    lines += ["## Known gaps", "", "| Requirement | Surface | What | Next |", "|---|---|---|---|"]
    lines += [
        f"| {', '.join(g['criteria'])} | {register['surfaces'][g['surface']]} | {g['what']} "
        f"| {g['next']} |"
        for g in gaps
    ]
    lines += [
        "",
        "## Every requirement",
        "",
        "*Checked in CI* covers a part of a requirement; *A person judges* is the rest. The state",
        "is that of the last passes by a person.",
    ]
    for heading, wanted in (
        ("WCAG 2.2, level A and AA", True),
        ("EN 301 549, beyond the web criteria", False),
    ):
        rows = [r for r in every if (r.level != "EN") is wanted]
        lines += ["", f"### {heading} ({len(rows)})", ""]
        lines += [
            "| | Requirement | Level | Checked in CI | A person judges | State |",
            "|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {r.id} | {r.title} | {r.level} | {', '.join(r.checks) or '–'} | {r.person} "
            f"| {_state(r, passes, gaps)} |"
            for r in rows
        ]
    lines += ["", "The names under *Checked in CI*:", ""]
    lines += [f"- {name}: `{path}`" for name, path in register["evidence"].items()]
    return "\n".join(lines) + "\n"


def _state(
    requirement: Requirement, passes: Mapping[str, Register], gaps: Sequence[Register]
) -> str:
    """Return the state of one requirement over its surfaces, the worst first."""
    if any(requirement.id in g["criteria"] for g in gaps):
        return "gap"
    if any(requirement.id in p["failed"] for p in passes.values()):
        return "failed"
    judged = [passes[s] for s in requirement.surfaces if s in passes]
    if len(judged) < len(requirement.surfaces):
        return f"judged on {len(judged)} of {len(requirement.surfaces)}" if judged else "not judged"
    if all(requirement.id in p.get("not_applicable", ()) for p in judged):
        return "does not apply"
    return "passed"


def published(sources: Path) -> dict[str, str]:
    """Return the editions that W3C and ETSI publish now, from the answers the workflow saved.

    Args:
        sources: The folder with ``series.json``, ``wcag.json``, ``wcag-em.json`` (W3C's API) and
            ``etsi.html`` (the folder of the standard's editions).

    Returns:
        The same keys as ``[norms]`` of the register.

    Raises:
        ValueError: An answer does not hold what it should.
    """

    def w3c(name: str, link: str, pattern: str) -> str:
        links = json.loads((sources / name).read_text(encoding="utf-8"))["_links"]
        if found := re.search(pattern, links[link]["href"]):
            return found.group(1)
        raise ValueError(f"{name} names no edition")

    listing = (sources / "etsi.html").read_text(encoding="utf-8")
    # A folder is <version>_<stage>; stage 60 is a published standard, the others are drafts.
    editions = {
        tuple(int(part) for part in found)
        for found in re.findall(r"/(\d\d)\.(\d\d)\.(\d\d)_60/", listing)
    }
    if not editions:
        raise ValueError("etsi.html lists no published edition")
    return {
        "wcag": w3c("series.json", "current-specification", r"/specifications/([\w.-]+)$"),
        "wcag_edition": w3c("wcag.json", "self", r"/versions/(\d{8})$"),
        "wcag_em": w3c("wcag-em.json", "self", r"/versions/(\d{8})$"),
        "en_301_549": ".".join(str(part) for part in max(editions)),
    }


def due(register: Register, now: Mapping[str, str], today: date) -> list[str]:
    """Return what a person has to do, most important first; empty when nothing is due.

    Args:
        register: The parsed register.
        now: The published editions (``published``).
        today: The day of the check.
    """
    names = {
        "wcag": "WCAG, the current recommendation",
        "wcag_edition": "WCAG, its latest publication",
        "wcag_em": "WCAG-EM",
        "en_301_549": "EN 301 549",
    }
    found = [
        f"**New edition.** {names[key]}: {now[key]} is published, the register is held against "
        f"{held}. Work through what changed (README, *A new edition*)."
        for key, held in register["norms"].items()
        if now[key] != held
    ]
    if today - register["law"]["checked"] > LAW_VALID:
        found.append(
            f"**The law.** Last read on {register['law']['checked']}: look whether the Official "
            "Journal cites a newer EN 301 549 and what the national rules ask."
        )
    passes = last_passes(register)
    for key, name in register["surfaces"].items():
        row = passes.get(key)
        if row is None:
            found.append(f"**Never tested by a person.** {name}.")
        elif today - row["date"] > PASS_VALID:
            found.append(f"**Test again.** {name}: the last pass is of {row['date']}.")
    examinations = [e["date"] for e in register.get("examination", [])]
    if not examinations:
        found.append("**No examination** by an outside auditor yet.")
    elif today - max(examinations) > EXAMINATION_VALID:
        found.append(f"**Examination too old.** The last one is of {max(examinations)}.")
    return found


def report(register: Register, findings: Sequence[str], today: date) -> str:
    """Return the text of the issue: what is due, and the gaps that are open."""
    lines = [f"Checked on {today} (ADR 0161, `docs/accessibility/README.md`).", ""]
    lines += [f"- [ ] {finding}" for finding in findings]
    if gaps := register.get("gap", []):
        lines += ["", "Known gaps:", ""]
        lines += [f"- {', '.join(g['criteria'])}: {g['what']}" for g in gaps]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, run: Runner = run_gh) -> int:
    """Run one subcommand and return the exit code (see the module docstring).

    Args:
        argv: The command line without the program name.
        run: Runs ``gh``; tests pass a fake.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doc", help="print the conformance report")
    watch = commands.add_parser("watch", help="compare the editions and list what is due")
    watch.add_argument("sources", type=Path, help="the folder with the saved answers")
    watch.add_argument("--summary", type=Path, help="also append the report to this file")
    watch.add_argument("--today", type=date.fromisoformat, default=None)
    watch.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    register = load()
    if args.command == "doc":
        sys.stdout.write(doc(register))
        return 0
    try:
        now = published(args.sources)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.stderr.write(f"a source could not be read, so nothing is compared: {error}\n")
        return 2
    today = args.today or datetime.now(UTC).date()
    findings = due(register, now, today)
    text = report(register, findings, today)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as summary:
            summary.write(text)
    tracker = IssueTracker(run)
    keep_report(
        tracker,
        tracker.open_issues(LABEL),
        PREFIX,
        LABEL,
        LABEL_DESCRIPTION,
        text,
        bool(findings),
        today,
        args.dry_run,
        CLOSED,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
