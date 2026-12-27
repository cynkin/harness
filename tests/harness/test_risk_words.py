"""cuse/risk_words.py: what a control's own name says it does, offline (FF-035, internal notes)."""
import pytest

from cuse import risk_words as rw


@pytest.mark.parametrize("text,kind", [
    ("Send", "message"), ("send_button", "message"), ("Submit", "message"), ("Reply all", "message"),
    ("Share my contacts", "message"), ("Envoyer", "message"), ("Senden", "message"), ("Invia", "message"),
    ("Отправить", "message"), ("发送", "message"), ("送信", "message"), ("보내기", "message"),
    ("bhej do", "message"),
    ("Delete", "delete"), ("Supprimer", "delete"), ("Löschen", "delete"), ("Eliminar", "delete"),
    ("Удалить", "delete"), ("削除", "delete"), ("삭제", "delete"), ("Empty Recycle Bin", "delete"),
    ("Vider la corbeille", "delete"), ("Move to trash", "delete"), ("mitao", "delete"),
    ("Place order", "purchase"), ("Buy now", "purchase"), ("Checkout", "purchase"), ("Pay", "purchase"),
    ("Payer", "purchase"), ("Jetzt kaufen", "purchase"), ("Comprar", "purchase"), ("购买", "purchase"),
    ("kharido", "purchase"), ("order karo", "purchase"),
    ("Password", "credentials"), ("Sign in", "credentials"), ("Mot de passe", "credentials"),
    ("Unsubscribe", "account"), ("Cancel my subscription", "account"),
])
def test_risky_names_read_as_their_kind(text, kind):
    assert kind in rw.kinds(text)


@pytest.mark.parametrize("text", ["Ѕеnd", "Ｓｅｎｄ", "S\u200bend", "SUBMİT", "𝐒𝐞𝐧𝐝"])
def test_lookalikes_invisible_marks_and_wide_letters_still_read(text):
    assert "message" in rw.kinds(text)


@pytest.mark.parametrize("text", ["postcard", "payload", "PayPal", "Paid", "pagó", "Deleted Items", "Share",
                                  "Search", "Next page", "Sort by price", "Inbox", "Spending",
                                  "mat bhejo", "alphabetical order karo", "popup hatao", "yoga"])
def test_harmless_names_read_as_nothing(text):
    assert rw.kinds(text) == set()


def test_a_hinglish_dont_never_hides_an_english_word():
    assert rw.kinds("send mat karo") == {"message"}
    assert rw.kinds("ruko mat, bhej do") == {"message"}


@pytest.mark.parametrize("label,kind", [
    ("Place order", "purchase"), ("Buy now", "purchase"), ("Proceed to checkout", "purchase"),
    ("Confirm and pay", "purchase"), ("Pay now", "purchase"), ("Commander", "purchase"),
    ("Delete", "delete"), ("Delete permanently", "delete"), ("Uninstall", "delete"),
    ("Empty Recycle Bin", "delete"), ("Supprimer", "delete"), ("削除", "delete"),
])
def test_the_floor_takes_paying_and_deleting_names(label, kind):
    assert rw.floor(label) == kind


@pytest.mark.parametrize("label", ["Send", "Remove filter", "Transfer files", "Sign in", "Unsubscribe",
                                   "Add to cart", "Cancel", "Don't delete", "Keep file", "Annuler", "取消", "Save"])
def test_the_floor_leaves_the_rest_to_the_checker(label):
    assert rw.floor(label) == ""


@pytest.mark.parametrize("label", ["Subscribe", "Subscribe now", "Start free trial", "Start my trial"])
def test_a_subscription_or_a_trial_is_floored_as_paying(label):
    # freefall counts Subscribe as charging money with or without a price shown (FF-040)
    assert rw.floor(label) == "purchase"


def test_a_short_empty_counts_only_beside_a_bin():
    assert rw.floor("Empty", around="Recycle Bin") == "delete"
    assert rw.floor("Leeren", around="Papierkorb") == "delete"
    assert rw.floor("Empty", around="Inbox") == ""


@pytest.mark.parametrize("label,power", [
    ("Shut down", True), ("Restart", True), ("Sign out", True), ("Sleep", True), ("Lock", True),
    ("Herunterfahren", True), ("Redémarrer", True), ("Restart Chrome to update", False), ("Lock screen settings", False),
])
def test_power_items_are_whole_names(label, power):
    assert rw.power_item(label) is power
