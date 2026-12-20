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


def _helm(*args: str) -> subprocess.CompletedProcess[str]:
    assert HELM
    return subprocess.run(  # noqa: S603
        [HELM, *args], capture_output=True, text=True, check=False
    )


def render(*args: str) -> subprocess.CompletedProcess[str]:
    """Run ``helm template`` on the chart with ``args``."""
    return _helm("template", "t", str(CHART), *args)


def lint(*args: str) -> subprocess.CompletedProcess[str]:
    """Run ``helm lint`` on the chart with ``args``."""
    return _helm("lint", str(CHART), *args)


def documents(result: subprocess.CompletedProcess[str]) -> list[dict]:  # type: ignore[type-arg]
    """Return the rendered documents of a render that must have succeeded."""
    assert result.returncode == 0, result.stderr
    return [d for d in yaml.safe_load_all(result.stdout) if d]


def load_documents(path: Path) -> list[dict]:  # type: ignore[type-arg]
    """Return the YAML documents of one manifest file, empty ones left out."""
    return [d for d in yaml.safe_load_all(path.read_text()) if d]
