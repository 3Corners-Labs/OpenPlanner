"""scripts/bundle-lib.sh: staging, verifying and loading an offline release bundle (ADR 0116)."""

import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from tests.fakes import updater_host
from tests.support.bundle import IMAGE, REGEXP, add_member, make_bundle, rewrite

LIB = Path(__file__).parents[2] / "scripts" / "bundle-lib.sh"
BASH = shutil.which("bash") or "/bin/bash"


class Lib:
    """Runs one function of the library with fake ``docker`` and ``cosign`` on the path."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "bin").mkdir()
        (root / "fakes").mkdir()
        for tool in ("docker", "cosign"):
            wrapper = root / "bin" / tool
            wrapper.write_text(
                f'#!/bin/sh\nexec "{sys.executable}" "{updater_host.__file__}" {tool} "$@"\n'
            )
            wrapper.chmod(0o755)

    def fail(self, operation: str) -> None:
        (self.root / "fakes" / "fail").write_text(operation + "\n")

    def call(self, function: str, *args: str) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "FAKE_HOST_DIR": str(self.root / "fakes"),
            "FAKE_PIN_FILE": str(self.root / "pins"),
        }
        script = f'OIDC_ISSUER=https://issuer.example; . "{LIB}"; {function} "$@"'
        return subprocess.run(  # noqa: S603 - fixed argv, no shell string from data
            [BASH, "-c", script, "bash", *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def calls(self) -> list[dict[str, object]]:
        log = self.root / "fakes" / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


@pytest.fixture
def lib(tmp_path: Path) -> Lib:
    (tmp_path / "pins").write_text("OPENPLANNER_IMAGE=x\n")
    return Lib(tmp_path)


def stage(lib: Lib, bundle: Path, version: str = "") -> subprocess.CompletedProcess[str]:
    return lib.call("bundle_stage", str(bundle), str(lib.root / "stage"), REGEXP, version)


def test_a_signed_bundle_is_staged_and_checked_against_the_workflow_identity(lib: Lib) -> None:
    bundle = make_bundle(lib.root)

    result = stage(lib, bundle, "1.4.0")

    assert result.returncode == 0, result.stderr
    assert (lib.root / "stage" / "images" / "app.tar").read_text() == "app image 1.4.0"
    verify = next(c for c in lib.calls() if c["tool"] == "cosign")
    assert verify["args"] == [
        "verify-blob",
        "--bundle",
        f"{lib.root}/stage/SHA256SUMS.sigstore.json",
        "--certificate-identity-regexp",
        REGEXP,
        "--certificate-oidc-issuer",
        "https://issuer.example",
        f"{lib.root}/stage/SHA256SUMS",
    ]


def test_a_signature_that_does_not_verify_refuses_the_bundle(lib: Lib) -> None:
    lib.fail("cosign")

    assert stage(lib, make_bundle(lib.root)).returncode == 1


def test_a_file_changed_after_signing_refuses_the_bundle(lib: Lib) -> None:
    bundle = make_bundle(lib.root)
    rewrite(bundle, change={"images/app.tar": b"evil image"})

    assert stage(lib, bundle).returncode == 1


def test_a_file_the_sums_do_not_list_refuses_the_bundle(lib: Lib) -> None:
    bundle = make_bundle(lib.root)
    rewrite(bundle, change={"extra.sh": b"echo hello"})

    assert stage(lib, bundle).returncode == 1


def test_a_bundle_is_checked_and_unpacked_from_a_private_copy(lib: Lib) -> None:
    bundle = make_bundle(lib.root)

    assert stage(lib, bundle).returncode == 0

    assert bundle.exists()  # the source stays as it was
    assert not (lib.root / "stage.tar").exists()  # and the copy is gone again


def test_a_signature_file_hidden_in_a_directory_is_not_exempt(lib: Lib) -> None:
    bundle = make_bundle(lib.root)
    rewrite(bundle, change={"images/SHA256SUMS": b"x"})

    assert stage(lib, bundle).returncode == 1


def test_a_head_member_that_is_a_link_is_refused_without_reading_the_archive(lib: Lib) -> None:
    bundle = make_bundle(lib.root)
    info = tarfile.TarInfo("index.json")
    info.type = tarfile.SYMTYPE
    info.linkname = "/etc/passwd"
    rewrite(bundle, drop=("index.json",))
    add_member(bundle, info)

    assert lib.call("bundle_announce", str(bundle), str(lib.root / "head"), REGEXP).returncode == 2


def test_a_bundle_without_its_signature_is_not_a_bundle(lib: Lib) -> None:
    bundle = make_bundle(lib.root)
    rewrite(bundle, drop=("SHA256SUMS.sigstore.json",))

    assert stage(lib, bundle).returncode == 1


@pytest.mark.parametrize(
    "member",
    [
        pytest.param(("../escape", tarfile.REGTYPE), id="parent"),
        pytest.param(("/abs/escape", tarfile.REGTYPE), id="absolute"),
        pytest.param(("link", tarfile.SYMTYPE), id="symlink"),
        pytest.param(("dev", tarfile.CHRTYPE), id="device"),
    ],
)
def test_a_member_that_could_leave_the_directory_is_never_unpacked(
    lib: Lib, member: tuple[str, bytes]
) -> None:
    bundle = make_bundle(lib.root)
    info = tarfile.TarInfo(member[0])
    info.type = member[1]
    info.linkname = "/etc/passwd"
    add_member(bundle, info)

    assert stage(lib, bundle).returncode == 2
    assert not list((lib.root / "stage").iterdir())  # nothing was unpacked
    assert not (lib.root.parent / "escape").exists()


def test_another_version_or_a_missing_file_is_not_usable(lib: Lib) -> None:
    bundle = make_bundle(lib.root, "1.4.0")

    assert stage(lib, bundle, "1.5.0").returncode == 2
    assert stage(lib, lib.root / "missing.tar").returncode == 2


def test_the_images_are_loaded_tagged_and_removed(lib: Lib) -> None:
    assert stage(lib, make_bundle(lib.root)).returncode == 0

    result = lib.call("bundle_load", str(lib.root / "stage"), IMAGE, f"{IMAGE}-proxy", "1")

    assert result.returncode == 0, result.stderr
    docker = [c["args"] for c in lib.calls() if c["tool"] == "docker"]
    loaded = [a for a in docker if a[0] == "load"]
    tagged = [a[-1] for a in docker if a[0] == "tag"]
    assert [a[-1].rsplit("/", 1)[-1] for a in loaded] == ["app.tar", "proxy.tar"]
    assert tagged == [f"{IMAGE}:1.4.0", f"{IMAGE}-proxy:1.4.0"]
    assert not list((lib.root / "stage" / "images").iterdir())


def test_without_the_proxy_only_the_application_image_is_loaded(lib: Lib) -> None:
    stage(lib, make_bundle(lib.root))

    lib.call("bundle_load", str(lib.root / "stage"), IMAGE, f"{IMAGE}-proxy", "0")

    docker = [c["args"] for c in lib.calls() if c["tool"] == "docker"]
    assert [a[-1].rsplit("/", 1)[-1] for a in docker if a[0] == "load"] == ["app.tar"]


def test_a_failing_load_is_reported(lib: Lib) -> None:
    stage(lib, make_bundle(lib.root))
    lib.fail("load")

    assert (
        lib.call("bundle_load", str(lib.root / "stage"), IMAGE, f"{IMAGE}-proxy", "1").returncode
        == 1
    )


def test_the_head_alone_announces_a_release(lib: Lib) -> None:
    bundle = make_bundle(lib.root)

    result = lib.call("bundle_announce", str(bundle), str(lib.root / "head"), REGEXP)

    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in (lib.root / "head").iterdir()) == [
        "SHA256SUMS",
        "SHA256SUMS.sigstore.json",
        "bundle.env",
        "index.json",
    ]


def test_a_head_with_a_changed_index_is_refused(lib: Lib) -> None:
    bundle = make_bundle(lib.root)
    rewrite(bundle, change={"index.json": b'{"releases": []}'})

    assert lib.call("bundle_announce", str(bundle), str(lib.root / "head"), REGEXP).returncode == 1
