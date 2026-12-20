"""The signal *the link was followed, nobody entered the trial call* (ADR 0076 step 2)."""

from datetime import datetime, timedelta

from app.domain.calls import BookingEvent, EventKind, trial_unanswered_click
from tests.support.domain import NOW

LIMIT = timedelta(minutes=3)
FOLLOWED = NOW


def _nobody_entered(events: list[BookingEvent], now: datetime, limit: timedelta) -> bool:
    return trial_unanswered_click(events, now, limit) is not None


def _event(kind: EventKind, after: timedelta = timedelta(0), detail: str = "") -> BookingEvent:
    return BookingEvent(booking_id=1, at=NOW + after, kind=kind, detail=detail)


def test_no_signal_before_the_link_was_followed() -> None:
    events = [_event(EventKind.TRIAL_CREATED)]

    assert not _nobody_entered(events, NOW + timedelta(hours=1), LIMIT)


def test_no_signal_while_the_wait_is_not_over() -> None:
    events = [_event(EventKind.TRIAL_JOINED, detail="browser")]

    assert not _nobody_entered(events, FOLLOWED + timedelta(minutes=2), LIMIT)


def test_signal_once_the_wait_is_over_without_an_entry() -> None:
    events = [_event(EventKind.TRIAL_JOINED, detail="browser")]

    assert _nobody_entered(events, FOLLOWED + LIMIT, LIMIT)
    assert _nobody_entered(events, FOLLOWED + timedelta(hours=1), LIMIT)


def test_an_entry_after_the_click_clears_the_signal() -> None:
    events = [
        _event(EventKind.TRIAL_JOINED, detail="choice"),
        _event(EventKind.TRIAL_ENTERED, timedelta(minutes=5)),
    ]

    assert not _nobody_entered(events, FOLLOWED + timedelta(hours=1), LIMIT)


def test_an_entry_a_moment_before_the_click_is_recorded_counts_too() -> None:
    """Webex's event can reach us before the redirect's own record is written."""
    events = [
        _event(EventKind.TRIAL_ENTERED, timedelta(seconds=-5)),
        _event(EventKind.TRIAL_JOINED, detail="browser"),
    ]

    assert not _nobody_entered(events, FOLLOWED + timedelta(hours=1), LIMIT)


def test_a_host_in_the_trial_call_is_not_the_participant() -> None:
    events = [
        _event(EventKind.TRIAL_JOINED, detail="browser"),
        _event(EventKind.TRIAL_ENTERED, timedelta(minutes=1), detail="host"),
    ]

    assert _nobody_entered(events, FOLLOWED + timedelta(hours=1), LIMIT)


def test_no_signal_once_the_trial_meeting_is_deleted() -> None:
    """After the trial is over the timeline keeps the facts; the page stops warning."""
    events = [
        _event(EventKind.TRIAL_JOINED, detail="browser"),
        _event(EventKind.TRIAL_DELETED, timedelta(minutes=20)),
    ]

    assert not _nobody_entered(events, FOLLOWED + timedelta(hours=1), LIMIT)


def test_a_click_after_the_deletion_is_flagged_again() -> None:
    events = [
        _event(EventKind.TRIAL_JOINED, detail="browser"),
        _event(EventKind.TRIAL_DELETED, timedelta(minutes=20)),
        _event(EventKind.TRIAL_JOINED, timedelta(hours=2), detail="browser"),
    ]

    assert _nobody_entered(events, FOLLOWED + timedelta(hours=3), LIMIT)


def test_the_latest_click_decides() -> None:
    """An entry after a first click does not answer a second click that came later."""
    events = [
        _event(EventKind.TRIAL_JOINED, detail="browser"),
        _event(EventKind.TRIAL_ENTERED, timedelta(minutes=1)),
        _event(EventKind.TRIAL_JOINED, timedelta(minutes=30), detail="browser"),
    ]

    assert _nobody_entered(events, FOLLOWED + timedelta(minutes=34), LIMIT)
    assert not _nobody_entered(events, FOLLOWED + timedelta(minutes=32), LIMIT)


def test_an_entry_of_an_earlier_visit_does_not_answer_a_new_click() -> None:
    events = [
        _event(EventKind.TRIAL_JOINED, detail="browser"),
        _event(EventKind.TRIAL_ENTERED, timedelta(seconds=5)),
        _event(EventKind.TRIAL_LEFT, timedelta(seconds=20)),
        _event(EventKind.TRIAL_JOINED, timedelta(seconds=30), detail="browser"),
    ]

    assert _nobody_entered(events, NOW + timedelta(seconds=30) + LIMIT, LIMIT)


def test_an_entry_after_the_second_click_answers_it() -> None:
    events = [
        _event(EventKind.TRIAL_JOINED, detail="browser"),
        _event(EventKind.TRIAL_ENTERED, timedelta(seconds=5)),
        _event(EventKind.TRIAL_JOINED, timedelta(seconds=30), detail="browser"),
        _event(EventKind.TRIAL_ENTERED, timedelta(seconds=40)),
    ]

    assert not _nobody_entered(events, NOW + timedelta(hours=1), LIMIT)


def test_the_signal_names_the_click_it_holds_for() -> None:
    events = [
        _event(EventKind.TRIAL_JOINED, detail="browser"),
        _event(EventKind.TRIAL_JOINED, timedelta(minutes=1), detail="browser"),
    ]

    assert trial_unanswered_click(events, NOW + timedelta(hours=1), LIMIT) == NOW + timedelta(
        minutes=1
    )
    assert trial_unanswered_click(events, NOW + timedelta(minutes=2), LIMIT) is None
