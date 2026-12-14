"""Register the dedicated office mentor in the local SudoRouter after provider readiness."""
import argparse
import http.cookiejar
import json
import urllib.request
from pathlib import Path

MODEL = "scene-mentor"
CHANNEL = "sudoedge-office-scene-mentor"
BASE = "http://127.0.0.1:26821"
ROUTER = "http://127.0.0.1:3000"


def register(provider_env, router_password):
    prefix, separator, key = provider_env.read_text().strip().partition("=")
    if prefix != "VLLM_API_KEY" or not separator or len(key) < 32:
        raise ValueError("invalid mentor provider configuration")
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )
    probe = urllib.request.Request(BASE + "/v1/models", headers={"Authorization": "Bearer " + key})
    with opener.open(probe, timeout=15) as reply:
        if [row["id"] for row in json.load(reply)["data"]] != [MODEL]:
            raise RuntimeError("unexpected upstream catalog")
    token = None

    def api(path, body=None, method=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(ROUTER + path, headers=headers, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        with opener.open(req, timeout=12) as reply:
            result = json.load(reply)
        if not result.get("success"):
            raise RuntimeError("SudoRouter declined " + path)
        return result.get("data")

    token = api("/api/user/login", {"username": "root", "password": router_password.read_text().strip()})["access_token"]
    channels = api("/api/channel/?p=0&page_size=100")
    rows = channels["items"] if isinstance(channels, dict) else channels
    if isinstance(channels, dict) and channels.get("total", len(rows)) > len(rows):
        raise RuntimeError("incomplete channel list")
    expected = dict(name=CHANNEL, type=1, models=MODEL, group="local", base_url=BASE, status=1)
    matched = [row for row in rows if row["name"] == CHANNEL or MODEL in row["models"].split(",")]
    if matched:
        if len(matched) != 1 or any(matched[0].get(k) != v for k, v in expected.items()):
            raise RuntimeError("conflicting existing mentor channel")
    else:
        api("/api/channel/", {"mode": "single", "channel": {**expected, "key": key}})
    # Existing local, unbilled models are explicitly listed in ModelRatio.
    def ratios():
        value, = [row["value"] for row in api("/api/option/") if row["key"] == "ModelRatio"]
        return json.loads(value or "{}")

    prices = ratios()
    if MODEL in prices:
        if prices[MODEL] != 0:
            raise RuntimeError("conflicting existing mentor price")
    else:
        if ratios() != prices:
            raise RuntimeError("router prices changed during registration")
        api("/api/option/", {"key": "ModelRatio", "value": json.dumps({**prices, MODEL: 0})}, "PUT")
    return {"provider": MODEL, "upstream_catalog_verified": True, "new_channel": not matched}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider-env", type=Path, required=True)
    parser.add_argument("--router-password", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(register(args.provider_env, args.router_password)))
