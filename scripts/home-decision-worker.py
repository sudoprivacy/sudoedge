"""Run the local synthetic decision provider in the existing Spark inference image."""

import json
import os
import re
import stat
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    config = json.loads((root / "worker.json").read_bytes())
    fixture = Path(config["fixture"])
    inference = Path(config["inference"])
    history = config.get("room_history_package")
    if history is not None and (not re.fullmatch(r"room-v4-[0-9a-f]{64}", history)
                                or not config.get("member_adapter") or not config.get("curtain_adapter")):
        raise ValueError("Incomplete history-aware room profile")
    socket = root / "wire" / "model.sock"
    if socket.exists():
        if not stat.S_ISSOCK(socket.lstat().st_mode):
            raise RuntimeError("unexpected file at model socket")
        socket.unlink()
    argv = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--name",
        "sudoedge-home-decision-9b",
        "--init",
        "--network=none",
        "--gpus=all",
        "--cpus=1",
        "--memory=30g",
        "--memory-swap=30g",
        "--pids-limit=512",
        "--shm-size=512m",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
    ]
    for source, destination, writable in [
        (inference / "venv", "/work/venv", False),
        (inference / "models/Qwen3.5-9B-Base", "/work/model", False),
        (fixture / "adapter", "/fixture/adapter", False),
        (fixture / "bundle", "/fixture/bundle", False),
        (fixture / "code/scripts", "/fixture/scripts", False),
        (root / "home_decision_provider.py", "/app/provider.py", False),
        (root / "home_brightness_preview.py", "/app/home_brightness_preview.py", False),
        *([(root / "home_room_selection.py", "/app/home_room_selection.py", False)]
          if config.get("room_selection") is True else []),
        *([(root / "home_prefill_graph.py", "/app/home_prefill_graph.py", False)]
          if config.get("prefill_graph") is True else []),
        *([(root / "home_jev_choice_readout.py", "/app/home_jev_choice_readout.py", False)]
          if config.get("choice_readout") is True else []),
        *([(root / "home_room_curtain_position.py", "/app/home_room_curtain_position.py", False)]
          if config.get("curtain_position") is True else []),
        *([(root / "home_room_adapters.py", "/app/home_room_adapters.py", False)]
          if config.get("curtain_adapter") or config.get("scene_intent_adapter") else []),
        *([(root / "home_registered_scene.py", "/app/home_registered_scene.py", False),
           (Path(config["scene_intent_adapter"]), "/fixture/scene-intent", False)]
          if config.get("scene_intent_adapter") else []),
        *([(Path(config["curtain_adapter"]), "/fixture/curtain-intent", False)]
          if "curtain_adapter" in config else []),
        *([(root / history, "/opt/room-v4", False),
           (Path(config["member_adapter"]), "/fixture/lamp-members", False)]
          if history else []),
        (root / "channel.key", "/app/channel.key", False),
        (root / "wire", "/wire", True),
        (root / "cache", "/cache", True),
    ]:
        argv += [
            "--mount",
            f"type=bind,src={source},dst={destination}"
            + ("" if writable else ",readonly"),
        ]
    env = {
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MAX_JOBS": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_DEACTIVATE_ASYNC_LOAD": "1",
        "USE_HF": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "XDG_CACHE_HOME": "/cache",
        "TRITON_CACHE_DIR": "/cache/triton",
        "CUDA_CACHE_PATH": "/cache/cuda",
        "CUPY_CACHE_DIR": "/cache/cupy",
        "PYTHONPATH": "/opt/room-v4:/fixture/scripts" if history else "/fixture/scripts",
    }
    for name, value in env.items():
        argv += ["--env", f"{name}={value}"]
    argv += [
        "--entrypoint",
        "/usr/bin/nice",
        config["image"],
        "-n",
        "10",
        "/work/venv/bin/python",
        "/app/provider.py",
        "--base-model",
        "/work/model",
        "--adapter",
        "/fixture/adapter",
        "--bundle",
        "/fixture/bundle",
        "--row-id",
        config["row_id"],
        "--socket",
        "/wire/model.sock",
        "--key-file",
        "/app/channel.key",
    ]
    if "idle_seconds" in config:
        seconds = config["idle_seconds"]
        if type(seconds) is not int or seconds < 0:
            raise ValueError("Invalid checkpoint retention")
        argv += ["--idle-seconds", str(seconds)]
    if config.get("expand_nf4") is True:
        argv.append("--expand-nf4")
    if config.get("last_token_readout") is True:
        argv.append("--last-token-readout")
    if config.get("prefill_graph") is True:
        argv.append("--prefill-graph")
    if config.get("choice_readout") is True:
        argv.append("--choice-readout")
    if history:
        argv.extend(["--retain-room-v3", "--score-request-purpose", "--purpose-adapter", "/fixture/curtain-intent",
                     "--member-adapter", "/fixture/lamp-members", "--relation-members", "--review-room-inventory",
                     "--ground-room-panel", "--ground-room-kelvin", "--review-room-adjustments"])
        if config.get("score_room_reads_together") is True:
            argv.append("--score-room-reads-together")
        if config.get("defer_group_reference") is True:
            argv.extend(["--batch-group-direction", "--defer-lamp-reference"])
    elif "curtain_adapter" in config:
        argv.extend(["--curtain-adapter", "/fixture/curtain-intent"])
    if config.get("scene_intent_adapter"):
        argv.extend(["--scene-intent-adapter", "/fixture/scene-intent"])
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main()
