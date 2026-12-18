import io
import unittest
from importlib.util import find_spec

from studio.analyze import Analysis
from studio.changes import hardware, make_plan
from studio.project import ProjectError


def project(code, **resources):
    files = {"main.py": code, **resources}
    return Analysis("Зал", {k: v.encode() for k, v in files.items()})


def fields(d):
    return {f["name"]: f["value"] for f in d.info["fields"]}


class EquipmentTests(unittest.TestCase):
    def test_driver_signature_and_class_settings(self):
        p = project("""from settings import Room
from display import EthernetClass
screen = EthernetClass(Room.HOST, Room.PORT, 'Display 1')
""", **{"settings.py": "class Room:\n    HOST='192.0.2.19'\n    PORT=1234",
        "display.py": "class EthernetClass:\n    def __init__(self,host,port,Model): pass"})
        self.assertEqual(p.devices[0].info["model"], "Display 1")
        self.assertEqual(fields(p.devices[0]), {"Адрес": "192.0.2.19", "Порт": "1234"})

    def test_imports_nested_keys_and_formatted_address(self):
        p = project("""from settings import VIDEO as video
import settings as cfg
screen = EthernetClass(video['host'], cfg.BASE + 3, Model=video.get('model'))
""", **{"settings.py": """BASE = 20
ZONE = 12
VIDEO = {'host': f'192.0.2.{ZONE}', 'model': 'Display 1'}
"""})
        d = p.devices[0]
        self.assertEqual(fields(d), {"Адрес": "192.0.2.12", "Порт": "23"})
        self.assertEqual(d.info["model"], "Display 1")
        self.assertEqual(d.info["origins"]["Адрес"], {"path": "settings.py", "line": 3})
        self.assertEqual(p.view()["modules"][0]["links"][0]["path"], "settings.py")

    def test_panel_processor_port_and_other_files(self):
        p = project("""from rooms import cpu
panel = UIDevice('Touch.A')
btn = Button(panel, 1)
projector = IRInterface(cpu, 'IR1', 'projector.ir')
sensor = DigitalInputInterface(cpu, 'D2')
""", **{"rooms.py": "cpu = ProcessorDevice('Controller A')",
        "devices.xml": '<Project><Device DeviceAlias="Controller A" Model="Control 350" IPAddress="192.0.2.2"/></Project>',
        "panel.ini": "[Touch.A]\nModel = Touch 10\nManufacturer = Demo",
        "rack.json": '{"devices":[{"alias":"projector","model":"Projector 200"}]}'})
        panel, btn, projector, sensor, cpu = p.devices
        self.assertEqual((cpu.info["model"], fields(cpu)["Адрес"]), ("Control 350", "192.0.2.2"))
        self.assertEqual((panel.info["model"], fields(panel)["Производитель"]), ("Touch 10", "Demo"))
        self.assertEqual(btn.info["parentId"], panel.info["id"])
        self.assertEqual(projector.info["parentId"], cpu.info["id"])
        self.assertEqual(projector.info["model"], "Projector 200")
        self.assertEqual(fields(projector)["IR-файл"], "projector.ir")
        self.assertIn("Модель", sensor.info["reasons"])

    def test_data_file_reference_only_uses_upload(self):
        p = project("""import json
devices = json.load(open('ports.json'))
screen = EthernetClass(devices['video'][0], int(devices['video'][1]))
""", **{"ports.json": '{"video":["192.0.2.101","2300"]}'})
        self.assertEqual(fields(p.devices[0]), {"Адрес": "192.0.2.101", "Порт": "2300"})

    def test_unknown_values_never_executed_or_guessed(self):
        p = project("""from settings import HOST
def create(port):
    screen = EthernetClass(HOST, port, Model=detect())
""", **{"settings.py": "HOST = 'old'\nif condition:\n    HOST='new'\nport=42"})
        d = p.devices[0]
        self.assertEqual(fields(d), {"Адрес": "Не определено", "Порт": "Не определено"})
        self.assertIn("вызов", d.info["reasons"]["Модель"])

    def test_conflicting_model_and_duplicate_addresses(self):
        p = project("a=EthernetClass('192.0.2.1',23,Model='Actual')\nb=EthernetClass('192.0.2.1',23)",
                    **{"a.json": '{"a":{"Model":"Other"}}'})
        self.assertEqual(p.devices[0].info["model"], "Actual")
        self.assertIn("Повтор адреса", [x["title"] for x in p.issues])
        self.assertTrue(p.devices[0].info["conflicts"])

    def test_schedules_and_opposite_commands(self):
        p = project("""@Timer(5)
def a(t,n):
    screen.Update('Power')
@Timer(10)
def b(t,n):
    screen.Update('Power')
    screen.Set('Power','On')
    screen.Set('Power','Off')
""")
        self.assertEqual({i["title"] for i in p.issues},
                         {"Возможное пересечение таймеров", "Противоречащие команды подряд"})


