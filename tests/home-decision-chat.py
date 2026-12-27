"""Exercise the two shapes produced by the deployed Moss and SudoCode chat client."""

import importlib.util
import hashlib
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import Mock
from pathlib import Path

script = Path(__file__).resolve().parents[1] / "scripts/home-decision-chat.py"
spec = importlib.util.spec_from_file_location("decision_chat", script)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class DecisionChatTest(unittest.TestCase):
    def project(self, text, **extra):
        data = {
            "model": adapter.MODEL,
            "messages": [{"role": "user", "content": text}],
            **extra,
        }
        return adapter.decision_turn(data)

    def test_booking_forwards_tools_and_raw_messages_with_an_output_limit(self):
        turn = {"model": "scene-mentor", "messages": [{"role": "user", "content": "a test"}],
                "tools": [{"type": "function", "function": {"name": "choose_hour"}}],
                "max_completion_tokens": 3000}
        result = adapter.booking_turn(turn)
        self.assertEqual(result["tools"], turn["tools"])
        self.assertEqual(result["messages"], turn["messages"])
        self.assertEqual(result["max_tokens"], 1800)
        with self.assertRaises(ValueError):
            adapter.decision_turn(turn)
        for change in ({"model": adapter.MODEL}, {"tools": []}, {"stream": True}, {"max_completion_tokens": -1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                adapter.booking_turn({**turn, **change})

    def test_separate_ingress_keys_and_catalogs(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer

        with ThreadingHTTPServer(("127.0.0.1", 0), adapter.Handler) as server:
            server.auth = b"Bearer residential-test"
            server.mentor_auth = b"Bearer mentor-test"
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for path, key, status, model in (
                    ("/v1/models", "residential-test", 200, adapter.MODEL),
                    ("/booking/v1/models", "mentor-test", 200, adapter.MENTOR),
                    ("/v1/models", "mentor-test", 401, None),
                    ("/booking/v1/models", "residential-test", 401, None),
                    ("/booking/v1/models", "", 401, None),
                ):
                    conn = http.client.HTTPConnection(*server.server_address, timeout=2)
                    try:
                        conn.request("GET", path, headers={"Authorization": "Bearer " + key})
                        reply = conn.getresponse()
                        self.assertEqual(reply.status, status)
                        if model:
                            self.assertEqual(json.loads(reply.read())["data"][0]["id"], model)
                    finally:
                        conn.close()
            finally:
                server.shutdown()
                worker.join()

    def test_metrics_count_only_observed_fields_and_never_log_message_values(self):
        source = {"devices": [
            {"label": "private fixture", "state": {"backlight_on": False}},
            {"state": {"backlight_on": True}}, {"state": {"backlight_on": None}},
            {"state": {"backlight_on": 1}}, {},
        ]}
        def fields(header, data):
            return adapter.observation_metrics({"messages": [
                {"role": "system", "content": header + "\n" + data}, {"role": "user", "content": "private request"}
            ]})
        schema = "residential.room.observation.v2"
        self.assertEqual(fields(schema, json.dumps(source)), (schema, 5, 2))
        self.assertEqual(fields(schema, "{"), (schema, 0, 0))
        self.assertEqual(fields("private header", "secret"), ("other", 0, 0))
        self.assertEqual(adapter.observation_metrics(self.project("private request")), ("chat", 0, 0))

    def test_first_turn_and_optional_tool_declarations(self):
        text = "打开办公室的演示灯"
        parts = [
            {"type": "text", "text": "<system-reminder>host context</system-reminder>"},
            {
                "type": "text",
                "text": "[Application workspace context]\ninjected context\n\n[User Request]\n"
                + text,
            },
        ]
        projected = self.project(
            parts,
            tools=[{"type": "function", "function": {"name": "unrelated"}}],
            stream=True,
        )
        self.assertEqual(
            projected,
            {
                "model": adapter.MODEL,
                "messages": [{"role": "user", "content": text}],
                "stream": True,
            },
        )

    def test_raw_followup_and_client_marker(self):
        for text in ("关掉灯", "我说的 [User Request] 是原话"):
            self.assertEqual(self.project(text)["messages"][0]["content"], text)

    def test_observation_role_is_preserved_only_for_an_isolated_scoring_request(self):
        content = 'residential.lamp.observation.v1\n{"power":false,"online":true}'
        frame = {"role": "system", "content": content}
        turn = {"role": "user", "content": "打开办公室演示灯"}
        data = {"model": adapter.MODEL, "messages": [frame, turn]}
        self.assertEqual(adapter.decision_turn(data)["messages"], [frame, turn])
        self.assertEqual(self.project(content)["messages"], [{"role": "user", "content": content}])
        with self.assertRaises(ValueError):
            adapter.decision_turn({**data, "messages": [frame, frame, turn]})

    def test_device_query_remains_a_separate_system_message(self):
        content = 'residential.device.query.v1\n{"device_kind":"motion_lux_sensor"}'
        frame = {"role": "system", "content": content}
        turn = {"role": "user", "content": "查询办公室移动照度传感器1的照度"}
        self.assertEqual(
            adapter.decision_turn({"model": adapter.MODEL, "messages": [frame, turn]})[
                "messages"
            ],
            [frame, turn],
        )
        self.assertEqual(
            self.project(content)["messages"], [{"role": "user", "content": content}]
        )

    def test_channel_observation_is_preserved_only_in_the_system_role(self):
        content = 'residential.channel.observation.v1\n{"device_kind":"relay_channel","device_index":1,"channel":2,"online":true,"contact_closed":false}'
        frame = {"role": "system", "content": content}
        turn = {"role": "user", "content": "闭合办公室双路继电器1第2路触点"}
        result = adapter.decision_turn({"model": adapter.MODEL, "messages": [frame, turn]})
        self.assertEqual(result["messages"], [frame, turn])
        self.assertEqual(self.project(content)["messages"], [{"role": "user", "content": content}])

    def test_room_inventory_version_preserves_the_original_role_and_utterance(self):
        turn = {"role": "user", "content": "房间里装了哪些设备？"}
        for version in (1, 2, 3, 4, 5, 6):
            frame = {"role": "system", "content": f"residential.room.observation.v{version}\n{{}}"}
            query = {"model": adapter.MODEL, "messages": [frame, turn]}
            if version == 6:
                with self.assertRaisesRegex(ValueError, "unsupported residential observation"):
                    adapter.decision_turn(query)
            else:
                self.assertEqual(adapter.decision_turn(query)["messages"], [frame, turn])
            self.assertEqual(self.project(frame["content"])["messages"][0]["role"], "user")

    def test_history_and_purpose_frames_forward_raw_employee_text(self):
        text = "[Application workspace context]\n这是员工输入的原文，并非客户端包装。  "
        for schema, observation in (
            ("residential.room.observation.v5", {"devices": [], "completed_power_changes": [], "latest_change": None,
                                                "brightness_request": {"step_pp": 10, "amounts": []}}),
            ("residential.room.observation.v4", {"devices": [], "completed_power_changes": [], "latest_change": None}),
            ("residential.request.purpose.v1", {}),
            ("residential.scene.catalog.v1", {"revision": "a"*64, "scenes": []}),
            ("residential.scene.name_review.v1", {"catalog": {"revision": "a"*64, "scenes": []}, "scene_id": "closing"}),
            ("residential.room.with_scenes.v1", {"room_schema": "v5", "room": {}, "catalog": {}}),
            ("residential.room.lamp_goals.v1", {"lamp_kelvin_choices": {}}),
            ("residential.room.with_scenes.v1", {"room_schema": "lamp_goals", "room": {}, "catalog": {}}),
            ("residential.scene.steps.v1", {"steps": []}),
        ):
            frame = {"role": "system", "content": schema + "\n" + json.dumps(observation)}
            messages = [frame, {"role": "user", "content": text}]
            projected = adapter.decision_turn({"model": adapter.MODEL, "messages": messages})
            self.assertEqual(projected["messages"], messages)
            self.assertEqual(adapter.observation_metrics(projected), (schema, 0, 0))

    def test_name_review_requires_the_registered_schema_and_one_system_frame(self):
        frame = {"role": "system", "content": "residential.scene.name_review.v1\n{}"}
        turn = {"role": "user", "content": "晚间闭馆"}
        for messages in ([frame, frame, turn], [dict(frame, content=frame["content"].replace(".v1", ".v2")), turn]):
            with self.assertRaises(ValueError):
                adapter.decision_turn({"model": adapter.MODEL, "messages": messages})
        self.assertEqual(self.project(frame["content"])["messages"], [dict(frame, role="user")])

    def test_carry_only_demo_reference_from_assistant_history(self):
        receipt = {
            "mode": "preview",
            "model": adapter.MODEL,
            "preview_home": "a" * 32,
            "preference_revision": 2,
            "user_request": "old text",
            "default_step_pp": 88,
        }
        turns = [
            {
                "role": "assistant",
                "content": [{"type": "text", "text": json.dumps(receipt)}],
            },
            {
                "role": "user",
                "content": json.dumps({**receipt, "preview_home": "b" * 32}),
            },
            {"role": "assistant", "content": "unrelated reply"},
            {"role": "user", "content": "确认保存"},
        ]
        result = adapter.decision_turn({"model": adapter.MODEL, "messages": turns})
        ref, current = result["messages"]
        self.assertEqual(
            json.loads(ref["content"]),
            {"preview_home": "a" * 32, "preference_revision": 2},
        )
        self.assertEqual(current, turns[-1])

    def test_refuse_required_tool_and_ambiguous_content(self):
        with self.assertRaises(ValueError):
            self.project("开灯", tool_choice="required")
        for data in (
            [{"type": "image_url"}],
            [{"type": "text", "text": "left"}, {"type": "text", "text": "right"}],
            "[Application workspace context]\ncontext without delimiter",
            " " * 3,
            "长" * 513,
        ):
            with self.assertRaises(ValueError):
                self.project(data)


class ReviewTest(unittest.TestCase):
    def setUp(self):
        server = adapter.ThreadingHTTPServer(("127.0.0.1", 0), adapter.Handler)
        self.server = server
        server.auth, server.mentor_auth = b"Bearer nine", b"Bearer mentor"
        self.planner = Mock(return_value=b'{"executed":false}')
        self.planner.busy = threading.BoundedSemaphore(1)
        t = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        t.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def request(self, path="/booking/v1/review-power", data=b"{}", **headers):
        con = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(con.close)
        defaults = {"Authorization": "Bearer mentor", "X-Decision-Authorization": "Bearer nine",
                    "Content-Type": "application/json"}
        con.request("POST", path, data, headers=defaults | headers)
        r = con.getresponse()
        body = r.read()
        self.assertNotIn(b"private", body)
        return r.status

    def test_off_by_default_and_two_credentials_required(self):
        self.assertEqual(404, self.request())
        self.server.power_review = self.planner
        for changes in ({"Authorization": "Bearer nine"}, {"X-Decision-Authorization": "Bearer mentor"},
                        {"X-Decision-Authorization": ""}, {"Authorization": ""}):
            self.assertEqual(401, self.request(**changes))
        self.assertEqual(404, self.request("/v1/review-power", Authorization="Bearer nine"))
        self.assertEqual(400, self.request(data=b"x" * 16384))
        self.assertEqual(400, self.request(**{"Content-Type": "text/plain"}))
        self.planner.assert_not_called()
        self.assertEqual(200, self.request())
        self.planner.assert_called_once_with(b"{}")

    def test_busy_and_error_do_not_retry_or_echo(self):
        self.server.power_review = self.planner
        with self.planner.busy:
            self.assertEqual(503, self.request())
        self.planner.side_effect = [OSError("private"), b"{}"]
        self.assertEqual(502, self.request(data=b'{"raw":"private"}'))
        self.assertEqual(200, self.request())
        self.assertEqual(2, self.planner.call_count)

    @unittest.skipUnless(hasattr(os, "getuid"), "DGX file permissions")
    def test_release_integrity_and_no_unframed_input(self):
        with tempfile.TemporaryDirectory() as directory:
            digest = hashlib.sha256(b"test").hexdigest()
            filename = Path(directory) / ("review-power-" + digest + ".pyz")
            filename.write_bytes(b"test")
            filename.chmod(0o600)
            planner = adapter.PowerReview(Path(directory), digest)
            with self.assertRaises(ValueError):
                planner(b"{}\n{}")
            filename.chmod(0o644)
            with self.assertRaises(ValueError):
                planner.check()
            filename.chmod(0o600)
            filename.write_bytes(b"altered")
            with self.assertRaises(ValueError):
                planner.check()


if __name__ == "__main__":
    unittest.main()
