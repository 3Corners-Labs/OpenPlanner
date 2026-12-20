"""The sentences of the pool staffing page about who holds a shortfall and who overlaps it."""

from datetime import UTC, datetime, time

from app.admin.pool_staffing_views import overlap_list, shortfall_list
from app.domain.pool_accounting import Shortfall
from app.domain.pool_overlap import ServiceOverlap, ServiceShare
from app.i18n import Translator, load_catalogues
from app.web.locale import RequestLocale

START = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
SHORT = Shortfall(START, datetime(2026, 1, 5, 9, 0, tzinfo=UTC), 1, 3)


TRANSLATOR = Translator(load_catalogues())


def locale(code: str) -> RequestLocale:
    return RequestLocale(TRANSLATOR.bind(code), remember=False, translator=TRANSLATOR)


def test_holders_are_named_counted_and_the_unnamed_get_a_phrase() -> None:
    shares = ((ServiceShare(1, 1), ServiceShare(2, 1), ServiceShare(None, 1)),)

    english = shortfall_list((SHORT,), 1, "Europe/Amsterdam", locale("en"), shares, {1: "Intake"})
    dutch = shortfall_list((SHORT,), 1, "Europe/Amsterdam", locale("nl"), shares, {1: "Intake"})

    assert english.rows[0].holders == (
        "Held by Intake: 1, a service that is no longer in use: 1, work without an appointment: 1."
    )
    assert dutch.rows[0].holders == (
        "Bezet door Intake: 1, een dienst die niet meer in gebruik is: 1, werk zonder afspraak: 1."
    )


def test_a_shortfall_without_a_holder_has_no_holders_sentence() -> None:
    found = shortfall_list((SHORT,), 1, "Europe/Amsterdam", locale("en"), ((),), {})

    assert found.rows[0].holders == ""


def test_an_overlap_names_the_service_the_weekday_and_the_hours() -> None:
    found = (
        ServiceOverlap(1, time(11, 0), time(12, 0), 5),
        ServiceOverlap(2, time(9), time(10), 6),
    )

    english = overlap_list(found, {5: "Intake"}, locale("en"))
    dutch = overlap_list(found[:1], {5: "Intake"}, locale("nl"))

    assert english[0] == "Intake also has its own staffing on Tuesday 11:00–12:00."
    assert english[1].startswith("a service that is no longer in use also has")
    assert dutch == ("Intake heeft op dinsdag 11:00–12:00 ook eigen bezetting.",)
