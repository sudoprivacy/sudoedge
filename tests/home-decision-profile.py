import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

script = Path(__file__).resolve().parents[1] / "scripts/install-home-decision.py"
spec = importlib.util.spec_from_file_location("home_setup", script)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class ProfileTest(unittest.TestCase):
    def test_worker_mounts_optional_scoring_modules(self):
        spec = importlib.util.spec_from_file_location("home_worker", script.with_name("home-decision-worker.py"))
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = {"fixture": folder, "inference": folder, "image": "test", "row_id": "test"}
            for enabled in (False, True):
                if enabled:
                    config.update(choice_readout=True, curtain_position=True, curtain_adapter=str(root / "trained"),
                                  scene_intent_adapter=str(root / "scene"))
                (root / "worker.json").write_text(json.dumps(config))
                with patch.object(worker, "__file__", str(root / "worker.py")), \
                     patch.object(worker.os, "getuid", return_value=1000, create=True), \
                     patch.object(worker.os, "getgid", return_value=1000, create=True), \
                     patch.object(worker.os, "execvp") as execute:
                    worker.main()
                executable, argv = execute.call_args.args
                self.assertEqual(executable, "docker")
                mount = f"type=bind,src={root / 'home_jev_choice_readout.py'},dst=/app/home_jev_choice_readout.py,readonly"
                self.assertEqual(mount in argv, enabled)
                self.assertEqual("--choice-readout" in argv, enabled)
                for name in ("home_room_curtain_position.py", "home_room_adapters.py", "home_registered_scene.py"):
                    self.assertEqual(f"type=bind,src={root / name},dst=/app/{name},readonly" in argv, enabled)
                self.assertEqual(f"type=bind,src={root / 'trained'},dst=/fixture/curtain-intent,readonly" in argv, enabled)
                self.assertEqual("--curtain-adapter" in argv, enabled)
                self.assertEqual("--scene-intent-adapter" in argv, enabled)
                self.assertEqual(f"type=bind,src={root / 'scene'},dst=/fixture/scene-intent,readonly" in argv, enabled)

    def test_room_history_profile_pins_modules_and_mounts_both_checkpoints(self):
        spec = importlib.util.spec_from_file_location("home_worker", script.with_name("home-decision-worker.py"))
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in setup.ROOM_HISTORY_MODULES:
                (root / (name + ".py")).write_bytes(name.encode())
            provider = root / "provider.py"
            provider.write_bytes(b'residential.room.observation.v4')
            package, files = setup.history_package(provider)
            self.assertNotIn("home_room_brightness.py", files)
            provider.write_bytes(b'residential.room.observation.v5')
            with self.assertRaises(FileNotFoundError):
                setup.history_package(provider)
            (root / "home_room_brightness.py").write_bytes(b"brightness module")
            modern, files = setup.history_package(provider)
            self.assertIn("home_room_brightness.py", files)
            self.assertNotEqual(package, modern)
            provider.write_bytes(b'residential.room.observation.v5 residential.room.lamp_goals.v1')
            with self.assertRaises(FileNotFoundError):
                setup.history_package(provider)
            (root / "home_lamp_property_goal.py").write_bytes(b"model lamp goals")
            goals, files = setup.history_package(provider)
            self.assertEqual(files["home_lamp_property_goal.py"], b"model lamp goals")
            self.assertNotEqual(modern, goals)
            provider.write_bytes(b'residential.room.observation.v4')
            package, files = setup.history_package(provider)
            self.assertIn("home_target_score.py", files)
            self.assertIn("home_room_selection_v3.py", files)
            self.assertEqual(package, setup.history_package(root / "provider.py")[0])
            (root / "home_target_score.py").write_bytes(b"different")
            self.assertNotEqual(package, setup.history_package(root / "provider.py")[0])
            values = {"provider_file": "provider.py", "fixture": ".", "inference": ".", "row_id": "row",
                      "image": "sha256:" + "1" * 64, "member_adapter": "members"}
            profile = root / "profile.json"
            profile.write_text(json.dumps(values))
            with self.assertRaises(SystemExit):
                setup.parse_options(["--profile", str(profile)])
            profile.write_text(json.dumps({**values, "curtain_adapter": "purpose"}))
            args = setup.parse_options(["--profile", str(profile)])
            self.assertEqual(args.member_adapter, root / "members")
            self.assertFalse(args.score_room_reads_together)
            self.assertFalse(args.defer_group_reference)
            profile.write_text(json.dumps({**values, "curtain_adapter": "purpose", "score_room_reads_together": True}))
            self.assertTrue(setup.parse_options(["--profile", str(profile)]).score_room_reads_together)
            profile.write_text(json.dumps({**values, "curtain_adapter": "purpose", "defer_group_reference": True}))
            self.assertTrue(setup.parse_options(["--profile", str(profile)]).defer_group_reference)
            config = {**values, "room_history_package": package, "score_room_reads_together": True, "defer_group_reference": True, "curtain_adapter": str(args.curtain_adapter),
                      "member_adapter": str(args.member_adapter)}
            (root / "worker.json").write_text(json.dumps(config))
            with patch.object(worker, "__file__", str(root / "worker.py")), \
                 patch.object(worker.os, "getuid", return_value=1000, create=True), \
                 patch.object(worker.os, "getgid", return_value=1000, create=True), \
                 patch.object(worker.os, "execvp") as execute:
                worker.main()
            argv = execute.call_args.args[1]
            self.assertIn(f"type=bind,src={root / package},dst=/opt/room-v4,readonly", argv)
            self.assertIn(f"type=bind,src={args.member_adapter},dst=/fixture/lamp-members,readonly", argv)
            self.assertIn("PYTHONPATH=/opt/room-v4:/fixture/scripts", argv)
            self.assertIn("--retain-room-v3", argv)
            self.assertIn("--score-room-reads-together", argv)
            self.assertIn("--batch-group-direction", argv)
            self.assertIn("--defer-lamp-reference", argv)
            self.assertIn("--relation-members", argv)
            self.assertEqual(argv[argv.index("--purpose-adapter") + 1], "/fixture/curtain-intent")
            self.assertEqual(argv[argv.index("--member-adapter") + 1], "/fixture/lamp-members")

    def test_profile_relative_paths_and_explicit_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / "home.json"
            values = {
                "provider_file": "code/provider.py",
                "fixture": "fixtures",
                "inference": "runtime",
                "row_id": "sample",
                "image": "sha256:" + "a" * 64,
            }
            profile.write_text(json.dumps(values))
            parsed = setup.parse_options(["--profile", str(profile), "--check"])
            self.assertEqual(
                parsed.provider_file, profile.parent / values["provider_file"]
            )
            self.assertTrue(parsed.check)
            options = [
                part
                for key, val in values.items()
                for part in ("--" + key.replace("_", "-"), val)
            ]
            self.assertEqual(setup.parse_options(options).image, parsed.image)
            self.assertFalse(parsed.prefill_graph)
            self.assertTrue(setup.parse_options(options + ["--prefill-graph"]).prefill_graph)
            profile.write_text(json.dumps({**values, "prefill_graph": True}))
            self.assertTrue(setup.parse_options(["--profile", str(profile)]).prefill_graph)
            profile.write_text(json.dumps({**values, "prefill_graph": "yes"}))
            with self.assertRaises(SystemExit):
                setup.parse_options(["--profile", str(profile)])
            for invalid in (True, "true"):
                profile.write_text(json.dumps({**values, "defer_group_reference": invalid}))
                with self.assertRaises(SystemExit):
                    setup.parse_options(["--profile", str(profile)])
                profile.write_text(json.dumps({**values, "score_room_reads_together": invalid}))
                with self.assertRaises(SystemExit):
                    setup.parse_options(["--profile", str(profile)])
            self.assertFalse(parsed.expand_nf4)
            self.assertFalse(parsed.last_token_readout)
            self.assertIsNone(parsed.curtain_adapter)
            self.assertIsNone(parsed.scene_intent_adapter)
            profile.write_text(json.dumps({**values, "scene_intent_adapter": "scene-weights"}))
            self.assertEqual(setup.parse_options(["--profile", str(profile)]).scene_intent_adapter,
                             profile.parent / "scene-weights")
            profile.write_text(json.dumps({**values, "curtain_adapter": "curtain-weights"}))
            self.assertEqual(setup.parse_options(["--profile", str(profile)]).curtain_adapter,
                             profile.parent / "curtain-weights")
            for bad in (True, "", 9):
                profile.write_text(json.dumps({**values, "curtain_adapter": bad}))
                with self.assertRaises(SystemExit):
                    setup.parse_options(["--profile", str(profile)])
            self.assertFalse(parsed.choice_readout)
            self.assertTrue(setup.parse_options(options + ["--choice-readout"]).choice_readout)
            profile.write_text(json.dumps({**values, "choice_readout": True}))
            self.assertTrue(setup.parse_options(["--profile", str(profile)]).choice_readout)
            profile.write_text(json.dumps({**values, "choice_readout": "false"}))
            with self.assertRaises(SystemExit):
                setup.parse_options(["--profile", str(profile)])
            self.assertTrue(setup.parse_options(options + ["--last-token-readout"]).last_token_readout)
            profile.write_text(json.dumps({**values, "last_token_readout": True}))
            self.assertTrue(setup.parse_options(["--profile", str(profile)]).last_token_readout)
            profile.write_text(json.dumps({**values, "last_token_readout": "false"}))
            with self.assertRaises(SystemExit):
                setup.parse_options(["--profile", str(profile)])
            self.assertTrue(setup.parse_options(options + ["--expand-nf4"]).expand_nf4)
            profile.write_text(json.dumps({**values, "expand_nf4": True}))
            self.assertTrue(setup.parse_options(["--profile", str(profile)]).expand_nf4)
            profile.write_text(json.dumps({**values, "expand_nf4": "true"}))
            with self.assertRaises(SystemExit):
                setup.parse_options(["--profile", str(profile)])
            self.assertEqual(setup.parse_options(options + ["--idle-seconds", "0"]).idle_seconds, 0)
            profile.write_text(json.dumps({**values, "idle_seconds": 0}))
            self.assertEqual(setup.parse_options(["--profile", str(profile)]).idle_seconds, 0)
            for bad in (-1, True, "0"):
                profile.write_text(json.dumps({**values, "idle_seconds": bad}))
                with self.assertRaises(SystemExit):
                    setup.parse_options(["--profile", str(profile)])
            with self.assertRaises(SystemExit):
                setup.parse_options(
                    ["--profile", str(profile), "--image", values["image"]]
                )
            values["image"] = "sha256:" + "z" * 64
            profile.write_text(json.dumps(values))
            with self.assertRaises(SystemExit):
                setup.parse_options(["--profile", str(profile)])


if __name__ == "__main__":
    unittest.main()
