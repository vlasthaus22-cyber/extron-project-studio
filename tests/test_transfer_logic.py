import ast
import json
import unittest

from studio.alignment import align, proposals
from studio.analyze import Analysis
from studio.changes import hardware
from studio.project import ProjectError


TARGET = """from extronlib import event
screen = EthernetClass('192.0.2.7', 23, Model='Receiver')
panel = UIDevice('Room')
btn = Button(panel, 1)
@event(btn, 'Pressed')
def start(key, mode):
    panel.ShowPage('Start')
"""
SOURCE = """from extronlib import event
from extronlib.system import Timer
from helpers import sound
display = EthernetClass('192.0.2.19', 25, Model='Donor')
ui = UIDevice('Test')
launch = Button(ui, 8)
@event(launch, 'Pressed')
def start(button, state):
    if state == 'Pressed':
        sound(display)
    else:
        display.Set('Power', 'Off')

@Timer(5)
def poll(timer, count):
    if count % 2 == 0:
        display.Update('Power')

def power(command, value, qualifier):
    if value == 'On':
        ui.ShowPopup('Ready')

display.SubscribeStatus('Power', None, power)
"""
HELPER = """LEVELS = [5, 10, 15]
def sound(device):
    for vol in LEVELS:
        device.Set('Volume', vol)
"""


def project(code, **files):
    return Analysis("test", {"main.py": code.encode(), **files})


def donor(code=SOURCE, helper=HELPER):
    return project(code, **{"helpers.py": helper.encode()})


def plan(dest, source, **options):
    groups = proposals(dest, source, options)["groups"]
    json.dumps(groups)
    return groups


def transfer(dest, source, **options):
    selected = [r["id"] for g in plan(dest, source, **options)
                for r in g["rows"] if r["kind"] == "logic"]
    return align(dest, source, dict(selected=selected, **options))


def scenario(body):
    return donor(SOURCE.split("    if state")[0] + "    " + body.replace("\n", "\n    ") + "\n")


