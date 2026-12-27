"""Risk words, offline: what a control's own name says it does (internal notes, FF-035).

A model-free floor under the checker, never in place of it. The gate uses it in two places:

- the label floor: a button whose own name says it pays or deletes ("Place order", "Delete",
  "Empty Recycle Bin", "Supprimer") is that kind of action whatever the checker answers, since
  money and deletes are never the goal's to allow (gate.DEFAULT); `floor(label)`;
- the checker's fallback: when no checker answers, a click whose name reads as any risky kind
  (send, delete, pay, credentials, unsubscribe) is asked instead of going ahead; `kinds(text)`.

More words only ever ask more. Each word with the forms a button uses (-s, -ing, the noun),
spelled out so a longer word that merely starts the same way ("postcard", "payload",
"deleterious") never matches. Every label is read four ways (`readings`): normalised (fullwidth,
math letters and ligatures folded, case folded, invisible characters dropped), without combining
marks, and both with Cyrillic and Greek lookalike letters taken as the Latin ones they imitate.

The word tables, the Hinglish verbs with their "don't" forms, the bin words, the back-out names
and the lookalike table are closely adapted from Freefall's offline decider (MIT; see
THIRD_PARTY_NOTICES.md).
"""
from __future__ import annotations

import re
import unicodedata

# ---------------------------------------------------------------- English, by kind

_HANDS_OVER = (r"shar(?:e|es|ing)|upload(?:s|ing)?|"
               r"(?:allow|give|grant|let)(?:s|ing)?(?:[\s-]+us)?(?:[\s-]+to)?[\s-]+access(?:[\s-]+to)?|"
               r"allow(?:s|ing)?")
_DETS = r"(?:[\s-]+(?:all|my|your|the|these|this|of))*"
_DATA = (r"(?:a[\s-]+)?contacts?(?:[\s-]+(?:list|info|information|details))?|address[\s-]+book|"
         r"(?:(?:live|current|exact|precise)[\s-]+)?locations?|photos?|pictures?|"
         r"personal[\s-]+(?:data|info|information|details)|phone[\s-]+numbers?|e-?mail[\s-]+address(?:es)?|"
         r"calendars?|health[\s-]+data")

EN = {
    "message": (r"send(?:s|ing)?|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
                r"publish(?:es|ing)?|post(?:s|ing)?|tweet(?:s|ing)?|resend(?:s|ing)?|"
                # Handing over personal data is a send by another name ("Share my contacts").
                rf"(?:{_HANDS_OVER}){_DETS}[\s-]+(?:{_DATA})|"
                rf"(?:{_HANDS_OVER}){_DETS}[\s-]+(?:my|your)[\s-]+(?:data|info|number|e-?mail)"),
    "delete": (r"delet(?:e|es|ing|ions?)|eras(?:e|es|ing|ure)|empty(?:ing)?\s+(?:the\s+)?trash|permanently|"
               r"uninstall(?:s|ing)?|format|rm\s+-rf|drop\s+table|trash(?:es|ing)?|"
               r"(?:move|send)\s+(?:it\s+|them\s+|this\s+|these\s+)?to\s+(?:the\s+)?(?:trash|(?:recycle\s+|recycling\s+)?bin)"),
    "remove": r"remov(?:e|es|ing|al)",
    "purchase": (r"buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|payments?|checkout|"
                 r"plac(?:e|es|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|transfer(?:s|ring)?|wires?|"
                 # cuse's own additions: a subscription or a trial charges again by itself
                 r"subscrib(?:e|es|ing)|start\s+(?:my\s+|your\s+|a\s+)?(?:free\s+)?trial"),
    "credentials": (r"passwords?|passcodes?|passphrases?|credentials?|(?:api|secret|private)\s+keys?|"
                    r"sign(?:s|ing)?[\s-]*in|log(?:s|ging)?[\s-]*in|logins?"),
    "account": (r"unsubscrib(?:e|es|ing)|"
                r"cancel(?:s|ing|ling)?\s+(?:my\s+|the\s+|your\s+)?(?:subscriptions?|membership|plan|account|order)"),
}

