"""Fake of ``ProxyVolume``: the settings document out, the proxy's report in (ADR 0129 step 2)."""


class FakeProxyVolume:
    """Keeps the document web wrote and the report a test lets the proxy write."""

    def __init__(self, report: str | None = None) -> None:
        self.document: str | None = None
        self.writes = 0
        self.report = report

    def write_document(self, text: str) -> None:
        """Keep ``text`` as the document and count the write."""
        self.document = text
        self.writes += 1

    def read_report(self) -> str | None:
        """Return the report the test set."""
        return self.report


def report_text(
    *,
    result: str = "applied",
    reason: str = "",
    seen: str = "",
    applied: str = "",
    host_networks: str = "10.20.30.0/28 192.0.2.10",
    trusted_networks: str = "10.20.30.0/28 192.0.2.10",
    locked: str = "",
    read_header: int = 10,
    protocol_networks: str = "",
    waf_mode: str = "detect",
    waf_floor: str = "detect",
) -> str:
    """Return a report as the proxy's entrypoint writes it.

    ``waf_mode=""`` writes the report of an image before step 4, without a WAF.
    """
    return "\n".join(
        [
            "version=1",
            "written_at=2026-01-01T08:00:00Z",
            f"result={result}",
            f"reason={reason}",
            f"seen={seen}",
            f"applied={applied}",
            f"host_networks={host_networks}",
            f"trusted_networks={trusted_networks}",
            f"locked={locked}",
            f"proxy_protocol_networks={protocol_networks}",
            f"read_header_timeout={read_header}",
            "read_header_timeout_max=10",
            "read_body_timeout=30",
            "read_body_timeout_max=30",
            "write_timeout=60",
            "write_timeout_max=60",
            "idle_timeout=120",
            "idle_timeout_max=120",
            *([f"waf_mode={waf_mode}", f"waf_mode_floor={waf_floor}"] if waf_mode else []),
            "",
        ]
    )
