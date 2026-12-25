import json
import unittest

from contract_lab import MODEL, exchange, fixture, parse_fixture_stream


class ContractLabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = fixture()
        cls.port, cls.token = cls.context.__enter__()
        cls.addClassCleanup(cls.context.__exit__, None, None, None)

    def get(self, token, **headers):
        return exchange(self.port, token, "GET", "/v1/models", **headers)

    def post(self, **payload):
        return exchange(self.port, self.token, "POST", "/v1/chat/completions",
                        {"model": MODEL, **payload})

    def test_anonymous_and_invalid(self):
        self.assertEqual(self.get(None)[0], 401)
        self.assertEqual(self.get("invalid")[0], 401)

    def test_discovery(self):
        status, body = self.get(self.token)
        self.assertEqual((status, json.loads(body)), (200, {"data": [{"id": MODEL}]}))

    def test_untrusted_origin_and_host(self):
        self.assertEqual(self.get(self.token, Origin="https://example.invalid")[0], 403)
        self.assertEqual(self.get(self.token, Host="example.invalid")[0], 403)

    def test_wrong_model(self):
        self.assertEqual(self.post(model="unknown", scenario="stream")[0], 400)

    def test_proposal_is_data_and_result_is_bound(self):
        status, body = self.post(scenario="propose")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["tool_calls"][0]["arguments"], {"values": [2, 3]})
        self.assertEqual(self.post(scenario="result", tool_result={"id": "wrong", "value": 5})[0], 400)
        self.assertEqual(self.post(scenario="result", tool_result={"id": "call-1", "value": 5})[0], 200)

    def test_stream(self):
        status, body = self.post(scenario="stream")
        self.assertEqual(status, 200)
        self.assertEqual(parse_fixture_stream(body), "fixture")

    def test_missing_or_trailing_terminal(self):
        for data in (b'data: {"delta":"x"}\n\n', b'data: {"delta":"x"}\n\ndata: [DONE]\n\ndata: x\n\n',
                     b'data: {"delta":2}\n\ndata: [DONE]\n\n'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_fixture_stream(data)

    def test_oversized_payload(self):
        self.assertEqual(self.post(scenario="stream", extra="x" * 4200)[0], 413)
