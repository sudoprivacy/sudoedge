"""Add the home decision preview to the existing local Router and cohost catalog."""

import argparse
import http.cookiejar
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

MODEL = "home-decision-9b"
CHANNEL = "sudoedge-home-decision-preview"
ENDPOINT = "http://127.0.0.1:26819"


def atomic_config(path, previous, value):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".decision-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, indent=2)
            f.write("\n")
        temp.chmod(path.stat().st_mode & 0o777)
        if path.read_bytes() != previous:
            raise RuntimeError("cohost config changed, retry registration")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def register(args):
    key = args.key_file.read_text().strip()
    probe = urllib.request.Request(ENDPOINT + "/v1/models", headers={"Authorization": "Bearer " + key})
    deadline = time.monotonic() + 25
    while True:
        try:
            with urllib.request.urlopen(probe, timeout=3) as response:
                if [m["id"] for m in json.load(response)["data"]] != [MODEL]:
                    raise RuntimeError("unexpected model at provider")
            break
        except urllib.error.HTTPError as exc:
            if exc.code not in (502, 503, 504) or time.monotonic() >= deadline:
                raise
        except OSError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(1)
    session = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    token = None

    def router(path, data=None, method=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            "http://127.0.0.1:3000" + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers=headers,
            method=method,
        )
        with session.open(request, timeout=12) as response:
            result = json.load(response)
        if not result.get("success"):
            raise RuntimeError("Router rejected " + path + ": " + str(result.get("message", ""))[:160])
        return result.get("data")

    original = args.cohost_config.read_bytes()
    config = json.loads(original)
    route = config["auth_modes"]["proxy"]["box-gpu"]
    if route["baseUrl"] != "nexus:///model":
        raise RuntimeError("box-gpu must use the local model mount")
    ingress_id = "home-decision-ingress"
    mount_path = "/home-decision"
    cohost_route = {"baseUrl": "nexus://" + mount_path, "apiKey": ""}
    if config["auth_modes"]["proxy"].get(ingress_id, cohost_route) != cohost_route:
        raise RuntimeError("existing cohost route conflict")
    config["auth_modes"]["proxy"][ingress_id] = cohost_route
    model_config = {
        "alias": MODEL,
        "name": MODEL,
        "input": ["text"],
        # scode budgets the whole chat envelope, including its own instructions and tools.
        # The provider projects only the latest user text into a separate 2,048-token scorer.
        "contextWindow": 65536,
        "maxOutputTokens": 512,
        "providers": {"proxy": {"provider": ingress_id, "model": MODEL, "api": "openai-completions"}},
    }
    aliases = [MODEL, "box-gpu:" + MODEL]
    for alias in aliases:
        if alias in config["models"] and config["models"][alias].get("providers") not in (
            model_config["providers"],
            {"proxy": {"provider": "box-gpu", "model": MODEL, "api": "openai-completions"}},
        ):
            raise RuntimeError("existing cohost model alias conflict")
    token = router(
        "/api/user/login", {"username": "root", "password": args.router_password.read_text().strip()}
    )["access_token"]
    channels = router("/api/channel/?p=0&page_size=100")
    rows = channels["items"] if isinstance(channels, dict) else channels
    if isinstance(channels, dict) and channels.get("total", len(rows)) > len(rows):
        raise RuntimeError("channel list exceeds registration page")
    owned = [c for c in rows if c["name"] == CHANNEL]
    if len(owned) > 1 or any(c["name"] != CHANNEL and MODEL in c.get("models", "").split(",") for c in rows):
        raise RuntimeError("conflicting preview channel")
    channel = {
        "name": CHANNEL,
        "type": 1,
        "models": MODEL,
        "group": "local",
        "base_url": ENDPOINT,
        "status": 1,
        "key": key,
    }
    if owned:
        c = owned[0]
        if any(c[k] != channel[k] for k in ("type", "models", "group", "base_url", "status")):
            raise RuntimeError("existing channel differs")
    else:
        router("/api/channel/", {"mode": "single", "channel": channel})
    for name, val in [
        ("ModelRatio", 0),
        (
            "ModelMetadata",
            {
                "context_window": 65536,
                "max_output_tokens": 512,
                "tool_calling_supported": False,
                "vision_supported": False,
            },
        ),
    ]:
        raw = next((o["value"] for o in router("/api/option/") if o["key"] == name), "{}")
        options = json.loads(raw or "{}")
        if options.get(MODEL) != val:
            options[MODEL] = val
            router("/api/option/", {"key": name, "value": json.dumps(options)}, "PUT")
    mount_original = args.mount_config.read_bytes()
    mounts = json.loads(mount_original)
    router_path = Path(mounts["routerConfig"])
    router_original = router_path.read_bytes()
    connections = json.loads(router_original)
    ingress = {"baseUrl": "http://127.0.0.1:26820/v1", "apiKey": args.ingress_key.read_text().strip()}
    if connections["auth_modes"]["api-key"].get(ingress_id, ingress) != ingress:
        raise RuntimeError("existing ingress credential mismatch")
    if ingress_id not in connections["auth_modes"]["api-key"]:
        connections["auth_modes"]["api-key"][ingress_id] = ingress
        atomic_config(router_path, router_original, connections)
    (local_mount,) = [m for m in mounts["routes"] if m["mountPath"] == "/model"]
    cache = Path(local_mount["blobRoot"]) / ingress_id
    cache.mkdir(mode=0o700, exist_ok=True)
    item = {
        "mountPath": mount_path,
        "providerId": ingress_id,
        "backendName": ingress_id,
        "blobRoot": str(cache),
    }
    matches = [m for m in mounts["routes"] if m["mountPath"] == mount_path or m["backendName"] == ingress_id]
    if matches and matches != [item]:
        raise RuntimeError("existing mount conflict")
    # Apply just the new mount now. The appliance restores the merged manifest at boot.
    with tempfile.NamedTemporaryFile(mode="w", dir=args.key_file.parent, suffix=".json") as partial:
        json.dump({**mounts, "routes": [item]}, partial)
        partial.flush()
        subprocess.run(
            ["sudoedge", "model", "restore"],
            env={**os.environ, "SUDOEDGE_MODEL_MOUNT_CONFIG": partial.name},
            check=True,
        )
    if not matches:
        mounts["routes"].append(item)
        atomic_config(args.mount_config, mount_original, mounts)
    config["models"].update({a: model_config for a in aliases})
    if config != json.loads(original):
        atomic_config(args.cohost_config, original, config)

    base = "http://127.0.0.1:43127/api/v1"
    credentials = json.loads(args.moss_credentials.read_bytes())

    def moss(path, data, access=None):
        headers = {"Content-Type": "application/json"}
        if access:
            headers["Authorization"] = "Bearer " + access
        req = urllib.request.Request(base + path, headers=headers, data=json.dumps(data).encode())
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.load(response)

    auth = moss("/auth/login", {"grant_type": "password", **credentials})["access_token"]
    refreshed = moss("/models/refresh-cache?scope=organization", {}, auth)
    if MODEL not in json.dumps(refreshed):
        raise RuntimeError("model not discovered by Moss")
    print("Registered", MODEL, "in local Router, cohost and Moss")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in (
        "key-file",
        "cohost-config",
        "router-password",
        "moss-credentials",
        "mount-config",
        "ingress-key",
    ):
        parser.add_argument("--" + flag, type=Path, required=True)
    register(parser.parse_args())
