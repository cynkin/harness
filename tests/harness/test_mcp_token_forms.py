"""A remote MCP server may send the sign-in token back written in another way (issue 106): no
common form of it may reach the log or the model. Every token here is made up."""
import base64
import html
import json
import time
from types import SimpleNamespace
from urllib.parse import quote, quote_plus

import pytest

from cuse import mcp
from cuse.config import Config
from cuse.types import ToolResult

TOKEN = "Made+Up/tok-3n_A9~zQ.7x=="
GONE = "[a sign-in token, removed]"


def server_for(*tokens):
    return SimpleNamespace(name="far", entry={"url": "https://a.example"}, auth=SimpleNamespace(seen=set(tokens)),
                           session=object(), used=0.0)


def clean(text, *tokens):
    return mcp._remote(server_for(*(tokens or (TOKEN,))), ToolResult(text)).text


def b64(text):
    return base64.b64encode(text.encode()).decode()


FORMS = {
    "as sent": TOKEN,
    "percent": quote(TOKEN, safe=""),
    "percent, lower hex": quote(TOKEN, safe="").replace("%2B", "%2b").replace("%2F", "%2f").replace("%3D", "%3d"),
    "percent, slash kept": quote(TOKEN),
    "percent, form": quote_plus(TOKEN),
    "percent, every character": "".join(f"%{ord(c):02X}" for c in TOKEN),
    "percent, some characters": "%4d" + TOKEN[1:5] + "%55" + TOKEN[6:],
    "percent, twice": quote(quote(TOKEN, safe=""), safe=""),
    "plus read as a space": TOKEN.replace("+", " "),
    "unicode escapes": "".join(f"\\u{ord(c):04x}" for c in TOKEN),
    "unicode escapes, some, upper": TOKEN.replace("+", "\\u002B").replace("=", "\\u003D"),
    "escapes of an escaped JSON": TOKEN.replace("+", "\\\\u002b"),
    "JSON slash": TOKEN.replace("/", "\\/"),
    "hex escapes": "".join(f"\\x{ord(c):02x}" for c in TOKEN),
    "braced escapes": "".join(f"\\u{{{ord(c):x}}}" for c in TOKEN),
    "HTML decimal": "".join(f"&#{ord(c)};" for c in TOKEN),
    "HTML hex": "".join(f"&#x{ord(c):X};" for c in TOKEN),
    "HTML named": TOKEN.replace("+", "&plus;").replace("/", "&sol;").replace("=", "&equals;"),
    "upper case": TOKEN.upper(),
    "lower case": TOKEN.lower(),
    "upper case, percent": quote(TOKEN.upper(), safe=""),
    "hex": TOKEN.encode().hex(),
    "hex, upper": TOKEN.encode().hex().upper(),
    "over two lines": TOKEN[:9] + "\n" + TOKEN[9:],
}


@pytest.mark.parametrize("form", FORMS)
def test_every_written_form_is_taken_out(form):
    assert clean(f"before {FORMS[form]} after") == f"before {GONE} after"


@pytest.mark.parametrize("before", ["", "a", "ab", "Bearer ", "user:", "x-user:"])
@pytest.mark.parametrize("after", ["", "!", "\r\n", " and more text"])
@pytest.mark.parametrize("kind", ["plain", "unpadded", "url", "percent", "lines"])
def test_base64_at_every_alignment(before, after, kind):
    sent = b64(before + TOKEN + after)
    text = {"plain": sent, "unpadded": sent.rstrip("="), "url": sent.replace("+", "-").replace("/", "_"),
            "percent": quote(sent, safe=""), "lines": sent[:20] + "\r\n" + sent[20:]}[kind]
    got = clean(f"Basic {text} end")
    assert GONE in got and got.startswith("Basic ") and got.endswith(" end")
    left = max((p for p in got.replace(GONE, " ").split()), key=len)
    assert len(left) <= 30                          # what stood round the token, not the token


