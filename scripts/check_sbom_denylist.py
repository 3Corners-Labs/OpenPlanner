"""Fail when a released image contains a Go module on the deny list (scripts/sbom_denylist.json).

The vulnerability gates (trivy ``ignore-unfixed``, grype ``--only-fixed``) pass a module whose
advisories have no fixed release, so such a module needs a gate of its own. This one reads what
the image is, not what a go.mod asks for: a CycloneDX or SPDX JSON SBOM of the image and the
build information of the Go executable (``go version -m``). Identities are normalised before the
comparison: a package URL's type, percent-encoding and case, its version, qualifiers and subpath
are dropped, and a module path in a name or a ``dep``/``=>`` line is read the same way. A
package inside a denied module (``.../v3/jwt``) is that module. A document that lists no Go
module besides the standard library fails too: a blind SBOM must never pass.

Usage: python3 -m scripts.check_sbom_denylist [--denylist FILE] INPUT [INPUT ...], where each
INPUT is a CycloneDX JSON, an SPDX JSON or a ``go version -m`` text file.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import unquote

DEFAULT_DENYLIST = Path(__file__).with_name("sbom_denylist.json")
NOT_A_MODULE = frozenset({"stdlib"})
"""Names an SBOM gives the Go standard library: a cataloguer that read only the toolchain
version has seen no module, so these do not count towards "this input lists Go modules"."""


def module_from_purl(purl: str) -> str | None:
    """Return the Go module path of a ``pkg:golang/...`` package URL, or None for another type.

    Args:
        purl: A package URL as an SBOM writes it.

    Returns:
        The lower-cased, decoded module path without version, qualifiers or subpath.
    """
    text = purl.strip()
    if not text.lower().startswith("pkg:"):
        return None
    body = text[4:].lstrip("/")
    kind, _, rest = body.partition("/")
    if kind.lower() != "golang":
        return None
    rest = rest.split("#", 1)[0].split("?", 1)[0]
    return normalise(unquote(rest))


def normalise(module: str) -> str:
    """Return a module path in the one form the comparison uses.

    Args:
        module: A module path, perhaps with a version after ``@`` or a trailing slash.

    Returns:
        The path lower-cased, without a version and without leading or trailing slashes.
    """
    return module.split("@", 1)[0].strip().strip("/").lower()


def _walk(node: object) -> list[dict[str, object]]:
    """Return every JSON object inside a document, nested components included.

    Args:
        node: A parsed JSON value.

    Returns:
        All objects found, depth first.
    """
    found: list[dict[str, object]] = []
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            found.append(item)
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return found


def modules_in_sbom(document: object) -> set[str]:
    """Return the Go modules a CycloneDX or SPDX JSON document lists.

    Args:
        document: The parsed SBOM.

    Returns:
        Normalised module paths, from every package URL in the document (CycloneDX ``purl``,
        SPDX ``externalRefs[].referenceLocator``) and from the name of a Go component.
    """
    modules: set[str] = set()
    for item in _walk(document):
        for key in ("purl", "referenceLocator"):
            value = item.get(key)
            if isinstance(value, str) and (module := module_from_purl(value)):
                modules.add(module)
                name = item.get("name")
                if isinstance(name, str) and name:
                    modules.add(normalise(name))
    return modules


def modules_in_buildinfo(text: str) -> set[str]:
    """Return the modules of ``go version -m`` output: every ``mod``, ``dep`` and ``=>`` line.

    Args:
        text: The output of ``go version -m`` for one executable.

    Returns:
        Normalised module paths, the replaced and the replacing module both.
    """
    modules: set[str] = set()
    for line in text.splitlines():
        fields = line.split()
        if (
            len(fields) >= 2
            and fields[0] in {"mod", "dep", "=>"}
            and not fields[1].startswith(("/", "."))
        ):
            modules.add(normalise(fields[1]))
    return modules


def read_input(path: Path) -> set[str]:
    """Return the modules one input lists, whatever its kind.

    Args:
        path: A CycloneDX JSON, an SPDX JSON or a ``go version -m`` text file.

    Returns:
        Its normalised module paths.

    Raises:
        json.JSONDecodeError: The input looks like JSON but does not parse (a truncated SBOM),
            so it fails for that reason and is never read as build information.
    """
    text = path.read_text(encoding="utf-8")
    if text.lstrip().startswith(("{", "[")):
        return modules_in_sbom(json.loads(text))
    return modules_in_buildinfo(text)


def denied(denylist: Path) -> dict[str, str]:
    """Return the deny list as module path to reason.

    Args:
        denylist: The JSON file with ``modules[].module`` and ``modules[].reason``.

    Returns:
        Normalised module path mapped to its reason.
    """
    entries = json.loads(denylist.read_text(encoding="utf-8"))["modules"]
    return {normalise(entry["module"]): entry["reason"] for entry in entries}


def hits(modules: set[str], rules: dict[str, str]) -> list[tuple[str, str]]:
    """Return each listed module that is a denied module or a package inside one.

    Args:
        modules: Normalised module or package paths of one input.
        rules: The deny list, normalised module path mapped to its reason.

    Returns:
        Sorted pairs of the listed path and the reason of the rule it falls under.
    """
    return sorted(
        (module, reason)
        for module in modules
        for rule, reason in rules.items()
        if module == rule or _inside(module, rule)
    )


def _inside(path: str, module: str) -> bool:
    """Return whether a path is a package of a module, not the module's next major version.

    Args:
        path: A normalised package or module path.
        module: A normalised module path from the deny list.

    Returns:
        True for ``module/pkg``; False for ``module/v2``, which is another module in Go.
    """
    if not path.startswith(module + "/"):
        return False
    first = path[len(module) + 1 :].split("/", 1)[0]
    return not (first[:1] == "v" and first[1:].isdigit())


def main(argv: list[str] | None = None) -> int:
    """Check every input against the deny list; print what was found and return the exit code.

    Args:
        argv: The command line without the program name.

    Returns:
        0 when no input lists a denied module and every input lists at least one Go module,
        1 otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--denylist", type=Path, default=DEFAULT_DENYLIST)
    parser.add_argument("inputs", type=Path, nargs="+")
    args = parser.parse_args(argv)
    rules = denied(args.denylist)
    failed = False
    for path in args.inputs:
        modules = read_input(path) - NOT_A_MODULE
        if not modules:
            sys.stderr.write(f"{path}: no Go module found; an SBOM that sees nothing cannot pass\n")
            failed = True
            continue
        found = hits(modules, rules)
        for module, reason in found:
            sys.stderr.write(f"{path}: {module} is denied: {reason}\n")
        failed = failed or bool(found)
        if not found:
            sys.stdout.write(f"{path}: {len(modules)} Go modules, none denied\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
