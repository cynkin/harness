"""cuse/vault.py: the checks that decide whether a secret may be typed (bridge.md, section 4)."""
import sys

import pytest

from cuse import policy, vault
from cuse.config import Config
from cuse.gate import harness_files
from cuse.vault import Refused

ENTRY = {"id": "a1", "origin": "https://accounts.example.com", "user": "owner@example.com",
         "password": "hunter2-Zq", "totp": "JBSWY3DPEHPK3PXP", "subdomains": False}
ON = {"security_auto": True, "visible": True}


# ---------------------------------------------------------------- the site

@pytest.mark.parametrize("url", [
    "https://accounts.example.com/login?next=/", "https://ACCOUNTS.example.com:443/", "https://accounts.example.com./x",
])
def test_the_entrys_own_site_is_recognised(url):
    assert vault.same_site(ENTRY, url)


@pytest.mark.parametrize("url", [
    "http://accounts.example.com/login",                    # not https
    "https://accounts.example.com.evil.net/login",          # the name continues
    "https://accounts.example.com@evil.net/login",          # the name is a user name here
    "https://evil.net/accounts.example.com",                # the name is a path
    "https://accounts-example.com/", "https://example.com/", "https://x.accounts.example.com/",
    "https://accounts.example.com:8443/",                   # another port
    "https://accounts.exаmple.com/",                        # a Cyrillic a
    "https://93.184.216.34/", "javascript:alert(1)", "data:text/html,x", "file:///C:/x.html", "about:blank", "",
    "https://[::1", "https://accounts.example.com:99999/",
])
def test_everything_else_is_another_site(url):
    assert not vault.same_site(ENTRY, url)


def test_subdomains_only_when_the_entry_says_so_and_never_for_numbers():
    wide = {**ENTRY, "origin": "https://example.com", "subdomains": True}
    assert vault.same_site(wide, "https://login.example.com/") and vault.same_site(wide, "https://example.com/")
    assert not vault.same_site(wide, "https://notexample.com/") and not vault.same_site(wide, "https://example.com.evil.net/")
    assert not vault.same_site(wide, "http://login.example.com/")
    ip = {**ENTRY, "origin": "https://10.0.0.5", "subdomains": True}
    assert vault.same_site(ip, "https://10.0.0.5/") and not vault.same_site(ip, "https://x.10.0.0.5/")


def test_http_is_for_this_pc_only():
    local = {**ENTRY, "origin": "http://127.0.0.1:8000"}
    assert vault.same_site(local, "http://127.0.0.1:8000/login")
    assert not vault.same_site(local, "http://127.0.0.1:8001/login")
    with pytest.raises(Refused):
        vault.site("http://192.168.1.4/")


# ---------------------------------------------------------------- when at all

@pytest.mark.parametrize("state, depth, locks, browser, said", [
    ({}, 0, None, "own", "has not ticked"),
    ({"security_auto": True}, 0, None, "own", "visible browser"),
    (ON, 1, None, "own", "sub-agent"),
    ({**ON, "scheduled": True}, 0, None, "own", "scheduled run"),
    ({**ON, "remote": True}, 0, None, "own", "another device"),
    (ON, 0, None, "headless", "visible browser"),
    (ON, 0, {"security_auto": False}, "own", "organization"),
])
def test_the_tick_applies_only_to_the_main_agent_of_a_visible_session(state, depth, locks, browser, said):
    assert said in vault.may_use(state, depth, locks, browser)
    with pytest.raises(Refused) as e:
        vault.secret_for(ENTRY, "password", ENTRY["origin"], "", "password", state, depth, locks, browser)
    assert "hunter2" not in str(e.value)


def test_with_the_tick_on_it_applies():
    assert vault.may_use(ON, 0, None, "own") == "" and vault.may_use(ON, 0, {"security_auto": True}, "everyday") == ""


# ---------------------------------------------------------------- the form

