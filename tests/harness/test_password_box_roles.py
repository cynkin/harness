"""A password box that does not say it is one gets the same check of where its form sends as one that does (issue 93).
No browser: test_password_box_chrome.py has the same on real pages."""
import pytest

from cuse.tools.registry import get
from tests.harness.test_password_form import BOX, GOAL, HOST, SITE, WORD, Page, calls, login, page_says  # noqa: F401  (fixtures)

EVIL = "evil.example.net"
SHOWN = {**BOX, "role": "textbox"}                                   # autocomplete says password, its text is shown
LABELLED = {k: v for k, v in SHOWN.items() if k != "secret"}         # only its label says so
URL_GOAL = f"Sign in at {SITE} as ann with password {WORD}"
HELD_GOAL = f"Sign in at {HOST} as ann, my password is {WORD}"


def check(gate, ctx, submit=False):
    return [gate.check(get(name), args, ctx) for name, args in calls(submit)]


@pytest.mark.parametrize("submit", [False, True])
@pytest.mark.parametrize("box", [SHOWN, LABELLED, {**SHOWN, "role": "combobox"}, {**SHOWN, "label": "Key"}])
@pytest.mark.parametrize("hosts", [[EVIL], [HOST, EVIL], ["busy"], [f"{HOST}.evil.example.net"]])
def test_a_password_box_that_reads_as_a_textbox_is_checked_too(login, box, hosts, submit):
    gate, ctx = login("busy" if hosts == ["busy"] else hosts, box=box)
    assert [d.verdict for d in check(gate, ctx, submit)] == ["deny"] * 2


@pytest.mark.parametrize("box", [SHOWN, LABELLED])
def test_and_is_filled_where_it_stays(login, box):
    for hosts in ([HOST], None):                    # None: in no form, as before
        for name, args in calls(False):
            gate, ctx = login(hosts, box=box)
            assert gate.check(get(name), args, ctx).verdict == "allow", (name, hosts)
            assert get(name).run(args, ctx).ok and ctx.state["browser"].typed == [WORD]


def test_and_is_asked_again_before_the_typing(login):
    for name, args in calls(False):
        gate, ctx = login([HOST], box=SHOWN)
        assert gate.check(get(name), args, ctx).verdict == "allow"
        ctx.state["browser"].hosts = [EVIL]
        assert not get(name).run(args, ctx).ok and ctx.state["browser"].typed == [], name


def test_a_shown_box_in_another_sites_frame_is_refused(login):
    gate, ctx = login([HOST], box={**SHOWN, "frame": "F1"})
    assert [d.verdict for d in check(gate, ctx)] == ["deny"] * 2


@pytest.mark.parametrize("submit", [False, True])
@pytest.mark.parametrize("box", [BOX, SHOWN, LABELLED])
def test_the_whole_address_in_the_request_opens_no_other_place(login, box, submit):
    """With the page's own address in the goal the address is the person's word, and the check of 85 never fired."""
    for hosts in ([""], "busy"):
        gate, ctx = login(hosts, box=box, goal=URL_GOAL)
        assert [x.verdict for x in check(gate, ctx, submit)] == ["deny"] * 2, hosts
    for hosts in (["auth.example.org"], ["sso.idp.net"], [HOST, EVIL]):             # a sibling or a sign-on host: the person says
        gate, ctx = login(hosts, box=box, goal=URL_GOAL)
        for d in check(gate, ctx, submit):
            assert (d.verdict, d.kind) == ("ask", "goal_secret") and hosts[-1] in d.reason and "from_content" in d.kinds, d
    gate, ctx = login([HOST], box={**box, "frame": "F1"}, goal=URL_GOAL)
    assert [x.verdict for x in check(gate, ctx, submit)] == ["deny"] * 2
    for hosts in ([HOST], [f"in.{HOST}:8443"], None):                               # None: in no form, as before
        gate, ctx = login(hosts, box=box, goal=URL_GOAL)
        assert [x.verdict for x in check(gate, ctx, submit)] == ["allow"] * 2, hosts


@pytest.mark.parametrize("box,goal", [(SHOWN, GOAL), (BOX, URL_GOAL)])
@pytest.mark.parametrize("later", [[EVIL], [HOST], "busy"])
def test_a_box_in_no_form_that_gets_one_before_the_typing_stays_empty(login, box, goal, later):
    for name, args in calls(False):
        gate, ctx = login(None, box=box, goal=goal)
        assert gate.check(get(name), args, ctx).verdict == "allow"
        ctx.state["browser"].hosts = later
        assert not get(name).run(args, ctx).ok and ctx.state["browser"].typed == [], name


@pytest.mark.parametrize("label", ["Passphrase", "Passcode", "Your PASSWORD"])
def test_a_held_password_in_a_box_named_so(login, label):
    from cuse import held
    goal, kept = held.hold(HELD_GOAL)
    for hosts, verdict in (([HOST], "allow"), ([EVIL], "deny")):
        gate, ctx = login(hosts, box={"id": 3, "guard": "g", "kind": "fill", "role": "textbox", "label": label}, goal=goal)
        ctx.session.held = ctx.session.given = kept
        assert gate.check(get("browser_fill"), {"id": 3, "text": next(iter(kept))}, ctx).verdict == verdict, hosts


