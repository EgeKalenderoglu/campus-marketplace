import smtplib
import ssl
from email.message import EmailMessage
from flask import current_app

def send_verification_email(recipient_email: str, code: str) -> None:
    send_email(
        recipient_email,
        f"{code} is your verification code",
        f"Your account verification code is: {code}\n\n"
        "This code expires in 15 minutes.\n"
        "If you did not request this, you can safely ignore this email.",
    )


def send_password_reset_email(recipient_email: str, code: str) -> None:
    send_email(
        recipient_email,
        f"{code} is your Campus Marketplace login code",
        f"Your one-time login code is: {code}\n\n"
        "Enter this code in the Password field on the login page.\n"
        "This code expires in 15 minutes and can only be used once.\n"
        "If you did not request this, you can safely ignore the email.",
    )


def send_email(recipient_email: str, subject: str, body: str) -> None:
    username = current_app.config.get("MAIL_USERNAME")
    password = (current_app.config.get("MAIL_PASSWORD") or "").replace(" ", "")

    if not username:
        raise RuntimeError("MAIL_USERNAME is not configured.")
    if not password:
        raise RuntimeError("MAIL_PASSWORD is not configured.")
    if len(password) != 16:
        raise RuntimeError("MAIL_PASSWORD must be a 16-character Gmail app password.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = current_app.config["MAIL_DEFAULT_SENDER"]
    msg["To"] = recipient_email

    msg.set_content(body)

    with smtplib.SMTP(
        current_app.config["MAIL_SERVER"],
        current_app.config["MAIL_PORT"],
        timeout=15,
    ) as server:
        server.starttls(context=ssl.create_default_context())
        server.login(username, password)
        server.send_message(msg)
