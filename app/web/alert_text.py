"""An alert written out for email and a Webex space (ADR 0082 points 9 and 10).

A fixed layout with i18n text blocks (ADR 0009: no editable template): the level, what the
alert is about (its action code), the reason code, the organisation and group slugs, since
when, how many reports were counted since the last message, the version and a link into the
portal. Never a name, address, note, join link or token: an alert holds none of those. The test
alert alone holds a link with a token, by which its recipient confirms (ADR 0162).
"""

from collections.abc import Callable
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from app.domain.alert_farewell import LAST_ALERT
from app.domain.alert_model import AlertTarget, RenderedAlert
from app.domain.alerts import (
    BOOKING_WAVE_EVENT,
    QUEUE_WAIT_EVENT,
    RECOVERY_EVENT,
    WORKER_ALERT,
    Alert,
    AlertLevel,
)
from app.domain.held_changes import ApprovalMode, HeldChange
from app.i18n import Translator, load_catalogues
from app.web.held_change_labels import HELD_LABELS

LEVEL_KEYS: dict[AlertLevel, str] = {
    AlertLevel.INFO: "alert.message.level.info",
    AlertLevel.WARNING: "alert.message.level.warning",
    AlertLevel.OUTAGE: "alert.message.level.outage",
}
"""The level in words; the catalogue keys are written out so the catalogue test finds them."""

Gettext = Callable[..., str]


CONFIRM_PATH = "/alerts/confirm"
"""The public page where a recipient confirms; the token follows it (ADR 0162)."""
STOP_PATH = "/alerts/stop"
"""The public page where a recipient stops a heavy change; the token follows it."""
STATUS_PATH = "/admin/settings"
"""Where *System status* lives; the worker alert leads there."""


def alert_path(alert: Alert) -> str:
    """Return where an alert leads in the portal, the same for the banner and a message.

    The worker alert leads to *System status*, a queue wait and work in recovery to the group's
    queue (where a supervisor lists and completes it), a wave of bookings to the list of
    the group's new bookings, an event in a trace to its chain in the log, and any other to the
    log's system problems (of its group).
    Whether the reader may open the log is the banner's own check.
    """
    if alert.action == WORKER_ALERT:
        return STATUS_PATH
    if alert.action in (QUEUE_WAIT_EVENT, RECOVERY_EVENT) and alert.group:
        return f"/admin/groups/{alert.group}/queue"
    if alert.action == BOOKING_WAVE_EVENT and alert.group:
        return f"/admin/groups/{alert.group}/agenda/new-bookings"
    if alert.trace_id:
        return f"/admin/audit?trace={alert.trace_id}"
    narrow = {
        "source": "system",
        "problems": "1",
        **({"group": alert.group} if alert.group else {}),
    }
    return f"/admin/audit?{urlencode(narrow)}"


def alert_link(base_url: str, alert: Alert) -> str:
    """Return the full address of ``alert_path`` for a message."""
    return f"{base_url.rstrip('/')}{alert_path(alert)}"


def compose_alert(
    alert: Alert,
    target: AlertTarget,
    suppressed: int,
    gettext: Gettext,
    *,
    base_url: str,
    version: str,
    when: str,
) -> RenderedAlert:
    """Return the subject, plain text and markdown of ``alert`` for ``target``.

    Args:
        alert: The open alert (codes only).
        target: Where it goes; its kind does not change the words.
        suppressed: Reports of the alert counted since the last message.
        gettext: Translates a key in the target's locale.
        base_url: The portal's public address, for the link.
        version: The running version.
        when: The alert's start, formatted at the edge.
    """
    level = gettext(LEVEL_KEYS[alert.level])
    if alert.action == LAST_ALERT:
        subject = gettext("alert.message.last.subject")
        lines = [
            gettext("alert.message.last.text"),
            gettext("alert.message.last.when", time=when),
        ]
        if alert.organisation:
            lines.append(gettext("alert.message.organisation", organisation=alert.organisation))
    else:
        subject = gettext("alert.message.subject", level=level, action=alert.action)
        lines = [
            gettext("alert.message.what", action=alert.action, reason=alert.reason or "-"),
            gettext("alert.message.since", time=when),
        ]
        if alert.organisation:
            lines.append(gettext("alert.message.organisation", organisation=alert.organisation))
        if alert.group:
            lines.append(gettext("alert.message.group", group=alert.group))
        if suppressed:
            lines.append(gettext("alert.message.repeated", count=suppressed))
    link = alert_link(base_url, alert)
    lines += [
        gettext("alert.message.link", link=link),
        gettext("alert.message.version", version=version),
    ]
    return _rendered(subject, lines)


