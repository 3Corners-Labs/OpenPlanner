"""The copy in which the mutation run works holds what its tests read (ADR 0058)."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_PATH = re.compile(r'"((?:deploy|docs|migrations|scripts|site|widget|e2e)/[^"]*)"')
SCRIPTS_IMPORT = re.compile(r"^\s*(?:from|import) scripts\b", re.MULTILINE)


def test_every_path_a_selected_test_reads_is_copied() -> None:
    """A path missing from ``also_copy`` stops the whole run, and only on main (ADR 0058)."""
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"][
        "mutmut"
    ]
    copied = tuple(settings["also_copy"])
    missing = set()
    for selection in settings["pytest_add_cli_args_test_selection"]:
        for module in sorted((ROOT / selection).rglob("*.py")):
            source = module.read_text(encoding="utf-8")
            read = REPOSITORY_PATH.findall(source)
            if SCRIPTS_IMPORT.search(source):
                read.append("scripts/")
            missing |= {(module.name, path) for path in read if not path.startswith(copied)}

    assert missing == set()
