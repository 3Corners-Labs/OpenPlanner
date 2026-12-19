"""A vendored folder on disk for tests: ``manifest.json`` and, when asked, the file it names."""

import hashlib
import json
from pathlib import Path

from app.adapters.vendored_files import MANIFEST


def write_vendored(
    folder: Path,
    *,
    file: str = "f.js",
    content: bytes | None = None,
    checksum_of: bytes | None = None,
    sha256: str | None = None,
    checksum_version: str | None = None,
    name: str = "x",
    version: str = "1",
    source: str = "test",
) -> Path:
    """Write a manifest in ``folder`` (made if missing) and return its path.

    Args:
        folder: The vendored folder.
        file: The file name the manifest names (may be a path, to test the refusal).
        content: The file's bytes, written next to the manifest; ``None`` leaves it unplaced.
        checksum_of: Bytes whose SHA-256 is the manifest's checksum; ``None`` with no
            ``sha256`` writes no checksum.
        sha256: The checksum as given, in place of the hash of ``checksum_of``.
        checksum_version: The version the checksum is of; defaults to ``version``.
        name: The package's name.
        version: The pinned version.
        source: Where the file comes from.
    """
    folder.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, object] = {"name": name, "version": version, "source": source, "file": file}
    if sha256 is not None or checksum_of is not None:
        digest = sha256 or hashlib.sha256(checksum_of or b"").hexdigest()
        manifest["checksum"] = {"version": checksum_version or version, "sha256": digest}
    if content is not None:
        (folder / file).write_bytes(content)
    path = folder / MANIFEST
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path
