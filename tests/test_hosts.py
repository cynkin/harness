"""agent/ollama.base: the first Ollama host that answers; none, and it says so at once."""
import pytest
import requests

from agent import config, ollama


class Answer:
    def raise_for_status(self):
        pass


def test_hosts_none_never_uses_ollama(monkeypatch):
    monkeypatch.setattr(config, "HOSTS", [])
    monkeypatch.setattr(ollama, "_host", {"url": None, "at": -1e9})
    monkeypatch.setattr(ollama._HTTP, "get", lambda *a, **k: pytest.fail("probed"))
    with pytest.raises(ollama.HostDown):
        ollama.base()


def test_the_first_host_that_answers_is_used_and_none_fails_fast(monkeypatch):
    monkeypatch.setattr(config, "HOSTS", ["wdesktop", "laptop"])
    monkeypatch.setattr(ollama, "_host", {"url": None, "at": -1e9})
    tried = []

    def get(url, timeout):
        tried.append(url)
        if "wdesktop" in url:
            raise requests.ConnectionError("off")
        return Answer()
    monkeypatch.setattr(ollama._HTTP, "get", get)
    assert ollama.base() == "http://laptop:11434"
    assert ollama.base() == "http://laptop:11434" and len(tried) == 2        # kept, not probed again
    ollama.forget_host()
    monkeypatch.setattr(ollama._HTTP, "get", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError()))
    with pytest.raises(ollama.HostDown):
        ollama.base()
    monkeypatch.setattr(ollama._HTTP, "get", lambda *a, **k: pytest.fail("probed again within a minute"))
    with pytest.raises(ollama.HostDown):
        ollama.base()
