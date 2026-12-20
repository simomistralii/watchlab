from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import validate as validate_schema
from support import (
    FakeClock,
    FakeTransport,
    ethereum_fixture,
    fixture_bytes,
    json_response,
    rpc_method,
)

from watchlab import cli
from watchlab.client import Client
from watchlab.http import Response

BTC = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
ETH = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"
SEED = " ".join(["abandon"] * 11 + ["about"])


SCHEMA_PATH = Path(__file__).parents[1] / "docs" / "schema.json"


def assert_json_schema(payload: dict[str, object]) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validate_schema(instance=payload, schema=schema)


def recorded(name: str, url: str) -> Response:
    return Response(200, {}, fixture_bytes(name), url)


def handler(method: str, url: str, body: bytes | None) -> Response:
    if "blockstream" in url:
        return recorded("bitcoin_blockstream.json", url)
    if "mempool" in url:
        return recorded("bitcoin_mempool.json", url)
    if "publicnode" in url or "cloudflare" in url:
        return recorded(ethereum_fixture(rpc_method(body)), url)
    if "solana" in url:
        return recorded("solana_getBalance.json", url)
    raise AssertionError(f"unexpected url {url}")


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> FakeTransport:
    transport = FakeTransport(handler)
    clock = FakeClock()

    def build(args: object) -> Client:
        return Client(transport=transport, min_request_interval=0, sleep=clock.sleep, clock=clock)

    monkeypatch.setattr(cli, "_client", build)
    return transport


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == "watchlab 0.1.0"


def test_help_without_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    assert "watchlab validate" in out
    assert "Public addresses only" in out


def test_balance_table(offline: FakeTransport, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([BTC, ETH]) == 0
    captured = capsys.readouterr()
    assert "57.88500744 BTC" in captured.out
    assert "5.974594554434635565 ETH" in captured.out
    assert "p2pkh" in captured.out
    assert "blockstream" in captured.out
    assert "not a value in money" in captured.err


def test_balance_json(offline: FakeTransport, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--json", BTC]) == 0
    payload = json.loads(capsys.readouterr().out)
    result = payload["results"][0]
    assert result["chain"] == "bitcoin"
    assert result["kind"] == "p2pkh"
    assert result["balance"]["amount"] == 5788500744
    assert result["balance"]["formatted"] == "57.88500744"
    assert result["balance"]["provider"] == "blockstream"
    assert_json_schema(payload)


def test_unavailable_balance_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    transport = FakeTransport(lambda method, url, body: json_response({"error": "down"}, status=502))
    monkeypatch.setattr(
        cli,
        "_client",
        lambda args: Client(transport=transport, max_retries=0, min_request_interval=0),
    )
    assert cli.main([BTC]) == 1
    out = capsys.readouterr().out
    assert "unavailable" in out
    assert "0 BTC" not in out


def test_validate_ok(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", BTC, ETH]) == 0
    out = capsys.readouterr().out
    assert out.count("ok") == 2
    assert "p2pkh" in out and "account" in out


def test_validate_refuses_and_hides_a_seed_phrase(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", SEED]) == 1
    out = capsys.readouterr().out
    assert "refused" in out
    assert "seed phrase" in out
    assert "abandon abandon" not in out
    assert "abandon" not in out


def test_validate_invalid_address(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", "nope"]) == 1
    assert "invalid" in capsys.readouterr().out


def test_validate_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", "--json", BTC]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["results"][0]["valid"] is True
    assert payload["results"][0]["address"] == BTC
    assert_json_schema(payload)



def test_balance_json_invalid_result_matches_schema(
    offline: FakeTransport, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--json", "nope"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert_json_schema(payload)


def test_balance_json_refused_result_matches_schema_and_hides_input(
    offline: FakeTransport, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--json", SEED]) == 1
    payload = json.loads(capsys.readouterr().out)
    result = payload["results"][0]
    assert result["refused"] is True
    assert "input" not in result
    assert "abandon" not in json.dumps(payload)
    assert_json_schema(payload)


def test_validate_json_invalid_result_matches_schema(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["validate", "--json", "nope"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert_json_schema(payload)


def test_validate_json_refused_result_matches_schema_and_hides_input(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["validate", "--json", SEED]) == 1
    payload = json.loads(capsys.readouterr().out)
    result = payload["results"][0]
    assert result["refused"] is True
    assert "input" not in result
    assert "abandon" not in json.dumps(payload)
    assert_json_schema(payload)


def test_providers_listing(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["providers"]) == 0
    out = capsys.readouterr().out
    for endpoint in ("blockstream.info", "mempool.space", "publicnode", "solana"):
        assert endpoint in out


def test_providers_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["providers", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    chains = {item["chain"] for item in payload["providers"]}
    from watchlab.chains import ALL_CHAINS

    assert chains == set(ALL_CHAINS)
    assert {"bitcoin", "ethereum", "bnb", "polygon", "solana"} <= chains


def test_balance_quiet_only_suppresses_the_note(offline, capsys):
    address = "1BoatSLRHtKNngkdXEeobR76b53LETtpyT"
    status = cli.main(["balance", address])
    normal = capsys.readouterr()
    assert cli.NOTE in normal.err
    assert cli.main(["balance", "--quiet", address]) == status
    quiet = capsys.readouterr()
    assert quiet.out == normal.out
    assert quiet.err == ""
    assert cli.main(["balance", "--json", "--quiet", address]) == status
    assert json.loads(capsys.readouterr().out)["results"]
