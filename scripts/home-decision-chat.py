"""Project an authenticated cohost chat turn onto the local text-only decision model."""

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODEL = "home-decision-9b"
MENTOR = "scene-mentor"
MAX_INPUT = 2 * 1024 * 1024
MAX_OUTPUT = 64 * 1024


class PowerReview:
    """Run one pinned, read-only local planner. No device or cloud endpoint."""

    def __init__(self, directory, digest):
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("a pinned planner release is required")
        self.path = directory / ("review-power-" + digest + ".pyz")
        self.digest = digest
        self.busy = threading.BoundedSemaphore(1)
        self.check()

    def check(self):
        for path in (self.path.parent, self.path):
            stat = path.lstat()
            if path.is_symlink() or stat.st_uid != os.getuid() or stat.st_mode & 0o077:
                raise ValueError("private planner installation required")
        if not self.path.is_file() or hashlib.sha256(self.path.read_bytes()).hexdigest() != self.digest:
            raise ValueError("planner release mismatch")

    def __call__(self, raw):
        self.check()
        if b"\n" in raw or b"\r" in raw:
            raise ValueError("one request required")
        worker = subprocess.run(
            [sys.executable, "-I", "-u", "-B", str(self.path)],
            input=raw + b"\n", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=15,
            env={"HOME": str(Path.home()), "LANG": "C.UTF-8", "OMP_NUM_THREADS": "1"},
        )
        if len(worker.stdout) > MAX_OUTPUT:
            raise ValueError("oversized response")
        result = json.loads(worker.stdout)
        if (not isinstance(result, dict) or result.get("schema") != "residential.review_power.v1"
                or result.get("executed") is not False):
            raise ValueError("invalid proposal")
        return worker.stdout

RESIDENTIAL_SCHEMAS = frozenset({
    "residential.lamp.observation.v1", "residential.curtain.observation.v1",
    "residential.device.query.v1", "residential.channel.observation.v1",
    "residential.room.observation.v1", "residential.room.observation.v2", "residential.room.observation.v3",
    "residential.room.observation.v4", "residential.room.observation.v5", "residential.request.purpose.v1",
    "residential.room.lamp_goals.v1",
    "residential.scene.catalog.v1", "residential.room.with_scenes.v1", "residential.scene.steps.v1",
    "residential.scene.name_review.v1",
})


def decision_turn(query):
    if not isinstance(query, dict) or query.get("model") != MODEL:
        raise ValueError("unsupported model")
    if query.get("tool_choice", "auto") not in ("none", "auto") or query.get("function_call", "auto") not in (
        "none",
        "auto",
    ):
        raise ValueError("the decision preview cannot run tools")
    messages = query.get("messages")
    if not isinstance(messages, list) or not messages or not isinstance(messages[-1], dict):
        raise ValueError("a user message is required")
    latest = messages[-1]
    if latest.get("role") != "user":
        raise ValueError("tool results are not decision requests")
    # A site service supplies a single current observation for read-only scoring.
    # End-user text never changes roles. This interface cannot authorize a write.
    observed = [
        m
        for m in messages[:-1]
        if isinstance(m, dict)
        and m.get("role") == "system"
        and isinstance(m.get("content"), str)
        and m["content"].startswith("residential.")
    ]
    content = latest.get("content")
    if isinstance(content, list):
        if not all(
            isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
            for p in content
        ):
            raise ValueError("a plain text request is required")
        # ACP supplies reminder blocks separately from the user-authored text.
        parts = [p["text"] for p in content]
        while (
            len(parts) > 1
            and parts[0].startswith("<system-reminder>")
            and parts[0].rstrip().endswith("</system-reminder>")
        ):
            parts.pop(0)
        if len(parts) != 1:
            raise ValueError("ambiguous user request")
        content = parts[0]
    if not observed and isinstance(content, str) and content.startswith("[Application workspace context]\n"):
        # Moss wraps the first conversation turn in prepareFirstMessageForScode.
        marker = "\n\n[User Request]\n"
        if content.count(marker) != 1:
            raise ValueError("ambiguous workspace envelope")
        content = content.split(marker, 1)[1]
    if not isinstance(content, str) or not 0 < len(content.strip()) <= 512:
        raise ValueError("a short lamp request is required")
    if observed:
        if len(messages) != 2 or len(observed) != 1:
            raise ValueError("ambiguous observation")
        schema, separator, _ = observed[0]["content"].partition("\n")
        if not separator or schema not in RESIDENTIAL_SCHEMAS:
            raise ValueError("unsupported residential observation schema")
        return {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": observed[0]["content"]},
                {"role": "user", "content": content},
            ],
            "stream": query.get("stream") is True,
        }
    projected = []
    for earlier in reversed(messages[:-1]):
        if not isinstance(earlier, dict) or earlier.get("role") != "assistant":
            continue
        value = earlier.get("content")
        if isinstance(value, list):
            value = "".join(
                p["text"]
                for p in value
                if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
            )
        if not isinstance(value, str) or len(value) > 8192:
            continue
        try:
            receipt = json.loads(value)
        except ValueError:
            continue
        if not isinstance(receipt, dict) or receipt.get("mode") != "preview" or receipt.get("model") != MODEL:
            continue
        home, revision = receipt.get("preview_home"), receipt.get("preference_revision")
        if (
            isinstance(home, str)
            and re.fullmatch("[0-9a-f]{32}", home)
            and type(revision) is int
            and 0 <= revision < 2**31
        ):
            projected.append(
                {
                    "role": "assistant",
                    "content": json.dumps({"preview_home": home, "preference_revision": revision}),
                }
            )
            break
    projected.append({"role": "user", "content": content})
    return {
        "model": MODEL,
        "messages": projected,
        "stream": query.get("stream") is True,
    }


