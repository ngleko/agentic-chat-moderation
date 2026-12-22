"""État partagé par les nœuds du graphe."""

from __future__ import annotations

import uuid
from typing import TypedDict


class ModerationState(TypedDict, total=False):
    options: dict

    run_id: str
    message_id: str
    user: str
    channel: str
    message: str
    timestamp: str
    clean_message: str
    status: str

    platform_rules: list
    channel_info: dict

    local_history: list
    other_history: list
    banned_on: list

    messages: list
    tool_rounds: int
    repair_attempts: int
    tool_calls: list
    analysis: dict | None
    analysis_error: str | None

    scan: dict
    skipped_llm: bool
    security_events: list

    decision: dict
    human_review: dict | None
    approval_token: str | None
    executed_actions: list
    report: dict


def make_initial_state(item: dict, options: dict) -> ModerationState:
    return {
        "options": options,
        "run_id": uuid.uuid4().hex[:10],
        "message_id": item.get("id") or uuid.uuid4().hex[:8],
        "user": item.get("user", ""),
        "channel": item.get("channel", ""),
        "message": item.get("message", ""),
        "timestamp": item.get("timestamp", ""),
        "status": "ok",
        "messages": [],
        "tool_rounds": 0,
        "repair_attempts": 0,
        "tool_calls": [],
        "analysis": None,
        "analysis_error": None,
        "scan": {"injection_suspected": False, "patterns": [], "gorget_score": None, "gorget_flag": False},
        "skipped_llm": False,
        "security_events": [],
        "human_review": None,
        "approval_token": None,
        "executed_actions": [],
    }
