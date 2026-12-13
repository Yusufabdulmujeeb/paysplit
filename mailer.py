import os
import smtplib
import threading
from email.message import EmailMessage


def _send(to, subject, body):
    host = os.environ.get("SMTP_HOST")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    sender = os.environ.get("MAIL_FROM")
    if not (host and user and password and sender):
        return
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls()
            server.login(user, password)
            server.send_message(message)
    except Exception as error:
        print("Email failed:", type(error).__name__)


def send_email_async(to, subject, body):
    threading.Thread(target=_send, args=(to, subject, body), daemon=True).start()