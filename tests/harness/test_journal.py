"""cuse/journal.py: an action with an outside effect is never repeated silently (bridge.md, 2)."""
from cuse import journal
from cuse.journal import Journal


def test_the_same_action_has_one_key_whatever_its_spelling():
    a = journal.key("send_mail", {"to": "a@x.com", "body": "Hello  there\n"})
    assert a == journal.key("send_mail", {"body": "Hello there", "to": "a@x.com"})
    assert a != journal.key("send_mail", {"to": "b@x.com", "body": "Hello there"})
    assert a != journal.key("post", {"to": "a@x.com", "body": "Hello there"})
    assert journal.key("t", {"n": 1}) != journal.key("t", {"n": "1"})
    assert journal.key("t", {"rows": [1, 2]}) != journal.key("t", {"rows": [2, 1]})


def test_which_calls_are_journalled():
    assert journal.needs({"message"}) and journal.needs({"purchase", "overwrite"}) and journal.needs({"account"})
    assert journal.needs(set(), effect="external") and journal.needs({"delete"}, outside_delete=True)
    assert not journal.needs({"overwrite"}) and not journal.needs({"delete"}) and not journal.needs(set(), effect="read")
    assert not journal.needs({"download"}, effect="external")          # fetching can be done again


def test_done_once_is_not_run_again_in_the_same_go_or_after_a_resume(tmp_path):
    j = Journal(tmp_path, run="one")
    k = journal.key("send_mail", {"to": "a@x.com"})
    assert j.guard(k) == ("run", "")
    j.begin(k, "send_mail", "mail to a@x.com", step=7)
    assert j.guard(k)[0] == "run"                    # the call that began it goes on
    j.done(k)
    verdict, said = j.guard(k)
    assert verdict == "done" and "already done at step 7" in said and "ask_user" in said
    again = Journal(tmp_path, run="two")             # a resume
    assert again.guard(k)[0] == "done" and again.unsettled() == []


def test_begun_and_never_marked_may_have_happened(tmp_path):
    j = Journal(tmp_path, run="one")
    k = journal.key("pay", {"amount": 5})
    j.begin(k, "pay", "payment of 5", step=3)        # the process dies here
    resumed = Journal(tmp_path, run="two")
    verdict, said = resumed.guard(k)
    assert verdict == "maybe" and "may have happened" in said and "step 3" in said
    assert [e["what"] for e in resumed.unsettled()] == ["payment of 5"]
    resumed.clear(k)                                 # the person said: do it again
    assert resumed.guard(k) == ("run", "") and resumed.unsettled() == []


def test_an_effect_that_was_not_seen_is_unconfirmed_not_done(tmp_path):
    j = Journal(tmp_path, run="one")
    k = journal.key("post", {"text": "hi"})
    j.begin(k, "post", "a post", step=1)
    j.done(k, confirmed=False, note="no confirmation page")
    verdict, said = j.guard(k)
    assert verdict == "maybe" and "effect was not seen" in said


def test_an_action_that_did_not_happen_is_forgotten(tmp_path):
    j = Journal(tmp_path, run="one")
    k = journal.key("send_mail", {"to": "a@x.com"})
    j.begin(k, "send_mail", "mail", step=2)
    j.failed(k)                                      # refused, or failed before sending
    assert j.guard(k) == ("run", "") and Journal(tmp_path, run="two").guard(k) == ("run", "")


def test_a_damaged_line_is_skipped_and_nothing_secret_is_needed(tmp_path):
    j = Journal(tmp_path, run="one")
    k = journal.key("send_mail", {"to": "a@x.com"})
    j.begin(k, "send_mail", "mail to a...@x.com", step=1)
    j.done(k)
    with j.path.open("a", encoding="utf-8") as f:
        f.write("{not json\n" + '{"key": 5, "state": "done"}\n' + '{"key": "x", "state": "nonsense"}\n')
    assert len(j.entries()) == 2 and j.guard(k)[0] == "done"
    assert Journal(tmp_path / "nowhere").entries() == []
