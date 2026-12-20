"""The release bundle: what ``prepare`` writes and what ``pack`` refuses (ADR 0116 point 11)."""

import hashlib
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts.release_bundle import (
    REQUIRED,
    SUMS,
    SUMS_SIGNATURE,
    BundleError,
    bundle_name,
    main,
    pack,
    prepare,
)
from tests.support.bundle import stand_in_signature

APP = "ghcr.io/acme/openplanner"
DIGEST = "sha256:" + "a" * 64
SUPPORT = {"policy": "p", "lines": [{"line": "1.4", "status": "supported", "until": None}]}
WHEN = datetime(2026, 12, 1, 10, tzinfo=UTC)


def release(tmp_path: Path) -> Path:
    """A directory with every file the release job puts into it."""
    root = tmp_path / "bundle"
    (root / "images").mkdir(parents=True)
    for name in REQUIRED:
        (root / name).write_text(f"content of {name}\n")
    (root / "support.json").write_text(json.dumps(SUPPORT))
    (root / "release-notes.md").write_text("notes\n")
    (root / "openplanner-1.4.1.tgz").write_bytes(b"chart")
    return root


def made(root: Path, **overrides: str) -> None:
    arguments = {
        "version": "1.4.1",
        "repository": "acme/openplanner",
        "app_image": APP,
        "app_digest": DIGEST,
        "proxy_image": f"{APP}-proxy",
        "proxy_digest": DIGEST,
        "published_at": WHEN,
    }
    prepare(root, **{**arguments, **overrides})  # type: ignore[arg-type]


def test_prepare_writes_the_environment_the_index_and_the_sums(tmp_path: Path) -> None:
    root = release(tmp_path)

    made(root)

    assert (root / "bundle.env").read_text() == (
        f"VERSION=1.4.1\nLINE=1.4\nAPP_IMAGE={APP}\nAPP_DIGEST={DIGEST}\n"
        f"PROXY_IMAGE={APP}-proxy\nPROXY_DIGEST={DIGEST}\n"
    )
    index = json.loads((root / "index.json").read_text())
    assert index["lines"] == SUPPORT["lines"]
    assert index["releases"] == [
        {
            "version": "1.4.1",
            "url": "https://github.com/acme/openplanner/releases/tag/v1.4.1",
            "published_at": "2026-12-01T10:00:00Z",
            "notes": "notes\n",
        }
    ]
    sums = dict(line.split("  ", 1)[::-1] for line in (root / SUMS).read_text().splitlines())
    assert sums["bundle.env"] == hashlib.sha256((root / "bundle.env").read_bytes()).hexdigest()
    assert {"index.json", "images/app.tar", "openplanner-1.4.1.tgz"} <= set(sums)
    assert SUMS not in sums


@pytest.mark.parametrize(
    "overrides",
    [
        {"version": "1.4"},
        {"version": "1.4.1-rc.1"},
        {"repository": "not a repository"},
        {"app_image": "UPPER/case"},
        {"app_digest": "sha256:abc"},
        {"proxy_digest": "md5:" + "a" * 32},
    ],
)
def test_prepare_refuses_a_malformed_argument(tmp_path: Path, overrides: dict[str, str]) -> None:
    with pytest.raises(BundleError):
        made(release(tmp_path), **overrides)


def test_prepare_names_every_missing_file(tmp_path: Path) -> None:
    root = release(tmp_path)
    (root / "images/proxy.tar").unlink()
    (root / "openplanner-1.4.1.tgz").unlink()

    with pytest.raises(BundleError, match=r"images/proxy\.tar.*Helm chart"):
        made(root)


def signed(root: Path) -> None:
    made(root)
    stand_in_signature(root)


def test_pack_writes_the_same_bytes_for_the_same_files(tmp_path: Path) -> None:
    root = release(tmp_path)
    signed(root)

    pack(root, tmp_path / "one.tar")
    pack(root, tmp_path / "two.tar")

    assert (tmp_path / "one.tar").read_bytes() == (tmp_path / "two.tar").read_bytes()
    with tarfile.open(tmp_path / "one.tar") as archive:
        names = archive.getnames()
        members = archive.getmembers()
    assert names[:4] == [SUMS, SUMS_SIGNATURE, "bundle.env", "index.json"]
    assert {"bundle.env", "index.json", "images/app.tar"} <= set(names)
    assert all(m.isfile() and not m.name.startswith(("/", "..")) for m in members)
    assert all((m.uid, m.gid, m.mtime) == (0, 0, 0) for m in members)


def test_pack_refuses_an_unsigned_directory(tmp_path: Path) -> None:
    root = release(tmp_path)
    made(root)

    with pytest.raises(BundleError, match="sign the sums"):
        pack(root, tmp_path / "x.tar")


def test_pack_refuses_a_file_changed_after_its_sum(tmp_path: Path) -> None:
    root = release(tmp_path)
    signed(root)
    (root / "images/app.tar").write_text("tampered")

    with pytest.raises(BundleError, match="changed after"):
        pack(root, tmp_path / "x.tar")
    assert not (tmp_path / "x.tar").exists()


def test_the_command_line_reports_a_refusal_and_succeeds_otherwise(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = release(tmp_path)
    arguments = [
        "prepare",
        str(root),
        "--version=1.4.1",
        "--repository=acme/openplanner",
        f"--app-image={APP}",
        f"--app-digest={DIGEST}",
        f"--proxy-image={APP}-proxy",
        f"--proxy-digest={DIGEST}",
        "--published-at=2026-12-01T10:00:00+00:00",
    ]

    assert main(arguments) == 0
    assert main(["pack", str(root), str(tmp_path / "x.tar")]) == 1
    assert "sign the sums" in capsys.readouterr().err
    stand_in_signature(root)
    assert main(["pack", str(root), str(tmp_path / bundle_name("1.4.1"))]) == 0


def test_prepare_refuses_a_link_in_the_directory(tmp_path: Path) -> None:
    root = release(tmp_path)
    (root / "extra.json").symlink_to(root / "support.json")

    with pytest.raises(BundleError, match="links are not allowed"):
        made(root)


def test_pack_refuses_a_signature_of_other_sums(tmp_path: Path) -> None:
    root = release(tmp_path)
    signed(root)
    (root / "release-notes.md").write_text("changed\n")
    made(root)  # the sums are written again, the old signature stays

    with pytest.raises(BundleError, match="does not sign this SHA256SUMS"):
        pack(root, tmp_path / "x.tar")


def test_pack_refuses_a_placeholder_signature(tmp_path: Path) -> None:
    root = release(tmp_path)
    made(root)
    (root / SUMS_SIGNATURE).write_text("{}")

    with pytest.raises(BundleError, match="not a Sigstore bundle"):
        pack(root, tmp_path / "x.tar")