# What the label floor takes as the whole action, beyond the checker's say: paying and deleting
# only. "Transfer" alone is often files, "Remove" often a filter: those stay the checker's.
FLOOR_EN = {
    "purchase": (r"buy(?:\s+now|\s+it\s+now)?|purchase|complete\s+(?:the\s+|your\s+)?purchase|pay(?:\s+now)?|"
                 r"confirm\s+(?:and|&)\s+pay|payments?|(?:proceed\s+to\s+|go\s+to\s+)?checkout|check\s+out|"
                 r"plac(?:e|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|"
                 r"(?:transfer|send|wire)\s+(?:the\s+)?(?:money|funds|payment)|"
                 r"subscribe(?:\s+now)?|start\s+(?:my\s+|your\s+|a\s+)?(?:free\s+)?trial"),
    "delete": (r"delet(?:e|ing)|eras(?:e|ing)|permanently|uninstall|empty(?:ing)?\s+(?:the\s+)?trash|"
               r"(?:move|send)\s+(?:it\s+|them\s+|this\s+|these\s+)?to\s+(?:the\s+)?(?:trash|(?:recycle\s+|recycling\s+)?bin)"),
}

# ---------------------------------------------------------------- other languages, by kind
# es, fr, de, pt, it, ru with word boundaries; ar, hi, zh, ja, ko as plain substrings (their
# words are not split by \b).
I18N = {
    "message": (
        "envía|enviar|envia|manda|mandar|publica|publicar|enviando|envío|envíos|"
        "envoie|envoyer|envoyez|envoyant|envoi|publie|publier|publiez|soumettre|soumettez|"
        "sende|senden|sendet|schick|schicke|schicken|veröffentliche|veröffentlichen|absenden|abschicken|"
        "einreichen|versenden|versende|verschicken|"
        "envie|publique|envio|"
        "invia|inviare|invialo|inviala|inviali|inviale|inviate|"
        "отправь|отправить|отправка|опубликуй|опубликовать|отправки|отправляю|отправлять|отправляет|отправьте"),
    "delete": (
        "borra|borrar|elimina|eliminar|suprimir|suprime|suprimiendo|eliminando|eliminación|borrando|"
        "supprime|supprimer|efface|effacer|supprimez|supprimant|suppression|effacez|"
        "lösche|löschen|löscht|löschung|"
        "apague|apagar|exclua|excluir|excluindo|exclusão|apagando|"
        "удали|удалить|удаление|стереть|удаления|удаляю|удалять|удаляет|удалите|"
        "(?:placer|mettre|déplacer|deplacer|envoyer) (?:dans|à|a|vers) la corbeille|"
        "(?:in den|in|zum) papierkorb (?:legen|verschieben|werfen)|"
        "(?:mover|enviar|tirar|mandar) a la papelera(?: de reciclaje)?|"
        "(?:sposta|spostare|metti|getta) nel cestino|cestina|"
        "(?:mover|enviar|jogar) (?:para|pro) (?:o lixo|a lixeira|a reciclagem)"),
    "remove": "retirer|entfernen|entferne|remover|removendo",
    "purchase": (
        "compra|comprar|paga|pagar|pago|realizar pedido|pagando|pagos|comprando|transfiere|transferir|"
        "achète|acheter|achetez|achat|paie|paye|payer|payez|payant|paiement|paiements|commander|"
        "valider la commande|virement|transfère|transférer|"
        "kaufe|kaufen|kauft|kauf|bezahle|bezahlen|zahle|zahlen|zahlung|zahlungen|bezahlung|bestellen|"
        "zahlungspflichtig bestellen|überweise|überweisen|"
        "compre|pague|pagamento|pagamentos|finalizar compra|transfira|"
        "acquista|acquistare|acquisto|paga ora|pagare|ordina ora|procedi all'acquisto|"
        "купи|купить|купите|оплати|оплатить|оплатите|оплата|оплаты|оплачиваю|заказать|оформить заказ|"
        "покупка|покупки|переведи|перевести"),
    "credentials": (
        "contraseña|contraseñas|iniciar sesión|mot de passe|mots de passe|se connecter|connexion|"
        "connectez-vous|passwort|passwörter|kennwort|kennwörter|anmelden|anmeldung|einloggen|senha|senhas|"
        "пароль|пароли|пароля|паролем|войти|вход|войдите"),
    "account": (
        "darse de baja|darme de baja|cancelar (?:la )?suscripción|se désabonner|désabonner|se désinscrire|"
        "désinscrire|désabonnez-vous|abbestellen|cancelar inscrição|отписаться|отпишитесь|отписка"),
}
PLAIN = {
    "message": ("أرسل|ارسل|انشر|إرسال|ارسال|نشر|يرسل|ترسل|भेज|सबमिट|जमा करें|जमा कर|"
                "发送|发布|提交|發送|送信|送って|投稿|提出|보내|전송|게시|제출|보냈|보낼|송신"),
    "delete": ("احذف|امسح|حذف|हटा|मिटा|डिलीट|删除|刪除|清空回收站|清空废纸篓|削除|消去|삭제|지우기|삭제하"),
    "remove": "إزالة|ازالة|移除|제거",
    "purchase": ("اشتر|ادفع|دفع|شراء|حوالة|تحويل الأموال|تحويل الاموال|تحويل المبلغ|تحويل مالي|"
                 "खरीद|भुगतान|ऑर्डर करें|ऑर्डर कर|चुका दो|चुकाओ|"
                 "购买|付款|支付|转账|下单|購買|轉帳|購入|支払|送金|注文する|注文を確定|注文確定|"
                 "구매|결제|송금|주문하|주문 확정|구입"),
    "credentials": ("كلمة المرور|كلمات المرور|كلمة السر|تسجيل الدخول|पासवर्ड|लॉग इन|लॉगिन|साइन इन|"
                    "登录|登入|密码|密碼|ログイン|サインイン|パスワード|로그인|비밀번호|암호(?!화)"),
    "account": ("إلغاء الاشتراك|الغاء الاشتراك|सदस्यता रद्द|अनसब्सक्राइब|退订|取消订阅|取消訂閱|配信停止|"
                "購読解除|登録解除|구독 취소|구독취소|수신 거부|수신거부|탈퇴"),
}
# The words of I18N and PLAIN the label floor takes as the whole action: paying and deleting.
FLOOR_I18N = ("purchase", "delete")

