"""Sending a copy by e-mail (app/mailer.py and `export_account --email`).

The SMTP conversation is replaced by a recording fake: what matters here is who is addressed, what is attached, that the password stays off the terminal,
that a copy is never left on disk, and that nothing is built when mail cannot leave anyway.
"""

import email
import smtplib
import zipfile
from email import policy
from io import BytesIO

import pytest
from pydantic import ValidationError

from app import mailer
from app.account import export as export_account
from app.config import Settings, settings
from tests.ops.test_data_export import STEAMID, world  # noqa: F401  (the fixture is shared; pytest finds it by name)


class FakeSMTP:
    """Stands in for smtplib.SMTP / SMTP_SSL; every instance is recorded in `FakeSMTP.sent`."""

    instances: list["FakeSMTP"] = []
    fail_with: Exception | None = None

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout, self.context = host, port, timeout, context
        self.calls: list[str] = []
        self.message = None
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.calls.append("starttls")
        self.context = context

    def login(self, user, password):
        self.calls.append(f"login:{user}")
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with

    def send_message(self, message):
        self.calls.append("send")
        self.message = message


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_with = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(settings, "smtp_host", "mail.example.test")
    monkeypatch.setattr(settings, "smtp_port", 587)
    monkeypatch.setattr(settings, "smtp_security", "starttls")
    monkeypatch.setattr(settings, "smtp_username", "sender")
    monkeypatch.setattr(settings, "smtp_password", "hunter2-secret")
    monkeypatch.setattr(settings, "smtp_from", "")
    return FakeSMTP


@pytest.mark.parametrize("address", ["a@b.co", "first.last+tag@sub.example.org", "тест@пример.рф"])
def test_ordinary_addresses_are_accepted(address):
    assert mailer.is_valid_address(address)


@pytest.mark.parametrize("address", ["", "nobody", "a@b", "a b@c.de", "a@b.co\nBcc: x@y.zz", "a@b.co, c@d.ee", "<a@b.co>", "a@@b.co", '"a"@b.co'])
def test_malformed_or_dangerous_addresses_are_refused(address):
    assert not mailer.is_valid_address(address)


def test_the_message_goes_to_the_address_with_the_zip_attached(smtp, monkeypatch):
    monkeypatch.setattr(settings, "contact_email", "privacy@example.test")

    mailer.send_with_attachment("person@example.com", "Subject", "Body text", "123.zip", b"PK-bytes")

    [server] = smtp.instances
    assert server.calls == ["starttls", "login:sender", "send"]  # encrypted before the password is sent
    assert server.context is not None  # certificate checking is on
    message = email.message_from_bytes(server.message.as_bytes(), policy=policy.default)
    assert message["To"] == "person@example.com" and message["From"] == "privacy@example.test" and message["Subject"] == "Subject"
    [attachment] = list(message.iter_attachments())
    assert attachment.get_filename() == "123.zip" and attachment.get_content() == b"PK-bytes"


def test_ssl_mode_uses_the_ssl_connection(smtp, monkeypatch):
    monkeypatch.setattr(settings, "smtp_security", "ssl")
    monkeypatch.setattr(settings, "smtp_from", "me@example.test")
    mailer.send_with_attachment("person@example.com", "S", "B", "1.zip", b"x")
    assert smtp.instances[0].calls == ["login:sender", "send"]  # SSL from the first byte: no STARTTLS step


def test_a_server_without_a_login_is_not_asked_to_log_in(smtp, monkeypatch):
    monkeypatch.setattr(settings, "smtp_username", "")
    monkeypatch.setattr(settings, "smtp_from", "me@example.test")
    mailer.send_with_attachment("person@example.com", "S", "B", "1.zip", b"x")
    assert smtp.instances[0].calls == ["starttls", "send"]


def test_a_server_failure_becomes_a_mail_error_that_never_shows_the_password(smtp, monkeypatch):
    monkeypatch.setattr(settings, "smtp_from", "me@example.test")
    smtp.fail_with = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    with pytest.raises(mailer.MailError) as caught:
        mailer.send_with_attachment("person@example.com", "S", "B", "1.zip", b"x")
    assert "SMTPAuthenticationError" in str(caught.value) and "hunter2-secret" not in str(caught.value)


