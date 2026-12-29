"""Synthetic local API contract lab. No models, credentials, or tool execution."""
import hashlib
import hmac
import http.client
import json
import math
import re
import secrets
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread, current_thread

MODEL = "fixture-model"
MAX_BODY = 4096
REQUEST_TIMEOUT_SECONDS = 0.5
MAX_GENERATION = 2**63 - 1


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


def _reject_constant(value):
    raise ValueError(f"invalid JSON number: {value}")


def _bounded_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("JSON number overflow")
    return value


def _bounded_int(text):
    if len(text.lstrip("-")) > 19:
        raise ValueError("JSON integer overflow")
    value = int(text)
    if not -MAX_GENERATION - 1 <= value <= MAX_GENERATION:
        raise ValueError("JSON integer overflow")
    return value


def _expected_sum(proposal):
    """Sum contract: payload must carry a numeric 'values' list."""
    if not isinstance(proposal, dict):
        return None
    values = proposal.get("values")
    if not isinstance(values, list) or not values or len(values) > 64:
        return None
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        return None
    try:
        total = math.fsum(values)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(total) or abs(total) > MAX_GENERATION:
        return None
    return int(total) if total == int(total) else total


def _valid_request_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def _valid_generation(value):
    return type(value) is int and 1 <= value <= MAX_GENERATION


def _payload_digest(payload):
    data = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


@contextmanager
def fixture():
    """Ephemeral loopback contract fixture with bounded request and shutdown time."""
    token = secrets.token_urlsafe(24)
    grants = {}
    issued_requests = set()
    max_generation = {}
    state_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, value, mime="application/json"):
            data = json.dumps(value).encode() if mime == "application/json" else value
            try:
                self.send_response(code)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                self.close_connection = True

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
            content_types = self.headers.get_all("Content-Type", [])
            if content_types != ["application/json"]:
                self.reply(415, {"error": "content_type"})
                return
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get_all("Transfer-Encoding", []) or len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 5:
                self.reply(400, {"error": "framing"})
                return
            size = int(lengths[0])
            if size > MAX_BODY:
                self.reply(413, {"error": "size"})
                return
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError("truncated body")
                payload = json.loads(raw, object_pairs_hook=_unique_object,
                                     parse_constant=_reject_constant, parse_float=_bounded_float,
                                     parse_int=_bounded_int)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                # Peer disconnected mid-body (incl. WinError 10053): expected,
                # do not reply to a dead socket; subsequent requests unaffected.
                self.close_connection = True
                return
            except (ValueError, OSError, RecursionError):
                self.reply(400, {"error": "body"})
                return
            if not isinstance(payload, dict) or payload.get("model") != MODEL:
                self.reply(400, {"error": "model"})
                return
            mode = payload.get("scenario")
            if mode == "propose":
                request_id = payload.get("request_id")
                generation = payload.get("generation")
                proposal = payload.get("payload")
                if (not _valid_request_id(request_id) or not _valid_generation(generation)
                        or not isinstance(proposal, dict)):
                    self.reply(400, {"error": "proposal"})
                    return
                expected = _expected_sum(proposal)
                if expected is None:
                    self.reply(400, {"error": "proposal"})
                    return
                with state_lock:
                    if generation <= max_generation.get(request_id, 0):
                        self.reply(409, {"error": "replay_or_regression"})
                        return
                    max_generation[request_id] = generation
                    issued_requests.add((request_id, generation))
                    # A newer generation obsoletes every earlier grant.
                    for old in [g for g, rec in grants.items() if rec[0] == request_id]:
                        del grants[old]
                    grant = secrets.token_urlsafe(24)
                    grants[grant] = (request_id, generation,
                                     _payload_digest(proposal), expected)
                result = {
                    "tool_calls": [{
                        "id": "call-1",
                        "name": "sum",
                        "arguments": proposal,
                    }],
                    "grant": grant,
                    "request_id": request_id,
                    "generation": generation,
                }
                self.reply(200, result)
            elif mode == "result":
                grant = payload.get("grant")
                request_id = payload.get("request_id")
                generation = payload.get("generation")
                proposal = payload.get("payload")
                with state_lock:
                    record = grants.get(grant) if isinstance(grant, str) else None
                    if (record is None or not _valid_request_id(request_id)
                            or not _valid_generation(generation)
                            or not isinstance(proposal, dict)
                            or record[:3] != (request_id, generation,
                                              _payload_digest(proposal))):
                        self.reply(403, {"error": "grant"})
                        return
                    tool_result = payload.get("tool_result")
                    if (not isinstance(tool_result, dict)
                            or tool_result.get("id") != "call-1"
                            or type(tool_result.get("value")) not in (int, float)
                            or not math.isfinite(tool_result["value"])
                            or tool_result["value"] != record[3]):
                        self.reply(400, {"error": "result"})
                        return
                    del grants[grant]
                self.reply(200, {"answer": "fixture acknowledged"})
            elif mode == "stream":
                self.reply(200, b'data: {"delta":"fixture"}\n\ndata: [DONE]\n\n', "text/event-stream")
            else:
                self.reply(400, {"error": "scenario"})

    class FixtureServer(ThreadingHTTPServer):
        daemon_threads = True
        block_on_close = False

        def handle_error(self, request, client_address):
            import sys as _sys
            exc = _sys.exc_info()[1]
            if isinstance(exc, (ConnectionAbortedError, ConnectionResetError,
                                BrokenPipeError)):
                return  # expected peer disconnect, incl. WinError 10053
            super().handle_error(request, client_address)

        def __init__(self, *args, **kwargs):
            self._sockets = set()
            self._workers = set()
            self._sockets_lock = Lock()
            super().__init__(*args, **kwargs)

        def process_request_thread(self, request, client_address):
            current = current_thread()
            with self._sockets_lock:
                self._workers.add(current)
            try:
                super().process_request_thread(request, client_address)
            finally:
                with self._sockets_lock:
                    self._workers.discard(current)
                    self._sockets.discard(request)

        def get_request(self):
            request, address = super().get_request()
            request.settimeout(REQUEST_TIMEOUT_SECONDS)
            with self._sockets_lock:
                self._sockets.add(request)
            return request, address

        def shutdown(self):
            super().shutdown()
            with self._sockets_lock:
                sockets = list(self._sockets)
            for sock in sockets:
                try:
                    sock.shutdown(2)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
            with self._sockets_lock:
                workers = list(self._workers)
            for worker_thread in workers:
                worker_thread.join(timeout=1)
            with self._sockets_lock:
                self._sockets.clear()

    # No address or port supplied by a caller; no proxy or external server.
    with FixtureServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05},
                        name="orion-contract-lab")
        worker.start()
        try:
            yield server.server_port, token
        finally:
            try:
                server.shutdown()
            finally:
                server.server_close()
                worker.join(timeout=3)
                if worker.is_alive():
                    raise RuntimeError("fixture shutdown unconfirmed")


def exchange(port, token, method, path, payload=None, **extra):
    headers = {"Authorization": "Bearer " + token} if token is not None else {}
    if method == "POST":
        headers["Content-Type"] = "application/json"
    headers.update(extra)
    body = None if payload is None else (
        payload if isinstance(payload, bytes) else json.dumps(payload).encode())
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
    value = json.loads(frames[0][6:], object_pairs_hook=_unique_object,
                       parse_constant=_reject_constant, parse_float=_bounded_float,
                                     parse_int=_bounded_int)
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
