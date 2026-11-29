"""Install the opt-in home decision preview on a provisioned SudoEdge Spark."""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import tempfile
from pathlib import Path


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("provider-file", "fixture", "inference"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--row-id", required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    if not args.image.startswith("sha256:") or len(args.image) != 71:
        parser.error("supply the pinned local inference image digest")
    subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", args.image], check=True)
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
            if hashlib.file_digest(file, "sha256").hexdigest() != plan["frozen_files"][rel]:
                raise ValueError("fixture hash mismatch: " + rel)
    if not (inference / "venv").is_dir() or not (inference / "models/Qwen3.5-9B-Base").is_dir():
        parser.error("base checkpoint or inference environment missing")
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
    for path in (
        args.provider_file,
        source / "home-decision-worker.py",
        source / "home-decision-chat.py",
        source / "register-home-decision.py",
    ):
        dest = root / ("home_decision_provider.py" if path == args.provider_file else path.name)
        if write_changed(dest, path.read_bytes()):
            changed.add(dest.name)
    config = {
        "fixture": str(fixture),
        "inference": str(inference),
        "image": args.image,
        "row_id": args.row_id,
    }
    if not (root / "worker.json").exists() or json.loads((root / "worker.json").read_bytes()) != config:
        write_changed(root / "worker.json", json.dumps(config).encode())
        changed.add("worker.json")
    for path in (source / "home-decision").glob("sudoedge-home-decision*"):
        write_changed(units / path.name, path.read_bytes())

    def systemctl(*args):
        subprocess.run(["systemctl", "--user", *args], check=True)

    systemctl("daemon-reload")
    if changed.intersection(("home_decision_provider.py", "home-decision-worker.py", "worker.json")):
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