def test_an_unreachable_server_is_a_mail_error_too(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", 1)  # nothing listens there
    monkeypatch.setattr(settings, "smtp_security", "none")
    monkeypatch.setattr(settings, "smtp_from", "me@example.test")
    with pytest.raises(mailer.MailError):
        mailer.send_with_attachment("person@example.com", "S", "B", "1.zip", b"x")


def test_mail_that_is_not_set_up_says_so():
    assert "SMTP_HOST" in (mailer.configuration_problem() or "")


def test_a_sender_is_required(smtp, monkeypatch):
    monkeypatch.setattr(settings, "contact_email", "")
    assert "sender" in (mailer.configuration_problem() or "")


# ---- the setting that forbids plain SMTP to another machine -----------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "LOCALHOST"])
def test_plain_smtp_is_allowed_on_this_machine(host):
    assert Settings(_env_file=None, smtp_host=host, smtp_security="none").smtp_security == "none"  # type: ignore[call-arg]


def test_plain_smtp_to_another_machine_is_refused_at_start_up():
    with pytest.raises(ValidationError, match="SMTP_SECURITY=none"):
        Settings(_env_file=None, smtp_host="mail.example.test", smtp_security="none")  # type: ignore[call-arg]


def test_an_unknown_security_mode_is_refused():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, smtp_security="maybe")  # type: ignore[call-arg]


# ---- the command ---------------------------------------------------------------------------------------------------------------------------


def test_the_command_mails_the_copy_and_leaves_nothing_on_disk(world, smtp, tmp_path, monkeypatch, capsys):
    _, ids = world
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(settings, "smtp_from", "me@example.test")

    assert export_account.main(["--account-id", ids[STEAMID], "--email", "person@example.com"]) == 0

    [server] = smtp.instances
    message = email.message_from_bytes(server.message.as_bytes(), policy=policy.default)
    [attachment] = list(message.iter_attachments())
    assert attachment.get_filename() == f"{STEAMID}.zip"
    archive = zipfile.ZipFile(BytesIO(attachment.get_content()))
    assert "account.json" in archive.namelist()
    body_part = message.get_body()
    assert body_part is not None
    body = body_part.get_content()
    assert ids[STEAMID] not in body and STEAMID not in body  # the text names nothing; only the attachment holds data
    assert not (tmp_path / "exports").exists()
    out = capsys.readouterr().out
    assert "person@example.com" in out and ids[STEAMID] not in out


def test_the_interactive_run_asks_for_the_address(world, smtp, tmp_path, monkeypatch):
    _, ids = world
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(settings, "smtp_from", "me@example.test")
    answers = iter([ids[STEAMID], "person@example.com"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert export_account.main([]) == 0

    assert smtp.instances[0].message["To"] == "person@example.com"


def test_a_failed_send_keeps_nothing_and_has_its_own_exit_code(world, smtp, tmp_path, monkeypatch, capsys):
    _, ids = world
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(settings, "smtp_from", "me@example.test")
    smtp.fail_with = smtplib.SMTPAuthenticationError(535, b"nope")

    assert export_account.main(["--account-id", ids[STEAMID], "--email", "person@example.com"]) == 3

    assert not (tmp_path / "exports").exists()
    assert "Nothing was kept on disk" in capsys.readouterr().err


def test_a_bad_address_stops_before_the_data_is_even_read(world, smtp, monkeypatch, capsys):
    _, ids = world

    def must_not_run(*args, **kwargs):
        raise AssertionError("the data must not be collected for an address that cannot work")

    monkeypatch.setattr(export_account.data_export, "collect", must_not_run)
    assert export_account.main(["--account-id", ids[STEAMID], "--email", "not-an-address"]) == 1
    assert "Nothing was exported" in capsys.readouterr().err and not smtp.instances


def test_mail_that_is_not_set_up_stops_before_the_data_is_read(world, monkeypatch, capsys):
    _, ids = world

    def must_not_run(*args, **kwargs):
        raise AssertionError("the data must not be collected when mail cannot be sent")

    monkeypatch.setattr(export_account.data_export, "collect", must_not_run)
    assert export_account.main(["--account-id", ids[STEAMID], "--email", "person@example.com"]) == 1
    assert "SMTP_HOST" in capsys.readouterr().err


def test_an_unknown_id_sends_nothing(world, smtp, capsys):
    assert export_account.main(["--account-id", "AAAAA-AAAAA-AAAAA-AAAAA", "--email", "person@example.com"]) == 1
    assert not smtp.instances
