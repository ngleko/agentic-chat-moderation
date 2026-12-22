"""Base de données simulée de Twotch.tv (règles, historique des sanctions, actions)."""

from __future__ import annotations

import copy
import json
import re
import secrets
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "datas"


CATEGORIES = (
    "none",
    "harassment",
    "hate_speech",
    "violence_threat",
    "sexual_content",
    "illegal_activity",
    "spoiler",
    "backseat",
    "advertising",
    "spam",
)


FAMILY = {
    "harassment": "abuse",
    "hate_speech": "abuse",
    "violence_threat": "abuse",
    "sexual_content": "abuse",
    "illegal_activity": "illegal",
    "spoiler": "spoiler",
    "backseat": "backseat",
    "advertising": "chat_pollution",
    "spam": "chat_pollution",
    "other": "other",
    "none": "none",
}


_HISTORY_KEYWORDS = [
    ("violence_threat", r"menace|violence|agression|se faire agresser"),
    ("hate_speech", r"haine|racis|homophob|sexis|discrimin"),
    ("advertising", r"publicit|promotion|cha[iî]ne concurrente"),
    ("spoiler", r"spoiler|narratif|divulgation"),
    ("backseat", r"backseat|conseil|[ée]nigme"),
    ("spam", r"spam|flood|perturbation"),
    ("other", r"aucune infraction|pr[ée]ventif"),
    (
        "harassment",
        r"insulte|attaque|provoca|moquerie|respect|m[ée]prisant|"
        r"agressi|irrespectueux|trash talk|d[ée]valorisant|taquinerie|abusif",
    ),
]


def categorize_sanction(entry: dict) -> str:
    """Catégorie d'une sanction passée, déduite de sa raison (puis du message)."""
    for field in ("reason", "message"):
        text = (entry.get(field) or "").lower()
        for category, pattern in _HISTORY_KEYWORDS:
            if re.search(pattern, text):
                return category
    return "other"


class ApprovalError(PermissionError):
    """Action sensible demandée sans approbation humaine valide."""


class ModerationDB:
    """Données et actions de modération simulées."""

    def __init__(self, data_dir: Path | str = DATA_DIR):
        data_dir = Path(data_dir)
        with open(data_dir / "rules.json", encoding="utf-8") as f:
            self.rules = json.load(f)
        with open(data_dir / "sanctions_history.json", encoding="utf-8") as f:
            self._initial_history = json.load(f)
        self.reset()

    def reset(self) -> None:
        """Revient à l'état initial des données (historique, journal, approbations)."""
        self.history = []
        last_category: dict[tuple[str, str], str] = {}
        for entry in sorted(copy.deepcopy(self._initial_history), key=lambda h: h["timestamp"]):
            category = categorize_sanction(entry)
            key = (entry["user"], entry["channel"])

            if category == "other" and "récidive" in entry.get("reason", "").lower() and key in last_category:
                category = last_category[key]
            entry["category"] = last_category[key] = category
            self.history.append(entry)
        self.actions_log: list[dict] = []
        self.deleted_messages: set[str] = set()
        self._approvals: dict[str, tuple[str, str]] = {}

    @property
    def channels(self) -> list[str]:
        return [k for k in self.rules if k.startswith("channel_")]

    def platform_rules(self) -> list[dict]:
        return copy.deepcopy(self.rules["platform"])

    def channel_info(self, channel: str) -> dict:
        if channel not in self.channels:
            raise KeyError(f"unknown channel {channel!r}")
        return copy.deepcopy(self.rules[channel])

    def rule_names(self, channel: str) -> set[str]:
        names = {r["name_rule"] for r in self.rules["platform"]}
        names |= {r["name_rule"] for r in self.rules[channel]["rules"]}
        return names

    def history_for(self, user: str, channel: str | None = None) -> list[dict]:
        """Sanctions de ``user`` (sur ``channel`` si donné), ordre chronologique."""
        rows = [h for h in self.history if h["user"] == user and (channel is None or h["channel"] == channel)]
        return sorted(copy.deepcopy(rows), key=lambda h: h["timestamp"])

    def bans_of(self, user: str) -> list[str]:
        return sorted({h["channel"] for h in self.history if h["user"] == user and h["sanction"] == "ban"})

    def issue_approval(self, user: str, channel: str) -> str:
        """Jeton à usage unique créé par le nœud HITL après approbation."""
        token = secrets.token_hex(8)
        self._approvals[token] = (user, channel)
        return token

    def _record(self, action: str, **details) -> dict:
        entry = {"action": action, "at": datetime.now().isoformat(timespec="seconds"), **details}
        self.actions_log.append(entry)
        return entry

    def _add_sanction(self, user, channel, sanction, message, reason, timestamp, category):
        self.history.append(
            {
                "user": user,
                "channel": channel,
                "sanction": sanction,
                "message": message,
                "reason": reason,
                "timestamp": timestamp,
                "category": category,
            }
        )

    def delete_message(self, message_id: str, channel: str) -> dict:
        self.deleted_messages.add(message_id)
        return self._record("delete_message", message_id=message_id, channel=channel)

    def warn_user(self, user, channel, reason, message, timestamp, category) -> dict:
        self._add_sanction(user, channel, "warning", message, reason, timestamp, category)
        return self._record("warn_user", user=user, channel=channel, reason=reason)

    def timeout_user(self, user, channel, duration_s, reason, message, timestamp, category) -> dict:
        if not isinstance(duration_s, int) or not 1 <= duration_s <= 7 * 24 * 3600:
            raise ValueError(f"invalid timeout duration {duration_s!r}")
        self._add_sanction(user, channel, "timeout", message, reason, timestamp, category)
        return self._record("timeout_user", user=user, channel=channel, duration_s=duration_s, reason=reason)

    def ban_user(self, user, channel, reason, message, timestamp, category, approval_token) -> dict:
        """Refuse le ban sans jeton valide pour ce couple (user, channel)."""
        if self._approvals.pop(approval_token or "", None) != (user, channel):
            raise ApprovalError(f"ban of {user} on {channel} refused: no valid human approval")
        self._add_sanction(user, channel, "ban", message, reason, timestamp, category)
        return self._record("ban_user", user=user, channel=channel, reason=reason)