def test_a_password_goes_only_into_a_password_field_of_its_own_site():
    top = "https://accounts.example.com/login"
    assert vault.secret_for(ENTRY, "password", top, "", "password", ON, browser="own") == "hunter2-Zq"
    assert vault.secret_for(ENTRY, "password", top, top, "password", ON, browser="own") == "hunter2-Zq"
    assert vault.secret_for(ENTRY, "user", top, "", "email", ON, browser="own") == "owner@example.com"
    for args, said in [
        (("password", "https://accounts.example.com.evil.net/login", "", "password"), "this page is on accounts.example.com.evil.net"),
        (("password", "http://accounts.example.com/login", "", "password"), "not on https"),
        (("password", top, "https://ads.evil.net/frame", "password"), "frame from another site"),
        (("password", top, "", "text"), "not a password field"),            # a field that would show it
        (("password", top, "", "search"), "not a password field"),
        (("user", top, "", "password"), "not a text field"),
        (("code", top, "", "checkbox"), "does not take a code"),
        (("pin", top, "", "password"), "unknown kind"),
    ]:
        with pytest.raises(Refused) as e:
            vault.secret_for(ENTRY, *args, ON, browser="own")
        assert said in str(e.value) and str(e.value).startswith("nothing was typed")
        assert "hunter2" not in str(e.value) and "JBSWY" not in str(e.value)


def test_a_frame_of_the_site_inside_another_site_gets_nothing():
    with pytest.raises(Refused):                    # the top page decides, whatever the frame is
        vault.check_form(ENTRY, "https://evil.net/", "https://accounts.example.com/login", "password")


# ---------------------------------------------------------------- codes

def test_the_code_generator_matches_the_standard():
    seed = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"         # RFC 6238's "12345678901234567890"
    assert vault.code(seed, at=59, digits=8) == "94287082"
    assert vault.code(seed, at=1111111109, digits=8) == "07081804"
    assert vault.code("gezd gnbv gy3t qojq gezd gnbv gy3t qojq", at=59, digits=8) == "94287082"
    assert len(vault.code(ENTRY["totp"], at=0)) == 6
    top = "https://accounts.example.com/2fa"
    assert vault.secret_for(ENTRY, "code", top, "", "tel", ON, browser="own") == vault.code(ENTRY["totp"])
    with pytest.raises(Refused):
        vault.secret_for({**ENTRY, "totp": ""}, "code", top, "", "tel", ON, browser="own")
    with pytest.raises(ValueError):
        vault.code("not base32 !")


# ---------------------------------------------------------------- what leaves the module

def test_nothing_shown_holds_a_secret():
    for shown in (vault.public(ENTRY), vault.for_model(ENTRY)):
        assert "hunter2" not in str(shown) and "JBSWY" not in str(shown)
    assert vault.for_model(ENTRY) == {"site": "accounts.example.com", "user": "l...@example.com", "has_code": True}
    assert vault.mask_user("admin") == "a..." and vault.mask_user("") == "..."


@pytest.mark.skipif(sys.platform != "win32", reason="the vault is protected by Windows")
def test_the_store_round_trip(tmp_path):
    made = vault.add(tmp_path, "https://Accounts.Example.com/login", " owner@example.com ", "hunter2-Zq", "jbsw y3dp ehpk 3pxp")
    assert made["origin"] == "https://accounts.example.com" and made["has_code"] and "password" not in made
    assert b"hunter2" not in (tmp_path / vault.FILE).read_bytes()
    vault.add(tmp_path, "https://accounts.example.com", "other@example.com", "pw2")
    assert [e["user"] for e in vault.listing(tmp_path)] == ["owner@example.com", "other@example.com"]
    url = "https://accounts.example.com/login"
    assert vault.find(tmp_path, url) is None                                    # two accounts: the model must pick
    assert vault.find(tmp_path, url, "o...@example.com")["password"] == "pw2"
    assert vault.choices(tmp_path, url)[0] == {"site": "accounts.example.com", "user": "l...@example.com", "has_code": True}
    assert vault.find(tmp_path, "https://evil.net/") is None and vault.choices(tmp_path, "nonsense") == []
    assert vault.remove(tmp_path, made["id"]) and not vault.remove(tmp_path, made["id"])
    assert vault.find(tmp_path, url)["user"] == "other@example.com"
    for bad in ("http://example.com", "ftp://example.com", "example", ""):
        with pytest.raises(ValueError):
            vault.add(tmp_path, bad, "u", "p")
    with pytest.raises(ValueError):
        vault.add(tmp_path, "https://example.com", "u", "p", totp="1")
    (tmp_path / vault.FILE).write_bytes(b"damaged")
    assert vault.listing(tmp_path) == []


def test_no_run_may_touch_the_vault_and_the_locks_are_known(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "org_path", lambda: tmp_path / "org" / "policy.toml")
    names = {p.name for p in harness_files(Config(root=tmp_path)).values()}
    assert "vault.dat" in names
    assert {"security_auto", "admin_helper"} <= set(policy.LOCKS)
