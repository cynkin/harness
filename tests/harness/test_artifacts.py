"""publish (tools/artifacts.py): a page in the working folder, off by default, served sandboxed."""
from pathlib import Path

import pytest

from cuse import config as config_module
from cuse.config import Config
from cuse.session import Session
from cuse.tools import artifacts, registry
from cuse.types import Context
from tests.harness.test_app_server import make  # noqa: F401  (the fixture)


def ctx_for(tmp_path):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    session = Session.new("goal", root=tmp_path / "sessions", workdir=work)
    return Context(goal="goal", session=session, workdir=work, config=Config(root=tmp_path)), session


def test_the_page_is_written_in_the_working_folder_and_recorded(tmp_path):
    ctx, session = ctx_for(tmp_path)
    r = artifacts.publish({"title": "Sales chart", "html": "<h1>héllo</h1>"}, ctx)
    assert r.ok
    p = Path(r.data["path"])
    assert p == (tmp_path / "work" / "artifacts" / "sales-chart-1.html").resolve()
    assert p.read_text(encoding="utf-8") == "<h1>héllo</h1>"
    again = artifacts.publish({"title": "Sales chart", "html": "<p>2</p>"}, ctx)
    assert Path(again.data["path"]).name == "sales-chart-2.html"
    ev = [e for e in session.events() if e["type"] == "artifact"]
    assert ev[0]["title"] == "Sales chart" and ev[0]["path"] == str(p)


def test_the_gate_sees_a_write_of_that_path(tmp_path):
    ctx, _ = ctx_for(tmp_path)
    tool = registry.get("publish")
    assert tool.effect == "write" and tool.toolset == "artifacts"
    facts = tool.facts({"title": "x", "html": "<p>"}, ctx)
    assert Path(facts["path"]).parent == (tmp_path / "work" / "artifacts").resolve()


def test_a_page_over_the_size_set_in_limits_is_refused(tmp_path):
    # limits.md: the size cap guards only space, so it is off by default; Settings › Limits sets it.
    ctx, _ = ctx_for(tmp_path)
    cap = 2 * 1024 * 1024
    ctx.config.limits["artifacts.max_bytes"] = cap
    r = artifacts.publish({"title": "big", "html": "a" * (cap + 1)}, ctx)
    assert not r.ok and "2 MB" in r.text
    assert not (tmp_path / "work" / "artifacts").exists()
    assert artifacts.publish({"title": "ok", "html": "a" * cap}, ctx).ok


def test_it_is_not_offered_by_default_and_can_be_turned_on():
    assert "artifacts" not in config_module.DEFAULT_TOOLSETS
    assert "artifacts" not in Config().toolsets
    assert "artifacts" in registry.SET_LINES and "artifacts" in registry.MODULES
    assert "publish" not in {t.name for t in registry.tools_for(config_module.DEFAULT_TOOLSETS)}
    assert "publish" in {t.name for t in registry.tools_for(["core", "artifacts"])}
    from cuse.app import store
    assert "artifacts" in config_module.KNOWN_TOOLSETS and store  # settings accepts it


def served(make, tmp_path):
    c = make()
    work = Path(c.h.config().root) / "work"
    session = Session.new("goal", root=c.h.runs.root, workdir=work)
    ctx = Context(goal="goal", session=session, workdir=work, config=c.h.config())
    r = artifacts.publish({"title": "Page", "html": "<script>1</script>"}, ctx)
    assert r.ok
    return c, session.id, Path(r.data["path"]).name


def test_listed_and_served_with_csp_and_nosniff(make, tmp_path):
    c, sid, name = served(make, tmp_path)
    status, rows, _ = c.call("GET", f"/api/sessions/{sid}/artifacts")
    assert status == 200 and any(r["name"] == name and r.get("page") for r in rows)
    status, body, r = c.call("GET", f"/api/artifacts/{sid}/{name}")
    assert status == 200 and body == b"<script>1</script>"
    csp = r.getheader("Content-Security-Policy")
    assert "default-src 'none'" in csp and "sandbox allow-scripts" in csp and "script-src 'unsafe-inline'" in csp
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    assert r.getheader("Content-Type").startswith("text/html")


@pytest.mark.parametrize("bad", ["..%2Fsecret.html", "%2E%2E%5Csecret.html", "x.txt", ".hidden.html", "nope.html"])
def test_traversal_and_other_files_are_refused(make, tmp_path, bad):
    c, sid, name = served(make, tmp_path)
    (Path(c.h.config().root) / "work" / "secret.html").write_text("no", encoding="utf-8")
    (Path(c.h.config().root) / "work" / "artifacts" / "x.txt").write_text("no", encoding="utf-8")
    assert c.call("GET", f"/api/artifacts/{sid}/{bad}")[0] == 404
    assert c.call("GET", f"/api/artifacts/nosuchsession/{name}")[0] == 404


def test_the_token_is_required(make, tmp_path):
    c, sid, name = served(make, tmp_path)
    assert c.call("GET", f"/api/artifacts/{sid}/{name}", token=False)[0] == 401
    assert c.call("GET", f"/api/sessions/{sid}/artifacts", token=False)[0] == 401


def test_an_escaped_title_is_shown_and_named_as_plain_text():
    from cuse.tools import artifacts
    assert artifacts._plain("Fruit, Veg &amp; Nuts") == "Fruit, Veg & Nuts"
    assert artifacts._slug("Fruit, Veg &amp; Nuts") == "fruit-veg-nuts"
