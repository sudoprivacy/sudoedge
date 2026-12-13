"""Install the opt-in home decision preview on a provisioned SudoEdge Spark."""

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path


ROOM_HISTORY_MODULES = (
    "home_lamp_relation", "home_power_reference", "home_power_speech", "home_recovery_review",
    "home_room_contact", "home_room_kelvin", "home_room_request_purpose", "home_room_selection_v3",
    "home_room_write_intent", "home_target_score",
)


def history_package(provider):
    files = {name + ".py": provider.with_name(name + ".py").read_bytes() for name in ROOM_HISTORY_MODULES}
    source = provider.read_bytes()
    if b"residential.room.observation.v5" in source:
        brightness = provider.with_name("home_room_brightness.py")
        files[brightness.name] = brightness.read_bytes()
    if b"residential.room.lamp_goals.v1" in source:
        lamp_goals = provider.with_name("home_lamp_property_goal.py")
        files[lamp_goals.name] = lamp_goals.read_bytes()
    hashes = [(name, hashlib.sha256(data).hexdigest()) for name, data in sorted(files.items())]
    return "room-v4-" + hashlib.sha256(json.dumps(hashes).encode()).hexdigest(), files


def write_changed(path, data):
    if path.exists() and path.read_bytes() == data:
        return False
    fd, name = tempfile.mkstemp(dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return True


def parse_options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("provider-file", "fixture", "inference"):
        parser.add_argument("--" + key, type=Path)
    parser.add_argument("--curtain-adapter", type=Path, help="Checkpoint for resolving curtain targets and intent")
    parser.add_argument("--scene-intent-adapter", type=Path, help="Checkpoint for routing a registered scene request")
    parser.add_argument("--member-adapter", type=Path, help="Checkpoint for history-aware room and lamp-group scoring")
    parser.add_argument("--row-id")
    parser.add_argument("--image")
    parser.add_argument("--idle-seconds", type=int, help="Zero preloads the checkpoint and keeps it resident")
    parser.add_argument("--expand-nf4", action="store_true", help="Expand frozen NF4 weights in GPU memory at startup")
    parser.add_argument("--last-token-readout", action="store_true", help="Project just the readout token for JEV scoring")
    parser.add_argument("--choice-readout", action="store_true", help="Project the active JEV choice vocabulary")
    parser.add_argument("--defer-group-reference", action="store_true",
                        help="Batch group class and direction, then resolve explicit lamp references on demand")
    parser.add_argument("--score-room-reads-together", action="store_true",
                        help="Resolve a V4 room read using the selected inventory target")
    parser.add_argument("--prefill-graph", action="store_true", help="Use the opt-in Qwen3.5 prefill CUDA graph")
    parser.add_argument(
        "--profile",
        type=Path,
        help="Local JSON asset manifest (paths relative to this file)",
    )
    parser.add_argument(
        "--check", action="store_true", help="Validate assets without installing"
    )
    args = parser.parse_args(argv)
    keys = ("provider_file", "fixture", "inference", "row_id", "image")
    explicit = [getattr(args, k) is not None for k in keys]
    if args.profile and (any(explicit) or args.idle_seconds is not None or args.expand_nf4
                         or args.last_token_readout or args.prefill_graph or args.choice_readout or args.curtain_adapter or args.member_adapter
                         or args.score_room_reads_together or args.defer_group_reference or args.scene_intent_adapter):
        parser.error("choose a profile or explicit asset options")
    if not any(explicit):
        profile = (
            args.profile or Path.home() / ".config/sudoedge/home-decision.json"
        ).expanduser()
        if not profile.is_file():
            parser.error(
                "supply --profile or stage ~/.config/sudoedge/home-decision.json"
            )
        config = json.loads(profile.read_bytes())
        if (
            not isinstance(config, dict)
            or not set(keys) <= set(config) <= set(keys) | {
                "idle_seconds", "expand_nf4", "last_token_readout", "prefill_graph", "choice_readout", "curtain_adapter", "member_adapter",
                "score_room_reads_together", "defer_group_reference", "scene_intent_adapter"}
            or not all(isinstance(config[k], str) and config[k].strip() for k in keys)
            or type(config.get("expand_nf4", False)) is not bool
            or type(config.get("last_token_readout", False)) is not bool
            or type(config.get("prefill_graph", False)) is not bool
            or type(config.get("choice_readout", False)) is not bool
            or type(config.get("score_room_reads_together", False)) is not bool
            or type(config.get("defer_group_reference", False)) is not bool
            or any(k in config and not (isinstance(config[k], str) and config[k].strip())
                   for k in ("curtain_adapter", "member_adapter", "scene_intent_adapter"))
        ):
            parser.error("invalid home-decision profile fields")
        args.idle_seconds = config.get("idle_seconds", args.idle_seconds)
        args.expand_nf4 = config.get("expand_nf4", args.expand_nf4)
        args.last_token_readout = config.get("last_token_readout", args.last_token_readout)
        args.prefill_graph = config.get("prefill_graph", args.prefill_graph)
        args.choice_readout = config.get("choice_readout", args.choice_readout)
        args.score_room_reads_together = config.get("score_room_reads_together", False)
        args.defer_group_reference = config.get("defer_group_reference", False)
        for k in ("curtain_adapter", "member_adapter", "scene_intent_adapter"):
            if k in config:
                setattr(args, k, profile.parent / Path(config[k]).expanduser())
        for k in keys:
            v = config[k]
            setattr(
                args, k, profile.parent / Path(v).expanduser() if k in keys[:3] else v
            )
    elif not all(explicit):
        parser.error("all five asset options are required without a profile")
    if not re.fullmatch("sha256:[0-9a-f]{64}", args.image):
        parser.error("supply the pinned local inference image digest")
    if args.idle_seconds is not None and (type(args.idle_seconds) is not int or args.idle_seconds < 0):
        parser.error("idle_seconds must be a nonnegative integer")
    if args.member_adapter and not args.curtain_adapter:
        parser.error("--member-adapter needs the shared purpose checkpoint in --curtain-adapter")
    if args.defer_group_reference and not args.member_adapter:
        parser.error("--defer-group-reference requires the lamp member adapter")
    if args.score_room_reads_together and not args.member_adapter:
        parser.error("--score-room-reads-together needs the V4 room profile with --member-adapter")
    return args


def main():
    args = parse_options()
    os.umask(0o077)
    subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", args.image], check=True
    )
    fixture = args.fixture.resolve(strict=True)
    inference = args.inference.resolve(strict=True)
    plan = json.loads((fixture / "plan.json").read_bytes())
    for rel in (
        "bundle/records.json",
        "adapter/adapter_model.safetensors",
        "adapter/adapter_config.json",
        "adapter/scoring_head.json",
        "adapter/scoring_head.safetensors",
        "code/scripts/home_target_score.py",
        "code/scripts/home_swift_plugin.py",
    ):
        with (fixture / rel).open("rb") as file:
            if (
                hashlib.file_digest(file, "sha256").hexdigest()
                != plan["frozen_files"][rel]
            ):
                raise ValueError("fixture hash mismatch: " + rel)
    if (
        not (inference / "venv").is_dir()
        or not (inference / "models/Qwen3.5-9B-Base").is_dir()
    ):
        raise ValueError("base checkpoint or inference environment missing")
    brightness_module = args.provider_file.with_name("home_brightness_preview.py")
    room_module = args.provider_file.with_name("home_room_selection.py")
    graph_module = args.provider_file.with_name("home_prefill_graph.py")
    choice_module = args.provider_file.with_name("home_jev_choice_readout.py")
    curtain_module = args.provider_file.with_name("home_room_curtain_position.py")
    adapter_module = args.provider_file.with_name("home_room_adapters.py")
    scene_module = args.provider_file.with_name("home_registered_scene.py")
    if args.scene_intent_adapter is not None:
        args.scene_intent_adapter = args.scene_intent_adapter.expanduser().resolve(strict=True)
        if not scene_module.is_file() or not adapter_module.is_file() or not room_module.is_file():
            raise ValueError("stage the registered scene, room selection and adapter modules beside the provider")
    if args.curtain_adapter is not None:
        args.curtain_adapter = args.curtain_adapter.expanduser().resolve(strict=True)
        if not curtain_module.is_file() or not adapter_module.is_file():
            raise ValueError("stage the curtain position and adapter modules beside the provider")
    if args.member_adapter is not None:
        args.member_adapter = args.member_adapter.expanduser().resolve(strict=True)
        if not room_module.is_file():
            raise ValueError("stage the room scoring module beside the provider")
        package, modules = history_package(args.provider_file)
    for path in (args.curtain_adapter, args.member_adapter, args.scene_intent_adapter):
        if path is None:
            continue
        for name in ("adapter_config.json", "adapter_model.safetensors", "scoring_head.json", "scoring_head.safetensors"):
            if not (path / name).is_file():
                raise ValueError("incomplete decision checkpoint: " + name)
    if args.choice_readout and not choice_module.is_file():
        raise ValueError("stage the JEV choice readout module beside the matching provider")
    graph_license = args.provider_file.parent / "licenses" / "transformers-LICENSE.txt"
    if args.prefill_graph and not (graph_module.is_file() and graph_license.is_file()):
        raise ValueError("stage the prefill graph module and its Transformers license beside the provider")
    if not args.provider_file.is_file() or not brightness_module.is_file():
        raise ValueError(
            "stage the decision provider and its brightness module together"
        )
    rows = json.loads((fixture / "bundle/records.json").read_bytes())
    selected = [r for r in rows if r["id"] == args.row_id]
    if (
        len(selected) != 1
        or selected[0]["model_input"]["state"]["home_profile"].get("synthetic")
        is not True
    ):
        raise ValueError("profile must select a single synthetic fixture")
    if args.check:
        print("Home decision preview assets verified")
        return
    home = Path.home()
    root = home / ".local/share/sudoedge/home-decision-9b"
    units = home / ".config/systemd/user"
    for directory in (root, root / "wire", root / "cache", units):
        directory.mkdir(parents=True, exist_ok=True)
    for name in ("channel.key", "ingress.key"):
        if not (root / name).exists():
            with (root / name).open("x") as out:
                out.write(secrets.token_urlsafe(40))
    source = Path(__file__).resolve().parent
    changed = set()
    if args.prefill_graph:
        (root / "licenses").mkdir(exist_ok=True)
        write_changed(root / "licenses" / graph_license.name, graph_license.read_bytes())
    for path in (
        args.provider_file,
        brightness_module,
        *([graph_module] if args.prefill_graph else []),
        *([choice_module] if args.choice_readout else []),
        *([room_module] if room_module.is_file() else []),
        *([curtain_module] if curtain_module.is_file() else []),
        *([adapter_module] if args.curtain_adapter or args.scene_intent_adapter else []),
        *([scene_module] if args.scene_intent_adapter else []),
        source / "home-decision-worker.py",
        source / "home-decision-chat.py",
        source / "register-home-decision.py",
    ):
        dest = root / (
            "home_decision_provider.py" if path == args.provider_file else path.name
        )
        if write_changed(dest, path.read_bytes()):
            changed.add(dest.name)
    config = {
        "fixture": str(fixture),
        "inference": str(inference),
        "image": args.image,
        "row_id": args.row_id,
    }
    if args.scene_intent_adapter is not None:
        config["scene_intent_adapter"] = str(args.scene_intent_adapter)
    if curtain_module.is_file():
        config["curtain_position"] = True
    if args.curtain_adapter is not None:
        config["curtain_adapter"] = str(args.curtain_adapter)
    if args.member_adapter is not None:
        directory = root / package
        directory.mkdir(exist_ok=True)
        for filename, data in modules.items():
            write_changed(directory / filename, data)
        config.update(member_adapter=str(args.member_adapter), room_history_package=package)
        if args.score_room_reads_together:
            config["score_room_reads_together"] = True
        if args.defer_group_reference:
            config["defer_group_reference"] = True
    if room_module.is_file():
        config["room_selection"] = True
    if args.idle_seconds is not None:
        config["idle_seconds"] = args.idle_seconds
    if args.expand_nf4:
        config["expand_nf4"] = True
    if args.last_token_readout:
        config["last_token_readout"] = True
    if args.prefill_graph:
        config["prefill_graph"] = True
    if args.choice_readout:
        config["choice_readout"] = True
    if (
        not (root / "worker.json").exists()
        or json.loads((root / "worker.json").read_bytes()) != config
    ):
        write_changed(root / "worker.json", json.dumps(config).encode())
        changed.add("worker.json")
    for path in (source / "home-decision").glob("sudoedge-home-decision*"):
        write_changed(units / path.name, path.read_bytes())

    def systemctl(*args):
        subprocess.run(["systemctl", "--user", *args], check=True)

    systemctl("daemon-reload")
    if changed.intersection(
        (
            "home_decision_provider.py",
            "home_room_selection.py",
            "home_brightness_preview.py",
            "home_prefill_graph.py",
            "home_jev_choice_readout.py",
            "home_room_curtain_position.py",
            "home_room_adapters.py",
            "home_registered_scene.py",
            "home-decision-worker.py",
            "worker.json",
        )
    ):
        systemctl("try-restart", "sudoedge-home-decision.service")
    if "home-decision-chat.py" in changed:
        systemctl("try-restart", "sudoedge-home-decision-chat.service")
    systemctl(
        "enable",
        "--now",
        "sudoedge-home-decision.service",
        "sudoedge-home-decision-proxy.socket",
        "sudoedge-home-decision-chat.service",
        "sudoedge-home-decision-register.path",
    )
    systemctl("enable", "sudoedge-home-decision-register.service")
    systemctl("start", "sudoedge-home-decision-register.service")


if __name__ == "__main__":
    main()
