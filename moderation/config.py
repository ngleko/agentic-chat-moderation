"""Configuration du pipeline et création du modèle de langage.

Le modèle se choisit dans ``conf.yaml`` (section ``model``) et chaque valeur peut être remplacée
par une variable d'environnement, lue aussi dans ``.env`` :

- ``LLM_PROVIDER`` : ``ollama`` ou ``openai`` (toute API compatible OpenAI) ;
- ``LLM_MODEL`` : nom du modèle ;
- ``LLM_BASE_URL`` : adresse du serveur ;
- ``LLM_API_KEY`` : clé de l'API (fournisseur ``openai``) ;
- ``LLM_EXTRA_BODY`` : paramètres propres au fournisseur, en JSON.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
PROVIDERS = ("ollama", "openai")
DEFAULT_BASE_URLS = {"ollama": "http://localhost:11434", "openai": None}
ENV_VARS = {"provider": "LLM_PROVIDER", "name": "LLM_MODEL", "base_url": "LLM_BASE_URL"}


def load_config(path: Path | str = ROOT / "conf.yaml", env_file: Path | str | None = ROOT / ".env", **model) -> dict:
    """Lit ``conf.yaml``. Pour le modèle : arguments, puis variables d'environnement, puis fichier."""
    if env_file:
        load_dotenv(env_file)
    with open(path, encoding="utf-8") as f:
        config = yaml.safe_load(f)

    settings = config["model"]
    for key, var in ENV_VARS.items():
        value = model.get(key) or os.environ.get(var)
        if value:
            settings[key] = value
    if settings["provider"] not in PROVIDERS:
        raise ValueError(f"unknown provider {settings['provider']!r}, expected one of {PROVIDERS}")
    settings["base_url"] = settings.get("base_url") or DEFAULT_BASE_URLS[settings["provider"]]

    extra_body = os.environ.get("LLM_EXTRA_BODY")
    if extra_body:
        settings["extra_body"] = json.loads(extra_body)
    return config


def model_label(config: dict) -> str:
    """Nom court du modèle, utilisé pour ranger les résultats (ex. ``qwen2.5-7b``)."""
    return config["model"]["name"].split("/")[-1].replace(":", "-")


def build_llm(config: dict):
    """Crée le modèle de chat LangChain du fournisseur choisi."""
    m = config["model"]
    sampling = {"temperature": m.get("temperature"), "top_p": m.get("top_p")}

    if m["provider"] == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=m["name"],
            base_url=m["base_url"],
            num_predict=m.get("max_tokens"),
            **sampling,
            **(m.get("ollama") or {}),
        )

    from langchain_openai import ChatOpenAI

    api_key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("LLM_API_KEY is not set: add it to .env (see .env.example)")
    return ChatOpenAI(
        model=m["name"],
        base_url=m["base_url"],
        api_key=api_key,
        max_tokens=m.get("max_tokens"),
        timeout=m.get("timeout"),
        max_retries=m.get("max_retries", 2),
        extra_body=m.get("extra_body") or None,
        **sampling,
    )
