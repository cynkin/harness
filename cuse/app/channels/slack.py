"""The Slack channel (docs/designs/channels.md, step 2): notices to an incoming webhook, watch only.

The webhook URL is the secret. Text is escaped as Slack asks (& < >), so a notice cannot carry a
link, a mention or a channel-wide ping.
"""
from __future__ import annotations

from .notify import Notice, NoticeStore, check_webhook, post_json


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class SlackStore(NoticeStore):
    SECTION = "slack"


class Slack(Notice):
    name = "slack"
    label = "Slack"
    Store = SlackStore

    @staticmethod
    def check_secret(secret: str) -> str:
        return check_webhook(secret)

    def deliver(self, title: str, text: str, urgent: bool = False) -> None:
        post_json(self.http, self.store.token(), {"text": escape(f"{title}\n{text}")[:3000]})
