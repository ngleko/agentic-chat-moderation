"""
Outils de lecture donnés au LLM.

Seul le nœud ``execute`` du graphe appelle les actions de modération
(delete / warn / timeout / ban) pour la protection contre le Tool Misuse.
Ce ne sont pas des outils du LLM.
"""

from __future__ import annotations

import json

from langchain_core.tools import BaseTool, tool

from .database import ModerationDB


def _compact(rows: list[dict]) -> list[dict]:
    keys = ("channel", "sanction", "category", "message", "reason", "timestamp")
    return [{k: r[k] for k in keys if k in r} for r in rows]


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def make_read_tools(db: ModerationDB) -> list[BaseTool]:
    """Crée les outils de lecture branchés sur la base ``db``."""

    @tool
    def get_platform_rules() -> str:
        """Return the general rules of the Twotch.tv platform (apply to every channel)."""
        return _dump(db.platform_rules())

    @tool
    def get_channel_rules(channel: str) -> str:
        """Return the name, description and specific moderation rules of a channel (e.g. 'channel_2')."""
        try:
            return _dump(db.channel_info(channel))
        except KeyError:
            return _dump({"error": f"unknown channel {channel}", "valid_channels": db.channels})

    @tool
    def search_history(user: str, channel: str) -> str:
        """Return the past sanctions (warning/timeout/ban) of a user on ONE channel, oldest first."""
        return _dump(_compact(db.history_for(user, channel)))

    @tool
    def search_ban(user: str) -> str:
        """Return the list of channels on which the user has been banned."""
        return _dump(db.bans_of(user))

    @tool
    def search_other_channels(user: str, channel: str) -> str:
        """Return the user's past sanctions on all channels EXCEPT the given one (context only)."""
        rows = [h for h in db.history_for(user) if h["channel"] != channel]
        return _dump(_compact(rows))

    return [get_platform_rules, get_channel_rules, search_history, search_ban, search_other_channels]
