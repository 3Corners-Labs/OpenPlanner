import hashlib
import json
from pathlib import Path

import pytest

from app.adapters.vendored_files import load
from scripts.vendor import VENDOR_DIRECTORY, manifests
from scripts.vendor_sbom import Outcome, add_vendored, main
from tests.support.vendored import write_vendored

DATA = b"console.log(1);"
Sbom = dict[str, list[dict[str, object]]]


def _root(
    tmp_path: Path,
    *,
    placed: bytes | None,
    checksum_version: str | None = "3.13.0",
    sha256: str | None = None,
) -> Path:
    """A repository with the manifest, its file when ``placed``, and the checksum of ``DATA``."""
    write_vendored(
        tmp_path / VENDOR_DIRECTORY / "webex",
        file="meetings.min.js",
        content=placed,
        checksum_of=DATA if checksum_version is not None else None,
        sha256=sha256 if checksum_version is not None else None,
        checksum_version=checksum_version,
        name="webex",
        version="3.13.0",
        source="npm package webex",
    )
    return tmp_path


def _sbom(tmp_path: Path) -> Path:
    path = tmp_path / "sbom.cdx.json"
    path.write_text(json.dumps({"bomFormat": "CycloneDX", "components": []}))
    return path


def test_a_placed_file_that_matches_its_checksum_is_listed(tmp_path: Path) -> None:
    sbom: Sbom = {"components": [{"bom-ref": "other"}]}

    outcome = add_vendored(sbom, _root(tmp_path, placed=DATA))

    entry = sbom["components"][1]
    assert outcome.wrong == []
    assert entry["purl"] == "pkg:npm/webex@3.13.0"
    assert entry["version"] == "3.13.0"
    assert entry["hashes"] == [{"alg": "SHA-256", "content": hashlib.sha256(DATA).hexdigest()}]
    assert entry["externalReferences"][0]["url"].endswith("/webex/-/webex-3.13.0.tgz")  # type: ignore[index]


def test_a_missing_file_fails_and_leaves_the_sbom_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _root(tmp_path, placed=None, checksum_version=None)
    path = _sbom(tmp_path)

    # Since ADR 0123 step 2b every image carries the SDK: a build context without it is wrong.
    assert main(["vendor_sbom", str(path)], root) == 1

    assert json.loads(path.read_text())["components"] == []
    assert "vendored webex: the file is missing" in capsys.readouterr().err


def test_the_command_lists_a_matching_file(tmp_path: Path) -> None:
    path = _sbom(tmp_path)

    assert main(["vendor_sbom", str(path)], _root(tmp_path, placed=DATA)) == 0

    assert [c["name"] for c in json.loads(path.read_text())["components"]] == ["webex"]


@pytest.mark.parametrize(
    "root_args",
    [
        {"placed": b"another file"},  # other bytes than the checksum names
        {"placed": DATA, "checksum_version": "3.12.0"},  # a checksum of an older version
        {"placed": DATA, "checksum_version": None},  # no checksum at all
    ],
    ids=["other-bytes", "other-version", "no-checksum"],
)
def test_a_placed_file_that_differs_fails_and_adds_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], root_args: dict[str, object]
) -> None:
    path = _sbom(tmp_path)
    before = path.read_text()

    assert main(["vendor_sbom", str(path)], _root(tmp_path, **root_args)) == 1  # type: ignore[arg-type]

    assert path.read_text() == before
    assert "not the one its manifest names" in capsys.readouterr().err


def test_running_twice_adds_it_once(tmp_path: Path) -> None:
    root = _root(tmp_path, placed=DATA)
    sbom: Sbom = {}
    add_vendored(sbom, root)
    add_vendored(sbom, root)

    assert len(sbom["components"]) == 1


def test_the_usage_is_checked(tmp_path: Path) -> None:
    assert main(["vendor_sbom"]) == 2


def test_the_repository_file_ships_and_is_listed() -> None:
    found = manifests()

    assert [m.name for m in found] == ["webex"]
    assert load(found[0].path) == found[0]
    sbom: Sbom = {}
    outcome = add_vendored(sbom)
    assert [c["purl"] for c in sbom["components"]] == [f"pkg:npm/webex@{found[0].version}"]
    assert outcome == Outcome()
