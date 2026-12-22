import pytest

from moderation.config import build_llm, load_config, model_label

ENV = ("LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_EXTRA_BODY", "OPENAI_API_KEY")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ENV:
        monkeypatch.delenv(var, raising=False)


def test_defaults_from_conf_yaml():
    model = load_config(env_file=None)["model"]
    assert model["provider"] == "ollama"
    assert model["name"] == "qwen2.5:7b"
    assert model["base_url"] == "http://localhost:11434"


def test_environment_overrides_conf_yaml(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "org/some-model:latest")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_EXTRA_BODY", '{"reasoning_effort": "none"}')
    config = load_config(env_file=None)
    assert config["model"]["provider"] == "openai"
    assert config["model"]["base_url"] == "https://api.example.com/v1"
    assert config["model"]["extra_body"] == {"reasoning_effort": "none"}
    assert model_label(config) == "some-model-latest"


def test_arguments_override_environment(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "from-env")
    assert load_config(env_file=None, name="from-argument")["model"]["name"] == "from-argument"


def test_env_file_is_read(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LLM_MODEL=llama3.1:8b\n")
    assert load_config(env_file=env_file)["model"]["name"] == "llama3.1:8b"


def test_unknown_provider():
    with pytest.raises(ValueError, match="unknown provider"):
        load_config(env_file=None, provider="other")


def test_build_ollama_model():
    llm = build_llm(load_config(env_file=None, name="mistral:7b", base_url="http://gpu-server:11434"))
    assert (llm.model, llm.base_url, llm.temperature, llm.num_ctx) == (
        "mistral:7b",
        "http://gpu-server:11434",
        0.0,
        6144,
    )


def test_build_openai_compatible_model(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    config = load_config(env_file=None, provider="openai", name="any-model", base_url="http://localhost:8000/v1")
    llm = build_llm(config)
    assert (llm.model_name, llm.openai_api_base) == ("any-model", "http://localhost:8000/v1")


def test_openai_provider_requires_a_key():
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        build_llm(load_config(env_file=None, provider="openai"))