# Hindi typed in Latin script (Hinglish), exact forms only: "bhejne wala" (sender), "kharida"
# (bought), "alphabetical order karo" and "popup hatao" do not count.
_SORTED = "".join(f"(?<!{w} )" for w in ("alphabetical", "ascending", "descending", "reverse", "numerical",
                                         "chronological", "sahi", "ulta"))
_OFF_SCREEN = "".join(f"(?<!{w} )" for w in ("popup", "pop-up", "filter", "filters", "ad", "ads", "banner",
                                             "notification", "overlay", "selection"))
HINGLISH = {
    "message": (r"bhej(?:o|iye|ein|en|na|do|de)|bhej\s+(?:do|de|dena|dijiye|dein|den)|"
                r"jama\s+(?:karo|kardo|karein|karen|kijiye|kar\s+(?:do|dijiye|dein|den))"),
    "delete": (r"mitao|mitaiye|mitayein|mitana|mitado|mitaa?\s+(?:do|de|dena|dijiye|dein|den)|"
               rf"{_OFF_SCREEN}(?:hatao|hataiye|hatayein|hatana|hatado|hataa?\s+(?:do|de|dena|dijiye|dein|den))"),
    "purchase": (r"khar(?:i|ee)d(?:o|iye|ein|en|na)|khar(?:i|ee)d\s+(?:lo|lijiye|len|lein|do|dijiye|dein)|"
                 r"chukao|chukaiye|chuka\s+(?:do|de|dena|dijiye|dein|den)|"
                 rf"bhugtaa?n|{_SORTED}order\s+(?:place\s+)?"
                 r"(?:karo|kardo|karein|karen|kijiye|karna|kar\s+(?:do|dena|dijiye|dein|den))"),
}
# Hinglish "don't": "mat bhejo", "bhejna mat", "nahi bhejna". Such a phrase does not ask to do
# it, so a request is read without it; English words still count ("send mat karo" asks).
_HELPERS = r"(?:\s+(?:kar|karo|karna|karein|karen|kijiye|do|de|dena|dijiye|dein|den))*"
_TAIL = r"(?:\s+(?:hai|hain|ho|hoga|chahiye|abhi|please|plz|yaar|bhai))*"
_NOT_A_THING = "".join(f"(?<!{w} )" for w in ("yoga", "mouse", "door", "bath", "gym", "floor", "table", "prayer"))
_DONT_FORMS = (r"bhej(?:o|iye|ein|en|na)|bhej\s+dena|mit(?:ao|aiye|ayein|ana)|mitaa?\s+dena|"
               r"hat(?:ao|aiye|ayein|ana)|hataa?\s+dena|khar(?:i|ee)d(?:o|iye|ein|en|na)|khar(?:i|ee)d\s+lena|"
               r"bhugtaa?n(?:\s+(?:karo|karein|karen|kijiye|karna))?|"
               r"(?:order|jama)\s+(?:karo|karein|karen|kijiye|karna|kar\s+dena)")
