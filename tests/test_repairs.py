import io
import json
import unittest
from zipfile import ZipFile

from studio.analyze import Analysis
from studio.changes import hardware, pack
from studio.project import ProjectError
from studio.repairs import repair


def project(code, **extra):
    return Analysis("test", {"main.py": code.encode(), **extra})


POLL = """from extronlib.system import Timer
screen = EthernetClass('192.0.2.9', 23, Model='Example')
INTERVAL = 1 / 4
@Timer(INTERVAL)
def poll(timer, count):
    screen.Update('Power')
"""
DUP = "screen.Update('Power')\nscreen.Update('Power')  # повтор\n"
FEEDBACK = """def status(command, value, qualifier):
    screen.Update('Power')
    label.SetText(value)
screen.SubscribeStatus('Power', None, status)
"""


class RepairTests(unittest.TestCase):
    def test_spam_copy_and_archive(self):
        p = project(POLL + DUP + FEEDBACK, **{"asset.bin": bytes(range(256))})
        p.devices[0].info["manualModel"] = "Example 2"
        copy, report = repair(p, {"text": "У меня в данном проекте идёт спам"})
        json.dumps(report)
        self.assertEqual((report["before"], report["after"]), (3, 0))
        self.assertEqual(len(report["applied"]), 3)
        self.assertEqual(hardware(p), hardware(copy))
        self.assertEqual(copy.devices[0].info["manualModel"], "Example 2")
        self.assertEqual(p.files["main.py"], (POLL + DUP + FEEDBACK).encode())
        self.assertEqual(p.periods[0]["seconds"], .25)
        self.assertEqual(copy.periods[0]["seconds"], 10)
        self.assertIn("+@Timer(10)", report["files"][0]["diff"])
        with ZipFile(io.BytesIO(pack(copy.files))) as archive:
            code = archive.read("main.py").decode()
            self.assertIn("INTERVAL = 1 / 4", code)
            self.assertIn("label.SetText(value)", code)
            self.assertIn("screen.SubscribeStatus", code)
            self.assertIn("# повтор", code)
            self.assertEqual(code.count("screen.Update"), 2)
            self.assertEqual(archive.read("asset.bin"), p.files["asset.bin"])
        self.assertIsNone(repair(copy, {"text": "спам"})[0])

    def test_individual_fix_only(self):
        p = project(DUP + POLL)
        i = next(i["id"] for i in p.issues if i["rule"] == "duplicate")
        copy, report = repair(p, {"issue": i, "text": "все", "edits": {"main.py": "wrong"}})
        self.assertEqual(report["after"], 1)
        self.assertEqual(copy.periods[0]["seconds"], .25)
        self.assertIn(POLL.encode(), copy.files["main.py"])
        self.assertEqual(len(repair(p, {"text": "дубли"})[1]["applied"]), 1)

    def test_custom_period_and_invalid_requests(self):
        p = project(POLL)
        for text, value in [("опрос раз в 2 минуты", 120), ("спам каждые 1,5 сек", 1.5),
                            ("опрос раз в минуту", 60), ("таймер 1 час", 3600), ("Спам", 21)]:
            copy, _ = repair(p, {"text": text, "seconds": 21})
            self.assertEqual(copy.periods[0]["seconds"], value)
        for data in [{"issue": -1}, {"issue": True}, {"issue": 1}, {"seconds": 0}, {"seconds": 86401},
                     {"text": "Спам, опрос 50 мс"}, {"text": "таймер с 1 с на 2 с"}, {"text": "не трогать спам"},
                     {"text": "Замени все адреса"}, {"text": "спам раз в 2"}, {"text": "Сделай красиво"}, {"text": None}]:
            with self.subTest(data=data), self.assertRaises(ProjectError):
                repair(p, data)

    def test_individual_then_remaining_repairs(self):
        p = project(POLL + "    screen.Update('Power')\n")
        step, _ = repair(p, {"text": "дубли"})
        copy, _ = repair(step, {"text": "спам"})
        self.assertEqual(copy.periods[0]["seconds"], 10)
        self.assertEqual(copy.name.count("исправлено"), 1)
        self.assertFalse(copy.issues)

    def test_shared_timer_and_specific_receiver(self):
        p = project(POLL + "    amp.Update('Volume')\n" + DUP + DUP.replace("screen", "amp"))
        copy, report = repair(p, {"text": "спам screen"})
        self.assertEqual(len(report["skipped"]), 1)
        self.assertEqual(copy.periods[0]["seconds"], .25)
        self.assertEqual(copy.files["main.py"].count(b"amp.Update"), 3)
        self.assertEqual(copy.files["main.py"].count(b"screen.Update"), 2)

    def test_feedback_requires_same_unqualified_request_and_single_callback_use(self):
        for code in [FEEDBACK.replace("'Power')", "'Power', {'Input': 1})"),
                     FEEDBACK.replace("None,", "{'Input': 1},"),
                     FEEDBACK + "status('Power', 1, None)\n",
                     FEEDBACK.replace("    screen.", "    if value: screen."),
                     FEEDBACK.replace("    screen.", "    return screen.")]:
            with self.subTest(code=code):
                copy, report = repair(project(code), {"text": "петля обратной связи"})
                self.assertIsNone(copy)
                self.assertEqual(len(report["skipped"]), 1)
        p = project(FEEDBACK, **{"other.py": b"from main import status"})
        self.assertIsNone(repair(p, {})[0])

    def test_unsafe_operations_kept(self):
        for code in [POLL + "    screen.Set('Power', 'On')\n", POLL.replace("1 / 4", "delay()"),
                     POLL.replace("@Timer", "Timer = func\n@Timer"), "while True: x.Update('Power')",
                     "screen.Send(b'x')\n" * 2, "screen.Set('Power','Off')\n" * 2,
                     "screen.Update(name())\n" * 2, "x.SetState(1)\n" * 2,
                     "x.Update('Power', {'Input': next_input()})\n" * 2,
                     "def broken(:", "job = Wait(0, callback)"]:
            with self.subTest(code=code):
                copy, report = repair(project(code), {})
                self.assertTrue(report["skipped"])
                self.assertIsNone(copy)

    def test_nonpositive_poll_and_bad_source(self):
        p = project(POLL.replace("1 / 4", "0"), **{"bad.py": b"def broken(:"})
        copy, report = repair(p, {"text": "исправить ошибки"})
        self.assertEqual(copy.periods[0]["seconds"], 10)
        self.assertEqual(copy.files["bad.py"], p.files["bad.py"])
        self.assertEqual(report["remaining"][0]["path"], "bad.py")

    def test_standalone_call_and_literal_qualifier(self):
        p = project("def poll(timer, count):\n    screen.Update('Power', {'Output': 1})\n"
                    "job = Timer(0.01, poll)\n")
        copy, _ = repair(p, {"issue": 0})
        self.assertIn(b"Timer(10, poll)", copy.files["main.py"])

    def test_duplicate_widget_and_source_format(self):
        code = ("# coding: cp1251\r\nbtn = Button(panel, 1)\r\n"
                "if show: btn.SetState(1); (btn.SetState(1)); log('Тест')  # пояснение\r\n")
        copy, _ = repair(Analysis("test", {"main.py": code.encode("cp1251")}), {})
        self.assertEqual(copy.files["main.py"], code.replace("(btn.SetState(1))", "pass").encode("cp1251"))

    def test_duplicate_in_feedback_is_not_edited_twice(self):
        code = FEEDBACK.replace("    label.SetText(value)", "    screen.Update('Power')")
        copy, report = repair(project(code), {"text": "Все доступные"})
        self.assertEqual(len(report["applied"]), 2)
        self.assertNotIn(b"screen.Update", copy.files["main.py"])
        self.assertFalse(copy.issues)
