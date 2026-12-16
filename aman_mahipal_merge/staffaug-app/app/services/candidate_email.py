import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr

from flask import current_app


class EmailDeliveryError(Exception):
    pass


def smtp_is_configured():
    config = current_app.config
    sender = config.get("MAIL_DEFAULT_SENDER") or ""
    _, sender_address = parseaddr(sender)
    if not config.get("MAIL_SERVER") or not sender_address or sender_address != sender or not config.get("MAIL_PORT"):
        return False
    if config.get("MAIL_USE_TLS") and config.get("MAIL_USE_SSL"):
        return False
    if bool(config.get("MAIL_USERNAME")) != bool(config.get("MAIL_PASSWORD")):
        return False
    return True


def send_candidate_email(recipient, subject, body):
    config = current_app.config
    if not smtp_is_configured():
        raise EmailDeliveryError("SMTP email is not configured. Contact an administrator.")

    _, parsed_recipient = parseaddr(recipient or "")
    if not parsed_recipient or parsed_recipient != recipient or any(c in recipient for c in "\r\n"):
        raise EmailDeliveryError("The candidate's email address is invalid.")
    if not subject or any(c in subject for c in "\r\n"):
        raise EmailDeliveryError("The email subject is invalid.")
    if not body.strip():
        raise EmailDeliveryError("The email message cannot be empty.")

    message = EmailMessage()
    message["From"] = config["MAIL_DEFAULT_SENDER"]
    message["To"] = parsed_recipient
    message["Subject"] = subject
    message.set_content(body)

    try:
        if config.get("MAIL_USE_SSL"):
            with smtplib.SMTP_SSL(
                config["MAIL_SERVER"], config["MAIL_PORT"], timeout=config.get("MAIL_TIMEOUT", 20),
                context=ssl.create_default_context(),
            ) as smtp:
                _send(smtp, config, message)
        else:
            with smtplib.SMTP(
                config["MAIL_SERVER"], config["MAIL_PORT"], timeout=config.get("MAIL_TIMEOUT", 20)
            ) as smtp:
                if config.get("MAIL_USE_TLS"):
                    smtp.starttls(context=ssl.create_default_context())
                _send(smtp, config, message)
    except (OSError, smtplib.SMTPException) as error:
        raise EmailDeliveryError("SMTP could not send the email. Check the mail settings and try again.") from error


def _send(smtp, config, message):
    if config.get("MAIL_USERNAME"):
        smtp.login(config["MAIL_USERNAME"], config["MAIL_PASSWORD"])
    smtp.send_message(message)
