import os
import smtplib
from email.message import EmailMessage


def send_mail(to_email: str, subject: str, html_body: str, text_body: str = "") -> None:
    host = os.getenv("MAIL_SERVER", "smtp.gmail.com")
    port = int(os.getenv("MAIL_PORT", "587"))
    username = os.getenv("MAIL_USERNAME")
    password = os.getenv("MAIL_PASSWORD")
    sender = os.getenv("MAIL_DEFAULT_SENDER") or username
    use_tls = os.getenv("MAIL_USE_TLS", "True").lower() == "true"
    use_ssl = os.getenv("MAIL_USE_SSL", "False").lower() == "true"

    if not username or not password or not sender:
        raise RuntimeError("Configuration email incomplète (MAIL_USERNAME/MAIL_PASSWORD/MAIL_DEFAULT_SENDER).")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    if not text_body:
        text_body = "Ouvrez cet email dans un client compatible HTML."
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
            smtp.login(username, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.ehlo()
            if use_tls:
                smtp.starttls()
                smtp.ehlo()
            smtp.login(username, password)
            smtp.send_message(msg)
