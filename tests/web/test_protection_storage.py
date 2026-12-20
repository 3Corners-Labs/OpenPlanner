"""The rate limiter's storage is a setting, so two web processes can share their counts (ADR 0036).

The default keeps the counters in the process; a shared store is chosen by the host with
``RATE_LIMIT_STORAGE_URI``. The tests use a registered test scheme as the shared store.
"""

from collections import Counter
from collections.abc import Iterator
from typing import ClassVar

import pytest
from limits.errors import ConfigurationError
from limits.storage import MemoryStorage
from pydantic import SecretStr, ValidationError

from app.config import Settings
from app.web.protection import RateLimits, configure_rate_limits, limiter, within_webhook_limit

SHARED: Counter[str] = Counter()
"""The counts of the stand-in for a store that two processes share."""

EXPIRATIONS: dict[str, float] = {}
"""When those counts end; a networked store keeps them with the counts."""


class _SharedStorage(MemoryStorage):
    """A memory storage whose counters live outside the instance, like a networked store."""

    STORAGE_SCHEME: ClassVar[list[str]] = ["sharedtest"]

    def __init__(self, uri: str | None = None, **options: object) -> None:
        super().__init__(uri, **options)
        self.storage = SHARED
        self.expirations = EXPIRATIONS


@pytest.fixture(autouse=True)
def _restore_memory() -> Iterator[None]:
    SHARED.clear()
    EXPIRATIONS.clear()
    yield
    configure_rate_limits(RateLimits(), enabled=False)


def test_default_storage_is_memory() -> None:
    configure_rate_limits(RateLimits(), enabled=True)

    assert isinstance(limiter.limiter.storage, MemoryStorage)
    assert Settings(environment="dev").rate_limit_storage_uri is None


def test_two_limiters_on_one_storage_share_their_counts() -> None:
    limits = RateLimits(webhooks="2/minute")
    configure_rate_limits(limits, enabled=True, storage_uri=SecretStr("sharedtest://"))
    assert within_webhook_limit("webex", "acme", "192.0.2.1")
    first_process = limiter.limiter.storage

    configure_rate_limits(limits, enabled=True, storage_uri=SecretStr("sharedtest://"))
    second_process = limiter.limiter.storage

    assert first_process is not second_process
    assert within_webhook_limit("webex", "acme", "192.0.2.1")
    assert not within_webhook_limit("webex", "acme", "192.0.2.1")


def test_starting_a_process_does_not_clear_a_shared_store() -> None:
    limits = RateLimits(webhooks="1/minute")
    configure_rate_limits(limits, enabled=True, storage_uri=SecretStr("sharedtest://"))
    assert within_webhook_limit("webex", "acme", "192.0.2.2")

    configure_rate_limits(limits, enabled=True, storage_uri=SecretStr("sharedtest://"))

    assert not within_webhook_limit("webex", "acme", "192.0.2.2")


def test_the_process_local_store_is_cleared_when_limits_are_configured() -> None:
    limits = RateLimits(webhooks="1/minute")
    configure_rate_limits(limits, enabled=True)
    assert within_webhook_limit("webex", "acme", "192.0.2.3")

    configure_rate_limits(limits, enabled=True)

    assert within_webhook_limit("webex", "acme", "192.0.2.3")


def test_an_unknown_scheme_is_refused_at_start() -> None:
    with pytest.raises(ValidationError, match="rate_limit_storage_uri"):
        Settings(environment="dev", rate_limit_storage_uri="nosuchstore://host")


def test_the_uri_is_not_part_of_the_settings_repr() -> None:
    settings = Settings(environment="dev", rate_limit_storage_uri="sharedtest://user:pw@host")

    assert "pw@host" not in repr(settings)


def test_a_store_that_cannot_be_built_changes_nothing_else() -> None:
    configure_rate_limits(RateLimits(), enabled=True)

    with pytest.raises(ConfigurationError, match="unknown storage scheme"):
        configure_rate_limits(RateLimits(), enabled=False, storage_uri=SecretStr("nope://x"))

    assert limiter.enabled is True
