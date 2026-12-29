"""The register of attacks and the weekly look at whether it is still complete (ADR 0163).

``docs/attacks/register.toml`` lists who would attack OpenPlanner and how, what stops them and
how it is seen, and which items of the public lists each attack covers. Complete means: every
item of every list is covered by an attack, or a reason says why it does not apply.

- ``doc`` prints the overview made from it (``docs/attacks/coverage.md``; a test fails when the
  two differ).
- ``brief`` prints one attack as an assignment for a tester or a language model of any supplier.
  It holds nothing that is not in this public repository.
- ``watch`` compares the editions in the register with what MITRE and OWASP publish and lists
  what a person has to do again; it keeps one open issue (``scripts/report_issue.py``). Exit code
  2 when a source could not be read, so that a silent source never looks like "nothing changed".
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

from scripts.report_issue import IssueTracker, Runner, expired, keep_report, run_gh

ROOT = Path(__file__).resolve().parents[1]
REGISTER = ROOT / "docs" / "attacks" / "register.toml"

LIST_VALID = timedelta(days=183)
"""How long a person's reading of a list counts, half a year: not every list has an edition that
a machine can read. Fixed on purpose: it is our rhythm of work, not a rule of the product."""

TRIED_VALID = timedelta(days=365)
"""How long an attempt by hand counts, the yearly rhythm of the penetration test."""

RESULTS = ("held", "fixed")
PREFIX = "Attack watch"
LABEL = "attack-watch"
LABEL_DESCRIPTION = "Security: a new edition of a list, or an attack to try again (ADR 0163)"
CLOSED = "No new edition and no attack to try is due"

ASSIGNMENT = """\
# Assignment: {goal}

You test the open-source booking platform OpenPlanner on request of its maintainers. Read the
source code only, or use a test installation of your own with made-up data. Never test a running
installation of somebody else.

- Attacker: {actor}
- Way of working: {how}
- What should stop it: {stopped}
- How it should be seen: {seen}
- Tests that hold it:
{checks}
- Background: `docs/threat-model.md`, `docs/authorization.md`, `docs/dataflow.md`

Do not assume the text above is right. Find every other route to the same goal, also through the
machine API, a configuration document, a command on the host or a job. Look at the order of
steps, at what happens on an error, and at whether the signal can be held back.

For each finding give: file and line, the steps, what the attacker gains, a test that fails now,
the smallest fix at the source, and how sure you are (0 to 1). Say what you checked and found in
order. Leave out what you cannot show in the code.

Send findings privately, as `SECURITY.md` says. Never put them in a public issue.
"""
"""What ``brief`` prints: written for any tester and any supplier's model."""


@dataclass(frozen=True)
class Norm:
    """One public list of attacks or faults, with every item as ``<id> <name>``."""

    id: str
    name: str
    edition: str
    checked: date
    why: str
    items: tuple[str, ...]

    @property
    def ids(self) -> tuple[str, ...]:
        """The items' identifiers."""
        return tuple(item.split(" ", 1)[0] for item in self.items)


@dataclass(frozen=True)
class Attack:
    """One attack: who, what for, how, what stops it, how it is seen, and what it covers."""

    id: str
    actor: str
    goal: str
    how: str
    stopped: str
    seen: str
    checks: tuple[str, ...]
    covers: tuple[str, ...]


@dataclass(frozen=True)
class Excluded:
    """Items of a list that do not apply, with the reason."""

    list: str
    items: tuple[str, ...]
    why: str


@dataclass(frozen=True)
class Attempt:
    """One attack that somebody tried by hand."""

    attack: str
    date: date
    by: str
    result: str
    note: str = ""


@dataclass(frozen=True)
class Register:
    """The register, ``docs/attacks/register.toml``."""

    actors: Mapping[str, str]
    testers: Mapping[str, str]
    lists: tuple[Norm, ...]
    attacks: tuple[Attack, ...]
    excluded: tuple[Excluded, ...] = ()
    tried: tuple[Attempt, ...] = ()

    def last(self, attack: str) -> Attempt | None:
        """Return the latest attempt of ``attack``."""
        return max(
            (t for t in self.tried if t.attack == attack), key=lambda t: t.date, default=None
        )


