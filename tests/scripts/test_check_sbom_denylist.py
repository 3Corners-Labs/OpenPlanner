"""Tests for scripts/check_sbom_denylist.py: a denied Go module fails the gate in every form."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import check_sbom_denylist as gate

DENIED = "github.com/go-jose/go-jose/v3"


@pytest.mark.parametrize(
    "purl",
    [
        "pkg:golang/github.com/go-jose/go-jose/v3@v3.0.5",
        "pkg:golang/github.com/go-jose/go-jose/v3@v3.0.5?type=module",
        "pkg:golang/GitHub.com/Go-Jose/go-jose/v3@v3.0.5#jwt",
        "pkg:golang/github.com%2Fgo-jose%2Fgo-jose%2Fv3@v3.0.5",
        "PKG:GOLANG/github.com/go-jose/go-jose/v3",
    ],
)
def test_every_spelling_of_a_purl_is_the_same_module(purl: str) -> None:
    """Case, percent-encoding, version, qualifiers and subpath do not hide the module."""
    assert gate.module_from_purl(purl) == DENIED


def test_another_purl_type_is_not_a_go_module() -> None:
    """An apk or npm package of the same name is not the Go module."""
    assert gate.module_from_purl("pkg:apk/alpine/zlib@1.3.2-r1") is None


def test_v4_is_not_v3() -> None:
    """The successor module stays allowed: the major version is part of the path."""
    assert gate.module_from_purl("pkg:golang/github.com/go-jose/go-jose/v4@v4.1.9") != DENIED


def _run(tmp_path: Path, name: str, content: str) -> int:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return gate.main([str(path)])


def test_cyclonedx_with_the_module_nested_fails(tmp_path: Path) -> None:
    """A component nested inside another one is found."""
    sbom = {
        "bomFormat": "CycloneDX",
        "components": [
            {
                "name": "caddy",
                "purl": "pkg:golang/caddy",
                "components": [{"name": DENIED, "purl": f"pkg:golang/{DENIED}@v3.0.5"}],
            }
        ],
    }
    assert _run(tmp_path, "a.cdx.json", json.dumps(sbom)) == 1


def test_spdx_external_ref_fails(tmp_path: Path) -> None:
    """SPDX carries the package URL in externalRefs."""
    sbom = {
        "spdxVersion": "SPDX-2.3",
        "packages": [
            {
                "name": DENIED,
                "externalRefs": [
                    {"referenceType": "purl", "referenceLocator": f"pkg:golang/{DENIED}@v3.0.5"}
                ],
            }
        ],
    }
    assert _run(tmp_path, "a.spdx.json", json.dumps(sbom)) == 1


def test_buildinfo_replacement_target_fails(tmp_path: Path) -> None:
    """A module that only appears as the target of a replace line is still in the binary."""
    text = (
        "./caddy: go1.27.5\n\tpath\tcaddy\n\tdep\texample.com/x\tv1.0.0\n"
        f"\t=>\t{DENIED}\tv3.0.5\th1:x=\n"
    )
    assert _run(tmp_path, "caddy.txt", text) == 1


def test_clean_buildinfo_passes(tmp_path: Path) -> None:
    """A binary without the module passes."""
    text = "./caddy: go1.27.5\n\tdep\tgithub.com/go-jose/go-jose/v4\tv4.1.9\th1:x=\n"
    assert _run(tmp_path, "caddy.txt", text) == 0


def test_an_sbom_without_go_modules_fails_closed(tmp_path: Path) -> None:
    """An SBOM that saw no Go module (wrong image, failed cataloguer) never passes."""
    assert _run(tmp_path, "empty.json", json.dumps({"components": []})) == 1
