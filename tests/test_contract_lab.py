import json
import socket
import threading
import time
import unittest

from contract_lab import MODEL, exchange, fixture, parse_fixture_stream


class ContractLabTests(unittest.TestCase):
    def setUp(self):
        context = fixture()
        self.port, self.token = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def get(self, token, **headers):
        return exchange(self.port, token, "GET", "/v1/models", **headers)

    def post(self, **payload):
        return exchange(self.port, self.token, "POST", "/v1/chat/completions",
                        {"model": MODEL, **payload})

    def post_raw(self, body, **headers):
        return exchange(self.port, self.token, "POST", "/v1/chat/completions",
                        body.encode() if isinstance(body, str) else body, **headers)

    def propose(self, request_id="request-1", generation=1, payload=None):
        return self.post(
            scenario="propose",
            request_id=request_id,
            generation=generation,
            payload={"values": [2, 3]} if payload is None else payload,
        )

    def test_anonymous_and_invalid(self):
        self.assertEqual(self.get(None)[0], 401)
        self.assertEqual(self.get("invalid")[0], 401)

    def test_rejects_out_of_range_numbers(self):
        for number in ("1e999", "9223372036854775808", "100000000000000000000"):
            with self.subTest(number=number):
                status, _ = self.post_raw('{"model": "' + MODEL + '", "value": ' + number + '}')
                self.assertEqual(status, 400)

    def test_rejects_invalid_sum_payloads(self):
        for payload in ([], {"values": []}, {"values": ["2"]},
                        {"values": [1e308, 1e308]}, {"values": [1e20]}):
            with self.subTest(payload=payload):
                status, _ = self.propose(payload=payload)
                self.assertEqual(status, 400)

    def test_discovery(self):
        status, body = self.get(self.token)
        self.assertEqual((status, json.loads(body)), (200, {"data": [{"id": MODEL}]}))

    def test_untrusted_origin_and_host(self):
        self.assertEqual(self.get(self.token, Origin="https://example.invalid")[0], 403)
        self.assertEqual(self.get(self.token, Host="example.invalid")[0], 403)

    def test_wrong_model(self):
        self.assertEqual(self.post(model="unknown", scenario="stream")[0], 400)

    def test_result_without_proposal_is_rejected(self):
        self.assertEqual(self.post(
            scenario="result",
            grant="not-issued",
            request_id="request-1",
            generation=1,
            payload={"values": [2, 3]},
            tool_result={"id": "call-1", "value": 5},
        )[0], 403)

    def test_grant_is_bound_and_consumed_once(self):
        status, body = self.propose(request_id="job-7", generation=3)
        self.assertEqual(status, 200)
        proposal = json.loads(body)
        self.assertEqual(proposal["tool_calls"][0]["arguments"], {"values": [2, 3]})
        grant = proposal["grant"]

        def result(request_id="job-7", generation=3, payload=None):
            return self.post(
                scenario="result",
                grant=grant,
                request_id=request_id,
                generation=generation,
                payload={"values": [2, 3]} if payload is None else payload,
                tool_result={"id": "call-1", "value": 5},
            )[0]

        self.assertEqual(result(request_id="other"), 403)
        self.assertEqual(result(generation=2), 403)
        self.assertEqual(result(payload={"values": [99]}), 403)
        self.assertEqual(result(), 200)
        self.assertEqual(result(), 403)

    def test_proposal_request_generation_cannot_be_replayed(self):
        self.assertEqual(self.propose(request_id="replay", generation=2)[0], 200)
        self.assertEqual(self.propose(request_id="replay", generation=2)[0], 409)

    def test_proposal_rejects_invalid_request_generation_or_payload(self):
        requests = (
            {"request_id": "bad/id", "generation": 1, "payload": {"values": [2, 3]}},
            {"request_id": "request-1", "generation": True, "payload": {"values": [2, 3]}},
            {"request_id": "request-1", "generation": 1, "payload": []},
        )
        for request in requests:
            with self.subTest(request=request):
                self.assertEqual(self.post(scenario="propose", **request)[0], 400)

    def test_invalid_tool_result_does_not_consume_matching_grant(self):
        status, body = self.propose()
        self.assertEqual(status, 200)
        grant = json.loads(body)["grant"]
        common = {
            "scenario": "result",
            "grant": grant,
            "request_id": "request-1",
            "generation": 1,
            "payload": {"values": [2, 3]},
        }
        self.assertEqual(self.post(**common, tool_result={"id": "call-1", "value": 4})[0], 400)
        self.assertEqual(self.post(**common, tool_result={"id": "call-1", "value": 5})[0], 200)

    def test_stream(self):
        status, body = self.post(scenario="stream")
        self.assertEqual(status, 200)
        self.assertEqual(parse_fixture_stream(body), "fixture")

    def test_missing_or_trailing_terminal(self):
        for data in (b'data: {"delta":"x"}\n\n', b'data: {"delta":"x"}\n\ndata: [DONE]\n\ndata: x\n\n',
                     b'data: {"delta":2}\n\ndata: [DONE]\n\n',
                     b'data: {"delta":"x","delta":"y"}\n\ndata: [DONE]\n\n',
                     b'data: {"delta":NaN}\n\ndata: [DONE]\n\n'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_fixture_stream(data)

    def test_oversized_payload(self):
        self.assertEqual(self.post(scenario="stream", extra="x" * 4200)[0], 413)

    def test_invalid_content_type_is_rejected(self):
        status, _ = exchange(
            self.port,
            self.token,
            "POST",
            "/v1/chat/completions",
            {"model": MODEL, "scenario": "stream"},
            **{"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)

    def test_duplicate_json_keys_and_nan_are_rejected(self):
        duplicate = (
            b'{"model":"fixture-model","scenario":"stream",'
            b'"payload":{"x":1,"x":2}}'
        )
        nan_value = b'{"model":"fixture-model","scenario":"stream","payload":NaN}'
        self.assertEqual(self.post_raw(duplicate)[0], 400)
        self.assertEqual(self.post_raw(nan_value)[0], 400)

    def test_partial_body_has_finite_timeout(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as client:
            client.settimeout(2)
            body = b'{"model":"fixture-model","scenario":"stream"}'
            header = (
                f"POST /v1/chat/completions HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                f"Authorization: Bearer {self.token}\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: 100\r\n\r\n"
            ).encode()
            client.sendall(header + body[:10])
            started = time.monotonic()
            response = client.recv(1024)
        self.assertLess(time.monotonic() - started, 2)
        self.assertTrue(response.startswith(b"HTTP/1.0 400"))

    def test_disconnected_partial_request_does_not_break_server(self):
        client = socket.create_connection(("127.0.0.1", self.port), timeout=2)
        client.sendall(
            f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\n"
            "Content-Type: application/json\r\nContent-Length: 100\r\n\r\n"
            '{"model":'.encode()
        )
        client.close()
        self.assertEqual(self.get(self.token)[0], 200)

    def test_shutdown_with_partial_header_releases_thread_and_port(self):
        baseline_threads = sum(
            thread.name == "orion-contract-lab" for thread in threading.enumerate())
        context = fixture()
        port, token = context.__enter__()
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.sendall(
            f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Authorization: Bearer {token}\r\n".encode()
        )
        time.sleep(0.1)
        started = time.monotonic()
        context.__exit__(None, None, None)
        elapsed = time.monotonic() - started
        client.close()
        self.assertLess(elapsed, 2)
        self.assertEqual(
            sum(thread.name == "orion-contract-lab" for thread in threading.enumerate()),
            baseline_threads,
        )
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
            probe.listen(1)

    def test_repeated_fixture_startup_and_shutdown_leaves_no_threads(self):
        baseline_threads = sum(
            thread.name == "orion-contract-lab" for thread in threading.enumerate())
        for _ in range(3):
            with fixture() as (port, _token):
                self.assertGreater(port, 0)
            self.assertEqual(
                sum(thread.name == "orion-contract-lab" for thread in threading.enumerate()),
                baseline_threads,
            )
