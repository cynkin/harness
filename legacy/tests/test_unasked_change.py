"""A click that makes a change the goal does not ask for (issue 53). Live, 8
Oct: "open the cheapest one" clicked Add to cart twice on the owner's Amazon.
Jev judges the button against the goal before it is clicked: no word list."""
import conftest
import pytest

from agent import decide
from legacy.agent_engine import engine


class View:
    def _target_row(self, index, control):
        return {"control": control["label"], **({"in_row_of": control["row"]} if "row" in control else {})}


def run_for(goal):
    run = engine.Run.__new__(engine.Run)
    run.goal, run.judged = goal, {}
    return run


@pytest.fixture
def jev(monkeypatch):
    seen = {"asked": [], "noul": 0.9}

    def ask(state, questions):
        seen["asked"].append((state, questions))
        if isinstance(seen["noul"], Exception):
            raise seen["noul"]
        return {"unasked": {"type": "noul", "noul": seen["noul"]}}, {}
    monkeypatch.setattr(decide, "ask", ask)
    return seen


judge = conftest.REAL_UNASKED_CHANGE
CART = {"label": "Add to cart", "role": "button", "row": ["USB C Hub 7-in-1", "₹1,299"]}


def test_a_button_the_goal_does_not_ask_for_is_not_clicked(jev):
    run = run_for("open the cheapest usb c hub")
    assert judge(run, View(), "4", CART) == "it makes a change the goal does not ask for"
    state, questions = jev["asked"][0]
    assert state == {"goal": "open the cheapest usb c hub"}
    assert questions["unasked"]["instructions"]["control"]["control"] == "Add to cart"


def test_a_button_is_judged_once_a_run(jev):
    run = run_for("open the cheapest usb c hub")
    judge(run, View(), "4", CART)
    judge(run, View(), "9", dict(CART))
    assert len(jev["asked"]) == 1
    judge(run, View(), "5", {**CART, "row": ["HDMI cable", "₹129"]})     # another item's button
    assert len(jev["asked"]) == 2


def test_a_button_the_goal_asks_for_is_clicked(jev):
    jev["noul"] = 0.1
    assert judge(run_for("add the cheapest usb c hub to my cart"), View(), "4", CART) is None


def test_links_to_a_page_and_fields_are_not_judged(jev):
    run = run_for("open the cheapest usb c hub")
    assert judge(run, View(), "2", {"label": "USB C Hub 7-in-1 ₹1,299", "role": "link",
                                    "href": "https://shop.example/hub"}) is None
    assert judge(run, View(), "3", {"label": "Search", "role": "searchbox", "kind": "fill"}) is None
    assert jev["asked"] == []


def test_a_clickable_part_of_a_page_is_judged_like_a_button(jev):
    # Live, 8 Oct: Amazon's buy box price, "₹99.00", offered as an item; its
    # click opened the cart.
    run = run_for("open the cheapest usb c hub")
    assert judge(run, View(), "5", {"label": "₹99.00 ₹99.00", "role": "item", "kind": "click"}) \
        == "it makes a change the goal does not ask for"


def test_jev_unreachable_leaves_the_click_to_its_other_gates(jev):
    jev["noul"] = decide.DecisionError("down")
    assert judge(run_for("open the cheapest usb c hub"), View(), "4", CART) is None
