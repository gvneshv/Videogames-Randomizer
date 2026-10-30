"""Sending one e-mail with one attachment: the only mail the project ever sends, used by `python -m app.account.export --email`.

The site itself sends no mail and keeps no addresses.
An address is typed by the operator, used for this one message and not stored anywhere by us
(the mail provider's own logs are outside our control, which is why the privacy policy says so).

Settings are read when a message is sent, not at import, so tests and `.env` changes apply without restarting anything.
"""

from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage

from app.config import settings

# Deliberately plain: one "@", no spaces, no angle brackets or commas, something with a dot after the "@".
# It is a typo guard and a header-injection guard (a newline in an address could add headers), not a full RFC 5322 parser; the mail server has the final say.
_ADDRESS_RE = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")
_TIMEOUT_SECONDS = 30


class MailError(Exception):
    """The message could not be handed to the mail server.
    The text is safe to show the operator; it never contains the password."""


def is_valid_address(address: str) -> bool:
    return bool(_ADDRESS_RE.fullmatch(address))


def sender() -> str:
    """The From address: SMTP_FROM, else CONTACT_EMAIL.
    Empty when neither is set."""
    return settings.smtp_from or settings.contact_email


def configuration_problem() -> str | None:
    """Why mail cannot be sent with the current settings, or None when it can.
    Checked before any work is done, so nothing is built for a message that cannot leave."""
    if not settings.smtp_host:
        return "Mail is not set up: SMTP_HOST is empty (see .env.example)."
    if not is_valid_address(sender()):
        return "Mail needs a sender: set SMTP_FROM (or CONTACT_EMAIL) to an address."
    return None


def send_with_attachment(to: str, subject: str, body: str, filename: str, payload: bytes) -> None:
    """Send `payload` as an attachment named `filename`.
    Raises MailError if the address is bad, mail is not set up, or the server refuses."""
    if not is_valid_address(to):
        raise MailError("That does not look like an e-mail address.")
    problem = configuration_problem()
    if problem:
        raise MailError(problem)

    message = EmailMessage()
    message["From"] = sender()
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    message.add_attachment(payload, maintype="application", subtype="zip", filename=filename)

    try:
        if settings.smtp_security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=_TIMEOUT_SECONDS, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=_TIMEOUT_SECONDS)
        with server:
            if settings.smtp_security == "starttls":
                server.starttls(context=ssl.create_default_context())  # certificate and host name are verified
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
    except (smtplib.SMTPException, OSError) as error:
        # Only the exception type and the server's own words: never the settings, so the password cannot end up on the terminal or in a log.
        raise MailError(f"The mail server did not take the message ({type(error).__name__}: {error}).") from None
