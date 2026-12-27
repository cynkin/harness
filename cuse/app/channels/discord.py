"""The Discord channel (docs/designs/channels.md, step 2): notices to a channel webhook, watch only.

The webhook URL is the secret (whoever has it can post to the channel). Mentions are never
parsed, so a notice cannot ping anyone.
"""
from __future__ import annotations

from .notify import Notice, NoticeStore, check_webhook, post_json


class DiscordStore(NoticeStore):
    SECTION = "discord"


class Discord(Notice):
    name = "discord"
    label = "Discord"
    Store = DiscordStore

    @staticmethod
    def check_secret(secret: str) -> str:
        return check_webhook(secret)

    def deliver(self, title: str, text: str, urgent: bool = False) -> None:
        post_json(self.http, self.store.token(), {
            "username": "cuse", "content": f"**{title}**\n{text}"[:2000],
            "allowed_mentions": {"parse": []}})
