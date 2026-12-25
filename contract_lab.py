"""Synthetic local API contract lab. No models, credentials, or tool execution."""
import hmac
import http.client
import json
import secrets
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

MODEL = "fixture-model"
MAX_BODY = 4096


@contextmanager
def fixture():
    """Ephemeral IPv4 loopback only; generated token never printed or persisted."""
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, value, mime="application/json"):
            data = json.dumps(value).encode() if mime == "application/json" else value
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            hosts = self.headers.get_all("Host", [])
            origins = self.headers.get_all("Origin", [])
            host = f"127.0.0.1:{self.server.server_port}"
            if hosts != [host] or origins not in ([], [f"http://{host}"]):
                self.reply(403, {"error": "boundary"})
                return False
            values = self.headers.get_all("Authorization", [])
            if len(values) != 1 or not hmac.compare_digest(
                values[0].encode(), ("Bearer " + token).encode()
            ):
                self.reply(401, {"error": "authorization"})
                return False
            return True

        def do_GET(self):
            if self.authorized():
                if self.path == "/v1/models":
                    self.reply(200, {"data": [{"id": MODEL}]})
                else:
                    self.reply(404, {"error": "route"})

        def do_POST(self):
            if not self.authorized():
                return
            if self.path != "/v1/chat/completions":
                self.reply(404, {"error": "route"})
                return
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get_all("Transfer-Encoding", []) or len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 5:
                self.reply(400, {"error": "framing"})
                return
            size = int(lengths[0])
            if size > MAX_BODY:
                self.reply(413, {"error": "size"})
                return
            self.connection.settimeout(2)
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError("truncated body")
                payload = json.loads(raw)
            except (ValueError, OSError, RecursionError):
                self.reply(400, {"error": "body"})
                return
            if not isinstance(payload, dict) or payload.get("model") != MODEL:
                self.reply(400, {"error": "model"})
                return
            mode = payload.get("scenario")
            if mode == "propose":
                result = {"tool_calls": [{"id": "call-1", "name": "sum", "arguments": {"values": [2, 3]}}]}
                self.reply(200, result)
            elif mode == "result" and payload.get("tool_result") == {"id": "call-1", "value": 5}:
                self.reply(200, {"answer": "fixture acknowledged"})
            elif mode == "stream":
                self.reply(200, b'data: {"delta":"fixture"}\n\ndata: [DONE]\n\n', "text/event-stream")
            else:
                self.reply(400, {"error": "scenario"})

    # No address or port supplied by a caller; no proxy or external server.
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        worker.start()
        try:
            yield server.server_port, token
        finally:
            server.shutdown()
            worker.join(timeout=3)
            if worker.is_alive():
                raise RuntimeError("fixture shutdown unconfirmed")


def exchange(port, token, method, path, payload=None, **extra):
    headers = {"Authorization": "Bearer " + token} if token is not None else {}
    headers.update(extra)
    body = None if payload is None else json.dumps(payload).encode()
    with_connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        with_connection.request(method, path, body=body, headers=headers)
        response = with_connection.getresponse()
        return response.status, response.read(MAX_BODY + 1)
    finally:
        with_connection.close()


def parse_fixture_stream(data):
    """Strict parser for this tiny fixture only, not a general SSE implementation."""
    if len(data) > MAX_BODY:
        raise ValueError("oversized fixture")
    frames = data.split(b"\n\n")
    if frames[-2:] != [b"data: [DONE]", b""] or len(frames) != 3:
        raise ValueError("missing or ambiguous termination")
    if not frames[0].startswith(b"data: "):
        raise ValueError("invalid frame")
    value = json.loads(frames[0][6:])
    if not isinstance(value, dict) or set(value) != {"delta"} or not isinstance(value["delta"], str):
        raise ValueError("invalid delta")
    return value["delta"]


if __name__ == "__main__":
    with fixture() as (port, token):
        for label, credential in [("anonymous", None), ("authenticated", token)]:
            status, _ = exchange(port, credential, "GET", "/v1/models")
            print(label, status)
        status, body = exchange(port, token, "POST", "/v1/chat/completions",
                                {"model": MODEL, "scenario": "stream"})
        if status != 200:
            raise SystemExit(1)
        print("stream", parse_fixture_stream(body))
