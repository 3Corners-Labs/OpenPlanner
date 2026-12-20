"""SMTP adapter for the ``MessageSender`` port (email channel).

Uses the standard library in a worker thread; no extra dependency. Each organisation's server
comes from its channel settings in the admin portal (ADR 0022); ``SMTP_HOST`` in the
environment is the fallback for organisations without one (development: Mailpit).

Failures are raised as ``IntegrationError`` with a short code, never the server's answer
(which can name the recipient):

    plaintext_refused  production without TLS and no host setting for a plain relay (ADR 0091)
    unreachable        DNS, refused, timeout, dropped connection        retried
    tls_failed         TLS handshake or certificate
    not_supported      server lacks STARTTLS or AUTH
    unauthorized       login refused
    sender_refused     MAIL FROM refused
    recipient_refused  every recipient refused
    rejected_<status>  any other SMTP reply                             retried if 4xx
    server_error       any other SMTP failure                           retried
"""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.domain.channels import ChannelKind
from app.domain.ports import IntegrationError, OutboundMessage

DEFAULT_TIMEOUT_SECONDS = 15.0
TRANSIENT, PERMANENT = 400, 500
"""SMTP reply classes: 4xx may succeed later, 5xx will not."""


@dataclass(frozen=True)
class SmtpConfig:
    """Where and how to deliver mail."""

    host: str
    port: int
    sender: str
    starttls: bool = False
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    implicit_tls: bool = False
    reply_to: str | None = None
    plaintext_allowed: bool = False
    """``False``, the default so that a new caller fails closed, makes the sender refuse a
    connection without TLS (ADR 0091 point 4); the factories in ``app/adapters/senders.py`` set it
    from ``Settings.smtp_plaintext_allowed``."""

    @property
    def plaintext(self) -> bool:
        """Whether mail goes to the server without TLS."""
        return not (self.starttls or self.implicit_tls)


def build_email(message: OutboundMessage, sender: str, reply_to: str | None = None) -> EmailMessage:
    """Return the MIME message: plain text, optional HTML alternative, attachments.

    Every message is marked ``Auto-Submitted: auto-generated`` (RFC 3834, ADR 0073) so
    autoresponders and spam filters know nobody typed it; ``Reply-To`` is set when given.
    """
    email = EmailMessage()
    email["From"] = sender
    email["To"] = message.recipient
    if reply_to:
        email["Reply-To"] = reply_to
    email["Subject"] = message.subject
    email["Date"] = formatdate(localtime=False)
    email["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1].strip("> "))
    email["Auto-Submitted"] = "auto-generated"
    email.set_content(message.text)
    if message.html is not None:
        email.add_alternative(message.html, subtype="html")
    for attachment in message.attachments:
        maintype, _, subtype = attachment.content_type.partition("/")
        email.add_attachment(
            attachment.data, maintype=maintype, subtype=subtype, filename=attachment.filename
        )
    return email


class SmtpMailSender:
    """Sends email messages over SMTP, optionally with STARTTLS and login."""

    def __init__(self, config: SmtpConfig) -> None:
        """Store the configuration."""
        self._config = config

    async def send(self, message: OutboundMessage) -> None:
        """Deliver an email message.

        Raises:
            ValueError: If the message is not for the email channel.
            IntegrationError: On delivery failure; ``retryable`` says whether a retry can help.
        """
        if message.channel is not ChannelKind.EMAIL:
            raise ValueError("SmtpMailSender only sends email")
        if self._config.plaintext and not self._config.plaintext_allowed:
            # Mail carries names and join links; refuse before a connection is opened (ADR 0091).
            raise IntegrationError("plaintext_refused", retryable=False)
        try:
            email = build_email(message, self._config.sender, self._config.reply_to)
            await asyncio.to_thread(self._deliver, email)
        except (smtplib.SMTPException, OSError) as error:
            raise classify(error) from None  # the server's answer may name the recipient

    def _deliver(self, email: EmailMessage) -> None:
        """Open a connection, secure and authenticate it if configured, and send."""
        config = self._config
        context = ssl.create_default_context()
        connection = (
            smtplib.SMTP_SSL(config.host, config.port, timeout=config.timeout, context=context)
            if config.implicit_tls
            else smtplib.SMTP(config.host, config.port, timeout=config.timeout)
        )
        with connection as smtp:
            if config.starttls and not config.implicit_tls:
                smtp.starttls(context=context)
            if config.username and config.password:
                smtp.login(config.username, config.password)
            smtp.send_message(email)


def classify(error: smtplib.SMTPException | OSError) -> IntegrationError:
    """Return the ``IntegrationError`` for an SMTP failure (see the module docstring).

    The order matters: ``SMTPException`` is an ``OSError`` and ``SSLError`` too.
    """
    if isinstance(error, ssl.SSLError):
        return IntegrationError("tls_failed", retryable=False)
    if isinstance(error, smtplib.SMTPNotSupportedError):
        return IntegrationError("not_supported", retryable=False)
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return IntegrationError("unauthorized", retryable=False)
    if isinstance(error, smtplib.SMTPSenderRefused):
        return IntegrationError("sender_refused", retryable=False)
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return IntegrationError("recipient_refused", retryable=False)
    if isinstance(error, smtplib.SMTPServerDisconnected | smtplib.SMTPConnectError):
        return IntegrationError("unreachable", retryable=True)
    if isinstance(error, smtplib.SMTPResponseException):
        status = error.smtp_code
        return IntegrationError(f"rejected_{status}", retryable=TRANSIENT <= status < PERMANENT)
    if isinstance(error, smtplib.SMTPException):
        return IntegrationError("server_error", retryable=True)
    return IntegrationError("unreachable", retryable=True)
