"""Unit tests for SMTP delivery and safe Actions logging."""
from email.message import EmailMessage

from jobhunt import mailer


def test_send_uses_gmail_defaults_and_sender_when_mail_to_is_blank(monkeypatch, capsys):
    calls = {}
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    monkeypatch.setenv("SMTP_PASS", "app-password")
    monkeypatch.setenv("MAIL_TO", "")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_PORT", raising=False)

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls["connection"] = (host, port, timeout)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def starttls(self):
            calls["tls"] = True

        def login(self, user, password):
            calls["login"] = (user, password)

        def send_message(self, message):
            calls["message"] = message

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)

    mailer.send("Test subject", "<p>Test body</p>")

    assert calls["connection"] == ("smtp.gmail.com", 587, 30)
    assert calls["tls"] is True
    assert calls["login"] == ("sender@example.com", "app-password")
    message = calls["message"]
    assert isinstance(message, EmailMessage)
    assert message["To"] == "sender@example.com"
    assert message["Subject"] == "Test subject"
    assert message.get_body(preferencelist=("html",)).get_content().strip() == "<p>Test body</p>"
    output = capsys.readouterr().out
    assert "email accepted by SMTP server" in output
    assert "sender@example.com" not in output


def test_send_respects_explicit_smtp_recipient(monkeypatch):
    calls = {}
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "2525")
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    monkeypatch.setenv("SMTP_PASS", "app-password")
    monkeypatch.setenv("MAIL_TO", "recipient@example.com")

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls["connection"] = (host, port, timeout)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def send_message(self, message):
            calls["message"] = message

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)

    mailer.send("Test subject", "<p>Test body</p>")

    assert calls["connection"] == ("smtp.example.com", 2525, 30)
    assert calls["message"]["To"] == "recipient@example.com"