class LogicTransferTests(unittest.TestCase):
    def setUp(self):
        self.target = project(TARGET, **{"layout.bin": bytes(range(128))})
        self.donor = donor()

    def test_joint_transfer_preserves_devices_and_entire_blocks(self):
        before = self.target.files.copy()
        changed, report = transfer(self.target, self.donor)
        self.assertEqual(self.target.files, before)
        self.assertEqual(set(changed.files), set(before))
        self.assertEqual(changed.files["layout.bin"], before["layout.bin"])
        self.assertEqual(hardware(changed), hardware(self.target))
        self.assertEqual(report["matched"], 3)
        self.assertFalse(report["gaps"])
        self.assertEqual(len(report["applied"]), 3)
        self.assertIn("screen.SubscribeStatus", report["files"][0]["diff"])
        code = changed.files["main.py"].decode()
        self.assertNotIn("192.0.2.19", code)
        self.assertNotIn("helpers", code)
        self.assertIn("screen.SubscribeStatus('Power', None,", code)
        self.assertIn("panel.ShowPopup('Ready')", code)
        self.assertIn("panel.ShowPage('Start')", code)
        tree = ast.parse(code)
        fns = {f.name: f for f in tree.body if isinstance(f, ast.FunctionDef)}
        invoke = fns["start"].body[0].value
        self.assertEqual([a.id for a in invoke.args], ["key", "mode"])
        branch = fns[invoke.func.id].body[0]
        self.assertIsInstance(branch, ast.If)
        self.assertEqual(ast.unparse(branch.orelse[0]), "screen.Set('Power', 'Off')")
        loop = fns[branch.body[0].value.func.id].body[0]
        self.assertIsInstance(loop, ast.For)
        self.assertEqual(ast.literal_eval(loop.iter), [5, 10, 15])
        self.assertIn("device.Set('Volume', vol)", ast.unparse(loop.body[0]))
        self.assertEqual(changed.periods[0]["seconds"], 5)
        self.assertEqual(changed.periods[0]["commands"], ["screen.Update"])
        self.assertFalse(changed.issues)
        self.assertEqual([g["rows"][0]["kind"] for g in plan(changed, self.donor)], ["same"] * 3)
        with self.assertRaises(ProjectError):
            transfer(changed, self.donor)

    def test_one_timer_named_callback_and_interval(self):
        source = donor(SOURCE.replace("@Timer(5)\n", "") + "\njob = Timer(0.2, poll)\n")
        timer = next(g for g in plan(self.target, source) if g["block"] == "timer")
        self.assertEqual(timer["period"], 10)
        for seconds in (-1, 0.1, 90000, True, "1000"):
            with self.assertRaises(ProjectError):
                plan(self.target, source, intervals={timer["id"]: seconds})
        selected = [timer["rows"][0]["id"]]
        changed, report = align(self.target, source, {"selected": selected, "intervals": {timer["id"]: 120}})
        self.assertEqual(changed.periods[0]["seconds"], 120)
        self.assertNotIn(b"SubscribeStatus", changed.files["main.py"])
        self.assertEqual(len(report["gaps"]), 2)
        again = next(g for g in plan(changed, source) if g["block"] == "timer")
        self.assertEqual(again["rows"][0]["kind"], "same")

    def test_finite_while_and_device_collection(self):
        test = scenario("n = 0\nwhile n < 3:\n    display.Set('Volume', n)\n    n += 1")
        changed, _ = transfer(self.target, test)
        self.assertIn(b"while n < 3:", changed.files["main.py"])
        self.assertIn(b"n += 1", changed.files["main.py"])
        code = SOURCE.split("    if state")[0].replace("@event", "SCREENS = [display]\n@event")
        changed, _ = transfer(self.target, donor(code + "    for d in SCREENS:\n        d.Update('Power')\n"))
        self.assertIn(b"for d in [screen]", changed.files["main.py"])

    def test_unused_button_new_event_preserves_binding(self):
        target = project(TARGET.split("@event")[0])
        source = scenario("if state:\n    display.Update('Power')")
        group = plan(target, source)[0]
        option = group["choices"][0]
        self.assertEqual(option["button"], "btn")
        options = {"events": {group["id"]: option["id"]}}
        changed, _ = transfer(target, source, **options)
        self.assertEqual(hardware(changed), hardware(target))
        self.assertIn(b"(btn, 'Pressed')", changed.files["main.py"])
        self.assertEqual(plan(changed, source, **options)[0]["rows"][0]["kind"], "same")
        self.assertFalse(any(c.get("button") == "btn" for c in plan(self.target, source)[0]["choices"]))

    def test_multiple_candidates_and_forged_mapping(self):
        target = project("tv = SerialClass(controller, 'COM1')\n" + TARGET)
        source = scenario("if state:\n    display.Set('Power', 'On')")
        group = plan(target, source)[0]
        self.assertFalse(group["rows"])
        key = group["devices"][0]["key"]
        with self.assertRaises(ProjectError):
            transfer(target, source, devices={key: "panel"})
        changed, _ = transfer(target, source, devices={key: "tv"})
        self.assertEqual(hardware(target), hardware(changed))
        self.assertIn(b"tv.Set('Power', 'On')", changed.files["main.py"])

    def test_unsafe_loops_dependencies_and_interface_writes_are_manual(self):
        for body in ["while True:\n    display.Update('Power')",
                     "n = 0\nwhile n < 3:\n    display.Update('Power')\n    continue\n    n += 1",
                     "for n in range(9999):\n    display.Update('Power')",
                     "if state:\n    display.Connect()",
                     "if state:\n    display.Port = 123\n    display.Update('Power')",
                     "if state:\n    unknown(display)", "if state:\n    sound()",
                     "if state:\n    display.Update('Power')\n    import os",
                     "if state:\n    display.Set('Power', missing)"]:
            with self.subTest(body=body):
                group = plan(self.target, scenario(body))[0]
                self.assertTrue(group["reason"])
                self.assertFalse(group["rows"])
                with self.assertRaises(ProjectError):
                    align(self.target, scenario(body), {"selected": ["logic:main.py:start"]})

    def test_subscription_preserves_qualifier_rejects_feedback_or_overlap(self):
        source = donor(SOURCE.replace("'Power', None, power", "'Power', {'Output': 2}, power"))
        changed, _ = transfer(self.target, source)
        self.assertIn(b"screen.SubscribeStatus('Power', {'Output': 2},", changed.files["main.py"])
        conflict = project(TARGET + "screen.SubscribeStatus('Power', None, existing)\n")
        group = next(g for g in plan(conflict, source) if g["block"] == "status")
        self.assertIn("уже есть", group["reason"])
        feedback = donor(SOURCE.replace("ui.ShowPopup('Ready')", "display.Update('Power')"))
        group = next(g for g in plan(self.target, feedback) if g["block"] == "status")
        self.assertIn("обратная связь", group["reason"])

    def test_duplicate_timer_conflicts_and_nonliteral_parameters(self):
        conflict = project(TARGET + "@Timer(20)\ndef poll(timer, count):\n    screen.Update('Power')\n")
        group = next(g for g in plan(conflict, self.donor) if g["block"] == "timer")
        self.assertIn("уже есть", group["reason"])
        unknown = donor(SOURCE.replace("@Timer(5)", "@Timer(get_time())"))
        self.assertFalse(next(g for g in plan(self.target, unknown) if g["block"] == "timer")["rows"])

    def test_recursion_and_dependency_with_same_name_in_target(self):
        test = donor(helper="def sound(device):\n    sound(device)\n")
        self.assertIn("Рекурсия", plan(self.target, test)[0]["reason"])
        changed, _ = transfer(project(TARGET + "def sound(x):\n    pass\n"), self.donor)
        self.assertEqual(changed.files["main.py"].count(b"def sound("), 1)
        self.assertIn(b"_sound_", changed.files["main.py"])

    def test_press_and_release_branches_must_keep_both_events(self):
        source = donor(SOURCE.split("@Timer")[0].replace("'Pressed')", "['Pressed', 'Released'])"))
        target = project(TARGET.replace("'Pressed')", "['Released', 'Pressed'])"))
        self.assertFalse(plan(self.target, source)[0]["rows"])
        changed, _ = transfer(target, source)
        self.assertIn(b"['Released', 'Pressed']", changed.files["main.py"])
        self.assertIn(b"if state == 'Pressed':", changed.files["main.py"])
        self.assertIn(b"else:", changed.files["main.py"])

    def test_startup_subscription_and_runtime_controlled_timer(self):
        source = donor(SOURCE.replace("display.SubscribeStatus", "def initialize():\n    display.SubscribeStatus")
                       + "\ninitialize()\npoll.Stop()\n")
        groups = {g["block"]: g for g in plan(self.target, source)}
        self.assertIn("другим кодом", groups["timer"]["reason"])
        self.assertEqual(groups["status"]["rows"][0]["kind"], "logic")
        copy, _ = transfer(self.target, source)
        self.assertIn(b"screen.SubscribeStatus", copy.files["main.py"])
        self.assertFalse(copy.periods)
        delayed = donor(SOURCE.replace("display.SubscribeStatus", "if online:\n    display.SubscribeStatus")
                        .replace("if online:", "def initialize():\n    if online:").replace(
                            "    display.SubscribeStatus", "        display.SubscribeStatus") + "initialize()\n")
        self.assertIn("условий запуска", next(g for g in plan(self.target, delayed) if g["block"] == "status")["reason"])

    def test_tampering_and_unresolved_parameters_do_not_inject_code(self):
        key = plan(self.target, self.donor)[0]["rows"][0]["id"]
        changed, _ = align(self.target, self.donor, {"selected": [key], "source": "do_not_insert()"})
        self.assertNotIn(b"do_not_insert", changed.files["main.py"])
        with self.assertRaises(ProjectError):
            align(self.target, self.donor, {"selected": [key], "events": {"main.py:start": "bad"}})
        with self.assertRaises(ProjectError):
            align(self.target, self.donor, {"selected": ["logic:arbitrary"]})
