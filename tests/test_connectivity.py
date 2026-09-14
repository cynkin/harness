"""Is the Ollama host reachable and are both models pulled? Skips if it is not."""
import pytest, requests

from agent import config, ollama


@pytest.fixture(scope="module")
def models():
    try:
        return ollama.installed_models()
    except (requests.RequestException, OSError) as e:
        pytest.skip(f"ollama host {config.HOST!r} unreachable: {e}")


@pytest.mark.parametrize("model", [config.PLANNER, config.VLM])
def test_model_is_pulled(models, model):
    # Ollama reads a name with no tag as ":latest", and lists it that way.
    name = model if ":" in model else f"{model}:latest"
    assert name in models, f"`ollama pull {model}` on {config.HOST}"


def test_planner_answers(models):
    out = ollama.generate(config.PLANNER, "What is 2 + 2? Reply with only the number.",
                          num_predict=16)
    assert "4" in out
