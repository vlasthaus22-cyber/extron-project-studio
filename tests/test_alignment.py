import json
import unittest
from pathlib import Path

from studio.alignment import align, proposals
from studio.analyze import Analysis
from studio.changes import hardware
from studio.project import ProjectError


SCREEN = "screen = EthernetClass('192.0.2.7', 23, Model='Demo')\n"
POWER = "screen.Set('Power', 'On')"
VOLUME = "screen.Set('Volume', 35)"
MUTE = "screen.Set('AudioMute', 'On')"


def handler(lines, name="start", button="btn"):
    return f"@event({button}, 'Pressed')\ndef {name}(button, state):\n" + "\n".join("    " + s for s in lines) + "\n"


def example(lines, header=SCREEN, tail="", **files):
    return Analysis("test", {"main.py": (header + handler(lines) + tail).encode(), **files})


def plan(target, source, **request):
    result = proposals(target, source, request)
    json.dumps(result)
    return result["groups"]


def apply(target, source, **request):
    groups = plan(target, source, **request)
    request["selected"] = [r["id"] for g in groups for r in g["rows"] if r["kind"] in {"add", "replace"}]
    return align(target, source, request)


class AlignmentTests(unittest.TestCase):
    def test_auto_match_add_in_order_keep_original_and_skip_existing(self):
        target = example([POWER, MUTE], **{"panel.bin": b"data"})
        donor = example([POWER, VOLUME, "screen.Update('Power')", MUTE])
        old = target.files.copy()
        copy, report = apply(target, donor)
        self.assertEqual(copy.files["main.py"], donor.files["main.py"])
        self.assertEqual(target.files, old)
        self.assertEqual(hardware(target), hardware(copy))
        self.assertEqual(copy.files["panel.bin"], b"data")
        self.assertEqual(len(report["applied"]), 2)
        self.assertEqual(report["matched"], 4)
        self.assertFalse(report["gaps"])
        self.assertTrue(all(r["kind"] == "same" for r in plan(copy, donor)[0]["rows"]))
        with self.assertRaises(ProjectError):
            apply(copy, donor)

    def test_choose_only_one_and_report_remaining(self):
        target, donor = example(["pass"]), example([POWER, VOLUME])
        row = plan(target, donor)[0]["rows"][1]
        self.assertIn("не подтверждена", row["evidence"])
        copy, report = align(target, donor, {"selected": [row["id"]], "code": "ignored()"})
        self.assertIn(VOLUME.encode(), copy.files["main.py"])
        self.assertNotIn(b"Power", copy.files["main.py"])
        self.assertNotIn(b"ignored", copy.files["main.py"])
        self.assertIn("Питание", report["gaps"][0])

    def test_replacement_is_distinct_from_addition(self):
        target = example(["screen.Set('Power', 'Off')  # питание"])
        source = example([VOLUME, POWER])
        rows = plan(target, source)[0]["rows"]
        self.assertEqual([r["kind"] for r in rows], ["add", "replace"])
        self.assertIn("уже встречается в проекте", rows[1]["evidence"])
        updated, _ = apply(target, source)
        self.assertIn((POWER + "  # питание").encode(), updated.files["main.py"])
        self.assertNotIn(b"Off", updated.files["main.py"])

    def test_driver_evidence_is_separate_from_existing_call(self):
        target = example(["pass"], "from drv import EthernetClass\n" + SCREEN,
                         **{"drv.py": b"class EthernetClass:\n    def SetPower(self, value): pass\n"})
        row = plan(target, example([POWER]))[0]["rows"][0]
        self.assertIn("Метод найден в драйвере", row["evidence"])

    def test_multiple_scenarios_line_numbers_shift(self):
        target = example(["pass"], tail=handler(["pass"], "stop", "other"))
        source = example([VOLUME, POWER], tail=handler([MUTE], "stop", "other"))
        copy, result = apply(target, source)
        self.assertEqual(result["matched"], 3)
        self.assertIn(MUTE.encode(), copy.files["main.py"])

    def test_conditional_and_dynamic_logic_never_flattened(self):
        for body in [["if state:", "    " + POWER], ["screen.Set('Power', state)"],
                     ["screen.Send('raw')"], ["start(button, state)"], ["return"], ["while True: pass"]]:
            with self.subTest(body=body):
                target, source = example(["pass"]), example(body)
                group = plan(target, source)[0]
                if body[0] == "if state:":
                    self.assertEqual([row["kind"] for row in group["rows"]], ["logic"])
                    self.assertIn("if state:", group["rows"][0]["source"])
                else:
                    self.assertTrue(group["reason"])
                with self.assertRaises(ProjectError):
                    align(target, source, {"selected": ["main.py:start:0"]})
                with self.assertRaises(ProjectError):
                    apply(source, example([POWER]))

    def test_shadowed_device_and_invalid_selection(self):
        source = example([POWER])
        target = example(["pass"], SCREEN.replace("screen", "button"))
        self.assertEqual(plan(target, source)[0]["rows"][0]["kind"], "manual")
        with self.assertRaises(ProjectError):
            align(target, source, {"selected": ["main.py:start:0"]})
        with self.assertRaises(ProjectError):
            apply(target, source, events={"main.py:start": "bad"})

    def test_choose_device_among_two_preserve_addresses(self):
        target = example(["pass"], SCREEN.replace("screen", "tv1")
                         + SCREEN.replace("screen", "tv2").replace(".7", ".8"))
        source = example([POWER])
        group = plan(target, source)[0]
        self.assertEqual(group["devices"][0]["selected"], "")
        key = group["devices"][0]["key"]
        with self.assertRaises(ProjectError):
            apply(target, source, devices={key: "x()"})
        copy, _ = apply(target, source, devices={key: "tv2"})
        self.assertEqual(hardware(copy), hardware(target))
        self.assertIn(b"tv2.Set", copy.files["main.py"])

    def test_imported_devices_with_alias(self):
        target = example(["pass"], "from devices import screen as lcd\n", **{"devices.py": SCREEN.encode()})
        copy, _ = apply(target, example([MUTE]))
        self.assertIn(b"lcd.Set", copy.files["main.py"])
        self.assertEqual(copy.files["devices.py"], SCREEN.encode())

    def test_cannot_invert_order_or_edit_shared_helper(self):
        source = example([POWER, VOLUME, MUTE])
        with self.assertRaises(ProjectError):
            apply(example([MUTE, POWER]), source)
        target = example(["setup(screen)"], tail="def setup(screen):\n    " + POWER + "\n    " + MUTE)
        with self.assertRaises(ProjectError):
            apply(target, source)
        with self.assertRaises(ProjectError):
            apply(target, example(["screen.Set('Power', 'Off')"]))

    def test_keep_channels_and_skip_duplicates(self):
        target = example(["screen.Set('Volume', 20, {'Output': 1})"])
        for source in [example(["screen.Set('Volume', 10, {'Output': 2})"]), example([MUTE, MUTE])]:
            with self.assertRaises(ProjectError):
                apply(target, source)

    def test_same_handler_not_used_for_two_source_events(self):
        source = example([POWER], tail=handler([VOLUME], "other", "other_btn"))
        target = example(["pass"])
        with self.assertRaises(ProjectError):
            apply(target, source, events={"main.py:other": "main.py:start"})

    def test_real_demo_direction_choice_and_helper_resolution(self):
        def demo(name):
            root = Path(__file__).resolve().parents[1] / "examples" / name
            return Analysis(name, {f.name: f.read_bytes() for f in root.iterdir() if f.is_file()})
        a, b = demo("primary"), demo("secondary")
        for p, d, cmd in [(a, b, b"screen.Set('Volume', 12)"), (b, a, b"projector.Set('Power', 'On')")]:
            g = plan(p, d)[0]
            self.assertFalse(g["selected"])
            copy, result = apply(p, d, events={g["id"]: g["choices"][0]["id"]})
            self.assertEqual(result["matched"], 3)
            self.assertEqual(hardware(p), hardware(copy))
            self.assertIn(cmd, copy.files["main.py"])
            self.assertEqual(set(copy.files), set(p.files))
            self.assertEqual(len(result["gaps"]), 3 if p is a else 2)
            if p is a:
                self.assertTrue(all("обработчик не выбран" in gap for gap in result["gaps"]))
                ids = [row["id"] for group in plan(p, d) for row in group["rows"] if row["kind"] == "logic"]
                staged, report = align(p, d, dict(selected=ids, events={g["id"]: g["choices"][0]["id"]}))
                self.assertEqual(hardware(p), hardware(staged))
                self.assertEqual(report["matched"], 3)
                self.assertIn(b"screen.SubscribeStatus('AudioMute'", staged.files["main.py"])
