"""Exercise the two shapes produced by the deployed Moss and SudoCode chat client."""

import importlib.util
import unittest
from pathlib import Path

script = Path(__file__).resolve().parents[1] / "scripts/home-decision-chat.py"
spec = importlib.util.spec_from_file_location("decision_chat", script)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class DecisionChatTest(unittest.TestCase):
    def project(self, text, **extra):
        data = {"model": adapter.MODEL, "messages": [{"role": "user", "content": text}], **extra}
        return adapter.decision_turn(data)

    def test_first_turn_and_optional_tool_declarations(self):
        text = "打开办公室的演示灯"
        parts = [
            {"type": "text", "text": "<system-reminder>host context</system-reminder>"},
            {
                "type": "text",
                "text": "[Application workspace context]\ninjected context\n\n[User Request]\n" + text,
            },
        ]
        projected = self.project(
            parts, tools=[{"type": "function", "function": {"name": "unrelated"}}], stream=True
        )
        self.assertEqual(
            projected,
            {"model": adapter.MODEL, "messages": [{"role": "user", "content": text}], "stream": True},
        )

    def test_raw_followup_and_client_marker(self):
        for text in ("关掉灯", "我说的 [User Request] 是原话"):
            self.assertEqual(self.project(text)["messages"][0]["content"], text)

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


if __name__ == "__main__":
    unittest.main()
