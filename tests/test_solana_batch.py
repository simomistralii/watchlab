"""Replay the recorded getBalance result in a batch with a second, synthetic reply."""

import json
import unittest

from support import FakeClock, FakeTransport, fixture_json, json_response

from watchlab.client import Client

FIRST = "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk"
SECOND = "So11111111111111111111111111111111111111112"
URL = "https://rpc.example.test/"
RECORDED = fixture_json("solana_getBalance.json")
OTHER = {"jsonrpc": "2.0", "id": 2, "result": {"value": 42}}


class SolanaBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.reply: object = [OTHER, RECORDED]
        self.transport = FakeTransport(lambda method, url, body: json_response(self.reply))
        self.client = Client(
            endpoints={"solana": [("local", URL)]},
            transport=self.transport,
            clock=self.clock,
            sleep=self.clock.sleep,
        )

    def test_reordered_batch_and_cache(self) -> None:
        rows = self.client.balances([FIRST, "invalid", SECOND])
        self.assertEqual(self.transport.urls, [URL])
        amounts = [row.balance.amount if row.balance else None for row in rows]
        self.assertEqual(amounts, [2601258151, None, 42])
        self.assertEqual(rows[0].balance.height, 483634846)
        self.assertEqual(
            json.loads(self.transport.calls[0][2]),
            [
                {
                    "jsonrpc": "2.0",
                    "id": i,
                    "method": "getBalance",
                    "params": [key, {"commitment": "finalized"}],
                }
                for i, key in enumerate([FIRST, SECOND], 1)
            ],
        )
        self.assertTrue(self.client.balance(SECOND).cached)
        self.assertEqual(self.transport.urls, [URL])

    def test_single_and_rate_limit(self) -> None:
        self.reply = RECORDED
        self.assertTrue(self.client.balances([FIRST])[0].ok)
        self.assertEqual(json.loads(self.transport.calls[0][2])["method"], "getBalance")
        self.reply = [OTHER, RECORDED]
        self.assertTrue(all(row.ok for row in self.client.balances([FIRST, SECOND], use_cache=False)))
        self.assertEqual(self.clock.sleeps, [1.0])

    def test_error_or_missing_reply_is_never_a_balance(self) -> None:
        for extra in ([], [{"jsonrpc": "2.0", "id": 2, "error": {"code": -1, "message": "busy"}}]):
            self.reply = [RECORDED, *extra]
            good, bad = self.client.balances([FIRST, SECOND], use_cache=False)
            self.assertTrue(good.ok)
            self.assertIsNone(bad.balance)
            self.assertIn(SECOND, bad.error)

    def test_invalid_batch_names_each_affected_address(self) -> None:
        for self.reply in (None, [RECORDED, RECORDED], [OTHER, {"id": True, "result": {"value": 0}}]):
            rows = self.client.balances([FIRST, SECOND], use_cache=False)
            for key, row in zip([FIRST, SECOND], rows, strict=True):
                self.assertIsNone(row.balance)
                self.assertIn(key, row.error)

    def test_duplicates_and_cached_rows_keep_their_positions(self) -> None:
        first, second, repeated = self.client.balances([FIRST, SECOND, FIRST])
        self.assertEqual(len(json.loads(self.transport.calls[0][2])), 2)
        self.assertEqual(first.balance.amount, repeated.balance.amount)
        self.assertTrue(repeated.balance.cached)
        self.assertEqual(second.balance.amount, 42)
        self.assertTrue(all(row.balance.cached for row in self.client.balances([SECOND, FIRST])))
        self.assertEqual(self.transport.urls, [URL])

    def test_http_failure_preserves_addresses(self) -> None:
        self.transport.handler = lambda method, url, body: json_response({}, status=400)
        rows = self.client.balances([FIRST, SECOND])
        self.assertEqual(self.transport.urls, [URL])
        for key, row in zip([FIRST, SECOND], rows, strict=True):
            self.assertIn(key, row.error)
            self.assertIsNone(row.balance)
