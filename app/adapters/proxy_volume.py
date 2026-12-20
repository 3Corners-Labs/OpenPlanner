"""``ProxyVolume`` on two directories: the settings document out, the proxy's report in (ADR 0129).

- ``<portal-certs>/proxy-settings`` (mode 644): the document web writes, through a temporary
  name and a rename, next to the certificate pair of ADR 0070 on the volume the proxy reads.
- ``<proxy-status>/state``: the report the proxy writes after every start and reload, on a
  volume of its own that web mounts read-only, so the proxy never writes where the key lives.

Neither call raises: a volume that cannot be written or read is logged by the exception's type
(never a path's content), and the page says the proxy has no report.
"""

from pathlib import Path

import structlog

from app.adapters.certificate_volume import write_atomically
from app.domain.proxy_settings import DOCUMENT_NAME, REPORT_NAME

log = structlog.get_logger()

_PUBLIC = 0o644
MAX_REPORT_BYTES = 16 * 1024
"""A report is a few hundred bytes; anything far larger is not the proxy's and is not read."""


class FileProxyVolume:
    """The document in ``document_dir`` and the report in ``report_dir``.

    Args:
        document_dir: The volume shared with the proxy (``TLS_PORTAL_CERTIFICATE_DIR``).
        report_dir: The proxy's own volume, read-only here (``PROXY_STATUS_DIR``).
    """

    def __init__(self, document_dir: Path, report_dir: Path) -> None:
        """Store the directories; nothing is read or written yet."""
        self._document = document_dir / DOCUMENT_NAME
        self._report = report_dir / REPORT_NAME

    def write_document(self, text: str) -> None:
        """Replace the document unless it already holds ``text``."""
        try:
            if self._document.is_file() and self._document.read_text() == text:
                return
            self._document.parent.mkdir(parents=True, exist_ok=True)
            write_atomically(self._document, text, _PUBLIC)
        except OSError as exc:
            log.warning("proxy.document.write_failed", error=type(exc).__name__)
            return
        log.info("proxy.document.written")

    def read_report(self) -> str | None:
        """Return the report as the proxy wrote it, or ``None`` when there is none to read."""
        try:
            if not self._report.is_file() or self._report.stat().st_size > MAX_REPORT_BYTES:
                return None
            return self._report.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            log.warning("proxy.report.unreadable", error=type(exc).__name__)
            return None