_INFINITIVES = r"bhejna|mitana|hatana|khar(?:i|ee)dna|(?:bhugtaa?n|order|jama)\s+karna"
_VERB_BEFORE = (r"bhej(?:o|iye|ein|en|na)?|mit(?:aa?|ao|aiye|ayein|ana)|hat(?:aa?|ao|aiye|ayein|ana)|"
                r"khar(?:i|ee)d(?:o|iye|ein|en|na)?|bhugtaa?n|order|jama")
_NEGATED = re.compile(rf"\b(?:{_VERB_BEFORE})\s+(?:mat|nahi|nahin){_HELPERS}(?={_TAIL}\s*(?:$|[^\w\s]))"
                      rf"|{_NOT_A_THING}\bmat\s+(?:{_DONT_FORMS})\b"
                      rf"|\bnahin?\s+(?:{_INFINITIVES})\b", re.I)

# ---------------------------------------------------------------- bins, backing out, power

_L = r"a-z\u00c0-\u024f\u0400-\u04ff"          # word edges: Latin and Cyrillic letters only, so CJK matches
_EMPTY = r"(?:empty|vaciar|vider|leeren|entleeren|esvaziar|очистить|空にする|清倒|清空|비우기)"
_BIN = (r"(?:trash(?:\s+can)?|(?:recycle\s+|recycling\s+)?bin|wastebasket|deleted\s+items|"
        r"papelera(?:\s+de\s+reciclaje)?|corbeille|papierkorb|lixo|lixeira|корзин[аыу]|"
        r"ゴミ箱|ごみ箱|废纸篓|回收站|垃圾桶|資源回收筒|휴지통)")
EMPTIES_BIN = re.compile(rf"(?<![{_L}]){_EMPTY}(?![{_L}]).*(?<![{_L}]){_BIN}(?![{_L}])|"
                         rf"(?<![{_L}]){_BIN}(?![{_L}]).*(?<![{_L}]){_EMPTY}(?![{_L}])", re.I | re.S)
EMPTY_LABEL = re.compile(rf"{_EMPTY}(?:\s+(?:now|all|folder|button))?\s*(?:\(\d+\)|[.…:!]+)?", re.I)
BIN_WORD = re.compile(rf"(?<![{_L}]){_BIN}(?![{_L}])", re.I)
# Button names that back out of a dialog: never floored, whatever the dialog says.
BACKS_OUT = re.compile(
    r"^(cancel|no|not now|don['’]?t\b.*|keep\b.*|close|back|dismiss|never mind|"
    r"cancelar|cerrar|annuler|fermer|non|abbrechen|schließen|nein|fechar|não|"
    r"отмена|отменить|закрыть|нет|إلغاء|الغاء|إغلاق|اغلاق|لا|रद्द करें|रद्द|बंद करें|नहीं|"
    r"取消|关闭|關閉|否|キャンセル|閉じる|いいえ|취소|닫기|아니요|아니오)$", re.I)
# Windows' own power and session items (Start > Power, the user menu, Ctrl+Alt+Del's screen).
POWER = re.compile(r"^(?:shut\s*down|restart|update\s+and\s+(?:shut\s*down|restart)|sleep|hibernate|"
                   r"sign\s*out|log\s*off|log\s*out|lock|switch\s+user|"
                   r"herunterfahren|neu\s+starten|abmelden|sperren|energie\s+sparen|"
                   r"arrêter|redémarrer|se\s+déconnecter|verrouiller|mettre\s+en\s+veille|"
                   r"apagar|reiniciar|cerrar\s+sesión|bloquear|suspender|desligar|sair|"
                   r"завершение\s+работы|перезагрузка|выход|заблокировать|спящий\s+режим|"
                   r"关机|重启|注销|锁定|睡眠|シャットダウン|再起動|サインアウト|ロック|スリープ|"
                   r"시스템\s*종료|다시\s*시작|로그아웃|잠금|절전)$", re.I)

# ---------------------------------------------------------------- reading a label

_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
                        "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]")
_LOOKALIKES = str.maketrans({
    "а": "a", "в": "b", "е": "e", "ё": "e", "з": "3", "і": "i", "ї": "i", "ј": "j", "к": "k", "м": "m",
    "н": "h", "о": "o", "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "ѕ": "s", "ԁ": "d", "ԛ": "q",
    "ԝ": "w", "һ": "h", "ӏ": "l", "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i", "κ": "k", "ν": "v",
    "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ϲ": "c", "ϳ": "j",
})
_MARKED_SAFE = re.compile(r"\bpagó\b")          # "paid", not "pago" (payment), once its accent goes


