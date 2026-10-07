"""Is the Ollama host reachable and is the vision model pulled? Skips if it is not.

MAI-UI is the only model a Jev run loads (config.VLM); qwen3 was the retired
engine's planner (legacy/README.md)."""
import pytest, requests

from agent import config, ollama


@pytest.fixture(scope="module")
def models():
    try:
        return ollama.installed_models()
    except (requests.RequestException, OSError, ollama.HostDown) as e:
        pytest.skip(f"ollama host {config.HOST!r} unreachable: {e}")


def test_the_vision_model_is_pulled(models):
    # Ollama reads a name with no tag as ":latest", and lists it that way.
    name = config.VLM if ":" in config.VLM else f"{config.VLM}:latest"
    assert name in models, f"`ollama pull {config.VLM}` on {config.HOST}"


def test_the_vision_model_answers_text(models, monkeypatch):
    # The advisor's fallback, and the only model a file of the person's reaches.
    # The real host, past conftest's stand-in one (a live check, skipped without it).
    monkeypatch.setattr(ollama, "_host", {"url": f"http://{config.HOST}:11434", "at": 1e18})
    out = ollama.generate(config.VLM, "What is 2 + 2? Reply with only the number.", num_predict=16)
    assert "4" in out