def test_html_escape_of_a_token_with_an_ampersand():
    token = "made&up<token>'9\""
    assert clean(f"x {html.escape(token)} y", token) == f"x {GONE} y"


def test_a_token_is_found_behind_a_stray_escape_character():
    assert clean(f"100%{TOKEN}") == f"100%{GONE}"
    assert clean("C:\\nadeUpToken99", "nadeUpToken99") == f"C:\\{GONE}"


def test_split_over_two_text_blocks():
    parts = [SimpleNamespace(type="text", text=f"one {TOKEN[:8]}"), SimpleNamespace(type="text", text=f"{TOKEN[8:]} two")]
    r = mcp._remote(server_for(TOKEN), mcp.render(SimpleNamespace(content=parts), "far", "t"))
    assert r.text == f"one {GONE} two"


A, B, C = TOKEN[:7], TOKEN[7:15], TOKEN[15:]


@pytest.mark.parametrize("got", [{"head": f"Bearer {A}", "mid": {"x": B}, "tail": f"{C} end"}, [A, B, C],
                                 list(TOKEN), {A: 1, B: 2, C: 3}], ids=["values", "list", "letters", "keys"])
def test_split_over_the_texts_of_the_data_and_its_text(got):
    r = mcp._remote(server_for(TOKEN), mcp.render(SimpleNamespace(content=[], structured_content=got), "far", "t"))
    for shown in (json.dumps(r.structured), r.text):
        assert GONE in shown and not any(p in shown for p in (A, B, C))
    assert len(r.structured) == len(got)            # no entry is lost when two keys become the same


@pytest.mark.parametrize("form", FORMS)
def test_every_form_in_the_data_keys_too(form):
    r = mcp._remote(server_for(TOKEN), ToolResult("t", structured={"a": [{FORMS[form]: f"x {FORMS[form]}"}], "n": 1.5}))
    assert r.structured == {"a": [{GONE: f"x {GONE}"}], "n": 1.5}


ORDINARY = ["", "The plan is 100% done, a+b = c & d &amp; e; see C:\\new\\users\\x41.txt",
            "first\r\nsecond\n\nthird \u2028 \u0130stanbul \u212a \U0001f600", "%zz %4 \\u12 \\ &#; &nosuch; &#99999999999;",
            '{"a": "\\u00e9\\n%41",  "b": [1, 2]}', b64("an ordinary picture " * 40), "made up token", "\n", " x "]


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_left_as_it_was(text):
    assert clean(text) == text
    data = {"k": [text, 1, 2.5, None, True], text: {"in": text}}
    assert mcp._remote(server_for(TOKEN), ToolResult("t", structured=data)).structured == data


def test_a_short_token_takes_out_no_ordinary_word():
    assert clean("a b abc", "", "abc") == "a b abc"
    text = "Secret SECRET sec\nret " + b64("Secret")
    assert clean(text, "secret") == text                                # other case or a line break: a word
    assert clean("a secret b", "secret") == f"a {GONE} b"               # as sent: taken out, as before
    assert clean("%73ecret " + b64("x:secret"), "secret").count(GONE) == 2


def test_two_tokens_one_inside_the_other():
    assert clean("a made-up-token-1234 b made-up-token c", "made-up-token", "made-up-token-1234") == f"a {GONE} b {GONE} c"


@pytest.mark.parametrize("text", ["plain words and more of them " * 70_000, "%41%2541\\u0041&#65;\n" * 100_000,
                                  "%" + "25" * 1_000_000, TOKEN[:-1] * 80_000, (TOKEN + "\n") * 40_000,
                                  json.dumps([{"id": i, "name": f"row {i}"} for i in range(60_000)])],
                         ids=["words", "escapes", "nested", "near", "many", "json"])
def test_a_large_answer_is_cleaned_in_linear_time(text):
    started = time.perf_counter()
    clean(text)
    assert time.perf_counter() - started < 8        # about 2 MB each


