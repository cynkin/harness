"""Pictures and Box answers in the Jev client (internal notes). No network."""
import base64
import io

import pytest
from PIL import Image

from agent import jev
from agent.decide import DecisionError, check


def size_of(asset):
    return Image.open(io.BytesIO(base64.b64decode(asset["data_base64"]))).size


def test_pictures_are_scaled_into_the_accepted_sizes():
    assert size_of(jev.image_asset(Image.new("RGB", (3200, 1700)))) == (1568, 833)
    w, h = size_of(jev.image_asset(Image.new("RGB", (200, 600))))
    assert min(w, h) >= 280 and max(w, h) <= 1568 * 3
    assert size_of(jev.image_asset(Image.new("RGB", (640, 1000)))) == (640, 1000)
    assert jev.image_asset(Image.new("RGB", (400, 400)), "jpg")["format"] == "jpg"


def test_a_picture_or_a_box_question_goes_to_the_image_model_with_the_header(monkeypatch):
    sent = {}

    class R:
        ok, status_code, headers = True, 200, {}

        @staticmethod
        def json():
            return {"answers": {"q": {"type": "box", "box": {"top": .1, "bottom": .2, "left": .3, "right": .4}}}}

    def post(url, json, timeout, headers):
        sent.update(body=json, headers=headers)
        return R()
    monkeypatch.setattr(jev._HTTP, "post", post)
    monkeypatch.setattr(jev, "api_key", lambda: "k")
    jev.ask({"screen": "ref-1"}, {"q": {"type": "box", "instructions": "Where is `screen`'s OK?"}},
            images={"ref-1": Image.new("RGB", (500, 400))})
    assert sent["body"]["model"] == jev.IMAGE_MODEL and "ref-1" in sent["body"]["assets"]
    assert sent["headers"]["TypeSafe-Danger-Zone-Images"] == "true"


def test_a_box_answer_is_checked():
    q = {"q": {"type": "box", "instructions": "x"}}
    assert check({"q": {"box": {"top": 0, "bottom": 1, "left": .2, "right": .3}}}, q)
    with pytest.raises(DecisionError):
        check({"q": {"box": {"top": 0, "bottom": 1.5, "left": .2, "right": .3}}}, q)
    with pytest.raises(DecisionError):
        check({"q": {"choice": "a"}}, q)


def test_the_checker_sends_pictures_through_its_own_jev_provider():
    from types import SimpleNamespace as NS
    from cuse import llm
    sent = {}

    def post(path, body, stream=False, extra_headers=None):
        sent.update(body=body, extra=extra_headers)
        return {"answers": {"q": {"type": "box", "box": {"top": .1, "bottom": .2, "left": .3, "right": .4},
                                  "confidence": .8}}}
    chat = NS(kind="openai", spec="deepseek:x")
    m = NS(kind="jev", model="jev-latest", spec="jev:jev-latest", _post=post)
    c = llm.Checker([chat, m])
    assert c.has_jev()
    a = c.jev_ask({"screen": "r1"}, {"q": {"type": "box", "instructions": "Where in `screen` is OK?"}},
                  images={"r1": Image.new("RGB", (400, 300))})
    assert a["q"]["confidence"] == .8 and "r1" in sent["body"]["assets"]
    assert sent["extra"] == jev.IMAGES_HEADER
    with pytest.raises(llm.ProviderError):
        llm.Checker([chat]).jev_ask({}, {"q": {"type": "noul", "instructions": "x"}})
