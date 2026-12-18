import json
import unittest
from unittest.mock import patch

from studio.alignment import align, proposals
from studio.bench import repair_run, simulate
from studio.changes import hardware
from studio.project import ProjectError
from studio.repairs import repair
from tests.test_bench import ECHO, PRESS, advance, demo, sample, status


POLL = """@Timer(0.5)
def poll(timer, count):
    display.Update("Power")
"""
DUP = """@event(key, "Pressed")
def go(button, state):
    display.Update("Power")
    display.Update("Power")
"""
INDICATOR = """def show(command, value, qualifier):
    if value == 'On' or 'Active':  # режим
        key.SetState(1)
    else:
        key.SetState(0)
display.SubscribeStatus("Power", None, show)
"""
SUB = 'display.SubscribeStatus("Power", None, show)\n'


def fix(project, actions, **kwargs):
    issue = simulate(project, actions)["findings"][0]["issue"]
    return repair_run(project, dict(issue=issue, actions=actions, **kwargs))


class BenchReviewTests(unittest.TestCase):
    def test_exact_replay_after_transfer_and_manual_actions(self):
        target, donor = demo("primary"), demo("secondary")
        groups = proposals(target, donor, {})["groups"]
        ids = [r["id"] for g in groups for r in g["rows"] if r["kind"] == "logic"]
        copy, _ = align(target, donor, dict(selected=ids))
        snapshot = copy.files.copy()
        actions = [ECHO, dict(type="test"), dict(type="status", device="main.py:screen",
                   command="AudioMute", value="On"), advance(2)]
        fixed, report = fix(copy, actions)
        r = report["replay"]
        self.assertEqual(simulate(fixed, actions), r)
        self.assertEqual(r["time"], 62)
        self.assertTrue(r["echo"])
        self.assertFalse(r["findings"])
        self.assertEqual(next(x for x in r["signals"] if x["command"] == "Power")["updates"], 6)
        self.assertEqual(copy.files, snapshot)
        self.assertEqual(hardware(copy), hardware(fixed))
        json.dumps(report, allow_nan=False)

    def test_indicator_uses_observed_counterexample_only(self):
        p = sample(INDICATOR)
        self.assertIsNone(repair(p, {"issue": 0, "tested": True})[0])
        self.assertFalse(simulate(p, [status("On"), status("Active")])["findings"])
        actions = [status("On"), status("Off"), status("Active"), status("Off")]
        self.assertEqual(simulate(p, actions)["panel"][0]["value"], "1")
        fixed, report = fix(p, actions)
        self.assertEqual(report["indicator"], dict(before="1", after="0", count=2))
        self.assertIn("or value == 'Active':  # режим", fixed.files["main.py"].decode())
        self.assertEqual(report["replay"]["panel"][0]["value"], "0")
        self.assertFalse(report["replay"]["findings"])
        self.assertEqual(simulate(fixed, [status("Active")])["panel"][0]["value"], "1")

    def test_unsafe_condition_is_advisory(self):
        p = sample(INDICATOR.replace("key.SetState(0)", "display.Set('Power', 'Off')"))
        item = simulate(p, [status("Off")])["findings"][0]
        self.assertFalse(item["fix"])
        self.assertIn("value == 'Active'", item["advice"])
        with self.assertRaises(ProjectError):
            fix(p, [status("Off")])

    def test_repeated_subscription_is_triggered_only_by_its_status(self):
        p = sample("def show(command, value, qualifier):\n    key.SetState(value)\n" + SUB * 2)
        self.assertFalse(simulate(p, [status(1, "Volume")])["findings"])
        self.assertIsNone(repair(p, {"text": "спам"})[0])
        actions = [status(1), status(0)]
        result = simulate(p, actions)
        self.assertEqual(result["counts"]["subscription"], 4)
        self.assertEqual(result["findings"][0]["count"], 2)
        fixed, report = fix(p, actions)
        self.assertEqual(fixed.files["main.py"].count(b"SubscribeStatus"), 1)
        self.assertEqual(report["replay"]["counts"]["subscription"], 2)
        self.assertEqual(report["replay"]["panel"], result["panel"])

    def test_exact_site_same_line_and_other_defects_left_untouched(self):
        p = sample(DUP.replace('    display.Update("Power")\n    ', '    display.Update("Power"); ') + POLL)
        actions = [PRESS, advance(60)]
        items = simulate(p, actions)["findings"]
        self.assertEqual([x["rule"] for x in items], ["duplicate", "period"])
        fixed, report = fix(p, actions, text="все", edits={"main.py": "wrong"})
        self.assertIn(b'; pass', fixed.files["main.py"])
        self.assertEqual(report["replay"]["findings"][0]["count"], 120)
        self.assertEqual(report["replay"]["counts"]["request"], 121)

    def test_feedback_preserves_subscription_and_echo(self):
        p = sample("def show(command, value, qualifier):\n    display.Update('Power')\n    key.SetState(value)\n" + SUB)
        actions = [ECHO, status("On")]
        _, report = fix(p, actions)
        result = report["replay"]
        self.assertFalse(result["warnings"] or result["alerts"] or result["findings"])
        self.assertEqual(result["counts"]["subscription"], 1)
        self.assertEqual(result["panel"][0]["value"], "On")

    def test_untriggered_forged_and_partial_rejected(self):
        p = sample(POLL + DUP)
        timer = next(i["id"] for i in p.issues if i["rule"] == "period")
        for actions, index in [([], timer), ([PRESS], timer), ([advance(1)], timer),
                               ([advance(60)], False), ([advance(60)], 999), ([advance(1700)], timer)]:
            with self.subTest(actions=actions, index=index), self.assertRaises(ProjectError):
                repair_run(p, dict(actions=actions, issue=index, findings=[dict(fix=True)]))
        with self.assertRaisesRegex(ProjectError, "ни разу"):
            fix(p, [advance(2)], seconds=10)
        _, r = fix(p, [advance(2)], seconds=1)
        self.assertEqual(r["replay"]["counts"]["timer"], 2)

    def test_conflicts_separate_qualifiers_and_actions(self):
        p = sample("""@event(key, 'Pressed')
def show(button, state):
    display.Set("Power", "On", {"Input": 1})
    display.Set("Power", "Off", {"Input": 2})
    if state == 'Pressed':
        display.Set("Power", "Off", {"Input": 1})
""")
        items = simulate(p, [PRESS, PRESS])["findings"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["rule"], "conflict")
        self.assertEqual(items[0]["count"], 2)
        self.assertNotEqual(items[0]["origin"]["line"], items[0]["line"])
        self.assertFalse(items[0]["fix"])

    def test_reject_regression_and_changed_inputs(self):
        p = sample(DUP)
        for code in (DUP.replace("Update", "Unknown"), DUP.replace('Update("Power")', 'Set("Power","On")'),
                     DUP.replace("Update", "SetState"), DUP.replace('"Power"', '"Volume"')):
            with self.subTest(code=code), patch("studio.bench.repair", return_value=(sample(code), {})):
                with self.assertRaises(ProjectError):
                    fix(p, [dict(type="test")])

    def test_unchanged_or_newly_broken_replay_never_becomes_a_copy(self):
        p = sample(DUP)
        with patch("studio.bench.repair", return_value=(p, {})):
            with self.assertRaisesRegex(ProjectError, "повторилось"):
                fix(p, [PRESS])
        single = DUP.rsplit("    display.", 1)[0]
        for call, error in [("unknown()", "новые замечания"), ("key.SetState(1)", "индикация"),
                            ("display.Set('Power', 'Off')", "команды оборудования")]:
            with self.subTest(call=call), patch("studio.bench.repair", return_value=(sample(single + "    " + call), {})):
                with self.assertRaisesRegex(ProjectError, error):
                    fix(p, [PRESS])

    def test_non_polling_timer_and_unsafe_repetitions_are_advisory(self):
        p = sample(POLL + '    display.Set("Power", "On")\n' * 2)
        items = simulate(p, [advance(10)])["findings"]
        self.assertEqual(len(items), 2)
        self.assertTrue(all(not i["fix"] and i["advice"] for i in items))

    def test_early_evidence_survives_log_rotation(self):
        p = sample(DUP + POLL)
        result = simulate(p, [PRESS, advance(400)])
        self.assertEqual(len(result["log"]), 500)
        self.assertGreater(result["log"][0]["time"], 0)
        self.assertEqual(result["findings"][0]["time"], 0)
        self.assertEqual(result["findings"][1]["count"], 800)