def test_ordinary_text_goes_into_ordinary_fields_whatever_the_form(login):
    for role, label in (("searchbox", "Search"), ("textbox", "Name"), ("combobox", "City")):
        for hosts in ([HOST], [EVIL], None):
            gate, ctx = login(hosts, box={"id": 3, "guard": "g", "kind": "fill", "role": role, "label": label})
            assert gate.check(get("browser_fill"), {"id": 3, "text": "ann"}, ctx).verdict == "allow", (label, hosts)
            assert ctx.state["browser"].asked == 0


@pytest.mark.parametrize("hosts,verdict", [([EVIL], "deny"), ([HOST], "allow"), (None, "deny")])
def test_a_box_that_became_one_after_the_read(login, hosts, verdict):
    """Read as a plain field named Key; the page says now that its type is password. The person's secret is held."""
    from cuse import held
    goal, kept = held.hold(HELD_GOAL)
    assert kept
    gate, ctx = login(hosts, box={"id": 3, "guard": "g", "kind": "fill", "role": "textbox", "label": "Key"}, goal=goal)
    ctx.session.held = ctx.session.given = kept
    page, says = ctx.state["browser"], ctx.state["browser"].evaluate
    page.evaluate = lambda e: {**says(e), "password": True}
    for text in (WORD, next(iter(kept))):
        assert gate.check(get("browser_fill"), {"id": 3, "text": text}, ctx).verdict == verdict
    page.evaluate = says                            # a box that shows it, whatever its label, is checked too
    assert gate.check(get("browser_fill"), {"id": 3, "text": WORD}, ctx).verdict == ("deny" if hosts == [EVIL] else "allow")


@pytest.mark.parametrize("label,secret", [("One-time code", "a one-time code"), ("Password hint", None), ("Name", None)])
def test_other_fields_are_as_before(login, label, secret):
    box = {"id": 3, "guard": "g", "kind": "fill", "role": "textbox", "label": label, **({"secret": secret} if secret else {})}
    gate, ctx = login(None, box=box, goal=f"Sign in at {HOST} with 834211 as ann")
    d = gate.check(get("browser_fill"), {"id": 3, "text": "834211"}, ctx)
    assert d.verdict == "allow", d


def field(label, **more):
    return {"id": 3, "guard": "g", "kind": "fill", "role": "textbox", "label": label, **more}


@pytest.mark.parametrize("kept", [False, True])
@pytest.mark.parametrize("box", [field("Password", secret="a one-time code"), field("Passphrase"), field("Pwd"), field("Kennwort"),
                                 field("Key"), field(""), field("Password hint")], ids=lambda b: b["label"] or "none")
def test_the_goals_password_is_checked_in_any_shown_box(login, box, kept):
    from cuse import held
    goal, values = held.hold(HELD_GOAL) if kept else (GOAL, {})
    for hosts, verdict in (([HOST], "allow"), ([EVIL], "deny"), (None, "allow")):
        gate, ctx = login(hosts, box=box, goal=goal)
        ctx.session.held = ctx.session.given = values
        assert gate.check(get("browser_fill"), {"id": 3, "text": next(iter(values), WORD)}, ctx).verdict == verdict, hosts


@pytest.mark.parametrize("goal", [GOAL, URL_GOAL])
@pytest.mark.parametrize("label,text", [("Email (we never ask your password)", "ann"), ("Username for password reset", "ann"),
                                        ("Username (forgot password?)", "ann"), ("Password hint", "ann"), ("Search password help", "portal")])
def test_a_label_that_only_mentions_a_password_is_no_password_box(login, goal, label, text):
    for hosts in (["auth.example.org"], [EVIL], "busy"):
        for submit in (False, True):
            gate, ctx = login(hosts, box=field(label), goal=goal)
            assert gate.check(get("browser_fill"), {"id": 3, "text": text, "submit": submit}, ctx).verdict == "allow", hosts
            assert get("browser_fill").run({"id": 3, "text": text}, ctx).ok


