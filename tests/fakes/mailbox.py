"""A fake test mailbox for the synthetic booking (ADR 0139): the token arrives on a chosen call."""

from collections.abc import Awaitable, Callable


class FakeMailbox:
    """The test mailbox of an environment, answering from a function.

    Args:
        token: Returns the token of the newest mail; called at every ``management_token``.
        delivers_from: The call (counted from 1) at which the mail arrives; earlier calls find
            none. A late mail is one that comes after the run stopped waiting.
        down: Whether every call raises, as an unreachable mailbox does.
    """

    def __init__(
        self,
        token: Callable[[], Awaitable[str | None]],
        *,
        delivers_from: int = 1,
        down: Exception | None = None,
    ) -> None:
        """Store the answer and the arrival."""
        self._token = token
        self._from = delivers_from
        self._down = down
        self.calls = 0
        self.cleared: list[str] = []

    async def management_token(self, address: str) -> str | None:
        """Return the token once the mail has arrived."""
        self.calls += 1
        if self._down:
            raise self._down
        return await self._token() if self.calls >= self._from else None

    async def clear(self, address: str) -> None:
        """Remember what was cleared; raise when the mailbox is down."""
        if self._down:
            raise self._down
        self.cleared.append(address)
