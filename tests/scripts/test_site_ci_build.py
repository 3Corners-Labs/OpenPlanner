"""Tests for scripts/site-ci-build.sh, the one CI build recipe of the website (ADR 0154)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "site-ci-build.sh"

# A stand-in for `gh`: the release list answers, `releases/latest` answers as LATEST says.
GH = """#!/usr/bin/env bash
case "$*" in
  *releases/latest*)
    case "$LATEST" in
      ok) echo '{"tag_name": "v0.7.0", "assets": []}' ;;
      404) echo 'gh: Not Found (HTTP 404)' >&2; exit 1 ;;
      *) echo 'gh: API rate limit exceeded (HTTP 403)' >&2; exit 1 ;;
    esac ;;
  *releases*) echo '[{"tag_name": "v0.8.0-rc.1", "assets": []}]' ;;
  *) exit 2 ;;
esac
"""


def _run(tmp_path: Path, latest: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(GH)
    (bin_dir / "uv").write_text(
        "#!/usr/bin/env bash\nexit 0\n"
    )  # the build itself is not under test
    for tool in ("gh", "uv"):
        (bin_dir / tool).chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "LATEST": latest,
        "GITHUB_REPOSITORY": "acme/demo",
        "RUNNER_TEMP": str(tmp_path),
        "GH_TOKEN": "test",
    }
    return subprocess.run(  # noqa: S603 - fixed script, test input
        [str(SCRIPT), "dist", "abc123"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_latest_stable_release_is_added_to_the_list(tmp_path: Path) -> None:
    result = _run(tmp_path, "ok")
    assert result.returncode == 0, result.stderr
    tags = [release["tag_name"] for release in json.loads((tmp_path / "releases.json").read_text())]
    assert tags == ["v0.8.0-rc.1", "v0.7.0"]


def test_no_stable_release_yet_leaves_the_list_as_it_is(tmp_path: Path) -> None:
    result = _run(tmp_path, "404")
    assert result.returncode == 0, result.stderr
    tags = [release["tag_name"] for release in json.loads((tmp_path / "releases.json").read_text())]
    assert tags == ["v0.8.0-rc.1"]


def test_any_other_failure_stops_the_build(tmp_path: Path) -> None:
    """A rate limit or a network error must not leave the page without its latest release."""
    result = _run(tmp_path, "403")
    assert result.returncode != 0
    assert "rate limit" in result.stderr
    assert not (tmp_path / "releases.json").exists()
