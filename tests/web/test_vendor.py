"""The vendored SDK of the call page (ADR 0123 point 3): manifest, size gate and checksum.

The file is committed and ships in the image (step 2b, the product owner's decision of
2026-12-19 on point 18). Each gate runs against the real file and, for the ways it can go wrong,
against a file written by the test.
"""

import gzip
import json
import os
import subprocess
from fnmatch import fnmatch
from pathlib import Path

import pytest

from app.adapters.vendored_files import Manifest, file_matches, load
from scripts.vendor import manifests
from tests.support.vendored import write_vendored

WEBEX = Path("app/web/static/vendor/webex")
MAX_GZIP_BYTES = 1_200 * 1024
"""The size gate of ADR 0123 point 3: growth past 1.2 MB gzipped is a decision, not a drift."""
FILE = "app/web/static/vendor/webex/meetings.min.js"


def problems(manifest: Manifest) -> list[str]:
    """Return what is wrong with a vendored folder; empty when it passes or is not placed."""
    if not manifest.placed:
        return []  # not placed (ADR 0123 point 3): the gates have nothing to check
    data = manifest.vendored.read_bytes()
    found = []
    if len(gzip.compress(data, mtime=0)) > MAX_GZIP_BYTES:
        found.append("file is over 1.2 MB gzipped")
    if not manifest.checksum_is_current:
        # Renovate moves ``version`` only: until the file and its checksum are replaced too, a
        # placed file is the old one (or has no checksum at all).
        found.append("no checksum of this version")
    elif not file_matches(manifest):
        found.append("sha256 differs from the manifest")
    return found


def _folder(
    folder: Path, data: bytes | None, *, version: str = "1", checksum: dict[str, str] | None = None
) -> Manifest:
    """Write a manifest (and ``data`` as its file, if given) and read it back."""
    given = checksum or {}
    return load(
        write_vendored(
            folder,
            version=version,
            content=data,
            checksum_of=data,
            sha256=given.get("sha256"),
            checksum_version=given.get("version", "1"),
        )
    )


def test_the_manifest_names_the_pinned_version_and_the_file() -> None:
    manifest = load(WEBEX / "manifest.json")

    assert manifest.name == "webex"
    assert manifest.version == "3.13.0"
    assert manifest.file == "meetings.min.js"
    assert "umd/meetings.min.js" in manifest.source
    assert manifest.sha256 is not None
    assert len(manifest.sha256) == 64


def test_the_manifest_carries_a_checksum_of_the_pinned_version_and_the_file_matches_it() -> None:
    raw = json.loads((WEBEX / "manifest.json").read_text())
    manifest = load(WEBEX / "manifest.json")

    assert set(raw) == {"name", "version", "source", "file", "checksum"}
    # A Renovate pull request moves ``version`` alone, so it fails here until the file and its
    # checksum are replaced in the same change (the runbook, the call page's SDK).
    assert manifest.checksum_is_current
    assert file_matches(manifest)


def test_every_vendored_folder_passes_and_there_is_one() -> None:
    found = manifests(Path("."))

    assert found
    for manifest in found:
        assert problems(manifest) == [], manifest.path


def test_a_file_that_fits_and_matches_passes(tmp_path: Path) -> None:
    assert problems(_folder(tmp_path, b"console.log(1);" * 100)) == []


def test_a_file_that_differs_from_the_manifest_fails(tmp_path: Path) -> None:
    manifest = _folder(tmp_path, b"swapped", checksum={"version": "1", "sha256": "0"})

    assert problems(manifest) == ["sha256 differs from the manifest"]


def test_a_placed_file_without_a_checksum_fails(tmp_path: Path) -> None:
    (tmp_path / "f.js").write_bytes(b"x")
    (tmp_path / "manifest.json").write_text(
        json.dumps({"name": "x", "version": "1", "source": "s", "file": "f.js"})
    )

    assert problems(load(tmp_path / "manifest.json")) == ["no checksum of this version"]


def test_a_version_update_alone_fails_where_the_file_is_placed(tmp_path: Path) -> None:
    # What a Renovate pull request does: it moves ``version`` and nothing else.
    assert problems(_folder(tmp_path, b"old file", version="2")) == ["no checksum of this version"]


def test_a_version_update_alone_passes_while_no_file_is_placed(tmp_path: Path) -> None:
    assert problems(_folder(tmp_path, None, version="2")) == []


def test_a_file_that_grew_past_the_gate_fails(tmp_path: Path) -> None:
    data = os.urandom(MAX_GZIP_BYTES + 100_000)  # random bytes do not compress

    assert problems(_folder(tmp_path, data)) == ["file is over 1.2 MB gzipped"]


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed arguments
        ["git", *args],  # noqa: S607 - git on the path
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_file_is_committed() -> None:
    tracked = _git("ls-files", "--", FILE).stdout.split()

    assert tracked == [FILE], "ADR 0123 step 2b: the SDK file is part of the repository"


def test_the_file_is_not_ignored_by_git() -> None:
    # ``--no-index`` asks the ignore rules themselves; without it a tracked file is never reported.
    assert _git("check-ignore", "--no-index", "--", FILE).returncode == 1


def _docker_ignores(path: str, lines: list[str]) -> bool:
    """Whether the ``.dockerignore`` ``lines`` leave ``path`` out of the build context.

    The last rule that matches the path or one of its folders wins, as in Docker. ``fnmatch``
    lets ``*`` cross a ``/``, so this errs towards "left out": it never passes a rule that drops
    the file.
    """
    parts = Path(path).parts
    candidates = ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]
    ignored = False
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        pattern = line.removeprefix("!").strip("/")
        if any(fnmatch(c, pattern) or fnmatch(c, pattern.replace("**/", "")) for c in candidates):
            ignored = not line.startswith("!")
    return ignored


def test_the_image_carries_the_file() -> None:
    lines = Path(".dockerignore").read_text().splitlines()

    assert not _docker_ignores(FILE, lines), "ADR 0123 step 2b: the SDK ships in the image"


@pytest.mark.parametrize("rule", [FILE, "**/*.min.js", "app/web/static/vendor/", "**/vendor"])
def test_a_rule_that_drops_the_file_is_seen(rule: str) -> None:
    assert _docker_ignores(FILE, ["*", "!app/", rule])
