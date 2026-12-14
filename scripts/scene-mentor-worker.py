"""Run the office booking mentor beside the residential scorer on the DGX."""
import json
import os
import subprocess
from pathlib import Path

IMAGE = "quay.io/gpustack/runner:cuda13.0-vllm0.22.1"
NAME = "sudoedge-office-scene-mentor"


def main():
    root = Path.home() / ".local/share/sudoedge/scene-mentor"
    config = root / "provider.env"
    if config.stat().st_mode & 0o077 or config.stat().st_uid != os.getuid():
        raise RuntimeError("mentor provider.env must be private to the service user")
    available = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                         if line.startswith("MemAvailable:")))
    if available < 65 * 1024**2:
        raise RuntimeError("insufficient available memory to start the mentor")
    worker = json.loads(subprocess.check_output(["docker", "inspect", "gpustack-worker"]))[0]
    volume, = [mount["Source"] for mount in worker["Mounts"] if mount["Destination"] == "/var/lib/gpustack"]
    model = Path(volume) / "cache/model_scope/Qwen/Qwen3-30B-A3B-Thinking-2507-FP8"
    wire = root / "wire"
    wire.mkdir(mode=0o700, exist_ok=True)
    wire.chmod(0o2770)
    # A crashed vLLM can leave a stale socket. Refuse to unlink a live instance.
    sock = wire / "model.sock"
    if sock.exists():
        import socket
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            try:
                probe.connect(str(sock))
            except ConnectionRefusedError:
                sock.unlink()
            else:
                raise RuntimeError("mentor socket already in use")
    args = [
        "docker", "run", "--rm", "--init", "--name", NAME, "--pull=never", "--network=none",
        "--gpus=all", "--cpus=2", "--memory=53g", "--memory-swap=53g", "--pids-limit=1024",
        "--shm-size=1g", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--group-add", str(wire.stat().st_gid),
        "--mount", f"type=bind,src={model},dst=/model,readonly",
        "--mount", f"type=bind,src={wire},dst=/wire", "--env-file", str(config),
        "-e", "OMP_NUM_THREADS=1", "-e", "OPENBLAS_NUM_THREADS=1", "-e", "HF_HUB_OFFLINE=1",
        "-e", "VLLM_NO_USAGE_STATS=1", "--entrypoint", "/bin/sh", IMAGE,
        "-c", 'umask 007; exec nice -n 10 vllm serve "$@"', "scene-mentor", "/model",
        "--served-model-name", "scene-mentor", "--uds", "/wire/model.sock",
        "--gpu-memory-utilization", "0.36", "--max-model-len", "4096", "--max-num-seqs", "2",
        "--enforce-eager", "--enable-auto-tool-choice", "--tool-call-parser", "hermes",
        "--reasoning-parser", "qwen3", "--no-enable-log-requests",
    ]
    os.execvp(args[0], args)


if __name__ == "__main__":
    main()
