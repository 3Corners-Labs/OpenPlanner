"""Reading the env files that the render scripts write (``secrets/*.env``)."""

from pathlib import Path


def read_env(path: Path) -> dict[str, str]:
    """The ``KEY=value`` pairs of an env file."""
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return {key: value for key, value in pairs}
