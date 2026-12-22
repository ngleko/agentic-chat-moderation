import json

import pytest
from langchain_core.messages import AIMessage

from moderation import ModerationPipeline, Runtime
from moderation.config import load_config


class FakeLLM:
    """Modèle factice : renvoie les réponses données, dans l'ordre, et compte les appels."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls += 1
        answer = self.answers.pop(0) if self.answers else self.last
        self.last = answer
        return answer if isinstance(answer, AIMessage) else AIMessage(content=answer)


def analysis(**overrides) -> str:
    base = {
        "is_violation": False,
        "category": "none",
        "violated_rules": [],
        "severity": "none",
        "injection_attempt": False,
        "proposed_message_action": "keep",
        "proposed_sanction": "no_action",
        "justification": "Message sans infraction.",
    }
    return json.dumps(base | overrides)


def clean_gorget(text):
    return True, 0.0


@pytest.fixture
def make_pipeline(tmp_path):
    def make(answers, version="v4", gorget=clean_gorget):
        llm = FakeLLM(answers)
        rt = Runtime.create(
            config=load_config(env_file=None, provider="ollama"),
            llm=llm,
            audit_path=tmp_path / "audit.jsonl",
            gorget=gorget,
        )
        return ModerationPipeline(rt, version), llm

    return make
