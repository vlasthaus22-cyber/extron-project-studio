import ast
import io
import unittest
from pathlib import Path
from zipfile import ZipFile

from studio.analyze import Analysis, compare
from studio.changes import action_catalog, command_options, hardware, make_plan, pack, parse_request, suggestions
from studio.project import ProjectError, collect_files, read_archive


ROOT = Path(__file__).resolve().parents[1]


def example(side):
    folder = ROOT / "examples" / side
    files = {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.glob("*.py")}
    return Analysis(side, files)


class AnalysisTests(unittest.TestCase):
    def test_scenario_follows_device_through_imported_function(self):
        project = example("primary")
        scenario = next(item for item in project.view()["scenarios"] if item["name"] == "start_meeting")
        self.assertEqual([(step["path"], step["line"], step["receiver"]) for step in scenario["steps"]], [
            ("main.py", 17, "start_button"), ("room_modes.py", 5, "screen"),
            ("room_modes.py", 6, "screen"), ("main.py", 20, "panel"),
        ])
        self.assertEqual(scenario["steps"][1]["receiverPath"], "main.py")

    def test_scenario_stops_at_recursive_or_ambiguous_calls(self):
        project = Analysis("test", {"main.py": b"@event(key, 'Pressed')\ndef start():\n"
            b"    repeat()\n    other()\n\ndef repeat():\n    repeat()\n"
            b"\ndef other():\n    a.Connect()\n\ndef other():\n    b.Connect()"})
        steps = project.scenarios[0]["steps"]
        self.assertEqual([step.get("callee") for step in steps], [None, "repeat", "other"])
        self.assertEqual(Analysis("empty", {"main.py": b"pass"}).scenarios, [])

    def test_analysis_and_comparison(self):
        primary = example("primary")
        secondary = example("secondary")
        view = primary.view()
        self.assertEqual(view["eventCount"], 3)
        self.assertEqual(view["periods"][0]["callback"], "poll_power")
        self.assertEqual(view["entryPoints"], ["main.py"])
        self.assertIn("Power", view["summary"])
        calls = next(block for block in primary.blocks if block["name"] == "meeting")["actions"]
        self.assertEqual([(call["command"], call["argument"]) for call in calls], [("Power", "On"), ("Input", "HDMI 1")])
        diff = compare(primary, secondary)
        self.assertTrue(any("AudioMute" in item["title"] for item in diff["second"]))
        self.assertTrue(any("Input" in item["title"] for item in diff["first"]))
        self.assertTrue(any(item["first"]["title"] == "main.py" for item in diff["common"]))

    def test_static_connection_and_partial_error(self):
        project = Analysis("test", {"ok.py": b"from extronlib.interface import SerialInterface as Port\n"
            b"RATE = 9600\nport = Port(controller, 'COM1', Baud=RATE)\n", "bad.py": b"def f("})
        device = project.view()["devices"][0]
        self.assertEqual(device["family"], "SerialInterface")
        speed = device["fields"][2]
        self.assertEqual(speed, {"name": "Скорость", "value": "9600", "editable": False})
        self.assertEqual(project.view()["warnings"][0]["path"], "bad.py")

    def test_zip_keeps_resources_and_blocks_unsafe_paths(self):
        files = {"main.py": b"pass", "resources/panel.bin": b"\x00\x01"}
        self.assertEqual(read_archive(pack(files), "project.gs"), files)
        with self.assertRaisesRegex(ProjectError, "контейнер"):
            read_archive(b"invalid", "project.gs")
        with self.assertRaisesRegex(ProjectError, "путь"):
            collect_files([("../code.py", b"pass")])
        with self.assertRaisesRegex(ProjectError, "одинаковый путь"):
            collect_files([("Main.py", b"pass"), ("main.py", b"pass")])


