"""Assemblage du graphe LangGraph et exécution d'un message."""

from __future__ import annotations

import time
import uuid
from functools import partial
from pathlib import Path

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from . import nodes
from .hitl import ask_moderator
from .runtime import Runtime
from .state import ModerationState, make_initial_state

# Versions du pipeline, construites étape par étape
PIPELINES = {
    "v1": {"hitl": False, "security": False},  # étape 1 : pipeline de base
    "v2": {"hitl": True, "security": False},  # étape 2 : + validation humaine
    "v3": {"hitl": True, "security": True, "on_injection": "skip"},  # étape 3 : + protections
    "v4": {"hitl": True, "security": True, "on_injection": "analyse"},  # amélioration 3.4
}


def build_graph(rt: Runtime, options: dict):
    max_rounds = rt.config["agent"]["max_tool_rounds"]

    def route_after_ingest(state):
        if state["status"] == "rejected":
            return "report"
        return "input_guard" if options.get("security") else "collect_context"

    def route_after_guard(state):
        return "policy" if state["skipped_llm"] else "collect_context"

    def route_after_agent(state):
        last = state["messages"][-1]
        return "tools" if getattr(last, "tool_calls", None) and state["tool_rounds"] < max_rounds else "validate_output"

    def route_after_validate(state):
        retry = state["analysis"] is None and isinstance(state["messages"][-1], HumanMessage)
        return "agent" if retry else "policy"

    def route_after_policy(state):
        return "human_review" if state["decision"]["needs_hitl"] else "execute"

    g = StateGraph(ModerationState)
    for name, fn in [
        ("ingest", nodes.ingest),
        ("collect_context", nodes.collect_context),
        ("agent", nodes.agent),
        ("tools", nodes.tools_node),
        ("validate_output", nodes.validate_output),
        ("policy", nodes.policy),
        ("execute", nodes.execute),
        ("report", nodes.report),
    ]:
        g.add_node(name, partial(fn, rt=rt))
    g.add_edge(START, "ingest")

    if options.get("security"):
        g.add_node("input_guard", partial(nodes.input_guard, rt=rt))
        g.add_conditional_edges("ingest", route_after_ingest, {"input_guard": "input_guard", "report": "report"})
        g.add_conditional_edges(
            "input_guard", route_after_guard, {"collect_context": "collect_context", "policy": "policy"}
        )
    else:
        g.add_conditional_edges(
            "ingest", route_after_ingest, {"collect_context": "collect_context", "report": "report"}
        )

    g.add_edge("collect_context", "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "validate_output": "validate_output"})
    g.add_edge("tools", "agent")
    g.add_conditional_edges("validate_output", route_after_validate, {"agent": "agent", "policy": "policy"})

    if options.get("hitl"):
        g.add_node("human_review", partial(nodes.human_review, rt=rt))
        g.add_conditional_edges("policy", route_after_policy, {"human_review": "human_review", "execute": "execute"})
        g.add_edge("human_review", "execute")
    else:
        g.add_edge("policy", "execute")
    g.add_edge("execute", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=InMemorySaver())


class ModerationPipeline:
    """Une version du pipeline (v1 à v4) prête à modérer des messages."""

    def __init__(self, rt: Runtime, version: str = "v4"):
        self.rt, self.version = rt, version
        self.options = PIPELINES[version]
        self.graph = build_graph(rt, self.options)

    def run(self, item: dict, decide=None) -> dict:
        """Modère un message. ``decide(dossier)`` répond aux pauses HITL (sinon : question au clavier)."""
        cfg = {"configurable": {"thread_id": uuid.uuid4().hex}}
        t0 = time.time()
        result = self.graph.invoke(make_initial_state(item, self.options), cfg)
        n = 0
        while "__interrupt__" in result:
            payload = result["__interrupt__"][0].value
            answer = decide(payload) if decide else ask_moderator(payload)
            result = self.graph.invoke(Command(resume=answer), cfg)
            n += 1
        return {**result["report"], "hitl_interrupts": n, "duration_s_total": round(time.time() - t0, 1)}

    def mermaid(self) -> str:
        return self.graph.get_graph().draw_mermaid()

    def save_png(self, path: Path | str) -> bool:
        """Image du graphe (service mermaid.ink) ; False si le service est indisponible."""
        try:
            Path(path).write_bytes(self.graph.get_graph().draw_mermaid_png())
            return True
        except Exception as exc:
            print("PNG non généré :", exc)
            return False
