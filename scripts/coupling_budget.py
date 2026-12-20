"""Keep the most coupled symbols of ``app/`` from growing unnoticed (ADR 0127 step 3).

The Graphify review of every pull request lists the symbols that many others depend on
(``Settings``, ``Transaction``) or that depend on many others (``create_app``, ``run_worker``). It
is advisory, and the service describes an older commit than the one under review. This script holds
the same idea where CI can fail on it: a small list of symbols, each with a ceiling, measured on
the checked-out code with the standard library.

Two measures, each deliberately simple, of every public top-level function and class of
``app/`` (a name that does not start with ``_``):

- ``afferent``: how many files of ``app/`` other than the defining one import the symbol from
  its module, or import the module and read the symbol from it. A bare name would match every
  attribute of the same name (``status``, ``key``), so only imports count. This counts files,
  not call sites, so a file that uses the symbol twenty times counts once. A name imported
  through a package that re-exports it is not counted for the defining module, and scopes are
  not followed: a local name equal to an imported module's name reads as that module.
- ``efferent``: how many different names the symbol's own body calls.

The numbers differ from Graphify's (which counts functions and resolves calls); what matters is
the direction. A ceiling is raised by editing ``scripts/coupling_budget.json`` in the same pull
request, with a ``reason``, so the growth is a decision a reviewer sees. A measure far under its
ceiling is reported so the ceiling can be lowered; that never fails the run.

The budget reads the measures of its listed symbols; the release pull request lists the highest
of all of them (ADR 0127 step 4, :func:`hotspots`).

    python3 -m scripts.coupling_budget [--root PATH]

Exit 1 when a measure is over its ceiling or a listed symbol cannot be found. Standard library
only.
"""

import argparse
import ast
import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

BUDGET_FILE = Path(__file__).with_name("coupling_budget.json")
SLACK = 0.10
Kind = Literal["afferent", "efferent"]
"""Which way a symbol is measured."""

KINDS: tuple[Kind, ...] = ("afferent", "efferent")

MeasureKey = tuple[Kind, str, str]
"""``(kind, path, symbol)``, ``path`` relative to the root (``app/config.py``)."""

Measures = dict[MeasureKey, int]
"""Each symbol's measure to its value."""


@dataclass(frozen=True)
class Entry:
    """One symbol of the budget: where it is, what is measured and the ceiling."""

    symbol: str
    path: str
    kind: Kind
    ceiling: int
    reason: str


@dataclass(frozen=True)
class Hotspot:
    """One symbol's measure: which symbol, in which file, which measure and its value."""

    symbol: str
    path: str
    kind: Kind
    value: int


def load(path: Path = BUDGET_FILE) -> list[Entry]:
    """Read the budget file.

    Args:
        path: The JSON file listing the entries.

    Returns:
        The entries, in file order.

    Raises:
        ValueError: An entry has an unknown kind, a non-positive ceiling or no reason.
    """
    entries = []
    for raw in json.loads(path.read_text(encoding="utf-8"))["symbols"]:
        entry = Entry(raw["symbol"], raw["path"], raw["kind"], int(raw["ceiling"]), raw["reason"])
        if entry.kind not in KINDS or entry.ceiling < 1 or not entry.reason.strip():
            raise ValueError(f"bad budget entry for {entry.symbol}")
        entries.append(entry)
    return entries


def _module(path: str) -> str:
    """Return the dotted module name of a file path such as ``app/domain/ports.py``."""
    return path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _absolute(module: str, node: ast.ImportFrom, is_package: bool) -> str | None:
    """Return the module an ``ImportFrom`` names, resolving a relative one from ``module``.

    ``module`` is the importing file's own module; for a package's ``__init__`` it is the
    package, which is where a relative import starts from.
    """
    if not node.level:
        return node.module
    parts = module.split(".")
    base = parts if is_package else parts[:-1]
    if node.level - 1:
        base = base[: -(node.level - 1)]
    return ".".join([*base, node.module] if node.module else base) or None