class ReviewTests(unittest.TestCase):
    def test_timer_change_is_local_and_reduces_spam(self):
        project = Analysis("test", {"main.py": b"from extronlib.system import Timer as Tick, Wait\r\n"
            b"DELAY = 0.25\r\ndef poll(timer, count):\r\n    unit.Update('Power')\r\n"
            b"job = Tick(DELAY, poll)\r\nother = Wait(DELAY, poll)\r\n"})
        self.assertEqual([issue["kind"] for issue in project.issues], ["spam"])
        key = project.issues[0]["timer"]
        files, _ = make_plan(project, None, {"periods": {key: 180}, "preserve": True})
        self.assertEqual(files["main.py"], project.files["main.py"].replace(b"Tick(DELAY", b"Tick(180"))
        self.assertEqual(Analysis("updated", files).issues, [])
        for value in (0, -1, True, float("inf"), "100"):
            with self.assertRaises(ProjectError):
                make_plan(project, None, {"periods": {key: value}})

    def test_spam_and_unresolved_intervals(self):
        project = Analysis("test", {"main.py": b"@Timer(get_period())\ndef poll(t, n):\n"
            b"    while True:\n        d.Send('x')\n        d.Send('x')\n",
            "broken.py": b"def invalid("})
        self.assertFalse(project.periods[0]["editable"])
        self.assertEqual({issue["line"] for issue in project.issues if issue["kind"] == "spam"}, {3, 5})
        self.assertTrue(any(issue["kind"] == "error" for issue in project.issues))

    def test_subscription_feedback_and_shadowed_period(self):
        project = Analysis("test", {"main.py": b"PERIOD = 0.1\ndef status(*args):\n"
            b"    d.Update('Power')\n    other.Update('Power')\n"
            b"d.SubscribeStatus('Power', None, status)\n"
            b"def schedule(PERIOD):\n    Timer(PERIOD, status)\n"})
        self.assertEqual([item["line"] for item in project.issues if item["kind"] == "spam"], [3])
        self.assertFalse(project.periods[0]["editable"])

    def test_action_mapping_both_directions(self):
        for side, source, name, device, command in (
                ("primary", "secondary", "start_meeting", "screen", "Set('Volume', 12)"),
                ("secondary", "primary", "audio_off", "projector", "Set('Input', 'HDMI 1')")):
            target, donor = example(side), example(source)
            handler = next(item for item in target.blocks if item["name"] == name)
            action = next(item for item in action_catalog(donor) if item["command"] == command)
            plan = {"actions": {"handler": handler["id"], "selected": [{"id": action["id"], "device": device}]}}
            files, _ = make_plan(target, donor, plan)
            self.assertIn(f"{device}.{command}", files["main.py"].decode())
            self.assertEqual(hardware(target), hardware(Analysis("result", files)))
            self.assertEqual(set(files), set(target.files))
            plan["actions"]["replace"] = True
            with self.assertRaisesRegex(ProjectError, "условия"):
                make_plan(target, donor, plan)

    def test_preservation_guard_and_logic_diff(self):
        target = example("primary")
        screen = next(device for device in target.devices if device.info["name"] == "screen")
        with self.assertRaisesRegex(ProjectError, "оборудования"):
            make_plan(target, None, {"preserve": True, "device": {"id": screen.info["id"], "fields": {"Порт": "91"}}})
        source = target.files.copy()
        source["room_modes.py"] = source["room_modes.py"].replace(b"HDMI 1", b"HDMI 2")
        diff = compare(target, Analysis("changed", source))
        self.assertTrue(any(item["kind"] == "Логика" and "HDMI 2" in item["title"] for item in diff["second"]))

    def test_replace_one_command_inside_condition(self):
        source = b"screen = EthernetClass('192.0.2.3', 23)\n@event(key, 'Pressed')\ndef start(b, s):\n" \
                 b"    if ready:\n        screen.Set('Power', 'Off')  # old\n    screen.Update('Power')\n"
        target = Analysis("existing", {"main.py": source})
        donor = example("primary")
        command = next(item for item in action_catalog(donor) if item["command"] == "Set('Power', 'On')")
        handler = next(item for item in target.blocks if item["name"] == "start")
        action = {"handler": handler["id"], "statement": handler["actions"][0]["statement"],
                  "selected": [{"id": command["id"], "device": "screen"}]}
        files, _ = make_plan(target, donor, {"actions": action})
        self.assertEqual(files["main.py"], source.replace(b"'Off'", b"'On'"))


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.primary = example("primary")
        self.secondary = example("secondary")
        self.screen = next(device for device in self.primary.devices if device.info["name"] == "screen")

    def test_replace_driver_keep_connection_and_original(self):
        choice = next(choice for choice in suggestions(self.primary, self.secondary, self.screen.info["id"])
                      if choice["side"] == "secondary")
        files, diffs = make_plan(self.primary, self.secondary, {"device": {
            "id": self.screen.info["id"], "driver": choice["id"], "model": "Demo Display 200", "method": "TCP"}})
        main = files["main.py"].decode()
        self.assertIn("from training_display import EthernetClass as", main)
        self.assertIn("'192.0.2.10', 23, Protocol='TCP', Model='Demo Display 200'", main)
        self.assertIn(b"Demo Display 100", self.primary.files["main.py"])
        self.assertEqual({entry["path"] for entry in diffs}, {"main.py", "training_display.py"})
        with ZipFile(io.BytesIO(pack(files))) as archive:
            self.assertEqual(archive.read("main.py"), files["main.py"])

    def test_different_transport_requires_explicit_change(self):
        with self.assertRaisesRegex(ProjectError, "тип интерфейса"):
            make_plan(self.primary, self.secondary, {"device": {
                "id": self.screen.info["id"], "model": "Demo Display 200", "method": "RS-232"}})
        with self.assertRaisesRegex(ProjectError, "совместимость"):
            make_plan(self.primary, self.secondary, {"device": {
                "id": self.screen.info["id"], "model": "Demo Display 200"}})
        files, _ = make_plan(self.primary, self.secondary, {"device": {
            "id": self.screen.info["id"], "method": "UDP", "fields": {"Протокол": "UDP", "Порт": "5000"}}})
        self.assertIn(b"'192.0.2.10', 5000, Protocol='UDP'", files["main.py"])

    def test_copy_and_activate_function(self):
        block = next(block for block in self.secondary.blocks if block["name"] == "quiet_mode")
        handler = next(block for block in self.primary.blocks if block["name"] == "start_meeting")
        files, _ = make_plan(self.primary, self.secondary, {"transfer": [{
            "type": "function", "id": block["id"], "target": "main.py",
            "activate": handler["id"], "argument": "screen",
        }], "comments": True})
        main = files["main.py"].decode()
        self.assertIn("QUIET_VOLUME = 12", main)
        self.assertIn("def quiet_mode(display):", main)
        self.assertIn("    quiet_mode(screen)\n    meeting(screen)", main)
        self.assertIn("# Студия Extron • start_meeting", main)
        ast.parse(main)

    def test_conflicting_module_is_not_overwritten(self):
        with self.assertRaisesRegex(ProjectError, "другим содержимым"):
            primary = Analysis("same path", {**self.primary.files, "training_modes.py": b"pass"})
            make_plan(primary, self.secondary, {"transfer": [{"type": "module", "id": "training_modes.py"}]})

    def test_parse_request_and_selected_command(self):
        proposal = parse_request("Заменили экран на модель Demo Display 200 с управлением через TCP.\nПорт: 1000")
        self.assertEqual(proposal, {"model": "Demo Display 200", "method": "TCP", "fields": {"Порт": "1000"}})
        targets, names = command_options(self.primary, self.secondary)
        self.assertIn("AudioMute", names)
        target = next(item for item in targets if item["call"] == "screen.Set")
        files, _ = make_plan(self.primary, self.secondary, {"commands": [{"id": target["id"], "value": "AudioMute"}]})
        self.assertIn(b"screen.Set('AudioMute', 'Off')", files["main.py"])


if __name__ == "__main__":
    unittest.main()
