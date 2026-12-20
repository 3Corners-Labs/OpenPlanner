"""A ``ProxyLog`` in memory: the proxy's log lines without its volume (ADR 0129 step 3)."""


class FakeProxyLog:
    """Hands out the lines it is given once, and keeps every line for the tail.

    Args:
        lines: The lines the proxy wrote, oldest first.
    """

    def __init__(self, *lines: str) -> None:
        """Store the lines; none is read yet."""
        self.lines = list(lines)
        self._unread = list(lines)

    def read_new(self) -> list[str]:
        """Return the lines not handed out yet."""
        unread, self._unread = self._unread, []
        return unread

    def tail(self, count: int) -> list[str]:
        """Return the last ``count`` lines, oldest first."""
        return self.lines[-count:] if count > 0 else []
