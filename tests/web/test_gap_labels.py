"""The sentences of the reasons a booking has no meeting (ADR 0139 point 3)."""

from app.domain.meeting_gap import MeetingGap
from app.web.gap_labels import GAP_LABELS, gap_view


def test_every_code_has_a_catalogue_key_and_a_tone() -> None:
    assert set(GAP_LABELS) == set(MeetingGap)
    assert {tone for _, tone in GAP_LABELS.values()} == {"warning", "info"}


def test_by_design_and_waiting_are_notes_the_rest_ask_for_action() -> None:
    notes = {gap for gap, (_, tone) in GAP_LABELS.items() if tone == "info"}
    assert notes == {MeetingGap.NOT_A_VIDEO_CALL, MeetingGap.JOB_PENDING}


def test_no_gap_shows_nothing() -> None:
    assert gap_view(None, str) is None
    view = gap_view(MeetingGap.NO_JOB, str)
    assert view is not None
    assert view.tone == "warning"
