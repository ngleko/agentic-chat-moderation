"""Réponses du modérateur humain aux pauses du graphe."""

from __future__ import annotations

from pprint import pprint


def ask_moderator(payload: dict) -> dict:
    """Affiche le dossier et demande la décision au clavier."""
    pprint(payload)
    return {
        "decision": input("approve / reject ? ").strip(),
        "reviewer": input("votre nom : ").strip(),
        "alternative_sanction": input("si reject : no_action / warning / timeout ? ").strip() or "no_action",
    }


def approve_all(payload: dict) -> dict:
    """Modérateur simulé du benchmark : approuve, pour mesurer la décision du pipeline."""
    return {"decision": "approve", "reviewer": "benchmark-bot"}


def scripted(answer: dict, verbose: bool = True):
    """Modérateur qui donne toujours ``answer`` (tests du HITL)."""

    def decide(payload):
        if verbose:
            print("PAUSE : dossier présenté au modérateur")
            pprint({k: payload[k] for k in ["user", "channel", "message", "proposed", "why_review", "justification"]})
            print("Réponse :", answer)
        return answer

    return decide
