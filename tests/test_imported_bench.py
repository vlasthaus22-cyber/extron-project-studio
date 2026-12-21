"""Exercise the path from an uploaded archive to a verified copy, including local imports."""
import io
import unittest
from zipfile import ZipFile

from studio.analyze import Analysis
from studio.bench import repair_run, simulate
from studio.changes import hardware, pack
from studio.project import read_archive
from studio.repairs import repair


DEVICES = b"""panel = UIDevice('Room')
play = Button(panel, 22)
off = Button(panel, 23)
keys = [play, off]
screen = EthernetClass('192.0.2.1', 23)
"""
MAIN = """import devices as av
from extronlib import event
from extronlib.system import Timer

@event(av.play, 'Pressed')
def press(button, state):
    print('Проверка')
    if button.ID == 22:
        av.screen.Set('Power', 'On')
        button.SetState(1)

@Timer(0.5)
def poll(timer, count):
    av.screen.Update('Power')
"""
TEST = [dict(type="test")]


def uploaded(main=MAIN, devices=DEVICES):
    files = {"Зал/main.py": ("# coding: cp1251\r\n" + main).encode("cp1251"),
             "Зал/devices.py": devices, "Зал/readme.txt": b"keep"}
    return Analysis("test", read_archive(pack(files), "room.zip"), archived=True)


class ImportedBenchTests(unittest.TestCase):
    def test_import_and_repair_in_wrapped_zip(self):
        p = uploaded()
        r = simulate(p, TEST)
        self.assertFalse(r["warnings"])
        self.assertEqual(r["counts"]["request"], 121)
        self.assertEqual(r["panel"][0]["value"], "1")
        self.assertEqual(r["counts"]["debug"], 1)
        updated, report = repair_run(p, dict(actions=TEST, issue=r["findings"][0]["issue"]))
        self.assertEqual(report["replay"]["counts"]["request"], 7)
        self.assertFalse(report["replay"]["alerts"])
        self.assertEqual(hardware(p), hardware(updated))
        with ZipFile(io.BytesIO(pack(updated.files))) as z:
            self.assertEqual(z.read("Зал/main.py"), p.files["Зал/main.py"].replace(b"0.5", b"10"))
            self.assertEqual(z.read("Зал/devices.py"), DEVICES)
            self.assertEqual(z.read("Зал/readme.txt"), b"keep")
        self.assertEqual(simulate(p, TEST), r)

    def test_star_import_and_relative_import(self):
        for main in (MAIN.replace("import devices as av", "from devices import *").replace("av.", ""),
                     MAIN.replace("import devices as av", "from . import devices as av")):
            with self.subTest(main=main):
                p = uploaded(main)
                r = simulate(p, TEST)
                self.assertEqual(r["counts"]["button"], 1)
                self.assertFalse(r["warnings"])
                self.assertEqual(repair(p, dict(text="Спам"))[0].periods[0]["seconds"], 10)

    def test_button_groups_across_modules(self):
        for main in (MAIN.replace("av.play", "av.keys"),
                     MAIN.replace("av.play", "all_keys").replace("from extronlib import event",
                            "from devices import keys as all_keys\nfrom extronlib import event")):
            with self.subTest(main=main):
                r = simulate(uploaded(main), TEST)
                self.assertEqual(r["counts"]["button"], 2)
                self.assertEqual(r["counts"]["panel"], 1)
                self.assertFalse(r["warnings"])

    def test_shadowed_or_unknown_module_never_receives_automatic_edits(self):
        for main in (MAIN.replace("import devices as av", "import external as av"),
                     MAIN.replace("import devices as av", "import devices as av\nav = factory()"),
                     MAIN.replace("timer, count", "av, count")):
            self.assertIsNone(repair(uploaded(main), dict(text="Спам"))[0])

    def test_qualified_subscription_and_feedback(self):
        p = uploaded("""import devices as av
def show(command, value, qualifier):
    av.play.SetState(1)
    av.screen.Update('Power')
av.screen.SubscribeStatus('Power', None, show)
""")
        r = simulate(p, TEST)
        self.assertEqual(r["counts"]["subscription"], 2)
        _, report = repair_run(p, dict(actions=TEST, issue=r["findings"][0]["issue"]))
        self.assertEqual(report["replay"]["counts"].get("request", 0), 0)
        self.assertEqual(report["replay"]["counts"]["panel"], 2)

    def test_partial_project_does_not_block_known_buttons(self):
        p = uploaded(MAIN + "unknown.SubscribeStatus('Power',None,press)\n" * 140)
        r = simulate(p, TEST)
        self.assertEqual(len(r["warnings"]), 101)
        self.assertIn("первые 100", r["warnings"][-1]["text"])
        self.assertEqual(r["counts"]["button"], 1)
        self.assertFalse(r["limited"])

    def test_large_signal_catalog_is_partial(self):
        p = uploaded(MAIN + "".join(f"av.screen.Update('Channel{i}')\n" for i in range(510)))
        r = simulate(p, [])
        self.assertEqual(len(r["signals"]), 500)
        self.assertTrue(any("500" in x["text"] for x in r["warnings"]))
        self.assertTrue(r["buttons"])
