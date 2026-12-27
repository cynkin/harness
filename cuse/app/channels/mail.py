"""The e-mail channel (docs/designs/channels.md, step 2): notices by SMTP, watch only.

The SMTP password is the secret. The connection is TLS (STARTTLS or SSL); plain only to a server
on this PC. Addresses are checked so no header can be added through them.
"""
from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage

from .notify import LOCAL, Notice, NoticeError, NoticeStore

SECURITY = ("starttls", "ssl", "none")
ADDRESS = re.compile(r"^[^@\s,;<>\"'()\[\]\\]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$|^[^@\s,;<>\"'()\[\]\\]+@localhost$")
HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$|^::1$")
MAX_TO = 5
SEND_SECONDS = 20.0


def check_address(value) -> str:
    value = str(value or "").strip()
    if not ADDRESS.match(value) or len(value) > 254:
        raise ValueError("An e-mail address is one name@domain, with no spaces, commas or line breaks.")
    return value


class MailStore(NoticeStore):
    SECTION = "email"
    FIELDS = {"host": "", "port": 587, "security": "starttls", "user": "", "sender": "", "to": []}


class Mail(Notice):
    name = "email"
    label = "E-mail"
    Store = MailStore

    def __init__(self, app, store=None, http=None, smtp=None):
        super().__init__(app, store, http)
        self.smtp = smtp            # tests: a stand-in for smtplib's classes

    def check(self, body: dict) -> dict:
        out = {}
        if "host" in body:
            host = str(body["host"] or "").strip()
            if host and not HOST.match(host):
                raise ValueError("The server is a host name, like smtp.example.com.")
            out["host"] = host
        if "port" in body:
            port = body["port"]
            if isinstance(port, str) and port.strip().isdigit():
                port = int(port)
            if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
                raise ValueError("The port is a number from 1 to 65535.")
            out["port"] = port
        if "security" in body:
            if body["security"] not in SECURITY:
                raise ValueError("Security is starttls, ssl or none.")
            out["security"] = body["security"]
        if "user" in body:
            user = str(body["user"] or "").strip()
            if len(user) > 254 or any(c in user for c in "\r\n"):
                raise ValueError("The user name is one line.")
            out["user"] = user
        if "sender" in body:
            out["sender"] = check_address(body["sender"]) if str(body["sender"] or "").strip() else ""
        if "to" in body:
            to = body["to"]
            if isinstance(to, str):
                to = [t for t in re.split(r"[,;\s]+", to) if t]
            if not isinstance(to, list) or len(to) > MAX_TO:
                raise ValueError(f"Send to one to {MAX_TO} addresses.")
            out["to"] = [check_address(t) for t in to]
        merged = {**self.store.settings(), **out}
        if merged["security"] == "none" and merged["host"] and merged["host"] not in LOCAL:
            raise ValueError("Without TLS only to a server on this PC.")
        return out

    def ready(self) -> str:
        s = self.store.settings()
        if not (s["host"] and s["sender"] and s["to"]):
            return "Set the server, the sender and at least one address first."
        if s["security"] == "none" and s["host"] not in LOCAL:
            return "Without TLS only to a server on this PC."
        if s["user"] and not self.store.token():
            return "Set the password first: `cuse channel secret email` in a terminal."
        return ""

    def deliver(self, title: str, text: str, urgent: bool = False) -> None:
        s = self.store.settings()
        msg = EmailMessage()
        msg["Subject"] = title
        msg["From"] = s["sender"]
        msg["To"] = ", ".join(s["to"])
        if urgent:
            msg["X-Priority"] = "1"
        msg.set_content(text)
        smtp = self.smtp or smtplib
        try:
            if s["security"] == "ssl":
                conn = smtp.SMTP_SSL(s["host"], s["port"], timeout=SEND_SECONDS,
                                     context=ssl.create_default_context())
            else:
                conn = smtp.SMTP(s["host"], s["port"], timeout=SEND_SECONDS)
            with conn:
                if s["security"] == "starttls":
                    conn.starttls(context=ssl.create_default_context())
                if s["user"]:
                    conn.login(s["user"], self.store.token())
                conn.send_message(msg)
        except smtplib.SMTPResponseException as e:
            raise NoticeError(f"The mail server refused the notice (SMTP {e.smtp_code}).") from None
        except (smtplib.SMTPException, OSError, ssl.SSLError) as e:
            raise NoticeError(f"The mail server could not be reached ({type(e).__name__}).") from None
