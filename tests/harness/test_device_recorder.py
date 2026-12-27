"""The device recorder (internal notes): moving the choice between control and cuse's own code changes no call to
control, no input, no sleep and no safety check, nor their order. The lists are those of the code before that work (cc2e723).

A list that differs is a change in behaviour until shown otherwise: find out why before recording anew. To record (every scene, no
other -k), set RECORD to the file and run: python -m pytest tests/harness/test_device_recorder.py -k test_scene
With PLANT set to a name in FAULTS that fault is there in every scene: the failures are the scenes that see it."""
import importlib
import inspect
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import NamedTuple

import pytest

from .device_scenes import NAMES, play
from .test_app_tools import ctx, desk  # noqa: F401  (fixtures)
from .test_app_type import _no_uia, keys  # noqa: F401
from .test_control_acting import acting, real  # noqa: F401

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

LISTS = Path(__file__).parent / "data" / "device_scenes.json"
RECORD, PLANT = os.environ.get("RECORD"), os.environ.get("PLANT")
assert not (RECORD and PLANT), "lists with a fault in them are never recorded"


class Fault(NamedTuple):
    where: str          # "module:function" or "module:Class.function"
    old: str
    new: str
    scene: str          # one that has to see it


WINDOW, APP = "agent.native.window:Window.", "cuse.tools.app:"
FAULTS = {
    "later part typed again": Fault(WINDOW + "real_text", "if n:", "if False:", "real text 70 / later text part handed back"),
    "typed by both": Fault(APP + "app_type", "if not win.real_text(p):", "if not (win.real_text(p) and False):", "app_type / control / yes"),
    "web field through control": Fault(APP + "_fill_field", "if not web and not by_hand:\n        done", "if True:\n        done", "web fill / done"),
    "real input on the own desktop": Fault("cuse.device_choice:choose", "acts and not own,", "acts,", "by_hand / own 2 / control / done"),
    "background ignored": Fault(WINDOW + "_by_control", "and self.background and", "and", "press in front / done"),
    "one more IsEnabled": Fault(WINDOW + "control_fill", "with self._front_kept(", "element.live.IsEnabled\n    with self._front_kept(",
                                "fill / done"),
    "one more Exists": Fault(WINDOW + "act", "done = self._press_by_control(", "element.Exists(0, 0)\n        done = self._press_by_control(",
                             "press / done"),
    "stop check lost": Fault(WINDOW + "act", "return done\n        stop.refuse()", "return done\n        pass", "press / handed back"),
}


@pytest.fixture
def plant():
    """plant(name): the fault put in the function's own code, so that whoever holds the function has it."""
    with pytest.MonkeyPatch.context() as patch:             # not the scene's own, which is undone before its end
        def does(name):
            fault = FAULTS[name]
            module, path = fault.where.split(":")
            module = found = importlib.import_module(module)
            for part in path.split("."):
                found = getattr(found, part)
            assert not hasattr(found, "__wrapped__"), f"{path} has a decorator: its own code is not what would be changed"
            source = textwrap.dedent(inspect.getsource(found))
            assert source.count(fault.old) == 1, f"{fault.where} was rewritten: say how {name!r} looks in it now"
            made = {}
            exec(compile(source.replace(fault.old, fault.new), module.__file__, "exec"), vars(module), made)
            patch.setattr(found, "__code__", made[found.__name__].__code__)
        yield does


@pytest.fixture(scope="module")
def lists():
    """The kept lists; with RECORD an empty one, written to that file at the end."""
    if not RECORD:
        yield json.loads(LISTS.read_text(encoding="utf-8"))
        return
    new = {}
    yield new
    rows = ",\n".join(f"{json.dumps(name)}: {json.dumps(new[name])}" for name in new)
    Path(RECORD).write_text(f"{{\n{rows}\n}}\n", encoding="utf-8", newline="\n")


@pytest.mark.parametrize("name", NAMES)
def test_scene(name, lists, plant, request, monkeypatch):
    if PLANT:
        plant(PLANT)
    notes = play(name, request, monkeypatch)
    if RECORD:
        lists[name] = notes
    assert notes == lists[name]


def test_every_list_has_its_scene():
    assert set(json.loads(LISTS.read_text(encoding="utf-8"))) == set(NAMES)


@pytest.mark.parametrize("name", FAULTS)
def test_a_planted_fault_is_seen(name, lists, plant, request, monkeypatch):
    plant(name)
    scene = FAULTS[name].scene
    assert play(scene, request, monkeypatch) != lists[scene]