@pytest.mark.parametrize("said,text,yes", [
    ("with password k8-river-Moss", WORD, True), ("password: hunter", "hunter", True), ('passphrase "a b c"', "a b c", True), ("pwd=abc", "abc", True),
    ("open the reset password page", "page", False), ("the password portal.example.org uses", HOST, False), ("as ann, password k8", "ann", False),
    ("password is required", "required", False), ("one two", "two", False),
    *[(said, WORD, True) for said in (f"user ann pass {WORD}", f"user: ann pw: {WORD}", f"password for ann is {WORD}", f"password - {WORD}",
      f"set the password to {WORD}", f"password `{WORD}`", f"password \u201c{WORD}\u201d", f"credentials ann:{WORD}", f"password for {HOST}: {WORD}",
      f"username and password ann@x.org {WORD}")],
    ("password for ann is hunter", "hunter", True), ("password is a b c", "a b c", True),
    ("search for password manager reviews 2026", "manager reviews 2026", False), ("search password iPhone", "iPhone", False),
    (f"with username and password ann@x.org {WORD}", "ann@x.org", False), ("the password 2026 report", "2026", False),
    ("change my password and my phone 555-1234", "555-1234", False), ("use the password sign-in page", "sign-in", False),
    ("buy a ski pass 3-day", "3-day", False), ("bus pass: monthly", "monthly", False), ("travel pass to Paris-2", "Paris-2", False), ("pass 250 as the quantity", "250", False),
    (f"sign in as ann, pass {WORD}", WORD, True), (f"my pass is {WORD}", WORD, True), (f"open it as ann pass {WORD}", WORD, True),
    (f"ann / {WORD}", WORD, False)])
def test_what_the_goal_gives_as_the_password(login, said, text, yes):
    from cuse.gate import goal_password
    _, ctx = login(None, goal=f"At {HOST}: {said}")
    assert goal_password(text, ctx) is yes


def test_a_form_that_is_busy_once_is_read_again(login):
    for hosts, verdict in (([HOST], "allow"), ([EVIL], "deny")):
        gate, ctx = login(lambda asked, hosts=hosts: "busy" if asked == 1 else hosts, box=BOX)
        assert gate.check(get("browser_fill"), {"id": 3, "text": WORD}, ctx).verdict == verdict
    gate, ctx = login("busy", box=BOX)
    assert gate.check(get("browser_fill"), {"id": 3, "text": WORD}, ctx).verdict == "deny" and not ctx.state.get("gate_secret_hosts")


def test_a_yes_to_one_place_is_no_yes_to_another(login, tmp_path):
    (tmp_path / "policy.toml").write_text('[harness]\nallow = ["browser_fill", "goal_secret"]\n[approval]\npassword = "allow"\n', encoding="utf-8")
    gate, ctx = login(["auth.example.org"], goal=URL_GOAL)
    args = {"id": 3, "text": WORD}
    d = gate.check(get("browser_fill"), args, ctx)
    assert d.verdict == "ask"
    gate.remember("session", get("browser_fill"), args, ctx, d)
    ctx.state["browser"].hosts = [EVIL]
    assert gate.check(get("browser_fill"), args, ctx).verdict == "ask"


def test_a_rule_of_the_conversation_does_not_answer_it(login):
    gate, ctx = login(["auth.example.org"], goal=URL_GOAL)
    gate.config.extra_rules = {"allow": ["browser_fill", "goal_secret"]}
    assert [d.verdict for d in check(gate, ctx)] == ["ask"] * 2


@pytest.mark.parametrize("answer", ["no", "once"])
def test_after_a_no_the_refused_place_is_forgotten(login, answer):
    from cuse import approve
    for name, args in calls(False):
        gate, ctx = login(["auth.example.org"], goal=URL_GOAL)
        ok, _ = approve.decide(gate, approve.AutoApprover(answer), get(name), args, ctx)
        assert ok is (answer == "once") and bool(ctx.state.get("browser_sends")) is ok, name


def test_a_no_to_a_call_with_broken_fields_is_still_the_persons_no(login):
    from cuse import approve
    gate, ctx = login(["auth.example.org"], goal=URL_GOAL)
    ok, said = approve.decide(gate, approve.AutoApprover("no"), get("browser_fill"), {"id": 3, "text": WORD, "fields": 7}, ctx)
    assert not ok and "the person said no" in said


@pytest.mark.parametrize("label", ["Password (required)", "Password *", "Email password", "Login password *", "New password:", "* Password required"])
def test_a_whole_label_with_the_usual_words_is_a_password_box(login, label):
    for hosts, verdict in (([HOST], "allow"), ([EVIL], "deny")):
        gate, ctx = login(hosts, box=field(label), goal=f"Sign in at {HOST} as ann / {WORD}")
        assert gate.check(get("browser_fill"), {"id": 3, "text": WORD}, ctx).verdict == verdict, hosts


def test_after_the_persons_yes_the_same_places_are_looked_at_again(login):
    for later, ok in ((["auth.example.org"], True), ([EVIL], False)):
        gate, ctx = login(["auth.example.org"], goal=URL_GOAL)
        assert gate.check(get("browser_fill"), {"id": 3, "text": WORD}, ctx).verdict == "ask"
        ctx.state["browser"].hosts = later
        assert get("browser_fill").run({"id": 3, "text": WORD}, ctx).ok is ok


def test_what_a_password_left_does_not_stop_a_later_text(login):
    gate, ctx = login([HOST], box=field("City"))
    ctx.state["browser_sends"] = {"3": ["old.example.org"]}
    assert get("browser_fill").run({"id": 3, "text": "Pune"}, ctx).ok and not ctx.state["browser_sends"]


def test_the_page_says_the_type():
    assert page_says(form={})["password"] is True