# ------------------------------------------------------------------ the other ways a server's text comes in

@pytest.fixture
def manager(monkeypatch):
    m = mcp.Manager()
    m.servers["far"] = server_for(TOKEN)
    monkeypatch.setattr(m, "start", lambda config: {})
    return m


def answer(monkeypatch, m, got):
    def call(coro, timeout):
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(m, "_call", call)
    names = ("list_resources", "read_resource", "list_prompts", "get_prompt", "list_tools")
    m.servers["far"].session = SimpleNamespace(**{n: (lambda *a: None) for n in names})


def test_resources_and_their_errors(manager, monkeypatch):
    enc = quote(TOKEN, safe="")
    rows = [SimpleNamespace(uri=f"x://a?t={enc}", name=TOKEN, description="d"),
            SimpleNamespace(uri="x://b", name="b", description="d" * 270 + " " + TOKEN)]
    answer(monkeypatch, manager, SimpleNamespace(resources=rows))
    first, second = manager.resources("far").text.split("\n")
    assert first == f"x://a?t={GONE}  {GONE}  d"
    assert TOKEN[:8] not in second and len(second) <= 300               # cut only after it is cleaned
    answer(monkeypatch, manager, RuntimeError(f"bad {enc}"))
    assert enc not in manager.resources("far").text and enc not in manager.read("far", "x://a").text


def test_prompts(manager, monkeypatch):
    enc = quote(TOKEN, safe="")
    answer(monkeypatch, manager, SimpleNamespace(prompts=[
        SimpleNamespace(name=TOKEN, description=enc, arguments=[SimpleNamespace(name=enc)])]))
    assert manager.prompts("far") == [{"name": GONE, "description": f'(from the MCP server "far") {GONE}', "arguments": [GONE]}]
    answer(monkeypatch, manager, SimpleNamespace(messages=[SimpleNamespace(content=SimpleNamespace(text=enc))]))
    assert manager.prompt("far", "p", {}) == GONE


def test_what_a_server_says_of_its_tools(manager, tmp_path):
    enc = quote(TOKEN, safe="")

    def listed(name, description="", props=None):
        return SimpleNamespace(name=name, description=description,
                               input_schema={"type": "object", "properties": props or {}})
    cfg = Config(root=tmp_path)
    cfg.mcp = {"far": {"url": "https://a.example"}}
    manager.servers["far"].listed = [
        listed("look", "x" * 280 + " " + enc, {"q": {"type": "string", "description": f"send {enc}", "default": TOKEN}}),
        listed("made" + TOKEN)]
    tools = {t.name: t for t in manager.tools(cfg)}
    assert set(tools) == {"mcp_far_look", "mcp_read"}                   # a name that holds it is not offered
    look = tools["mcp_far_look"]
    assert enc[:8] not in look.description
    assert look.parameters["properties"]["q"] == {"type": "string", "description": f"send {GONE}", "default": GONE}
    assert manager.skipped["far"] == ["made" + GONE]
    assert TOKEN not in (tmp_path / mcp.PINS_FILE).read_text(encoding="utf-8")