def _dotted(node: ast.expr) -> str | None:
    """Return ``a.b.c`` for a chain of names and attributes, ``None`` for anything else."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return f"{head}.{node.attr}" if head else None
    return None


def _reached(
    tree: ast.AST, path: str, defined: Mapping[str, Mapping[str, str]]
) -> set[tuple[str, str]]:
    """Return the ``(module, name)`` symbols of ``defined`` that a file's imports reach.

    ``from app.config import Settings`` (or a relative ``from .config import Settings``) reaches
    ``Settings`` directly. ``from app.domain import errors`` or ``import app.domain.errors``
    reaches a symbol of that module only where the file reads it from that module
    (``errors.DomainError``, ``app.domain.errors.DomainError``); an attribute of another object
    with the same name does not count.
    """
    own = _module(path)
    package = path.endswith("/__init__.py")
    reached: set[tuple[str, str]] = set()
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _absolute(own, node, package)
            if module is None:
                continue
            for alias in node.names:
                if alias.name in defined.get(module, {}):
                    reached.add((module, alias.name))
                bound[alias.asname or alias.name] = f"{module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    bound[alias.asname] = alias.name
                else:
                    bound.setdefault(alias.name.split(".")[0], alias.name.split(".")[0])
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        chain = _dotted(node.value)
        if chain is None:
            continue
        head, _, rest = chain.partition(".")
        if head not in bound:
            continue
        module = ".".join(filter(None, (bound[head], rest)))
        if node.attr in defined.get(module, {}):
            reached.add((module, node.attr))
    return reached


def _called(node: ast.AST) -> int:
    """Count the different names that the calls inside a tree call."""
    called: set[str] = set()
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call):
            func = inner.func
            called.add(func.id if isinstance(func, ast.Name) else getattr(func, "attr", ""))
    called.discard("")
    return len(called)


def measures(root: Path) -> Measures:
    """Measure every public top-level function and class of ``app/`` both ways.

    Each file is parsed once and its imports resolved once, so the whole of ``app/`` is
    measured in a few seconds.

    Args:
        root: The repository root, or any directory holding an ``app/`` tree.

    Returns:
        Both measures of every symbol; empty when there is no ``app/``.
    """
    trees = {
        file.relative_to(root).as_posix(): ast.parse(file.read_text(encoding="utf-8"))
        for file in sorted((root / "app").rglob("*.py"))
    }
    symbols = [
        (path, node)
        for path, tree in trees.items()
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        and not node.name.startswith("_")
    ]
    defined: dict[str, dict[str, str]] = {}
    for path, node in symbols:
        defined.setdefault(_module(path), {})[node.name] = path
    users: dict[tuple[str, str], int] = {}
    for path, tree in trees.items():
        for module, name in _reached(tree, path, defined):
            if defined[module][name] != path:
                users[module, name] = users.get((module, name), 0) + 1
    found: Measures = {}
    for path, node in symbols:
        found["afferent", path, node.name] = users.get((_module(path), node.name), 0)
        found["efferent", path, node.name] = _called(node)
    return found


def hotspots(found: Mapping[MeasureKey, int], top: int = 10) -> dict[Kind, list[Hotspot]]:
    """Return the ``top`` symbols of each measure, highest first.

    Args:
        found: The result of :func:`measures`.
        top: How many symbols per measure.

    Returns:
        ``afferent`` and ``efferent`` to their list; ties are ordered by file and name so the
        list is the same on every run.
    """
    ranked: dict[Kind, list[Hotspot]] = {}
    for kind in KINDS:
        rows = [Hotspot(s, p, k, v) for (k, p, s), v in found.items() if k == kind]
        rows.sort(key=lambda row: (-row.value, row.path, row.symbol))
        ranked[kind] = rows[:top]
    return ranked


def report(root: Path, entries: list[Entry]) -> tuple[list[str], list[str]]:
    """Measure every entry and sort the result into failures and hints.

    Args:
        root: The repository root.
        entries: The budget.

    Returns:
        The failures (over a ceiling, or a symbol not found, so a renamed or deleted symbol
        fails instead of measuring as zero) and the hints (a ceiling that could be lowered).
    """
    found = measures(root)
    failures: list[str] = []
    hints: list[str] = []
    for entry in entries:
        value = found.get((entry.kind, entry.path, entry.symbol))
        if value is None:
            failures.append(f"{entry.symbol}: not found in {entry.path}")
        elif value > entry.ceiling:
            failures.append(
                f"{entry.symbol} ({entry.kind}): {value} is over its ceiling {entry.ceiling}"
            )
        elif value < entry.ceiling * (1 - SLACK):
            hints.append(
                f"{entry.symbol} ({entry.kind}): {value}, ceiling {entry.ceiling} can be lowered"
            )
    return failures, hints


def main(argv: list[str] | None = None) -> int:
    """Run the check on the repository and print what it found."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)
    try:
        entries = load(BUDGET_FILE)
    except (ValueError, KeyError, OSError) as error:
        print(f"coupling: the budget file is unusable: {error}", file=sys.stderr)
        return 1
    failures, hints = report(args.root, entries)
    for line in hints:
        print(f"hint: {line}")
    for line in failures:
        print(f"coupling: {line}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
