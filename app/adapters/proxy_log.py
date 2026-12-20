"""``ProxyLog`` on the proxy's volume: ``<proxy-status>/proxy.log`` (ADR 0129 step 3).

Caddy writes the file (its ``log openplanner``, JSON, rolled at 1 MiB) and the proxy's entrypoint
appends its own lines; web and the worker mount the volume read-only. The worker keeps where it
stopped: the file's inode and offset. A new inode (Caddy rolled the file) first finishes the
rolled file, found beside it by that inode (``proxy-<time>.log``), then starts the new one at 0;
a shorter file starts again at 0; at most ``READ_MAX`` bytes are read per call, and a part line
waits for its newline. The first call starts at the end, so a restarted worker does not pass the
history on again.

No call raises: a file that cannot be read is logged by the exception's type, never a line.
"""

import os
from pathlib import Path

import structlog

from app.domain.proxy_log import LINE_MAX, LOG_NAME

log = structlog.get_logger()

READ_MAX = 256 * 1024
"""The most bytes read per call: a guard, a busy proxy writes far less between two rounds."""


class FileProxyLog:
    """The proxy's log file in ``status_dir``.

    Args:
        status_dir: The proxy's volume, read-only here (``PROXY_STATUS_DIR``).
    """

    def __init__(self, status_dir: Path) -> None:
        """Store the path; nothing is read until the first call."""
        self._path = status_dir / LOG_NAME
        self._inode: int | None = None
        self._offset = 0
        self._started = False
        self._skipping = False  # inside a line longer than READ_MAX: drop up to its end

    def read_new(self) -> list[str]:
        """Return the whole lines written since the last call; none on the first call."""
        try:
            if not self._path.is_file():
                self._started, self._inode, self._offset = True, None, 0
                return []
            with self._path.open("rb") as file:
                stat = os.fstat(file.fileno())  # the file opened, not the path: a roll may race
                if not self._started:
                    self._started, self._inode, self._offset = True, stat.st_ino, stat.st_size
                    return []
                lines: list[str] = []
                if stat.st_ino != self._inode:
                    lines = self._rest_of_rolled()
                    self._inode, self._offset, self._skipping = stat.st_ino, 0, False
                elif stat.st_size < self._offset:  # cut short in place: start again
                    self._offset, self._skipping = 0, False
                file.seek(self._offset)
                return lines + self._take(file.read(READ_MAX))
        except OSError as exc:
            log.warning("proxy.log.unreadable", error=type(exc).__name__)
            return []

    def _rest_of_rolled(self) -> list[str]:
        """Return the lines still unread in the file Caddy rolled away (renamed beside it)."""
        if self._inode is None:
            return []
        for rolled in self._path.parent.glob(f"{self._path.stem}-*{self._path.suffix}"):
            with rolled.open("rb") as file:
                if os.fstat(file.fileno()).st_ino == self._inode:
                    # To its end, READ_MAX at a time: the file is closed and at most the roll size.
                    lines: list[str] = []
                    file.seek(self._offset)
                    while chunk := file.read(READ_MAX):
                        before = self._offset
                        lines += self._take(chunk)
                        file.seek(self._offset if self._offset > before else before + len(chunk))
                    return lines
        return []

    def _take(self, chunk: bytes) -> list[str]:
        """Return the whole lines of ``chunk`` read at the offset, and move the offset past them.

        A line longer than ``READ_MAX`` is not the proxy's: it is dropped up to its end, also
        when that end comes in a later read, so no part of it is taken for a line of its own.
        """
        start = 0
        if self._skipping:
            first = chunk.find(b"\n")
            if first < 0:
                self._offset += len(chunk)
                return []
            self._skipping, start = False, first + 1
        end = chunk.rfind(b"\n")
        if end < start:
            if len(chunk) - start >= READ_MAX:  # one line longer than READ_MAX: skipped
                self._offset += len(chunk)
                self._skipping = True
            else:
                self._offset += start  # the part line waits for its end
            return []
        self._offset += end + 1
        return _lines(chunk[start:end])

    def tail(self, count: int) -> list[str]:
        """Return the last ``count`` whole lines, oldest first."""
        try:
            if not self._path.is_file():
                return []
            size = self._path.stat().st_size
            with self._path.open("rb") as file:
                file.seek(max(0, size - (count + 1) * LINE_MAX))
                chunk = file.read()
        except OSError as exc:
            log.warning("proxy.log.unreadable", error=type(exc).__name__)
            return []
        lines = _lines(chunk[: chunk.rfind(b"\n")] if b"\n" in chunk else b"")
        if size > len(chunk) and lines:
            lines = lines[1:]  # the first may be cut at its start
        return lines[-count:] if count > 0 else []


def _lines(data: bytes) -> list[str]:
    """Return the non-empty lines of ``data``, decoded (invalid bytes replaced)."""
    return [line for line in data.decode("utf-8", errors="replace").split("\n") if line.strip()]
