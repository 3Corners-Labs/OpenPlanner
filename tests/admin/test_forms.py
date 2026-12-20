"""Reading admin form values: dd-mm-yyyy dates and 24-hour times, whatever the browser locale."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from app.admin.forms import Field, FormData, refusal_message
from app.domain.errors import DomainError, ErrorCode
from app.i18n import Translator, load_catalogues

AMSTERDAM = ZoneInfo("Europe/Amsterdam")


def _form(values: dict[str, str]) -> FormData:
    return FormData(values, Translator(load_catalogues()).bind("nl"))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("09:00", time(9)), ("9:05", time(9, 5)), ("17.30", time(17, 30)), ("23:59", time(23, 59))],
)
def test_clock_reads_a_24_hour_time(raw: str, expected: time) -> None:
    form = _form({"opens": raw})

    assert form.clock("opens") == expected
    assert form.errors == []


@pytest.mark.parametrize("raw", ["", "24:00", "9:5", "12:00 PM", "09:00:00", "noon"])
def test_clock_refuses_anything_else_with_the_hh_mm_message(raw: str) -> None:
    form = _form({"opens": raw})

    assert form.clock("opens") is None
    assert [(e.field, e.message) for e in form.errors] == [("opens", "Vul een tijd in als uu:mm.")]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("03-04-2026", date(2026, 4, 3)),
        ("3-4-2026", date(2026, 4, 3)),
        ("03/04/2026", date(2026, 4, 3)),
        ("3.4.2026", date(2026, 4, 3)),
        ("2026-04-03", date(2026, 4, 3)),  # ISO, as in links and older bookmarks
    ],
)
def test_day_reads_day_month_year(raw: str, expected: date) -> None:
    form = _form({"holiday_day": raw})

    assert form.day("holiday_day") == expected
    assert form.errors == []


@pytest.mark.parametrize("raw", ["", "31-02-2026", "04/03/26", "April 3", "2026-4-3"])
def test_day_refuses_anything_else_with_the_format_message(raw: str) -> None:
    form = _form({"holiday_day": raw})

    assert form.day("holiday_day") is None
    # The parse message, not the field's domain message ("already has a holiday").
    assert [(e.field, e.message) for e in form.errors] == [
        ("holiday_day", "Vul een datum in als dd-mm-jjjj.")
    ]


@pytest.mark.parametrize(
    ("value", "shown"),
    [("2026-04-03", "03-04-2026"), ("3-4-2026", "3-4-2026"), ("", ""), ("onzin", "onzin")],
)
def test_date_field_shows_iso_values_as_day_month_year(value: str, shown: str) -> None:
    assert Field("day", "Datum", "date", value).date_text == shown


def test_moment_joins_day_and_time_in_the_team_zone() -> None:
    form = _form({"ends_at": "01-07-2026", "ends_at_time": "18:30"})

    assert form.optional_moment("ends_at", AMSTERDAM) == datetime(2026, 7, 1, 16, 30, tzinfo=UTC)
    assert form.moment_value("ends_at") == "01-07-2026T18:30"


def test_moment_is_none_when_both_parts_are_empty() -> None:
    form = _form({"ends_at": "", "ends_at_time": ""})

    assert form.optional_moment("ends_at", AMSTERDAM) is None
    assert form.errors == []


@pytest.mark.parametrize(
    "values",
    [
        {"ends_at": "2026-07-01", "ends_at_time": ""},
        {"ends_at": "", "ends_at_time": "18:30"},
        {"ends_at": "morgen", "ends_at_time": "18:30"},
        {"ends_at": "2026-07-01", "ends_at_time": "6:30 PM"},
    ],
)
def test_moment_needs_a_valid_day_and_time(values: dict[str, str]) -> None:
    form = _form(values)

    assert form.optional_moment("ends_at", AMSTERDAM) is None
    assert [(e.field, e.message) for e in form.errors] == [
        ("ends_at", "Vul een datum (dd-mm-jjjj) en tijd (uu:mm) in.")
    ]


def test_moment_value_keeps_the_submitted_parts_or_falls_back() -> None:
    assert _form({"ends_at_time": "8:00"}).moment_value("ends_at") == "T8:00"
    assert _form({}).moment_value("ends_at", "2026-01-03T00:00") == "2026-01-03T00:00"


@pytest.mark.parametrize(
    ("raw", "expected"), [("0", 0), ("30", 30), ("007", 7), ("999999", 999999)]
)
def test_integer_reads_plain_ascii_digits(raw: str, expected: int) -> None:
    form = _form({"duration_minutes": raw})

    assert form.integer("duration_minutes") == expected
    assert form.errors == []


@pytest.mark.parametrize(
    "raw",
    ["²", "٣", "３０", "+5", "-5", "5.0", "1 2", "", "   ", "1000000", "abc"],
    ids=lambda raw: repr(raw),
)
def test_integer_refuses_anything_else_with_an_error_of_the_field_and_never_raises(
    raw: str,
) -> None:
    form = _form({"duration_minutes": raw})

    assert form.integer("duration_minutes") is None
    assert [e.field for e in form.errors] == ["duration_minutes"]
    assert form.errors[0].message


def test_optional_integer_is_none_without_an_error_when_empty() -> None:
    form = _form({"duration_minutes": "  "})

    assert form.optional_integer("duration_minutes") is None
    assert form.errors == []


def test_a_secret_is_read_as_typed_and_never_trimmed() -> None:
    form = _form({"secret": " pass word ", "name": " Acme "})

    assert form.secret("secret") == " pass word "
    assert form.text("name") == "Acme"  # every other input is trimmed


@pytest.mark.parametrize("raw", ["", "   ", "\t"])
def test_a_blank_secret_is_none_so_the_stored_one_is_kept(raw: str) -> None:
    assert _form({"secret": raw}).secret("secret") is None
    assert _form({}).secret("secret") is None


def test_value_reads_a_secret_as_typed_and_anything_else_trimmed() -> None:
    form = _form({"a": " x ", "b": "  "})

    assert form.value("a", secret=True) == " x "
    assert form.value("a", secret=False) == "x"
    assert form.value("b", secret=True) is None  # a blank secret keeps the stored one
    assert form.value("b", secret=False) == ""


def test_the_production_hold_of_the_call_page_names_its_own_rule() -> None:
    """ADR 0123 point 18: the refusal says what the host records, not the general sentence."""
    combination = DomainError(ErrorCode.SETTING_COMBINATION, "embedded_call_enabled")

    assert refusal_message("embedded_call_enabled", combination) == (
        "admin.form.error.embedded_call_production_hold"
    )
    assert refusal_message("storage_critical_free_percent", combination) == (
        "admin.form.error.setting_combination"
    )
    invalid = DomainError(ErrorCode.SETTING_INVALID, "embedded_call_enabled")
    assert refusal_message("embedded_call_enabled", invalid) == "admin.form.error.setting_invalid"


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (ErrorCode.OWN_QUEUE_IN_USE, "houdt zijn eigen wachtrij"),
        (ErrorCode.CONTACT_CENTER_UNAVAILABLE, "geen koppeling"),
    ],
)
def test_the_refusals_of_the_kind_of_dispatch_are_linked_to_their_field_with_their_own_sentence(
    code: ErrorCode, text: str
) -> None:
    """ADR 0043: without a message of its own the settings form said only the general sentence."""
    form = _form({})

    form.refusal(DomainError(code, "dispatch_kind"))

    assert text in (form.error_for("dispatch_kind") or "")
