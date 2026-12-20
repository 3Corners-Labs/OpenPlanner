"""Keep the most coupled symbols of ``app/`` from growing unnoticed (ADR 0127 step 3).

The Graphify review of every pull request lists the symbols that many others depend on
(``Settings``, ``Transaction``) or that depend on many others (``create_app``, ``run_worker``). It
is advisory, and the service describes an older commit than the one under review. This script holds
the same idea where CI can fail on it: a small list of symbols, each with a ceiling, measured on
the checked-out code with the standard library.

Two measures, each deliberately simple:

- ``afferent``: how many files of ``app/`` other than the defining one name the symbol, as an
  import, a name or an attribute. This counts files, not call sites, so a file that uses the
  symbol twenty times counts once.
- ``efferent``: how many different names the symbol's own body calls.

The numbers differ from Graphify's (which counts functions and resolves calls); what matters is
the direction. A ceiling is raised by editing ``scripts/coupling_budget.json`` in the same pull
request, with a ``reason``, so the growth is a decision a reviewer sees. A measure far under its
ceiling is reported so the ceiling can be lowered; that never fails the run.

The same two measures, taken over every public top-level function and class of ``app/``, give
the hotspot list of the release pull request (ADR 0127 step 4, :func:`hotspots`).

    python3 -m scripts.coupling_budget [--root PATH]

Exit 1 when a measure is over its ceiling or a listed symbol cannot be found. Standard library
only.
"""

import argparse
import ast
import json
import sys
from dataclasses import dataclass
from pathlib import Path

BUDGET_FILE = Path(__file__).with_name("coupling_budget.json")
SLACK = 0.10
KINDS = ("afferent", "efferent")


@dataclass(frozen=True)
class Entry:
    """One symbol of the budget: where it is, what is measured and the ceiling."""

    symbol: str
    path: str
    kind: str
    ceiling: int
    reason: str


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


def _names(tree: ast.AST) -> set[str]:
    """Return every identifier a tree imports, reads, assigns or accesses as an attribute."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.ImportFrom | ast.Import):
            found.update(alias.name.split(".")[-1] for alias in node.names)
    return found


def _definition(root: Path, entry: Entry) -> ast.AST:
    """Return the definition of the symbol in its file.

    Raises:
        LookupError: The file is missing or does not define the symbol, so a renamed or deleted
            symbol fails the check instead of measuring as zero.
    """
    try:
        tree = ast.parse((root / entry.path).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise LookupError(entry.symbol) from error
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and (
            node.name == entry.symbol
        ):
            return node
    raise LookupError(entry.symbol)


def afferent(root: Path, entry: Entry) -> int:
    """Count the files of ``app/`` besides the defining one that name the symbol.

    Raises:
        LookupError: The symbol is not defined in its file.
    """
    _definition(root, entry)
    own = (root / entry.path).resolve()
    count = 0
    for file in sorted((root / "app").rglob("*.py")):
        if file.resolve() == own:
            continue
        tree = ast.parse(file.read_text(encoding="utf-8"))
        if entry.symbol in _names(tree):
            count += 1
    return count


def _called(node: ast.AST) -> int:
    """Count the different names that the calls inside a tree call."""
    called: set[str] = set()
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call):
            func = inner.func
            called.add(func.id if isinstance(func, ast.Name) else getattr(func, "attr", ""))
    called.discard("")
    return len(called)


def efferent(root: Path, entry: Entry) -> int:
    """Count the different names that the body of the symbol calls.

    Raises:
        LookupError: The symbol is not defined in its file.
    """
    return _called(_definition(root, entry))


@dataclass(frozen=True)
class Hotspot:
    """One symbol's measure: which symbol, in which file, which measure and its value."""

    symbol: str
    path: str
    kind: str
    value: int


def _module(path: str) -> str:
    """Return the dotted module name of a file path such as ``app/domain/ports.py``."""
    return path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _imported(tree: ast.AST) -> tuple[set[tuple[str, str]], set[str]]:
    """Return what a tree imports: ``(module, name)`` pairs and the modules imported whole.

    ``from app.domain import errors`` gives the pair ``("app.domain", "errors")`` and the module
    ``app.domain.errors``, because the name may be either; ``import app.config`` gives the module.
    """
    pairs: set[tuple[str, str]] = set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                pairs.add((node.module, alias.name))
                modules.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return pairs, modules


def _attributes(tree: ast.AST) -> set[str]:
    """Return every attribute name accessed in a tree (``errors.DomainError`` gives one)."""
    return {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}


def _imports(
    module: str,
    name: str,
    pairs: set[tuple[str, str]],
    modules: set[str],
    attributes: set[str],
) -> bool:
    """Return whether a file's imports reach ``name`` of ``module``, directly or as an attribute."""
    return (module, name) in pairs or (module in modules and name in attributes)


def measures(root: Path) -> dict[tuple[str, str, str], int]:
    """Measure every public top-level function and class of ``app/`` both ways.

    A symbol is public when its name does not start with ``_``. Over the whole of ``app/`` a
    bare name would match every attribute of the same name (``status``, ``key``), so here a file
    counts for ``afferent`` only when it imports the symbol from its module, or imports the
    module and reads the symbol from it. Each file is parsed once.

    Args:
        root: The repository root, or any directory holding an ``app/`` tree.

    Returns:
        ``(kind, path, symbol)`` to the value, ``path`` relative to ``root``. Empty when there is
        no ``app/``.
    """
    trees = {
        file.relative_to(root).as_posix(): ast.parse(file.read_text(encoding="utf-8"))
        for file in sorted((root / "app").rglob("*.py"))
    }
    uses = {path: (*_imported(tree), _attributes(tree)) for path, tree in trees.items()}
    found: dict[tuple[str, str, str], int] = {}
    for path, tree in trees.items():
        module = _module(path)
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                continue
            if node.name.startswith("_"):
                continue
            found["afferent", path, node.name] = sum(
                1
                for other, (pairs, modules, attributes) in uses.items()
                if other != path and _imports(module, node.name, pairs, modules, attributes)
            )
            found["efferent", path, node.name] = _called(node)
    return found


def hotspots(found: dict[tuple[str, str, str], int], top: int = 10) -> dict[str, list[Hotspot]]:
    """Return the ``top`` symbols of each measure, highest first.

    Args:
        found: The result of :func:`measures`.
        top: How many symbols per measure.

    Returns:
        ``afferent`` and ``efferent`` to their list; ties are ordered by file and name so the
        list is the same on every run.
    """
    ranked: dict[str, list[Hotspot]] = {}
    for kind in KINDS:
        rows = [Hotspot(s, p, k, v) for (k, p, s), v in found.items() if k == kind]
        rows.sort(key=lambda row: (-row.value, row.path, row.symbol))
        ranked[kind] = rows[:top]
    return ranked


def measure(root: Path, entry: Entry) -> int:
    """Return the current value of the entry's measure."""
    return afferent(root, entry) if entry.kind == "afferent" else efferent(root, entry)


def report(root: Path, entries: list[Entry]) -> tuple[list[str], list[str]]:
    """Measure every entry and sort the result into failures and hints.

    Args:
        root: The repository root.
        entries: The budget.

    Returns:
        The failures (over a ceiling, or a symbol not found) and the hints (a ceiling that could
        be lowered).
    """
    failures: list[str] = []
    hints: list[str] = []
    for entry in entries:
        try:
            value = measure(root, entry)
        except LookupError:
            failures.append(f"{entry.symbol}: not found in {entry.path}")
            continue
        if value > entry.ceiling:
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