def load(path: Path = REGISTER) -> Register:
    """Return the parsed register."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return Register(
        actors=raw["actors"],
        testers=raw["testers"],
        lists=tuple(Norm(**{**row, "items": tuple(row["items"])}) for row in raw["list"]),
        attacks=tuple(
            Attack(**{**row, "checks": tuple(row["checks"]), "covers": tuple(row["covers"])})
            for row in raw["attack"]
        ),
        excluded=tuple(
            Excluded(**{**row, "items": tuple(row["items"])})
            for row in raw.get("not_applicable", ())
        ),
        tried=tuple(Attempt(**row) for row in raw.get("tried", ())),
    )


def problems(register: Register, root: Path = ROOT) -> list[str]:
    """Return what is wrong in the register, one sentence each; empty when it is complete.

    Args:
        register: The register.
        root: Where the paths of the checks start.
    """
    known = [i for norm in register.lists for i in norm.ids]
    names = [a.id for a in register.attacks]
    found = [f"{i} is listed twice" for i in sorted({i for i in known if known.count(i) > 1})]
    found += [f"{n} is listed twice" for n in sorted({n for n in names if names.count(n) > 1})]
    covered = {i for a in register.attacks for i in a.covers}
    absent = {i for e in register.excluded for i in e.items}
    for norm in register.lists:
        found += [
            f"{item} ({norm.name}) has no attack and no reason why it does not apply"
            for item, i in zip(norm.items, norm.ids, strict=True)
            if i not in covered | absent
        ]
    found += [f"{i} is covered and said not to apply" for i in sorted(covered & absent)]
    found += [f"{i} is in no list" for i in sorted((covered | absent) - set(known))]
    for attack in register.attacks:
        if attack.actor not in register.actors:
            found.append(f"{attack.id}: no actor is called {attack.actor}")
        if not attack.checks:
            found.append(f"{attack.id}: no test holds it")
        found += [
            f"{attack.id}: {path} does not exist"
            for path in attack.checks
            if not (root / path).is_file()
        ]
    for attempt in register.tried:
        if attempt.attack not in names:
            found.append(f"an attempt names {attempt.attack}, which is not listed")
        if attempt.by not in register.testers or attempt.result not in RESULTS:
            found.append(f"the attempt of {attempt.attack} names an unknown tester or result")
    return found


def doc(register: Register) -> str:
    """Return the overview as Markdown: every attack, and every item of every list."""
    lines = [
        "# Attacks: what we count on, and what covers which list",
        "",
        "Generated from `register.toml` by `python -m scripts.attacks doc` (ADR 0163). Do not",
        "edit by hand. *Held by* names tests that fail when the measure goes; that shows the",
        "measure is there, not that nobody can get past it. *Tried* is an attempt by hand.",
        "",
        f"## The attacks ({len(register.attacks)})",
        "",
        "| Attack | Who | How | What stops it | How it is seen | Held by | Tried |",
        "|---|---|---|---|---|---|---|",
    ]
    for a in register.attacks:
        last = register.last(a.id)
        tried = f"{last.date}, {last.result}" if last else "never"
        checks = "<br>".join(f"`{path}`" for path in a.checks)
        lines.append(
            f"| **{a.goal}** (`{a.id}`) | {register.actors[a.actor]} | {a.how} | {a.stopped} "
            f"| {a.seen} | {checks} | {tried} |"
        )
    reasons = {i: e.why for e in register.excluded for i in e.items}
    for norm in register.lists:
        lines += [
            "",
            f"## {norm.name} ({norm.edition})",
            "",
            f"Why: {norm.why}. Last read on {norm.checked}.",
            "",
            "| Item | Covered by |",
            "|---|---|",
        ]
        for item, i in zip(norm.items, norm.ids, strict=True):
            covering = ", ".join(f"`{a.id}`" for a in register.attacks if i in a.covers)
            lines.append(f"| {item} | {covering or f'Does not apply: {reasons.get(i)}'} |")
    return "\n".join(lines) + "\n"


def brief(register: Register, attack_id: str) -> str:
    """Return one attack as an assignment for a tester or a language model.

    Raises:
        ValueError: No attack has this name.
    """
    attack = next((a for a in register.attacks if a.id == attack_id), None)
    if attack is None:
        raise ValueError(f"no attack is called {attack_id}")
    return ASSIGNMENT.format(
        goal=attack.goal.lower(),
        actor=register.actors[attack.actor],
        how=attack.how,
        stopped=attack.stopped,
        seen=attack.seen,
        checks="\n".join(f"  - `{path}`" for path in attack.checks),
    )


def published(sources: Path) -> dict[str, str]:
    """Return the editions MITRE and OWASP publish now, from the answers the workflow saved.

    Args:
        sources: The folder with ``attack.json`` (MITRE's index of its data), ``top10.html`` and
            ``api.html`` (the front pages of the two OWASP lists).

    Returns:
        The edition by the list's ``id``; a list that is not here is read by a person.

    Raises:
        ValueError: An answer does not hold what it should.
    """
    index = json.loads((sources / "attack.json").read_text(encoding="utf-8"))
    enterprise = [c for c in index["collections"] if c["name"] == "Enterprise ATT&CK"]
    if not enterprise:
        raise ValueError("attack.json has no Enterprise ATT&CK")
    versions = [str(v["version"]) for v in enterprise[0]["versions"]]

    def year(name: str, pattern: str) -> str:
        found: list[str] = re.findall(pattern, (sources / name).read_text(encoding="utf-8"))
        if not found:
            raise ValueError(f"{name} names no edition")
        return max(found)

    return {
        "attack": max(versions, key=lambda v: tuple(int(part) for part in v.split("."))),
        "top10": year("top10.html", r"\b(20\d\d)/"),
        "api": year("api.html", r"editions/(20\d\d)"),
    }


def due(register: Register, now: Mapping[str, str], today: date) -> list[str]:
    """Return what a person has to do, most important first; empty when nothing is due."""
    found = [
        f"**New edition.** {norm.name}: {now[norm.id]} is published, the register holds "
        f"{norm.edition}. Work through what changed (README, *A new edition*)."
        for norm in register.lists
        if norm.id in now and now[norm.id] != norm.edition
    ]
    found += [
        f"**Read again.** {norm.name}: last read on {norm.checked}."
        for norm in register.lists
        if expired(norm.checked, LIST_VALID, today)
    ]
    never = [a.id for a in register.attacks if register.last(a.id) is None]
    if never:
        found.append(
            f"**Never tried by hand** ({len(never)} of {len(register.attacks)}): "
            f"{', '.join(never)}. Start with the first one."
        )
    found += [
        f"**Try again.** {a.goal} (`{a.id}`): last tried on {last.date}."
        for a in register.attacks
        if (last := register.last(a.id)) and expired(last.date, TRIED_VALID, today)
    ]
    return found


def report(findings: Sequence[str], today: date) -> str:
    """Return the text of the issue: what is due, and how to do it."""
    lines = [f"Checked on {today} (ADR 0163, `docs/attacks/README.md`).", ""]
    lines += [f"- [ ] {finding}" for finding in findings]
    lines += [
        "",
        "`python -m scripts.attacks brief <attack>` prints the assignment. A weakness that is",
        "found goes to a private report (`SECURITY.md`), never into this issue.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, run: Runner = run_gh) -> int:
    """Run one subcommand and return the exit code (see the module docstring).

    Args:
        argv: The command line without the program name.
        run: Runs ``gh``; tests pass a fake.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doc", help="print the overview")
    one = commands.add_parser("brief", help="print one attack as an assignment")
    one.add_argument("attack")
    watch = commands.add_parser("watch", help="compare the editions and list what is due")
    watch.add_argument("sources", type=Path, help="the folder with the saved answers")
    watch.add_argument("--today", type=date.fromisoformat, default=None)
    watch.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    register = load()
    if args.command == "doc":
        sys.stdout.write(doc(register))
        return 0
    if args.command == "brief":
        try:
            sys.stdout.write(brief(register, args.attack))
        except ValueError as error:
            sys.stderr.write(f"{error}; docs/attacks/README.md lists the names\n")
            return 2
        return 0
    try:
        now = published(args.sources)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.stderr.write(f"stopped, nothing is compared or written: {error}\n")
        return 2
    today = args.today or datetime.now(UTC).date()
    findings = due(register, now, today)
    tracker = IssueTracker(run)
    found = tracker.open_issues(LABEL)
    text = report(findings, today)
    keep_report(
        tracker,
        found,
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
