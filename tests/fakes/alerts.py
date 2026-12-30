"""A fake of the text side of alerts: an alert as its codes, a question as its token."""

from app.domain.alert_model import AlertTarget, RenderedAlert
from app.domain.alerts import Alert
from app.domain.held_changes import HeldChange


class FakeAlertWriter:
    """``AlertWriter`` without catalogue texts; keeps the tokens of the questions it wrote."""

    def __init__(self) -> None:
        self.tokens: list[str] = []
        self.locales: list[str] = []

    def __call__(
        self, alert: Alert, target: AlertTarget, suppressed: int, locale: str
    ) -> RenderedAlert:
        text = f"{alert.action}|{alert.reason}|{alert.organisation}|{suppressed}|{locale}"
        return RenderedAlert(alert.action, text, text)

    def question(self, token: str, locale: str) -> RenderedAlert:
        self.tokens.append(token)
        self.locales.append(locale)
        return RenderedAlert("question", f"question|{locale}", f"question|{locale}")

    def held(self, change: HeldChange, token: str, locale: str) -> RenderedAlert:
        self.tokens.append(token)
        text = f"held|{change.kind.value}|{change.mode.value}|{locale}"
        return RenderedAlert("held", text, text)
