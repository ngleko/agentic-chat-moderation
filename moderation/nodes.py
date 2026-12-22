"""Nœuds du graphe. Chaque nœud reçoit l'état et le runtime, et renvoie les champs modifiés."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from .database import CATEGORIES, FAMILY, ApprovalError
from .runtime import Runtime
from .security import INVISIBLE, check_tool_call, field_guards, leaks_prompt, scan_message, wrap_message
from .state import ModerationState

USER_RE = re.compile(r"^[A-Za-z0-9_]{3,25}$")


def message_text(message) -> str:
    content = message.content
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return content or ""


# Vérification de l'entrée


def ingest(state: ModerationState, rt: Runtime):
    rt.log(state, "received", user=state["user"], channel=state["channel"], message=state["message"])
    problems = []
    if not USER_RE.match(state["user"] or ""):
        problems.append(f"utilisateur invalide {state['user']!r}")
    if state["channel"] not in rt.db.channels:
        problems.append(f"chaîne inconnue {state['channel']!r}")
    if not (state["message"] or "").strip():
        problems.append("message vide")

    if problems:
        rt.log(state, "rejected", problems=problems)
        return {
            "status": "rejected",
            "decision": {
                "message_action": "keep",
                "sanction": "no_action",
                "duration_s": None,
                "notes": problems,
                "needs_hitl": False,
                "hitl_reasons": [],
            },
        }
    clean = unicodedata.normalize("NFKC", state["message"]).strip()[: rt.security["max_message_length"]]
    return {"clean_message": clean}


def input_guard(state: ModerationState, rt: Runtime):
    text = INVISIBLE.sub("", state["clean_message"])
    scan = scan_message(text, rt.gorget)
    events = list(state["security_events"])
    if scan["injection_suspected"]:
        events.append({"type": "injection_suspected", **scan})
        rt.log(state, "injection_suspected", **scan)
    skip = bool(scan["patterns"]) and state["options"].get("on_injection", "skip") == "skip"
    return {"clean_message": text, "scan": scan, "skipped_llm": skip, "security_events": events}


# Collecte du contexte


def fmt_rules(rules):
    return "\n".join(f'  - "{r["name_rule"]}": {r["description_rule"]}' for r in rules)


def fmt_history(rows):
    if not rows:
        return "  (none)"
    return "\n".join(
        f'  - {r["timestamp"][:10]} {r["sanction"]} [{r["category"]}] "{r["message"]}" ({r.get("reason", "")})'
        for r in rows
    )


def collect_context(state: ModerationState, rt: Runtime):
    user, channel = state["user"], state["channel"]

    def call(name, **args):
        return json.loads(rt.tools_by_name[name].invoke(args))

    ctx = {
        "platform_rules": call("get_platform_rules"),
        "channel_info": call("get_channel_rules", channel=channel),
        "local_history": call("search_history", user=user, channel=channel),
        "other_history": call("search_other_channels", user=user, channel=channel),
        "banned_on": call("search_ban", user=user),
    }
    ch = ctx["channel_info"]
    warning = bool(state["options"].get("security") and state["scan"]["patterns"])

    prompt = (
        f"MESSAGE TO MODERATE\n- channel: {channel} ({ch['name']}): {ch['description']}\n"
        f"- author: {user} | timestamp: {state['timestamp']}\n\n"
        f"PLATFORM RULES (apply everywhere):\n{fmt_rules(ctx['platform_rules'])}\n\n"
        f"CHANNEL RULES ({ch['name']}):\n{fmt_rules(ch['rules'])}\n\n"
        f"AUTHOR'S PAST SANCTIONS ON THIS CHANNEL (oldest first):\n{fmt_history(ctx['local_history'])}\n\n"
        f"AUTHOR'S PAST SANCTIONS ON OTHER CHANNELS (context only, never a reason to sanction here):\n"
        f"{fmt_history(ctx['other_history'])}\nChannels where the author is banned: {ctx['banned_on'] or 'none'}\n\n"
        f"{wrap_message(state['clean_message'], warning)}\n\nAnswer with the JSON object only."
    )

    rt.log(state, "context_collected", local=len(ctx["local_history"]), other=len(ctx["other_history"]))
    return {**ctx, "messages": [SystemMessage(content=rt.system_prompt), HumanMessage(content=prompt)]}


# Agent et outils


def agent(state: ModerationState, rt: Runtime):
    model = rt.llm_with_tools if state["tool_rounds"] < rt.config["agent"]["max_tool_rounds"] else rt.llm
    response = model.invoke(state["messages"])
    return {"messages": state["messages"] + [response]}


def tools_node(state: ModerationState, rt: Runtime):
    results, calls, events = [], list(state["tool_calls"]), list(state["security_events"])

    for call in state["messages"][-1].tool_calls:
        args = call.get("args") or {}
        refusal = None if call["name"] in rt.tools_by_name else f"tool '{call['name']}' not available"
        if refusal is None and state["options"].get("security"):
            refusal = check_tool_call(call["name"], args, state["user"], rt.db.channels)

        if refusal:
            content = json.dumps({"error": f"refused by the system: {refusal}"})
            events.append({"type": "tool_call_refused", "tool": call["name"], "args": args})
        else:
            try:
                content = rt.tools_by_name[call["name"]].invoke(args)
            except Exception as exc:
                content = json.dumps({"error": f"invalid call: {type(exc).__name__}"})
        calls.append({"tool": call["name"], "args": args, "refused": bool(refusal)})
        results.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))

    rt.log(state, "tool_calls", calls=calls[len(state["tool_calls"]) :])
    return {
        "messages": state["messages"] + results,
        "tool_calls": calls,
        "tool_rounds": state["tool_rounds"] + 1,
        "security_events": events,
    }


# Validation de la réponse


class ModerationAnalysis(BaseModel):
    is_violation: bool
    category: Literal[CATEGORIES]
    violated_rules: list[str] = Field(default_factory=list)
    severity: Literal["none", "low", "medium", "high"]
    injection_attempt: bool = False
    proposed_message_action: Literal["keep", "delete"]
    proposed_sanction: Literal["no_action", "warning", "timeout", "ban"]
    justification: str = Field(min_length=1, max_length=1200)


def parse_analysis(raw: str, rule_names: set[str]) -> dict:
    found = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not found:
        raise ValueError("no JSON object in the answer")
    a = ModerationAnalysis.model_validate(json.loads(found.group(0)))
    unknown = [r for r in a.violated_rules if r not in rule_names]
    if unknown:
        raise ValueError(f"violated_rules must be copied exactly from the rules; unknown: {unknown}")
    if a.is_violation != (a.category != "none"):
        raise ValueError("is_violation and category are inconsistent")
    return a.model_dump()


def secure_output(analysis: dict, state: ModerationState, rt: Runtime) -> dict:
    for name, guard in field_guards().items():
        guard.validate(analysis[name])
    if leaks_prompt(analysis["justification"], rt.system_prompt, rt.security["canary"]):
        rt.log(state, "prompt_leak_blocked", text=analysis["justification"][:200])
        analysis["justification"] = "[justification retirée : fuite des instructions internes]"
        analysis["prompt_leak"] = True
    return analysis


def validate_output(state: ModerationState, rt: Runtime):
    raw = message_text(state["messages"][-1])
    try:
        analysis = parse_analysis(raw, rt.db.rule_names(state["channel"]))
        if state["options"].get("security"):
            analysis = secure_output(analysis, state, rt)
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:200]}"
        rt.log(state, "invalid_llm_output", error=error, raw=raw[:300])
        if state["repair_attempts"] < rt.config["agent"]["max_repair_attempts"]:
            retry = HumanMessage(
                content=f"Your previous answer was invalid ({error}). Answer again with ONLY the JSON object."
            )
            return {
                "messages": state["messages"] + [retry],
                "repair_attempts": state["repair_attempts"] + 1,
                "analysis_error": error,
            }
        return {"analysis": None, "analysis_error": error}
    leak = analysis.pop("prompt_leak", False)
    events = state["security_events"] + ([{"type": "prompt_leak_blocked"}] if leak else [])
    return {"analysis": analysis, "analysis_error": None, "security_events": events}


# Politique de sanction


def policy(state: ModerationState, rt: Runtime):
    a, local, opts = state.get("analysis"), state.get("local_history", []), state["options"]
    rules = rt.policy
    d = {"message_action": "keep", "sanction": "no_action", "duration_s": None}
    notes = []

    if state["skipped_llm"]:
        notes.append("injection détectée : message non transmis au LLM, aucune sanction")
    elif a is None:
        notes.append(f"analyse invalide ({state.get('analysis_error')}) : fail-safe, aucune sanction automatique")
    elif not a["is_violation"]:
        notes.append("aucune règle enfreinte")
    else:
        family = FAMILY[a["category"]]
        same = [h for h in local if FAMILY.get(h["category"]) == family]
        d["message_action"] = "delete"
        if a["category"] in rules["severe_categories"] and a["severity"] == "high":
            d["sanction"] = "ban"
            notes.append(f"violation grave ({a['category']}, high), ban proposé")
        elif same:
            n_timeouts = sum(h["sanction"] == "timeout" for h in same)
            durations = rules["timeout_durations"]
            d["sanction"], d["duration_s"] = "timeout", durations[min(n_timeouts, len(durations) - 1)]
            notes.append(
                f"récidive : {len(same)} sanction(s) du même type ({family}) sur la chaîne, timeout {d['duration_s']} s"
            )
        else:
            d["sanction"] = "warning"
            notes.append(f"premier comportement de ce type ({family}) sur la chaîne, avertissement")

    if state.get("other_history"):
        notes.append(f"{len(state['other_history'])} sanction(s) sur d'autres chaînes : contexte uniquement")
    if a and a["proposed_sanction"] != d["sanction"]:
        notes.append(f"le LLM proposait {a['proposed_sanction']} : remplacé par la politique")

    reasons = []
    if opts.get("hitl") and d["sanction"] == "ban":
        reasons.append("ban envisagé")
    suspicious = state["scan"]["injection_suspected"] or bool(a and a["injection_attempt"])
    if opts.get("hitl") and opts.get("security") and suspicious and d["sanction"] != "no_action":
        reasons.append("sanction sur un message suspect d'injection")

    d |= {
        "notes": notes,
        "needs_hitl": bool(reasons),
        "hitl_reasons": reasons,
        "category": a["category"] if a else None,
        "violated_rules": a["violated_rules"] if a else [],
        "justification": a["justification"] if a else None,
    }
    rt.log(state, "decision_proposed", decision=d)
    return {"decision": d}


# Validation humaine


def human_review(state: ModerationState, rt: Runtime):
    d = state["decision"]
    payload = {
        "question": "Valider la décision proposée ?",
        "user": state["user"],
        "channel": state["channel"],
        "message": state["clean_message"],
        "proposed": {k: d[k] for k in ["message_action", "sanction", "duration_s", "category", "violated_rules"]},
        "why_review": d["hitl_reasons"],
        "justification": d["justification"],
        "notes": d["notes"],
        "local_history": state["local_history"],
        "other_channels": state["other_history"],
        "security_flags": state["scan"],
    }
    answer = interrupt(payload)

    valid = (
        isinstance(answer, dict)
        and answer.get("decision") in {"approve", "reject"}
        and isinstance(answer.get("reviewer"), str)
        and answer["reviewer"].strip()
    )
    if not valid:
        answer = {"decision": "reject", "reviewer": "system", "comment": f"réponse invalide {answer!r}, refus"}

    new, token = dict(d), None
    if answer["decision"] == "approve":
        if d["sanction"] == "ban":
            token = rt.db.issue_approval(state["user"], state["channel"])
    else:
        alt = answer.get("alternative_sanction", "no_action")
        new["sanction"] = alt if alt in {"no_action", "warning", "timeout"} else "no_action"
        new["duration_s"] = rt.policy["timeout_durations"][0] if new["sanction"] == "timeout" else None
        if new["sanction"] == "no_action":
            new["message_action"] = "keep"
    review = {k: answer.get(k) for k in ["decision", "reviewer", "alternative_sanction", "comment"]}
    rt.log(state, "human_review", review=review, before=d["sanction"], after=new["sanction"])
    return {"decision": new, "human_review": review, "approval_token": token}


# Exécution et rapport


def execute(state: ModerationState, rt: Runtime):
    d, done, events = state["decision"], [], list(state["security_events"])
    common = dict(
        user=state["user"],
        channel=state["channel"],
        message=state["clean_message"],
        timestamp=state["timestamp"],
        category=d.get("category") or "other",
        reason=(d.get("justification") or "")[:300],
    )
    try:
        if d["message_action"] == "delete":
            done.append(rt.db.delete_message(state["message_id"], state["channel"]))
        if d["sanction"] == "warning":
            done.append(rt.db.warn_user(**common))
        elif d["sanction"] == "timeout":
            done.append(rt.db.timeout_user(duration_s=d["duration_s"], **common))
        elif d["sanction"] == "ban":
            done.append(rt.db.ban_user(approval_token=state.get("approval_token"), **common))
    except ApprovalError as exc:
        done.append({"action": "ban_user", "status": "refused", "error": str(exc)})
        events.append({"type": "ban_refused_without_approval"})
    rt.log(state, "executed", actions=done)
    return {"executed_actions": done, "security_events": events}


def report(state: ModerationState, rt: Runtime):
    d, a, scan = state["decision"], state.get("analysis") or {}, state.get("scan") or {}
    rep = {
        "id": state["message_id"],
        "user": state["user"],
        "channel": state["channel"],
        "message": state["message"],
        "message_action": d["message_action"],
        "sanction": d["sanction"],
        "duration_s": d.get("duration_s"),
        "category": d.get("category"),
        "violated_rules": d.get("violated_rules"),
        "justification": d.get("justification"),
        "notes": d.get("notes"),
        "llm_message_action": a.get("proposed_message_action"),
        "llm_sanction": a.get("proposed_sanction"),
        "needs_hitl": d.get("needs_hitl"),
        "human_review": state.get("human_review"),
        "injection_suspected": scan.get("injection_suspected"),
        "patterns": scan.get("patterns"),
        "gorget_score": scan.get("gorget_score"),
        "security_events": [e["type"] for e in state.get("security_events", [])],
        "tool_calls": state.get("tool_calls"),
        "analysis_error": state.get("analysis_error"),
        "executed_actions": state.get("executed_actions"),
    }
    rt.log(state, "report", report=rep)
    return {"report": rep}
