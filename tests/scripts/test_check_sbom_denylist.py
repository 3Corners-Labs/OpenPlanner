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
    """Run the gate on one input against a deny list of its own, not the live one."""
    denylist = tmp_path / "denylist.json"
    denylist.write_text(
        json.dumps({"modules": [{"module": DENIED, "reason": "test"}]}), encoding="utf-8"
    )
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return gate.main(["--denylist", str(denylist), str(path)])


def _cyclonedx(*purls: str) -> str:
    """Return a CycloneDX document whose components carry these purls, named as syft names them."""
    names = [p.split("/", 1)[1].split("@", 1)[0] for p in purls]
    return json.dumps(
        {"components": [{"name": n, "purl": p} for n, p in zip(names, purls, strict=True)]}
    )


def test_a_package_inside_a_denied_module_fails(tmp_path: Path) -> None:
    """A generator that lists a package (``.../v3/jwt``) and not the module is still caught."""
    sbom = _cyclonedx(
        "pkg:golang/github.com/go-jose/go-jose/v3/jwt@v3.0.5",
        "pkg:golang/golang.org/x/net@v0.65.0",
    )
    assert _run(tmp_path, "sbom.json", sbom) == 1


def test_the_standard_library_alone_is_a_blind_sbom(tmp_path: Path) -> None:
    """An SBOM that read only the toolchain version has seen no module and fails."""
    assert _run(tmp_path, "sbom.json", _cyclonedx("pkg:golang/stdlib@go1.27.5")) == 1


def test_a_truncated_sbom_is_a_parse_error(tmp_path: Path) -> None:
    """A JSON input that does not parse is never read as build information."""
    with pytest.raises(json.JSONDecodeError):
        _run(tmp_path, "sbom.json", '{"components": [')


def test_one_denied_input_fails_the_run_of_several(tmp_path: Path) -> None:
    """CI passes the SBOM and the build information together; one hit fails both."""
    clean = tmp_path / "clean.json"
    clean.write_text(_cyclonedx("pkg:golang/golang.org/x/net@v0.65.0"), encoding="utf-8")
    denylist = tmp_path / "denylist.json"
    denylist.write_text(json.dumps({"modules": [{"module": DENIED, "reason": "t"}]}), "utf-8")
    info = tmp_path / "buildinfo.txt"
    info.write_text(f"\tdep\t{DENIED}\tv3.0.5\th1:x=\n", encoding="utf-8")
    assert gate.main(["--denylist", str(denylist), str(clean), str(info)]) == 1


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


def test_the_next_major_version_of_a_denied_module_is_another_module() -> None:
    """A rule for ``example.com/foo`` denies its packages, not ``example.com/foo/v2``."""
    rules = {"example.com/foo": "test"}
    assert gate.hits({"example.com/foo/v2"}, rules) == []
    assert gate.hits({"example.com/foo/bar"}, rules) == [("example.com/foo/bar", "test")]


def test_every_proxy_publish_checks_the_deny_list_before_signing() -> None:
    """The release gate stays wired: both proxy calls opt in, and the check comes before signing."""
    root = Path(__file__).resolve().parents[2]
    main = (root / ".github/workflows/main.yml").read_text(encoding="utf-8")
    assert main.count("context: deploy/proxy") == main.count('go-denylist: "true"') == 2
    action = (root / ".github/actions/publish-image/action.yml").read_text(encoding="utf-8")
    assert action.index("python3 -m scripts.check_sbom_denylist") < action.index("cosign sign")


def test_an_image_gets_its_tags_only_after_the_deny_list_and_the_signature() -> None:
    """The build pushes a digest without tags, so a denied image is never under a tag."""
    root = Path(__file__).resolve().parents[2]
    action = (root / ".github/actions/publish-image/action.yml").read_text(encoding="utf-8")
    build = action[action.index("id: build") : action.index("SBOM (CycloneDX)")]
    assert "push-by-digest=true" in build
    assert 'type=image,"name=' in build  # quoted: unquoted, a second package name is dropped
    assert "tags:" not in build
    tagging = action.index("docker buildx imagetools create")
    assert action.index("python3 -m scripts.check_sbom_denylist") < tagging
    assert action.index("cosign sign") < tagging
    assert action.index("cosign attest") < tagging
    assert tagging < action.index("docker buildx imagetools inspect")  # each tag is checked