class AssistantTests(unittest.TestCase):
    def test_subscription_route_and_optional_display_guard(self):
        p = project("""screen=EthernetClass('a',23)
panel=UIDevice('TP')
button=Button(panel,4)
def indication(command,value,qualifier):
    button.SetState(value)
screen.SubscribeStatus('Power',None,indication)
@Timer(5)
def poll(t,n):
    screen.Update('Power')
""")
        request = next(x for x in p.assistant.values() if x["method"] == "Update")
        self.assertEqual(p.scenarios[request["feedback"][0]]["name"], "indication")
        display = next(x for x in p.assistant.values() if x["method"] == "SetState")
        files, _ = make_plan(p, None, {"suggestion": {"id": display["id"], "index": 0}})
        self.assertIn(b"indication._studio_value != value", files["main.py"])
        self.assertEqual(hardware(p), hardware(Analysis("updated", files)))

    def test_driver_options_are_local_and_edits_preserve_hardware(self):
        p = project("""from display import EthernetClass
screen=EthernetClass('192.0.2.8',23)
@Timer(2)
def poll(t,n):
    screen.Update('Power')
""", **{"display.py": """class EthernetClass:
    def UpdateInput(self): pass
    def SubscribeStatus(self): pass
""", "other.py": "class EthernetClass:\n    def UpdateVolume(self): pass"})
        record = next(iter(p.assistant.values()))
        self.assertEqual(len(record["options"]), 2)
        self.assertIn("SubscribeStatus", record["notes"][0])
        for i in range(2):
            files, _ = make_plan(p, None, {"suggestion": {"id": record["id"], "index": i, "after": "bad()"}})
            self.assertIn(b"screen.Update('Input')", files["main.py"])
            self.assertEqual(b"screen.Update('Power')" in files["main.py"], bool(i))
            self.assertNotIn(b"bad()", files["main.py"])
            self.assertEqual(hardware(p), hardware(Analysis("updated", files)))
        with self.assertRaises(ProjectError):
            make_plan(p, None, {"suggestion": {"id": record["id"], "index": -1}})

    def test_shared_receiver_has_no_specific_replacement(self):
        p = project("""a=EthernetClass('a',1)
b=EthernetClass('b',2)
def change(unit):
    unit.Set('Power','On')
@event(btn,'Pressed')
def start():
    change(a)
    change(b)
    a.Set('Input','HDMI 1')
""")
        rec = next(x for x in p.assistant.values() if x["before"].startswith("unit."))
        self.assertEqual(rec["options"], [])

    def test_duplicate_suppression_leaves_first_request(self):
        p = project("def poll():\n    s.Update('Power')\n    s.Update('Power')")
        rec = next(x for x in p.assistant.values() if x["options"])
        files, _ = make_plan(p, None, {"suggestion": {"id": rec["id"], "index": 0}})
        self.assertEqual(files["main.py"].count(b"s.Update"), 1)

    @unittest.skipUnless(find_spec("reportlab") and find_spec("pypdf"), "PDF dependencies")
    def test_manual_model_and_graph_in_pdf(self):
        from studio.atlas_pdf import atlas_pdf
        from pypdf import PdfReader

        p = project("import helper\ncpu=ProcessorDevice('Room')\np=IRInterface(cpu,'IR1','screen.ir')",
                    **{"helper.py": "pass"})
        before = hardware(p)
        p.devices[1].info["manualModel"] = "Beam 123"
        text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(atlas_pdf(p))).pages)
        self.assertIn("Beam 123", text)
        self.assertIn("Импорт · строка 1", text)
        self.assertEqual(hardware(p), before)
