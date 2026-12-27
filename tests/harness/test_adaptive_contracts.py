from .test_workflow import ctx, fake
from cuse.tools import workflow as wf
from cuse.config import Config


def test_unneeded_recovery_is_not_dispatched(monkeypatch, tmp_path):
    seen, _ = fake(monkeypatch)
    wf.workflow({"stages": [{"name": "start", "tasks": [{"task": "inspect"}]},
                            {"name": "retry", "when": {"stage": "start", "status": "failed"},
                             "tasks": [{"task": "recover"}]}]}, ctx(tmp_path))
    assert [row["task"] for row in seen] == ["inspect"]


def test_optional_features_disabled():
    cfg = Config()
    assert not cfg.adaptive.get("routing") and not cfg.adaptive.get("procedures")
