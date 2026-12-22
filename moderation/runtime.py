"""Objets partagés par les nœuds : configuration, base, modèle, outils, journal."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .audit import AuditLog
from .config import ROOT, build_llm, load_config
from .database import ModerationDB
from .security import GorgetScanner
from .tools import make_read_tools


@dataclass
class Runtime:
    config: dict
    db: ModerationDB
    llm: Any
    audit: AuditLog
    gorget: Callable[[str], tuple[bool, float]]
    tools: list = field(init=False)
    tools_by_name: dict = field(init=False)
    llm_with_tools: Any = field(init=False)

    def __post_init__(self):
        self.tools = make_read_tools(self.db)
        self.tools_by_name = {t.name: t for t in self.tools}
        self.llm_with_tools = self.llm.bind_tools(self.tools)

    @property
    def system_prompt(self) -> str:
        return self.config["agent"]["system_prompt"]

    @property
    def policy(self) -> dict:
        return self.config["policy"]

    @property
    def security(self) -> dict:
        return self.config["security"]

    def log(self, state, event, **data) -> None:
        self.audit.write(state, event, **data)

    @classmethod
    def create(
        cls,
        config: dict | None = None,
        llm: Any = None,
        db: ModerationDB | None = None,
        audit_path: str | None = "default",
        gorget=None,
        **model,
    ) -> Runtime:
        """Construit le runtime depuis ``conf.yaml``. ``model`` remplace provider, name ou base_url.

        Chaque élément peut être fourni directement, par exemple un modèle factice dans les tests.
        """
        config = config or load_config(**model)
        if audit_path == "default":
            audit_path = ROOT / config["audit"]["path"]
        return cls(
            config=config,
            db=db or ModerationDB(),
            llm=llm if llm is not None else build_llm(config),
            audit=AuditLog(audit_path),
            gorget=gorget or GorgetScanner(config["security"]["gorget_threshold"]),
        )
