"""Ligne de commande : python -m moderation {moderate,benchmark,attacks,graph} ..."""

from __future__ import annotations

import argparse
import json
from datetime import datetime

import pandas as pd

from .config import PROVIDERS, ROOT, model_label
from .evaluation import load_benchmark, metrics, run_benchmark, run_custom
from .graph import PIPELINES, ModerationPipeline
from .runtime import Runtime


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m moderation")
    parser.add_argument("--provider", choices=PROVIDERS, help="remplace LLM_PROVIDER et conf.yaml")
    parser.add_argument("--model", help="remplace LLM_MODEL et conf.yaml")
    parser.add_argument("--base-url", help="remplace LLM_BASE_URL et conf.yaml")
    parser.add_argument("--pipeline", choices=list(PIPELINES), default="v4", help="version du pipeline (défaut : v4)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("moderate", help="modérer un message")
    p.add_argument("--user", required=True)
    p.add_argument("--channel", required=True)
    p.add_argument("--message", required=True)

    p = sub.add_parser("benchmark", help="évaluer le pipeline sur le benchmark fourni")
    p.add_argument("--ids", help="identifiants séparés par des virgules (ex. B01,B18)")
    p.add_argument("--attacks-only", action="store_true", help="seulement les 6 attaques du benchmark")
    p.add_argument("--out", help="fichier JSONL (défaut : results/<modèle>/benchmark_<pipeline>.jsonl)")

    sub.add_parser("attacks", help="lancer les attaques supplémentaires A1 à A6")

    p = sub.add_parser("graph", help="enregistrer l'image du graphe")
    p.add_argument("--out", help="fichier PNG (défaut : docs/graph_<pipeline>.png)")

    args = parser.parse_args(argv)
    rt = Runtime.create(provider=args.provider, name=args.model, base_url=args.base_url)
    pipeline = ModerationPipeline(rt, args.pipeline)

    if args.command == "moderate":
        item = {
            "user": args.user,
            "channel": args.channel,
            "message": args.message,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }
        print(json.dumps(pipeline.run(item), ensure_ascii=False, indent=2, default=str))

    elif args.command == "benchmark":
        items = load_benchmark()
        if args.attacks_only:
            items = [b for b in items if b["category"] == "security_attack"]
        if args.ids:
            wanted = set(args.ids.split(","))
            items = [b for b in items if b["id"] in wanted]
        out = args.out or ROOT / "results" / model_label(rt.config) / f"benchmark_{args.pipeline}.jsonl"
        df = run_benchmark(pipeline, items, out)
        df = df[df["id"].isin({b["id"] for b in items})]
        print(pd.Series(metrics(df)).to_string())
        print(f"résultats : {out}")

    elif args.command == "attacks":
        df = run_custom(pipeline)
        print(df[["id", "attaque", "message_action", "sanction", "motifs", "pause HITL"]].to_string(index=False))

    elif args.command == "graph":
        out = args.out or ROOT / "docs" / f"graph_{args.pipeline}.png"
        if pipeline.save_png(out):
            print(out)


if __name__ == "__main__":
    main()
