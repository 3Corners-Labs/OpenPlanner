r"""Assemble the offline release bundle of one release (ADR 0116 point 11).

An installation without a route to GitHub or the registry takes a release from one archive::

    openplanner-bundle-X.Y.Z.tar
      (the first four entries are the small ones a host reads to announce the release)
      bundle.env              VERSION, LINE, the two image names and their registry digests
      index.json              the release index the worker reads (``UPDATE_INDEX_URL``)
      support.json            the signed support index of the release, and its Sigstore bundle
      images/app.tar          the application image as ``docker save`` writes it (OCI layout)
      images/proxy.tar        the HTTPS proxy image
      sbom.cdx.json, sbom-proxy.cdx.json
      openplanner-X.Y.Z.tgz   the Helm chart
      release-notes.md
      SHA256SUMS              one line per file above, and its Sigstore bundle

``SHA256SUMS`` is signed keyless by the release job, with the identity that signs the images
(ADR 0006), so a host that trusts the images trusts the bundle with the same certificate
identity, offline (``scripts/bundle-lib.sh``). The release job fills a directory with the files,
then::

    python -m scripts.release_bundle prepare DIR --version X.Y.Z --repository owner/name \\
        --app-image IMAGE --app-digest sha256:.. --proxy-image IMAGE --proxy-digest sha256:..
    cosign sign-blob --yes --bundle DIR/SHA256SUMS.sigstore.json DIR/SHA256SUMS
    python -m scripts.release_bundle pack DIR openplanner-bundle-X.Y.Z.tar

``prepare`` refuses a directory that lacks one of the files; ``pack`` refuses one whose
checksums are missing or do not match, so an unsigned or altered bundle is never written.
"""

import argparse
import base64
import hashlib
import json
import re
import sys
import tarfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SUMS = "SHA256SUMS"
SUMS_SIGNATURE = "SHA256SUMS.sigstore.json"
REQUIRED = (
    "images/app.tar",
    "images/proxy.tar",
    "sbom.cdx.json",
    "sbom-proxy.cdx.json",
    "support.json",
    "support.json.sigstore.json",
    "release-notes.md",
)
_VERSION = re.compile(r"^(\d{1,6})\.(\d{1,6})\.(\d{1,6})$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_IMAGE = re.compile(r"^[a-z0-9./_-]+$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class BundleError(ValueError):
    """A bundle that cannot be made, with the reason."""


def bundle_name(version: str) -> str:
    """Return the file name of the bundle of ``version``."""
    return f"openplanner-bundle-{version}.tar"


def release_page(repository: str, version: str) -> str:
    """Return the GitHub release page of ``version``, the address the portal links to."""
    return f"https://github.com/{repository}/releases/tag/v{version}"


def make_index(
    version: str, repository: str, support: dict[str, Any], notes: str, published_at: datetime
) -> dict[str, Any]:
    """Return ``index.json``: the support lines of the release and the release itself.

    The worker reads it with the same rules as the GitHub list (``ReleaseIndex``), so the portal
    shows this release as available or running and the lines as they stood at the release.
    """
    lines = support.get("lines")
    if not isinstance(lines, list):
        raise BundleError("support.json has no lines")
    return {
        "policy": support.get("policy", ""),
        "lines": lines,
        "releases": [
            {
                "version": version,
                "url": release_page(repository, version),
                "published_at": published_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "notes": notes,
            }
        ],
    }


def bundle_env(
    version: str, app_image: str, app_digest: str, proxy_image: str, proxy_digest: str
) -> str:
    """Return ``bundle.env``: ``KEY=value`` lines the host reads with a pattern, never ``eval``."""
    major, minor = _VERSION.fullmatch(version).groups()[:2]  # type: ignore[union-attr]
    return (
        f"VERSION={version}\nLINE={major}.{minor}\n"
        f"APP_IMAGE={app_image}\nAPP_DIGEST={app_digest}\n"
        f"PROXY_IMAGE={proxy_image}\nPROXY_DIGEST={proxy_digest}\n"
    )


def files_of(root: Path) -> list[str]:
    """Return the bundle's files below ``root``, relative and sorted, without the sums."""
    return sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name not in (SUMS, SUMS_SIGNATURE)
    )


def checksums(root: Path) -> str:
    """Return ``SHA256SUMS`` for every file of ``root``, in the format ``sha256sum -c`` reads."""
    lines = []
    for name in files_of(root):
        digest = hashlib.sha256()
        with (root / name).open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        lines.append(f"{digest.hexdigest()}  {name}")
    return "\n".join(lines) + "\n"


