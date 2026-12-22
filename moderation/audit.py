"""Journal d'audit : une ligne JSON par étape du pipeline."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path | str | None):
        self.path = Path(path) if path else None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, state: dict, event: str, **data) -> None:
        if self.path is None:
            return
        line = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "run_id": state["run_id"],
            "message_id": state["message_id"],
            "event": event,
            **data,
        }
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")

    def read(self) -> list[dict]:
        if self.path is None or not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