def _rendered(subject: str, lines: list[str]) -> RenderedAlert:
    """Return the message of ``lines`` as plain text and as markdown for a space."""
    return RenderedAlert(subject, "\n".join(lines), f"**{subject}**\n\n" + "\n\n".join(lines))


class AlertComposer:
    """Writes the alerts and the question to a recipient out (``AlertWriter``).

    The last message to who may stop getting the alerts, the question whether they arrive and
    the message that a heavy change waits keep the shipped words: an administrator could
    otherwise reword them into nothing first (ADR 0162).

    Args:
        gettext: ``Translator.gettext`` (locale first).
        base_url: The portal's public address, for the links.
        version: The running version.
        timezone: The zone times are shown in (``ADMIN_TIMEZONE``).
    """

    def __init__(
        self, gettext: Callable[..., str], base_url: str, version: str, timezone: str
    ) -> None:
        """Store the parts and load the shipped words."""
        self._gettext = gettext
        self._base_url = base_url
        self._version = version
        self._zone = ZoneInfo(timezone)
        self._shipped = Translator(load_catalogues()).gettext

    def __call__(
        self, alert: Alert, target: AlertTarget, suppressed: int, locale: str
    ) -> RenderedAlert:
        """Return ``alert`` for ``target`` in ``locale``."""
        words: Gettext = self._shipped if alert.action == LAST_ALERT else self._gettext

        def translate(key: str, **params: object) -> str:
            return words(locale, key, **params)

        when = alert.since.astimezone(self._zone).strftime("%Y-%m-%d %H:%M")
        return compose_alert(
            alert,
            target,
            suppressed,
            translate,
            base_url=self._base_url,
            version=self._version,
            when=when,
        )

    def question(self, token: str, locale: str) -> RenderedAlert:
        """Return the test alert with the link that confirms its recipient."""
        link = f"{self._base_url.rstrip('/')}{CONFIRM_PATH}/{token}?lang={locale}"
        return _rendered(
            self._shipped(locale, "alert.message.test.subject"),
            [
                self._shipped(locale, "alert.message.test.text"),
                self._shipped(locale, "alert.message.test.confirm", link=link),
                self._shipped(locale, "alert.message.test.again"),
                self._shipped(locale, "alert.message.version", version=self._version),
            ],
        )

    def held(self, change: HeldChange, token: str, locale: str) -> RenderedAlert:
        """Return the message that a heavy change waits, with the link that stops it.

        It names what kind of change it is and the organisation. Who proposed it and what it
        changes stand in the portal: a message goes to addresses outside it.
        """
        shipped: Gettext = self._shipped

        def words(key: str, **params: str | int) -> str:
            return shipped(locale, key, **params)

        two = change.mode is ApprovalMode.TWO_PEOPLE
        hours = int(change.wait.total_seconds() // 3600)
        base = self._base_url.rstrip("/")
        lines = [
            words("alert.message.held.text"),
            words("alert.message.held.what", change=words(HELD_LABELS[change.kind])),
        ]
        if change.organisation:
            lines.append(words("alert.message.organisation", organisation=change.organisation))
        when = change.proposed_at.astimezone(self._zone).strftime("%Y-%m-%d %H:%M")
        lines += [
            words("alert.message.held.when", time=when),
            words("alert.message.held.two_people")
            if two
            else words("alert.message.held.one_administrator", hours=hours),
            words("alert.message.held.stop", link=f"{base}{STOP_PATH}/{token}?lang={locale}"),
            words("alert.message.held.portal", link=f"{base}/admin/approvals"),
            words("alert.message.version", version=self._version),
        ]
        return _rendered(words("alert.message.held.subject"), lines)