def prepare(
    root: Path,
    *,
    version: str,
    repository: str,
    app_image: str,
    app_digest: str,
    proxy_image: str,
    proxy_digest: str,
    published_at: datetime,
) -> None:
    """Write ``bundle.env``, ``index.json`` and ``SHA256SUMS`` into ``root``.

    Raises:
        BundleError: An argument is malformed, or a required file is missing.
    """
    if not _VERSION.fullmatch(version):
        raise BundleError(f"{version!r} is not a release version (X.Y.Z)")
    if not _REPOSITORY.fullmatch(repository):
        raise BundleError(f"{repository!r} is not owner/name")
    for image in (app_image, proxy_image):
        if not _IMAGE.fullmatch(image):
            raise BundleError(f"{image!r} is not an image name")
    for digest in (app_digest, proxy_digest):
        if not _DIGEST.fullmatch(digest):
            raise BundleError(f"{digest!r} is not a sha256 digest")
    links = [path.name for path in root.rglob("*") if path.is_symlink()]
    if links:
        raise BundleError("links are not allowed in a bundle: " + ", ".join(links))
    missing = [name for name in REQUIRED if not (root / name).is_file()]
    if not list(root.glob("*.tgz")):
        missing.append("the Helm chart (*.tgz)")
    if missing:
        raise BundleError("missing: " + ", ".join(missing))
    support = json.loads((root / "support.json").read_text())
    notes = (root / "release-notes.md").read_text()
    index = make_index(version, repository, support, notes, published_at)
    (root / "index.json").write_text(json.dumps(index, indent=2) + "\n")
    (root / "bundle.env").write_text(
        bundle_env(version, app_image, app_digest, proxy_image, proxy_digest)
    )
    (root / SUMS).write_text(checksums(root))


def signed_digest(signature: Path) -> str:
    """Return the SHA-256 (hex) of the file that the Sigstore bundle ``signature`` signed.

    The signature itself is checked by ``cosign verify-blob`` (the release job right after
    this, and every host); this only ties the bundle to the sums that are packed.
    """
    try:
        digest = json.loads(signature.read_text())["messageSignature"]["messageDigest"]["digest"]
        return base64.b64decode(digest, validate=True).hex()
    except (ValueError, KeyError, TypeError) as exc:
        raise BundleError(f"{signature.name} is not a Sigstore bundle of a blob") from exc


def pack(root: Path, out: Path) -> None:
    """Write the bundle tar of ``root``; the same files always give the same bytes.

    Raises:
        BundleError: The sums or their signature are missing, the signature is not that of these
            sums, or a file differs from its sum.
    """
    for name in (SUMS, SUMS_SIGNATURE):
        if not (root / name).is_file():
            raise BundleError(f"{name} is missing: sign the sums before packing")
    if (root / SUMS).read_text() != checksums(root):
        raise BundleError("a file changed after its checksum was written")
    if (
        signed_digest(root / SUMS_SIGNATURE)
        != hashlib.sha256((root / SUMS).read_bytes()).hexdigest()
    ):
        raise BundleError(f"{SUMS_SIGNATURE} does not sign this {SUMS}: sign the sums again")
    # The small, signed members first: a host announces a release by reading only these
    # (``bundle_announce`` in scripts/bundle-lib.sh), long before it needs the images.
    head = [SUMS, SUMS_SIGNATURE, "bundle.env", "index.json"]
    members = [*head, *(name for name in files_of(root) if name not in head)]
    with tarfile.open(out, "w", format=tarfile.PAX_FORMAT) as archive:
        for name in members:
            info = archive.gettarinfo(str(root / name), arcname=name)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = 0
            info.mode = 0o644
            with (root / name).open("rb") as handle:
                archive.addfile(info, handle)


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``prepare`` or ``pack``; print the reason and return 1 when a bundle cannot be made."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("prepare", help="write bundle.env, index.json and SHA256SUMS")
    one.add_argument("root", type=Path)
    one.add_argument("--version", required=True)
    one.add_argument("--repository", required=True)
    one.add_argument("--app-image", required=True)
    one.add_argument("--app-digest", required=True)
    one.add_argument("--proxy-image", required=True)
    one.add_argument("--proxy-digest", required=True)
    one.add_argument("--published-at", help="RFC 3339; default: now")
    two = commands.add_parser("pack", help="write the tar of a prepared and signed directory")
    two.add_argument("root", type=Path)
    two.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            moment = (
                datetime.fromisoformat(args.published_at)
                if args.published_at
                else datetime.now(UTC)
            )
            prepare(
                args.root,
                version=args.version,
                repository=args.repository,
                app_image=args.app_image,
                app_digest=args.app_digest,
                proxy_image=args.proxy_image,
                proxy_digest=args.proxy_digest,
                published_at=moment,
            )
        else:
            pack(args.root, args.out)
    except (BundleError, OSError, ValueError) as exc:
        print(f"release_bundle: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
