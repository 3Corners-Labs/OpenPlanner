"""Every heavy change has a name, and its message says who approves (ADR 0162 step 4)."""

from dataclasses import replace
from datetime import timedelta

from app.domain.held_changes import ApprovalMode, HeldChange, HeldKind
from app.i18n import Translator, load_catalogues
from app.web.alert_text import AlertComposer
from app.web.held_change_labels import HELD_LABELS
from tests.support.domain import NOW

CHANGE = HeldChange(
    1,
    HeldKind.SUPERUSER_GRANT,
    None,
    ApprovalMode.ONE_ADMINISTRATOR,
    timedelta(hours=24),
    "sub-super",
    NOW,
    "salt",
    "hash",
)


def test_every_kind_has_a_name() -> None:
    assert HELD_LABELS.keys() == set(HeldKind)


def test_the_message_names_the_change_the_wait_and_the_link_and_not_who_proposed_it() -> None:
    reworded = lambda *_args, **_kwargs: "niets aan de hand"  # noqa: E731
    write = AlertComposer(reworded, "https://voorbeeld.nl/", "1.2.3", "Europe/Amsterdam")

    alone = write.held(CHANGE, "a1b2", "nl").text
    together = write.held(
        replace(CHANGE, mode=ApprovalMode.TWO_PEOPLE, organisation="demo"), "a1b2", "en"
    ).text

    assert "Iemand superuser maken" in alone
    assert "24 uur" in alone
    assert "zonder dat een tweede persoon meekijkt" in alone
    assert "https://voorbeeld.nl/alerts/stop/a1b2?lang=nl" in alone
    assert "sub-super" not in alone + together
    assert "niets aan de hand" not in alone
    assert "Another superuser has to approve it first." in together
    assert "demo" in together


def test_the_wait_of_one_administrator_is_never_called_two_people() -> None:
    texts = Translator(load_catalogues())

    for locale, claim in (("nl", "vier ogen"), ("en", "four eyes")):
        for key in (
            "admin.approvals.mode.one_administrator",
            "alert.message.held.one_administrator",
            "admin.audit.reason.without_second_person",
        ):
            assert claim not in texts.gettext(locale, key, hours=24).lower()
