"""Rendering the Helm chart for the deploy tests: one helm call and one YAML reading."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
CHART = ROOT / "deploy" / "helm" / "openplanner"
HELM = shutil.which("helm")
needs_helm = pytest.mark.skipif(HELM is None, reason="helm is not installed")


def helm(command: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run ``helm template`` or ``helm lint`` on the chart with ``args``."""
    assert HELM
    target = ["template", "t"] if command == "template" else [command]
    return subprocess.run(  # noqa: S603
        [HELM, *target, str(CHART), *args], capture_output=True, text=True, check=False
    )


def documents(result: subprocess.CompletedProcess[str]) -> list[dict]:  # type: ignore[type-arg]
    """Return the rendered documents of a render that must have succeeded."""
    assert result.returncode == 0, result.stderr
    return [d for d in yaml.safe_load_all(result.stdout) if d]
