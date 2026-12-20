"""Which cause a refused "schedule on behalf of the host" has, worked out from follow-up reads."""

import pytest

from app.domain.scheduling_refusal import (
    HostAccount,
    RefusalCause,
    reads_account,
    reads_host,
    refusal_cause,
)

NO_USER = HostAccount(found=False)
ATTENDEE = HostAccount(found=True)
HOST = HostAccount(found=True, host_sites=("acme.webex.com",))


@pytest.mark.parametrize("status", [401, 403])
def test_an_app_that_may_not_read_meetings_at_all_is_not_authorised(status: int) -> None:
    assert refusal_cause(status, None, None) is RefusalCause.NOT_AUTHORISED
    assert refusal_cause(status, 403, NO_USER) is RefusalCause.NOT_AUTHORISED


@pytest.mark.parametrize("status", [None, 429, 500, 404])
def test_without_a_clear_answer_about_the_app_the_cause_stays_unknown(status: int | None) -> None:
    assert refusal_cause(status, 403, NO_USER) is RefusalCause.UNKNOWN


@pytest.mark.parametrize("status", [None, 401, 429, 503])
def test_without_a_clear_answer_about_the_host_the_cause_stays_unknown(status: int | None) -> None:
    assert refusal_cause(200, status, NO_USER) is RefusalCause.UNKNOWN


@pytest.mark.parametrize("account", [None, HOST])
def test_an_app_that_reads_the_hosts_meetings_but_may_not_write_lacks_the_write_scope(
    account: HostAccount | None,
) -> None:
    assert refusal_cause(200, 200, account) is RefusalCause.WRITE_SCOPE


@pytest.mark.parametrize("status", [200, 400, 403, 404])
def test_an_account_that_is_no_user_or_no_host_wins_over_what_the_host_read_said(
    status: int,
) -> None:
    assert refusal_cause(200, status, NO_USER) is RefusalCause.HOST_NOT_IN_ORGANISATION
    assert refusal_cause(200, status, ATTENDEE) is RefusalCause.HOST_NO_LICENCE


@pytest.mark.parametrize("status", [400, 403, 404])
def test_a_refusal_for_this_host_only_is_about_the_host(status: int) -> None:
    assert refusal_cause(200, status, None) is RefusalCause.HOST
    assert refusal_cause(200, status, HOST) is RefusalCause.HOST_SITE


def test_the_host_is_asked_about_only_when_the_app_itself_reads() -> None:
    assert reads_host(200)
    assert not any(reads_host(status) for status in (None, 401, 403, 404, 500))


def test_the_account_is_asked_for_only_after_a_clear_answer_about_the_host() -> None:
    assert all(reads_account(status) for status in (200, 400, 403, 404))
    assert not any(reads_account(status) for status in (None, 401, 429, 500))
