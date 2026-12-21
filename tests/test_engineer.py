import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from studio import ai_models as ai
from studio.bench import simulate
from studio.changes import hardware
from studio.engineer import analyze, improve, model_script
from studio.project import ProjectError
from tests.test_bench import PRESS, advance, demo, sample, status
from tests.test_bench_review import DUP, INDICATOR, POLL


class EngineerTests(unittest.TestCase):
    def test_analysis_explains_module_path_and_button_number(self):
        p = demo("primary")
        with patch("studio.ai_models.request", side_effect=AssertionError):
            r = analyze(p, dict(question="Проверь кнопку №1 за 2 минуты"))
        self.assertIn("room_modes.py:5", r["answer"])
        self.assertIn("main.py:17", r["answer"])
        self.assertEqual(r["metrics"]["button"], 1)
        self.assertEqual(r["metrics"]["timer"], 240)
        self.assertEqual(r["run"]["panel"][0]["value"], "Встреча")
        self.assertTrue(any(x["target"] == "room_modes.py" for x in r["links"]))
        with self.assertRaises(ProjectError):
            analyze(p, dict(question="кнопка 98"))

    def test_manual_sequence_overrides_automatic_scenario(self):
        p = sample(INDICATOR)
        actions = [status("Off"), advance(0.1)]
        r = analyze(p, dict(question="таймер за 2 минуты", actions=actions))
        self.assertEqual(r["run"], simulate(p, actions))
        self.assertEqual(r["metrics"]["findings"], 1)
        self.assertIn("Off", r["steps"][0])

    def test_repairs_reindex_issues_and_replay_every_round(self):
        p = sample(DUP + POLL + INDICATOR)
        original = p.files.copy()
        actions = [PRESS, status("Off"), advance(60)]
        items = simulate(p, actions)["findings"]
        self.assertEqual(len(items), 3)
        ids = [f["issue"] for f in items]
        copy, report = improve(p, dict(actions=actions, selected=ids, seconds=10, edits={"main.py": "wrong"}))
        self.assertEqual([x["after"]["findings"] for x in report["rounds"]], [2, 1, 0])
        self.assertEqual(report["replay"], simulate(copy, actions))
        self.assertEqual(hardware(p), hardware(copy))
        self.assertEqual(original, p.files)
        self.assertEqual(len(report["files"]), 1)
        self.assertIn("or value == 'Active'", report["files"][0]["diff"])
        self.assertIn("+@Timer(10)", report["files"][0]["diff"])
        self.assertIn("+    pass", report["files"][0]["diff"])
        self.assertEqual(report["after"]["request"], 7)
        self.assertEqual(report["rounds"][1]["indicator"]["after"], "0")
        json.dumps(report, allow_nan=False)

    def test_partial_stop_retains_last_verified_copy(self):
        p = sample(DUP + POLL)
        actions = [PRESS, advance(2)]
        ids = [x["issue"] for x in simulate(p, actions)["findings"]]
        copy, report = improve(p, dict(actions=actions, selected=ids, seconds=60))
        self.assertEqual(len(report["rounds"]), 1)
        self.assertIn("ни разу", report["stop"])
        self.assertIn(POLL.encode(), copy.files["main.py"])
        self.assertEqual(report["after"]["findings"], 1)
        with self.assertRaises(ProjectError):
            improve(p, dict(actions=actions, selected=[ids[1]], seconds=60))

    def test_no_consent_to_dormant_duplicate_or_forged_ids(self):
        p = sample(DUP + POLL)
        for ids in ([], [False], [888], [0, 0], [1], "all"):
            with self.subTest(ids=ids), self.assertRaises(ProjectError):
                improve(p, dict(actions=[PRESS], selected=ids))
        _, report = improve(p, dict(actions=[PRESS, advance(60)], selected=[0]))
        self.assertEqual(report["after"]["findings"], 1)

    def test_bounded_rounds(self):
        body = "".join(f'    display.Update("S{i}")\n' * 2 for i in range(10))
        p = sample("@event(key,'Pressed')\ndef go(button, state):\n" + body)
        _, r = improve(p, dict(actions=[PRESS], selected=list(range(10))))
        self.assertEqual(len(r["rounds"]), 8)
        self.assertEqual(r["after"]["findings"], 2)
        self.assertIn("предел", r["stop"])

    def test_actions_strictly_from_catalog(self):
        catalog = simulate(sample(DUP), [])
        for steps in ([], [dict(type="exec")], [dict(type="button", index=-1)],
                      [dict(type="button", index=True)], [dict(type="button", index=0, code="print(1)")],
                      [dict(type="advance", seconds=0)], [dict(type="advance", seconds=float("nan"))],
                      [dict(type="status", index=0, value={})], [dict(type="status", index=0, value="x", device="bad")],
                      [dict(type="echo", enabled="true")], [advance(1)] * 25):
            with self.subTest(steps=steps), self.assertRaises(ProjectError):
                model_script(steps, catalog)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.p = demo("primary")
        self.data = dict(id="demo", provider="openai", model="gpt-test", question="Проверь проект")
        self.r = analyze(self.p, self.data)
        ai.GRANTS.clear()

    def ticket(self, data=None):
        data = data or self.data
        return ai.consult(self.p, data, self.r)["preview"]["ticket"]

    def test_preview_requires_one_time_permission_and_exact_body(self):
        with patch.object(ai, "request") as send:
            preview = ai.consult(self.p, self.data, self.r)["preview"]
            send.assert_not_called()
            self.assertNotIn("192.0.2.10", preview["body"])
            self.assertNotIn("fragment", preview["body"])
            self.assertNotIn("history", preview["body"])
            self.assertFalse(json.loads(preview["body"])["store"])
            answer = dict(answer="Проверьте таймер.", issues=[0, 999, False], steps=[
                dict(type="button", index=0), dict(type="status", index=0, value="Off"), advance(10)])
            send.return_value = {"choices": [{"message": {"content": json.dumps(answer)}}]}
            approved = dict(self.data, approve=True, ticket=preview["ticket"])
            result = ai.consult(self.p, approved, self.r)
            self.assertEqual(result["recommended"], [0])
            self.assertEqual(result["scenario"]["metrics"]["timer"], 20)
            self.assertEqual(result["scenario"]["metrics"]["button"], 1)
            with self.assertRaises(ProjectError):
                ai.consult(self.p, approved, self.r)
            send.assert_called_once_with("openai", "/v1/chat/completions", preview["body"])

    def test_changed_question_provider_project_history_source_or_expired(self):
        with patch.object(ai, "request") as send:
            for delta in [dict(model="other"), dict(id="other"), dict(provider="ollama"), dict(history=["text"]),
                          dict(source="main.py"), dict(question="Другое"), dict(ticket="")]:
                approved = dict(self.data, approve=True, ticket=self.ticket())
                approved.update(delta)
                with self.subTest(delta=delta), self.assertRaises(ProjectError):
                    ai.consult(self.p, approved, self.r)
            ticket = self.ticket()
            with patch.object(ai.time, "monotonic", return_value=10**14), self.assertRaises(ProjectError):
                ai.consult(self.p, dict(self.data, approve=True, ticket=ticket), self.r)
            send.assert_not_called()

    def test_redact_and_minimize_code(self):
        p = sample("API_KEY = 'do-not-share'\n" + "pass\n"*100 + "END = 1")
        data = dict(self.data, source="main.py", history=["old"]*6)
        raw = ai.payload(p, data, analyze(p, data))
        content = json.loads(json.loads(raw)["messages"][1]["content"])
        self.assertNotIn("do-not-share", raw)
        self.assertNotIn("192.0.2.7", raw)
        self.assertNotIn("END = 1", raw)
        self.assertEqual(len(content["history"]), 4)
        self.assertEqual(len(content["fragment"]["code"].splitlines()), 80)

    def test_invalid_actions_or_plain_text_cannot_edit(self):
        with patch.object(ai, "request") as send:
            for content in ['{"answer":"ok","steps":[{"type":"exec"}],"edits":["bad"]}', "<b>hello</b>"]:
                send.return_value = dict(choices=[dict(message=dict(content=content))])
                result = ai.consult(self.p, dict(self.data, approve=True, ticket=self.ticket()), self.r)
                self.assertNotIn("scenario", result)
                self.assertNotIn("edits", result)
                self.assertTrue(result.get("rejected") or result["answer"] == content)

    def test_no_auth_on_local_endpoint_and_no_redirects(self):
        log = []
        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                log.append((self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"models":[{"name":"test:1"},{"name":"test:cloud"},{"name":"proxy","remote_host":"cloud"}]}')

            def do_POST(self):
                log.append((self.path, self.headers.get("Authorization")))
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200 if self.path != "/redirect" else 302)
                self.send_header("Location", "/api/tags")
                self.end_headers()
                if self.path == "/api/show":
                    self.wfile.write(b'{"model_info":{"local":true}}')
                else:
                    self.wfile.write(b'{"message":{"content":"ok"}}')

        with HTTPServer(("127.0.0.1", 0), Stub) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.object(ai, "LOCAL", f"127.0.0.1:{server.server_port}"), patch.object(ai, "key", side_effect=AssertionError):
                    params = dict(self.data, provider="ollama", model="test:1")
                    self.assertEqual(ai.models("ollama"), ["test:1"])
                    approval = dict(params, approve=True, ticket=self.ticket(params))
                    self.assertEqual(ai.consult(self.p, approval, self.r)["answer"], "ok")
                    with self.assertRaises(ProjectError):
                        ai.request("ollama", "/redirect", "{}")
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(log, [(p, None) for p in ("/api/tags", "/api/tags", "/api/show", "/api/chat", "/redirect")])

    def test_ollama_reject_remote_model_before_chat(self):
        params = dict(self.data, provider="ollama", model="alias")
        with patch.object(ai, "request", side_effect=[dict(models=[dict(name="alias")]),
                                                     dict(remote_model="remote", model_info={"type": "x"})]) as send:
            with self.assertRaises(ProjectError):
                ai.consult(self.p, dict(params, approve=True, ticket=self.ticket(params)), self.r)
            self.assertEqual(send.call_count, 2)

    def test_cloud_auth_is_server_only_and_errors_are_generic(self):
        fake = "not-a-real-credential"
        with patch.dict(os.environ, {"OPENAI_API_KEY": fake}), patch.object(ai.http.client, "HTTPSConnection") as connector:
            response = connector.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"data":[{"id":"gpt-test"},{"id":"gpt-test-audio"}]}'
            self.assertEqual(ai.models("openai"), ["gpt-test"])
            connector.assert_called_once_with("api.openai.com", timeout=12)
            self.assertEqual(connector.return_value.request.call_args.args[-1]["Authorization"], "Bearer " + fake)
            preview = ai.consult(self.p, self.data, self.r)["preview"]
            self.assertNotIn(fake, preview["body"])
            response.status = 401
            with self.assertRaises(ProjectError) as error:
                ai.consult(self.p, dict(self.data, approve=True, ticket=preview["ticket"]), self.r)
            self.assertNotIn(fake, str(error.exception))

    def test_missing_key_and_unknown_hosts_are_blocked(self):
        with patch.object(ai, "key", return_value=""), patch.object(ai.http.client, "HTTPSConnection") as call:
            for service in ("openai", "https://example.org", "rules"):
                with self.assertRaises(ProjectError):
                    ai.models(service)
            call.assert_not_called()
