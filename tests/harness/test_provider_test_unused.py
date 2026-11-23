"""Settings' Test works for a provider no role uses yet (23 Nov: Jev before it is in Models)."""
from cuse.app import server
from cuse.config import Config


def test_an_unused_jev_provider_is_tested_on_jev_latest(monkeypatch):
    cfg = Config()
    cfg.providers = {"jev": {"kind": "jev", "url": "https://x.test", "key_env": "NO_SUCH_KEY_ENV"}}
    cfg.models = {"driver": ["deepseek:deepseek-flash"]}
    seen = {}
    from cuse import llm

    class M:
        def __init__(self, spec, c):
            seen["spec"], self.kind = spec, "jev"
    monkeypatch.setattr(llm, "Model", M)
    monkeypatch.setattr(llm, "Checker", lambda ms: type("C", (), {"yes_no": lambda self, q, f: True})())
    monkeypatch.setattr(server, "_scrub", lambda t, c, n: t)
    out = server.provider_test(cfg, "jev")
    assert out["ok"] and seen["spec"] == "jev:jev-latest"
