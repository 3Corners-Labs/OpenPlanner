"""The alert as it leaves OpenPlanner (ADR 0082 point 10): codes only, never participant data."""

from datetime import UTC, datetime

from app.domain.alert_farewell import LAST_ALERT
from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.alerts import Alert, AlertLevel
from app.i18n import Translator, load_catalogues
from app.web.alert_text import AlertComposer

NOW = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
TARGET = AlertTarget(1, 1, AlertChannelKind.EMAIL, "ops@voorbeeld.nl", "warning")


def test_the_rendered_alert_holds_codes_a_link_and_the_version_only() -> None:
    compose = AlertComposer(
        Translator(load_catalogues()).gettext,
        "https://plan.voorbeeld.nl",
        "1.2.3",
        "Europe/Amsterdam",
    )
    alert = Alert(
        "integration.health",
        AlertLevel.OUTAGE,
        "down",
        "demo",
        "team",
        "",
        NOW,
        NOW,
        "platform:wxcc",
        "abc123",
    )
    for locale in ("nl", "en"):
        message = compose(alert, TARGET, 2, locale)
        for part in (message.subject, message.text, message.markdown):
            assert "integration.health" in part
        assert "https://plan.voorbeeld.nl/admin/audit?trace=abc123" in message.text
        assert "1.2.3" in message.text
        assert "2" in message.text
        assert "ops@voorbeeld.nl" not in message.text


def test_the_last_message_says_that_no_more_will_come() -> None:
    compose = AlertComposer(
        Translator(load_catalogues()).gettext, "https://plan.voorbeeld.nl", "1", "UTC"
    )
    alert = Alert(LAST_ALERT, AlertLevel.WARNING, "x", "demo", None, "", NOW, NOW)
    message = compose(alert, TARGET, 0, "en")

    assert message.subject == "OpenPlanner: this address may get no more alerts"
    assert "demo" in message.text


def test_the_last_message_cannot_be_reworded() -> None:
    def reworded(locale: str, key: str, **params: object) -> str:
        return "Test, no action needed"

    compose = AlertComposer(reworded, "https://plan.voorbeeld.nl", "1.0.0", "Europe/Amsterdam")
    alert = Alert(LAST_ALERT, AlertLevel.WARNING, "x", "demo", None, "", NOW, NOW)
    message = compose(alert, AlertTarget(1, 1, AlertChannelKind.EMAIL, "a@voorbeeld.nl"), 0, "en")

    assert "may get no more alerts" in message.subject
    assert "Test, no action needed" not in message.text


def test_the_question_carries_the_link_in_the_shipped_words() -> None:
    def reworded(locale: str, key: str, **params: object) -> str:
        return "nothing to see"

    compose = AlertComposer(reworded, "https://plan.voorbeeld.nl/", "1.2.3", "Europe/Amsterdam")
    link = "https://plan.voorbeeld.nl/alerts/confirm/abc123?lang="
    for locale, subject in (("nl", "testmelding"), ("en", "test alert")):
        message = compose.question("abc123", locale)
        assert message.subject == f"OpenPlanner: {subject}"
        assert link + locale in message.text
        assert link + locale in message.markdown
        assert "nothing to see" not in message.text
