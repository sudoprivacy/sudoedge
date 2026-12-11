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
                    config.update(choice_readout=True, curtain_position=True, curtain_adapter=str(root / "trained"))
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
                for name in ("home_room_curtain_position.py", "home_room_adapters.py"):
                    self.assertEqual(f"type=bind,src={root / name},dst=/app/{name},readonly" in argv, enabled)
                self.assertEqual(f"type=bind,src={root / 'trained'},dst=/fixture/curtain-intent,readonly" in argv, enabled)
                self.assertEqual("--curtain-adapter" in argv, enabled)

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
            self.assertFalse(parsed.expand_nf4)
            self.assertFalse(parsed.last_token_readout)
            self.assertIsNone(parsed.curtain_adapter)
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
