import ast
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.alignment import align, proposals
from studio.analyze import Analysis
from studio.bench import simulate
from studio.changes import hardware
from studio.project import ProjectError
from studio.repairs import repair


DEVICES = """display = EthernetClass('192.0.2.7', 23, Model='Demo')
panel = UIDevice('Room')
key = Button(panel, 1)
other = Button(panel, 2)
"""
PRESS = dict(type="button", id="main.py:key/Pressed")
ECHO = dict(type="echo", enabled=True)


def advance(seconds):
    return dict(type="advance", seconds=seconds)


def status(value, command="Power", qualifier=None):
    return dict(type="status", device="main.py:display", command=command, value=value, qualifier=qualifier)


def sample(code, **files):
    return Analysis("test", {"main.py": (DEVICES + code).encode(), **files})


def demo(side):
    folder = Path(__file__).resolve().parents[1] / "examples" / side
    return Analysis(side, {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()})


class BenchTests(unittest.TestCase):
    def test_demo_after_transfer_repair_and_repeat(self):
        target, donor = demo("primary"), demo("secondary")
        groups = proposals(target, donor, {})["groups"]
        ids = [r["id"] for g in groups for r in g["rows"] if r["kind"] == "logic"]
        copy, _ = align(target, donor, dict(selected=ids))
        snapshot = copy.files.copy()
        script = [dict(type="test")]
        original, result = [simulate(project, script) for project in (target, copy)]
        self.assertNotIn("subscription", original["counts"])
        self.assertEqual(result["counts"]["subscription"], 2)
        self.assertEqual(result["subscriptions"][0]["count"], 2)
        self.assertEqual(sum(x["request"] for x in result["samples"]), result["counts"]["request"])
        self.assertEqual(sum(x["status"] for x in result["samples"]), result["counts"]["status"])
        self.assertEqual(result["counts"]["timer"], 122)
        self.assertEqual(result["counts"]["request"], 125)
        self.assertEqual(result["counts"]["panel"], 5)
        self.assertEqual(result["time"], 60)
        self.assertEqual(result["alerts"][0]["count"], 120)
        self.assertEqual(result["alerts"][0]["time"], 1.5)
        self.assertFalse(result["warnings"])
        for entry in result["log"]:
            if entry["path"]:
                lines = copy.modules[entry["path"]].text.splitlines()
                self.assertTrue(1 <= entry["line"] <= len(lines))
        self.assertEqual(result, simulate(copy, script))
        self.assertEqual(copy.files, snapshot)
        self.assertEqual(hardware(target), hardware(copy))
        fixed, _ = repair(copy, {"text": "спам"})
        after = simulate(fixed, script)
        self.assertEqual(next(x for x in after["signals"] if x["command"] == "Power")["updates"], 6)
        self.assertFalse(after["alerts"])
        self.assertEqual(after["panel"], result["panel"])
        json.dumps(after, allow_nan=False)

    def test_buttons_distinct_devices_releases_and_helper(self):
        p = sample("""from helper import scene
buttons = [key, other]
@event(buttons, ['Pressed', 'Released'])
def start(button, state):
    if button == key and state == 'Pressed':
        scene(display)
    else:
        button.SetState(0)
""", **{"helper.py": b"def scene(d):\n    for i in range(2):\n        d.Set('Volume', i)\n"})
        result = simulate(p, [PRESS, dict(type="button", id="main.py:other/Released")])
        self.assertEqual(len(result["buttons"]), 4)
        self.assertEqual(result["counts"]["request"], 2)
        self.assertEqual(result["signals"][0]["requested"], 1)
        self.assertEqual(result["panel"][0]["device"], "other")
        self.assertEqual(result["alerts"][0]["path"], "helper.py")
        self.assertFalse(result["warnings"])

    def test_qualifier_cache_subscription_and_manual_response(self):
        p = sample("""def changed(command, value, qualifier):
    if value == 'On':
        panel.ShowPopup('Ready')
    else:
        panel.HidePopup('Ready')
display.SubscribeStatus('Power', {'Output': 2}, changed)
@event(key, 'Pressed')
def ask(button, state):
    display.Update('Power', {'Output': 2})
""")
        r = simulate(p, [PRESS, status("On", qualifier={"Output": 1})])
        self.assertFalse(r["panel"])
        self.assertTrue(r["signals"][0]["waiting"])
        r = simulate(p, [PRESS, status("On", qualifier={"Output": 2})])
        self.assertFalse(r["signals"][0]["waiting"])
        self.assertEqual(r["panel"][0]["value"], "открыто")
        r = simulate(p, [status("Off", qualifier={"Output": 2})])
        self.assertEqual(r["panel"][0]["value"], "закрыто")

    def test_set_is_not_a_confirmed_state_and_echo_is_optional(self):
        p = sample("""@event(key,'Pressed')
def go(button, state):
    display.Set('Power', 'On')
    display.Update('Power')
    if display.ReadStatus('Power') == 'On':
        key.SetState(1)
""")
        manual = simulate(p, [PRESS])
        self.assertFalse(manual["signals"][0]["known"])
        self.assertTrue(manual["warnings"])
        self.assertFalse(manual["panel"])
        echo = simulate(p, [ECHO, PRESS])
        self.assertEqual(echo["signals"][0]["replies"], 2)
        self.assertEqual(echo["panel"][0]["value"], "1")
        self.assertFalse(echo["warnings"])
        self.assertFalse(simulate(p, [])["echo"])

    def test_write_status_and_bounded_feedback(self):
        p = sample("""def update(command, value, qualifier):
    display.Update('Power')
display.SubscribeStatus('Power', None, update)
@event(key,'Pressed')
def push(button, state):
    display.WriteStatus('Power', 'On')
""")
        r = simulate(p, [ECHO, PRESS])
        self.assertEqual(r["counts"]["subscription"], 1)
        self.assertIn("Обратная связь", r["alerts"][0]["reason"])
        self.assertTrue(r["warnings"])
        self.assertLess(r["counts"]["total"], 15)

    def test_virtual_clock_boundaries_wait_stop_and_restart(self):
        p = sample("""@Wait(0.7)
def one():
    panel.ShowPage('Home')
def tick(timer, count):
    if count == 2:
        timer.Stop()
    display.Update('Power')
job = Timer(0.3, tick)
@event(key, 'Pressed')
def begin(button, state):
    job.Restart()
""")
        result = simulate(p, [advance(.2), advance(.1), advance(.3), advance(.1), advance(1)])
        self.assertEqual(result["time"], 1.7)
        self.assertEqual(result["counts"]["timer"], 3)
        self.assertEqual(result["panel"][0]["time"], .7)
        self.assertTrue(all(t["next"] is None for t in result["timers"]))
        result = simulate(p, [advance(1), PRESS, advance(.3)])
        self.assertEqual(result["counts"]["timer"], 4)
        self.assertEqual(result["signals"][0]["updates"], 3)

    def test_rate_separates_channels_and_normal_intervals(self):
        p = sample("""@Timer(1)
def poll(timer,count):
    display.Update('Power', {'Output': 1})
    display.Update('Power', {'Output': 2})
""")
        result = simulate(p, [advance(20)])
        self.assertFalse(result["alerts"])
        self.assertEqual(len(result["signals"]), 2)
        self.assertEqual(result["counts"]["request"], 40)

    def test_no_project_execution_foreign_io_or_unbounded_loops(self):
        p = sample("""import os
os.system('NEVER')
@event(key,'Pressed')
def go(button, state):
    os.system('NEVER')
@Timer(1)
def loop(timer, count):
    while True:
        display.Update('Power')
""")
        with patch("os.system", side_effect=AssertionError), patch("builtins.exec", side_effect=AssertionError), \
                patch("builtins.eval", side_effect=AssertionError):
            r = simulate(p, [PRESS, advance(1)])
        self.assertEqual(r["counts"]["request"], 256)
        self.assertGreaterEqual(len(r["warnings"]), 2)
        self.assertTrue(r["alerts"])

    def test_caps_malformed_inputs_and_partial_parse(self):
        p = sample("""@Timer(.001)
def fast(timer,count):
    display.Update('Power')
""", **{"broken.py": b"def bad(:"})
        r = simulate(p, [advance(100)])
        self.assertTrue(r["limited"])
        self.assertLess(r["time"], 100)
        self.assertEqual(len(r["log"]), 500)
        self.assertTrue(any(x["path"] == "broken.py" for x in r["warnings"]))
        for script in [[advance(0)], [advance(float("nan"))], [PRESS], [dict(type="exec")],
                       [status([])], [status("On", qualifier="foo")], [advance(1)] * 101]:
            with self.subTest(script=script), self.assertRaises(ProjectError):
                simulate(p, script)

    def test_numeric_status_constant_and_indicator_timer(self):
        p = sample("""SIGNAL = "Volume"
def show(command, value, qualifier):
    if value >= 20:
        key.SetState(1)
    else:
        key.SetState(0)
display.SubscribeStatus(SIGNAL, None, show)
@Timer(5)
def check(timer, count):
    if count % 2 == 0:
        other.SetState(display.ReadStatus(SIGNAL))
""")
        r = simulate(p, [status(10, "Volume"), status(25, "Volume"), advance(10)])
        self.assertFalse(r["warnings"])
        self.assertEqual([x["value"] for x in r["panel"]], ["1", "25"])
        self.assertEqual(r["subscriptions"][0]["count"], 2)

    def test_pause_resume_and_limit_keep_log_bounded(self):
        p = sample("""@Timer(3)
def ping(timer, count):
    display.Update('Power')
@event(key, 'Pressed')
def stop(button, state):
    ping.Pause()
@event(other, 'Pressed')
def resume(button, state):
    ping.Resume()
""")
        events = [advance(2), PRESS, advance(10), dict(type="button", id="main.py:other/Pressed"), advance(1)]
        r = simulate(p, events)
        self.assertEqual(r["timers"][0]["count"], 1)
        self.assertEqual(r["timers"][0]["next"], 16)
        self.assertFalse(r["warnings"])
