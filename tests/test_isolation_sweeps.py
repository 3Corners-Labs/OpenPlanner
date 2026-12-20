"""The isolation sweeps run in the merge queue for every pull request (ADR 0138 point 7).

Three sweeps prove that organisations stay apart: the matrix sweep (every role against every
admin route, own and other organisation), the concurrent A/B isolation test and the export
marker sweep (WP-B1, WP-B2). The two last run in the fast lane, so on every pull request; the
matrix sweep is in the full lane, which the merge queue runs for every pull request before it
reaches ``main`` (ADR 0058). This test fails when a change would let a pull request merge
without one of them.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
FAST_LANE_SWEEPS = (
    "tests/admin/test_tenant_isolation_concurrent.py",
    "tests/admin/test_privacy_sweep_exports.py",
    "tests/api/test_privacy_sweep_api.py",
)


def _workflow() -> dict[str, object]:
    loaded = yaml.safe_load(CI.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_the_merge_queue_runs_the_matrix_sweep() -> None:
    workflow = _workflow()
    triggers = workflow.get(True, workflow.get("on"))  # YAML 1.1 reads `on` as true
    jobs = workflow["jobs"]

    assert isinstance(triggers, dict)
    assert "merge_group" in triggers
    assert isinstance(jobs, dict)
    matrix = jobs["matrix"]
    assert "github.event_name != 'pull_request'" in matrix["if"]
    assert any(step.get("run") == "make matrix" for step in matrix["steps"])


def test_the_other_sweeps_run_on_every_pull_request() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")

    assert re.search(r'^test:\n\t\$\(UV\) pytest -n auto -m "not matrix"', makefile, re.M)
    for path in FAST_LANE_SWEEPS:
        text = (ROOT / path).read_text(encoding="utf-8")
        assert "mark.matrix" not in text, path
