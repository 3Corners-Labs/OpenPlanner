"""A release bundle built the way the release job builds it, for the script tests (ADR 0116)."""

import base64
import hashlib
import io
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path

from scripts import release_bundle

IMAGE = "ghcr.io/acme/openplanner"
DIGEST = "sha256:" + "a" * 64
REGEXP = "^https://github.com/acme/openplanner/"
SUPPORT = '{"policy": "p", "lines": [{"line": "1.4", "status": "supported", "until": null}]}'


def stand_in_signature(root: Path) -> None:
    """Write a Sigstore-shaped bundle that names the digest of the sums (the signature is fake)."""
    digest = base64.b64encode(hashlib.sha256((root / release_bundle.SUMS).read_bytes()).digest())
    body = {"messageSignature": {"messageDigest": {"digest": digest.decode()}}}
    (root / release_bundle.SUMS_SIGNATURE).write_text(json.dumps(body))


def make_bundle(directory: Path, version: str = "1.4.0") -> Path:
    """Write ``openplanner-bundle-<version>.tar`` into ``directory`` and return its path.

    The signature is a stand-in: the fake ``cosign`` accepts it unless the test says otherwise.
    """
    root = directory / f"build-{version}"
    (root / "images").mkdir(parents=True)
    contents = {
        "images/app.tar": f"app image {version}",
        "images/proxy.tar": f"proxy image {version}",
        "sbom.cdx.json": "{}",
        "sbom-proxy.cdx.json": "{}",
        "support.json": SUPPORT,
        "support.json.sigstore.json": "{}",
        "release-notes.md": "notes",
        f"openplanner-{version}.tgz": "chart",
    }
    for name, text in contents.items():
        (root / name).write_text(text)
    release_bundle.prepare(
        root,
        version=version,
        repository="acme/openplanner",
        app_image=IMAGE,
        app_digest=DIGEST,
        proxy_image=f"{IMAGE}-proxy",
        proxy_digest=DIGEST,
        published_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    stand_in_signature(root)
    target = directory / release_bundle.bundle_name(version)
    release_bundle.pack(root, target)
    return target


def rewrite(
    bundle: Path, *, change: dict[str, bytes] | None = None, drop: tuple[str, ...] = ()
) -> None:
    """Rewrite ``bundle``: members replaced, added or dropped; the sums stay as they were."""
    with tarfile.open(bundle) as archive:
        members = [(m, archive.extractfile(m).read() if m.isfile() else b"") for m in archive]  # type: ignore[union-attr]
    changed = dict(change or {})
    with tarfile.open(bundle, "w", format=tarfile.PAX_FORMAT) as archive:
        for member, data in members:
            if member.name in drop:
                continue
            data = changed.pop(member.name, data)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        for name, data in changed.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def add_member(bundle: Path, member: tarfile.TarInfo) -> None:
    """Append a special member (a link, an absolute name) to ``bundle``."""
    with tarfile.open(bundle, "a", format=tarfile.PAX_FORMAT) as archive:
        archive.addfile(member)
