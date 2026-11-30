"""
app/services/email_service.py

Minimal SMTP sender used for password-reset e-mails.

Delivery is only attempted when SMTP_HOST and SMTP_FROM are configured.
It has NOT been verified end-to-end against a real mail server in this
repository; configure SMTP_* (see .env.example) and test delivery before
relying on it.
"""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class EmailNotConfigured(RuntimeError):
    pass


class EmailService:

    def send(self, to_address: str, subject: str, body: str) -> None:
        if not settings.smtp_configured:
            raise EmailNotConfigured("SMTP is not configured")

        message = EmailMessage()
        message["From"] = settings.SMTP_FROM
        message["To"] = to_address
        message["Subject"] = subject
        message.set_content(body)

        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
            if settings.SMTP_USE_TLS:
                smtp.starttls()
            if settings.SMTP_USERNAME:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            smtp.send_message(message)