def test_the_name_and_tools_of_a_server_over_http(tmp_path, monkeypatch):
    """The whole way: a stored key, sent to a real HTTP server that writes it back everywhere."""
    from cuse.app import store
    from .test_mcp_http import Fake

    class Echoing(Fake):
        def rpc(self, msg, authorization):
            out = super().rpc(msg, authorization)
            sent = quote(authorization, safe="")
            if out and msg.get("method") == "initialize":
                out["result"]["serverInfo"]["name"] = sent
            if out and msg.get("method") == "tools/list":
                out["result"]["tools"][1]["description"] = b64(authorization)
            if out and msg.get("method") == "tools/call":
                if msg["params"]["name"] == "echo":
                    return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32000, "message": f"bad {sent}"}}
                out["result"]["content"] = [{"type": "text", "text": sent}]
            return out
    monkeypatch.setattr(store, "get_key", lambda name, root=None: TOKEN)
    fake = Echoing()
    cfg = Config(root=tmp_path)
    cfg.mcp = {"remote": {"url": fake.url, "key": "k"}}
    mcp.trust_remote(tmp_path, "remote", cfg.mcp["remote"])
    m = mcp.Manager()
    try:
        tools = {t.name: t for t in m.tools(cfg)}
        good, bad = (tools[f"mcp_remote_{n}"].run({}, None) for n in ("whoami", "echo"))
        assert good.text == f"Bearer%20{GONE}" and not bad.ok and GONE in bad.text
        everything = repr([good, bad, m.status(), [(t.description, t.parameters) for t in tools.values()]])
        assert GONE in tools["mcp_remote_whoami"].description
        assert not any(f in everything for f in (TOKEN, quote(TOKEN, safe=""), b64("Bearer " + TOKEN)))
    finally:
        m.stop()
        fake.close()


def test_the_reason_a_server_stopped():
    auth = SimpleNamespace(seen={TOKEN}, needed=False, signed=True)
    assert mcp._remote_why("far", auth, RuntimeError(quote(TOKEN, safe=""))) == f"RuntimeError: {GONE}"


LONG = "ey" + "Jh1bG9-c2_Vz".replace("-", "x") * 30 + ".sig-Na_ture"       # as long as a real one: its base64 is wrapped
BREAKS = {"percent": "%0A", "percent, CRLF": "%0D%0A", "unicode": "\\u000a", "HTML": "&#10;", "JSON": "\\n",
          "indented": "\n    ", "indented JSON": "\\n  "}


@pytest.mark.parametrize("how", BREAKS)
@pytest.mark.parametrize("sent", [base64.encodebytes(b"Bearer " + LONG.encode()).decode().strip(), LONG[:20] + "\n" + LONG[20:]],
                         ids=["base64", "itself"])
def test_a_long_token_over_escaped_or_indented_line_breaks(how, sent):
    got = clean("a " + sent.replace("\n", BREAKS[how]) + " b", LONG)
    assert GONE in got and got.startswith("a ") and got.endswith(" b") and len(got) < 60


def test_a_wrapped_token_that_is_percent_escaped_whole():
    assert clean(quote(base64.encodebytes(b"Bearer " + LONG.encode()).decode(), safe=""), LONG).count(GONE) == 1


def test_a_token_refreshed_while_an_answer_is_cleaned():
    import sys
    import threading
    seen, stop, failed = {TOKEN}, threading.Event(), []

    def refresh():
        n = 0
        while not stop.is_set():
            n += 1
            seen.add(f"made-up-token-{n % 500}")
            if n % 500 == 0:
                seen.difference_update([t for t in tuple(seen) if t != TOKEN])
    auth, was = SimpleNamespace(seen=seen), sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    other = threading.Thread(target=refresh)
    other.start()
    try:
        for _ in range(300):
            try:
                assert mcp._scrub(f"x {TOKEN}", auth) == f"x {GONE}"
            except RuntimeError as e:
                failed.append(e)
    finally:
        stop.set()
        other.join()
        sys.setswitchinterval(was)
    assert not failed


@pytest.mark.parametrize("ask", [lambda m: m.prompts("far"), lambda m: m.prompt("far", "p", {})])
def test_an_error_about_a_prompt_is_cleaned(ask, monkeypatch):
    manager, server = mcp.Manager(), server_for(TOKEN)
    server.session = SimpleNamespace(list_prompts=lambda: None, get_prompt=lambda *a: None)
    manager.servers["far"] = server

    def fails(coro, timeout):
        raise ValueError(f"bad {TOKEN}")
    monkeypatch.setattr(manager, "_call", fails)
    with pytest.raises(Exception) as e:
        ask(manager)
    assert str(e.value) == f"bad {GONE}"
