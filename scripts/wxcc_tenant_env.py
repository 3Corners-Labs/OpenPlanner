"""The file that holds the secrets of one test tenant, beside its description.

The executor (``scripts/wxcc_tenant_apply.py``) takes its token and a messaging asset's webhook
from the environment. Setting them by hand for every command costs time and goes wrong, so they
may also stand in a file of ``NAME=value`` lines next to the description: ``lab.env`` beside
``lab.json``. This module reads that file and refuses one that is not safe to keep a token in:

- a file other accounts of the machine can read (``chmod 600``);
- a file inside a git repository, where a token is one ``git add`` away from being published.

What a refusal says never repeats a line of the file: a line that is wrong may be the token.
These are fixed rules of where a secret may stand, not settings.
"""

from collections.abc import Collection
from pathlib import Path

OTHERS = 0o077
"""The permission bits of the group and of everyone else."""


class Unusable(ValueError):  # noqa: N818 - a refusal the executor prints, not a programming error
    """The file of secrets cannot be used; the message says why, without anything of its content."""


def beside(description: Path) -> Path:
    """Return where the secrets of a description stand: its own name, ending in ``.env``."""
    return description.with_suffix(".env")


def read(path: Path, names: Collection[str]) -> dict[str, str]:
    """Return the values the file gives for ``names``; a name left empty is not returned.

    Blank lines and lines that start with ``#`` are skipped; ``export`` before a name and quotes
    around a value are allowed.

    Raises:
        Unusable: When the file cannot be read, is readable by others, stands in a repository,
            or has a line that is not ``NAME=value`` for one of ``names``.
    """
    try:
        mode = path.stat().st_mode
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise Unusable(f"{path} cannot be read: {error.strerror}") from None
    except UnicodeDecodeError:
        raise Unusable(f"{path} is not a text file") from None
    if mode & OTHERS:
        raise Unusable(f"{path} can be read by others: chmod 600 it first")
    if any((parent / ".git").exists() for parent in path.resolve().parents):
        raise Unusable(f"{path} stands in a git repository: keep a token outside any repository")
    found: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, equals, value = line.removeprefix("export ").partition("=")
        if not equals or name.strip() not in names:
            expected = ", ".join(sorted(names))
            raise Unusable(f"{path} line {number} is not NAME=value for one of {expected}")
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value:
            found[name.strip()] = value
    return found
