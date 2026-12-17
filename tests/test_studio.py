import ast
import io
import unittest
from pathlib import Path
from zipfile import ZipFile

from studio.analyze import Analysis, compare
from studio.changes import command_options, make_plan, pack, parse_request, suggestions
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
        self.assertEqual(view["eventCount"], 2)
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