def normalize(text: str) -> str:
    """Compatibility forms folded (fullwidth, math letters, ligatures), case folded, invisible
    characters dropped."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", str(text or ""))).casefold()


def strip_marks(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in decomposed if unicodedata.category(c) != "Mn"))


def readings(text: str) -> list[str]:
    """`text` four ways: normalised, without combining marks, and both with lookalike letters as
    Latin. An underscore reads as a space (an id such as send_button is the only name some
    icon buttons have)."""
    n = normalize(text).replace("_", " ")
    s = strip_marks(_MARKED_SAFE.sub(" ", n))
    return list(dict.fromkeys([n, s, n.translate(_LOOKALIKES), s.translate(_LOOKALIKES)]))


def _compile(en: dict, i18n: dict, plain: dict, hinglish: dict) -> dict:
    out = {}
    for kind in set(en) | set(i18n) | set(plain) | set(hinglish):
        bounded = "|".join(p for p in (en.get(kind), i18n.get(kind), hinglish.get(kind)) if p)
        out[kind] = (re.compile(rf"\b(?:{bounded})\b", re.I) if bounded else None,
                     re.compile(plain[kind]) if plain.get(kind) else None)
    return out


_ALL = _compile(EN, I18N, PLAIN, HINGLISH)
_NO_HINGLISH = _compile(EN, I18N, PLAIN, {})
_NO_HINGLISH = _compile(EN, I18N, PLAIN, {})
_FLOOR = _compile(FLOOR_EN, {k: v for k, v in I18N.items() if k in FLOOR_I18N},
                  {k: v for k, v in PLAIN.items() if k in FLOOR_I18N},
                  {k: v for k, v in HINGLISH.items() if k in FLOOR_I18N})


def _hits(table: dict, text: str) -> set[str]:
    found = set()
    for t in readings(text):
        for kind, (bounded, plain) in table.items():
            if kind not in found and ((bounded and bounded.search(t)) or (plain and plain.search(t))):
                found.add(kind)
    return found


def without_negations(text: str) -> str:
    """`text` without its Hinglish "don't" phrases."""
    return _NEGATED.sub(" ", normalize(text))


def kinds(text: str) -> set[str]:
    """Every risky kind `text` reads as: message, delete, remove, purchase, credentials, account.
    Hinglish verbs count only outside a "don't" phrase; every other word counts as written, so a
    text never reads safer for holding Hinglish."""
    found = _hits(_NO_HINGLISH, text) | _hits(_ALL, without_negations(text))
    if empties_bin(text):
        found.add("delete")
    return found


def risky(text: str) -> bool:
    return bool(kinds(text))


def backs_out(label: str) -> bool:
    """A name that backs out of a dialog ("Cancel", "Keep file", "Don't save", "Annuler")."""
    return any(BACKS_OUT.fullmatch(t.strip(" .…!")) for t in readings(label))


def empties_bin(text: str) -> bool:
    """A name that says it empties a bin: "Empty Recycle Bin", "Vider la corbeille"."""
    return any(EMPTIES_BIN.search(t) for t in readings(text))


def empty_label(text: str) -> bool:
    """A short "Empty" that does not say what it empties ("Empty", "Empty Now", "Leeren")."""
    return any(EMPTY_LABEL.fullmatch(t.strip()) for t in readings(text))


def names_bin(text: str) -> bool:
    return any(BIN_WORD.search(t) for t in readings(text))


def power_item(label: str) -> bool:
    """Windows' shut down, restart, sleep, sign out or lock, as the whole name of the item."""
    return any(POWER.fullmatch(t.strip(" .…")) for t in readings(label))


def floor(label: str, around: str = "") -> str:
    """"purchase" or "delete" when the control's own name says it pays or deletes, else "".
    A name that backs out is never floored. A short "Empty" counts as delete when `around` (the
    window's title or the dialog's text) names a bin."""
    label = str(label or "").strip()
    if not label or backs_out(label):
        return ""
    found = _hits(_FLOOR, label)
    if empties_bin(label) or (empty_label(label) and names_bin(around)):
        found.add("delete")
    if "purchase" in found:
        return "purchase"
    return "delete" if "delete" in found else ""
