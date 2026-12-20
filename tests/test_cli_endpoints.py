import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from support import FakeTransport, fixture_bytes

from watchlab import cli
from watchlab.http import Response

BTC = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
ENV = "WATCHLAB_BITCOIN_ENDPOINTS"


def recorded(method: str, url: str, body: bytes | None) -> Response:
    return Response(200, {}, fixture_bytes("bitcoin_blockstream.json"), url)


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.http = FakeTransport(recorded)
        self.out = io.StringIO()
        self.err = io.StringIO()

    def invoke(self, env, *args):
        with (
            patch.dict(os.environ, env, clear=True),
            patch("watchlab.http.UrllibTransport", return_value=self.http),
            redirect_stdout(self.out),
            redirect_stderr(self.err),
        ):
            return cli.main(args)

    def test_selected_endpoint_and_notice_once(self):
        endpoints = "first=https://one.example,local=http://localhost:3000/api"
        self.assertEqual(self.invoke({ENV: endpoints}, BTC, BTC, "--provider", "local", "--json"), 0)
        self.assertEqual(self.http.calls, [("GET", f"http://localhost:3000/api/address/{BTC}", None)])
        data = json.loads(self.out.getvalue())
        self.assertIn("trusted", data["notice"])
        for row in data["results"]:
            self.assertEqual(row["balance"]["endpoint"], "http://localhost:3000/api")
            self.assertEqual(row["balance"]["amount"], 5788500744)

    def test_quiet_table_still_identifies_source(self):
        self.assertEqual(self.invoke({ENV: "node=https://node.example"}, BTC, BTC, "--quiet"), 0)
        self.assertIn("https://node.example", self.out.getvalue())
        self.assertEqual(self.out.getvalue().count("trusted"), 1)

    def test_invalid_settings_stop_before_request(self):
        for value in ("node=ftp://host", "bad", "x=https://", "a=http://x,a=http://y",
                      "x=http://host:bad", "x=https://user:secret@host", ""):
            with self.subTest(value=value), self.assertRaises(SystemExit) as error:
                self.invoke({ENV: value}, BTC)
            self.assertEqual(error.exception.code, 2)
        self.assertIn("ftp", self.err.getvalue())
        self.assertNotIn("secret", self.err.getvalue())
        self.assertEqual(self.http.calls, [])

    def test_other_chains_and_defaults(self):
        env = {"WATCHLAB_ETHEREUM_ENDPOINTS": "eth=https://eth.example",
               "WATCHLAB_SOLANA_ENDPOINTS": "sol=http://localhost:8899"}
        self.assertEqual(self.invoke(env, "providers", "--json"), 0)
        providers = json.loads(self.out.getvalue())["providers"]
        self.assertEqual([p["name"] for p in providers], ["blockstream", "mempool.space", "eth", "sol"])

    def test_defaults_unchanged(self):
        self.assertEqual(self.invoke({}, BTC, "--json"), 0)
        data = json.loads(self.out.getvalue())
        self.assertNotIn("notice", data)
        self.assertNotIn("endpoint", data["results"][0]["balance"])
        self.assertTrue(self.http.calls[0][1].startswith("https://blockstream.info/"))

    def test_validation_ignores_endpoint_settings(self):
        self.assertEqual(self.invoke({ENV: "bad"}, "validate", BTC), 0)
        self.assertEqual(self.http.calls, [])

    def test_refused_input_never_reaches_override(self):
        phrase = " ".join(["abandon"] * 11 + ["about"])
        self.assertEqual(self.invoke({ENV: "node=https://node.example"}, phrase, "--json"), 1)
        self.assertTrue(json.loads(self.out.getvalue())["results"][0]["refused"])
        self.assertNotIn(phrase, self.out.getvalue())
        self.assertEqual(self.http.calls, [])
