"""cuse doctor --security: planted faults are found, a clean home has none, nothing is written."""
import os
import subprocess
import sys

from cuse.config import Config
from cuse.doctor import security


def _cfg(home, **kw):
    # The sandbox on: `security` now also flags it being off on a platform that has one (9 Dec),
    # and these tests are about the other findings.
    return Config(root=home, policy_path=home / "policy.toml", sandbox={"shell": "on"}, **kw)


def _listing(home):
    return sorted((str(p.relative_to(home)), p.stat().st_size, p.stat().st_mtime_ns) for p in home.rglob("*"))


def _clean(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _owner_only(home)
    (home / "cuse.toml").write_text('mode = "ask"\n', encoding="utf-8")
    (home / "policy.toml").write_text('[harness]\nallow = ["shell_run(git status)"]\n', encoding="utf-8")
    temp = tmp_path / "temp"
    temp.mkdir()
    return home, temp


def _owner_only(folder):
    """A clean home: only the owner, SYSTEM and administrators (a temp folder may inherit more)."""
    if sys.platform == "win32":
        subprocess.run(["icacls", str(folder), "/inheritance:r", "/grant:r",
                        f"{os.environ['USERNAME']}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"],
                       capture_output=True, check=True)
    else:
        os.chmod(folder, 0o700)


def _open_to_all(folder):
    if sys.platform == "win32":
        subprocess.run(["icacls", str(folder), "/grant", "*S-1-1-0:(OI)(CI)M"], capture_output=True, check=True)
    else:
        os.chmod(folder, 0o777)


def test_clean_home_has_no_findings(tmp_path):
    home, temp = _clean(tmp_path)
    assert security(_cfg(home), temp=temp, browser_lines=[]) == []


def test_five_planted_faults_are_found(tmp_path):
    home, temp = _clean(tmp_path)
    (home / "policy.toml").write_text('[harness]\nallow = ["purchase"]\n', encoding="utf-8")       # 1
    (home / "cuse.toml").write_text('mode = "goal"\n', encoding="utf-8")                           # 2
    (home / ".env").write_text("DEEPSEEK_API_KEY=sk-planted\n", encoding="utf-8")                  # 3
    (home / "runs" / "cuse-profile-x").mkdir(parents=True)                                         # 5
    shared = tmp_path / "shared"                                                                   # 6
    shared.mkdir()
    (shared / "hook.py").write_text("print()\n", encoding="utf-8")
    _open_to_all(shared)
    cfg = _cfg(home, providers={"deepseek": {"key_env": "DEEPSEEK_API_KEY"}},
               hooks=[{"on": "run_end", "run": f'python "{shared / "hook.py"}"'}])
    before = _listing(home)
    found = security(cfg, temp=temp, browser_lines=[])
    assert _listing(home) == before
    text = "\n".join(f.what for f in found)
    assert "'purchase'" in text
    assert 'mode = "goal"' in text
    assert "DEEPSEEK_API_KEY" in text
    assert "cuse-profile-x" in text and "not seeded" in text
    assert "hook" in text and "other users can write" in text
    assert len(found) == 5


def test_only_the_browser_profile_names_are_profiles(tmp_path):
    """The sandbox, MCP and run_code temp folders are also `cuse-*` and often empty; they are not
    browser profiles (9 Dec, found by running the doctor page live)."""
    from cuse import doctor
    home, temp = _clean(tmp_path)
    for name in ("cuse-mcp-abc", "cuse-sbx-abc", "cuse-hook-abc", "cuse-code", "cuse-own-abc"):
        (temp / name).mkdir()
    (temp / "cuse-hidden-abc").mkdir()
    found = doctor.unseeded_profiles(_cfg(home), temp=temp)
    assert len(found) == 1 and "cuse-hidden-abc" in found[0].what


def test_seeded_profile_and_loopback_port_are_fine(tmp_path):
    home, temp = _clean(tmp_path)
    prof = temp / "cuse-ok"
    prof.mkdir()
    (prof / "Local State").write_text('{"password_manager": {"os_password_blank": false}}', encoding="utf-8")
    lines = [f'chrome.exe --user-data-dir="{prof}" --remote-debugging-address=127.0.0.1',
             f'chrome.exe --user-data-dir="{temp / "cuse-bad"}" --remote-debugging-address=0.0.0.0']
    found = security(_cfg(home), temp=temp, browser_lines=lines)
    assert [f.severity for f in found] == ["high"] and "0.0.0.0" in found[0].what


def test_yes_in_schedule(tmp_path):
    home, temp = _clean(tmp_path)
    (home / "schedules.toml").write_text('[[run]]\nargs = "--yes tidy"\n', encoding="utf-8")
    assert any("--yes" in f.what for f in security(_cfg(home), temp=temp, browser_lines=[]))