def booking_turn(query):
    if not isinstance(query, dict) or query.get("model") != MENTOR:
        raise ValueError("unsupported mentor model")
    messages = query.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("mentor messages required")
    if query.get("stream") or query.get("tool_choice", "auto") != "auto":
        raise ValueError("expected a non-streaming automatic tool request")
    tools = query.get("tools")
    if not isinstance(tools, list) or not tools or not all(
        isinstance(tool, dict) and tool.get("type") == "function" for tool in tools
    ):
        raise ValueError("booking function declarations required")
    # The booking caller supplies a bounded schema and the mentor only proposes a tool.
    requested = query.get("max_completion_tokens", query.get("max_tokens", 1800))
    if type(requested) is not int or requested <= 0:
        raise ValueError("positive completion budget required")
    return {"model": MENTOR, "messages": messages, "tools": tools, "tool_choice": "auto",
            "stream": False, "temperature": query.get("temperature", 0), "max_tokens": min(requested, 1800)}


def observation_metrics(turn):
    """Summarize the model input without recording user text, device names or readings."""
    first = turn["messages"][0]
    if first["role"] != "system":
        return "chat", 0, 0
    schema, _, payload = first["content"].partition("\n")
    if schema not in RESIDENTIAL_SCHEMAS:
        return "other", 0, 0
    if not schema.startswith("residential.room."):
        return schema, 0, 0
    try:
        room = json.loads(payload)
    except (ValueError, RecursionError):
        return schema, 0, 0
    devices = room.get("devices") if isinstance(room, dict) else None
    if not isinstance(devices, list):
        return schema, 0, 0
    readings = sum(isinstance(row, dict) and isinstance(row.get("state"), dict)
                   and type(row["state"].get("backlight_on")) is bool for row in devices)
    return schema, len(devices), readings


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, body, mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def review_power(self, planner):
        # The caller needs both registered local providers. The proposal cannot
        # stand in for the subsequent employee, scope and live-state checks.
        decision = self.headers.get_all("X-Decision-Authorization", [])
        if (len(decision) != 1 or len(self.headers.get_all("Authorization", [])) != 1
                or not hmac.compare_digest(decision[0].encode(), self.server.auth)):
            return self.answer(401, b'{"error":"authentication required"}')
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding")
                or len(lengths) != 1 or not re.fullmatch(r"[1-9][0-9]{0,4}", lengths[0])
                or int(lengths[0]) >= 16384):
            return self.answer(400, b'{"error":"invalid request"}')
        self.connection.settimeout(4)
        data = self.rfile.read(int(lengths[0]))
        if len(data) != int(lengths[0]):
            return self.answer(400, b'{"error":"incomplete request"}')
        if not planner.busy.acquire(blocking=False):
            return self.answer(503, b'{"error":"busy"}')
        try:
            reply = planner(data)
        except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
            return self.answer(502, b'{"error":"review unavailable"}')
        finally:
            planner.busy.release()
        return self.answer(200, reply)

    def dispatch(self, method):
        self.connection.settimeout(180)
        booking = self.path.startswith("/booking/v1/")
        path = self.path.removeprefix("/booking") if booking else self.path
        expected = self.server.mentor_auth if booking else self.server.auth
        if expected is None or not hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected):
            return self.answer(401, b'{"error":{"message":"authentication required"}}')
        if (method == "POST" and self.path == "/booking/v1/review-power"
                and getattr(self.server, "power_review", None) is not None):
            return self.review_power(self.server.power_review)
        if (method, path) not in (
            ("GET", "/v1/models"),
            ("POST", "/v1/chat/completions"),
        ):
            return self.answer(404, b'{"error":{"message":"unknown route"}}')
        body = None
        if method == "POST":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < size <= MAX_INPUT:
                    raise ValueError("invalid request body")
                query = json.loads(self.rfile.read(size))
                turn = booking_turn(query) if booking else decision_turn(query)
                body = json.dumps(turn).encode()
            except (ValueError, TypeError) as error:
                return self.answer(400, json.dumps({"error": {"message": str(error)[:120]}}).encode())
        else:
            return self.answer(
                200,
                json.dumps({"object": "list", "data": [{"id": MENTOR if booking else MODEL, "object": "model"}]}).encode(),
            )
        try:
            config = json.loads(self.server.router_config.read_bytes())
            route = config["auth_modes"]["api-key"]["sudorouter"]
            if route["baseUrl"].rstrip("/") != "http://127.0.0.1:3000/v1":
                raise ValueError("expected local router")
            request = urllib.request.Request(
                "http://127.0.0.1:3000" + path,
                data=body,
                headers={
                    "Authorization": "Bearer " + route["apiKey"],
                    "Content-Type": "application/json",
                },
            )
            started = time.perf_counter()
            with self.server.opener.open(request, timeout=155) as upstream:
                reply = upstream.read(MAX_OUTPUT + 1)
                if len(reply) > MAX_OUTPUT:
                    raise ValueError("invalid provider response")
                elapsed = round((time.perf_counter() - started) * 1000)
                schema, count, indicators = ("scene-mentor", 0, 0) if booking else observation_metrics(turn)
                logging.getLogger(__name__).info(
                    "decision_request schema=%s devices=%d backlight_fields=%d upstream_ms=%d status=%d",
                    schema, count, indicators, elapsed, upstream.status,
                )
                self.answer(upstream.status, reply, upstream.headers.get_content_type())
        except urllib.error.HTTPError as error:
            self.answer(error.code, b'{"error":{"message":"local decision request failed"}}')
        except (OSError, KeyError, ValueError):
            self.answer(502, b'{"error":{"message":"local decision provider unavailable"}}')

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--router-config", type=Path, required=True)
    args = parser.parse_args()
    secret = args.key_file.read_bytes().strip()
    if len(secret) < 32:
        raise ValueError("ingress credential required")
    with ThreadingHTTPServer(("127.0.0.1", 26820), Handler) as http:
        http.auth = b"Bearer " + secret
        http.mentor_auth = None
        mentor_file = os.environ.get("SUDOEDGE_SCENE_MENTOR_KEY_FILE")
        if mentor_file:
            mentor_key = Path(mentor_file).read_bytes().strip()
            if len(mentor_key) < 32 or hmac.compare_digest(mentor_key, secret):
                raise ValueError("separate mentor credential required")
            http.mentor_auth = b"Bearer " + mentor_key
        digest = os.environ.get("SUDOEDGE_POWER_REVIEW_SHA256")
        if digest and http.mentor_auth:
            http.power_review = PowerReview(Path(__file__).resolve().parent, digest)
        http.router_config = args.router_config
        http.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        http.serve_forever()
