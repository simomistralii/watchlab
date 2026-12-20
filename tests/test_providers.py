from __future__ import annotations

import pytest
from support import (
    FakeTransport,
    ethereum_fixture,
    fixture_bytes,
    fixture_json,
    json_response,
    rpc_method,
)

from watchlab.addresses import validate
from watchlab.http import HttpClient, Response
from watchlab.providers import (
    EsploraProvider,
    EthereumProvider,
    ProviderError,
    SolanaProvider,
    format_amount,
)

BTC = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
ETH = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"
SOL = "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk"


def http(handler, *, retries: int = 0) -> HttpClient:  # type: ignore[no-untyped-def]
    return HttpClient(FakeTransport(handler), max_retries=retries)


def esplora_handler(method: str, url: str, body: bytes | None) -> Response:
    if "blockstream" in url:
        return Response(200, {}, fixture_bytes("bitcoin_blockstream.json"), url)
    raise AssertionError(f"unexpected url {url}")


def test_bitcoin_balance_from_a_recorded_response() -> None:
    provider = EsploraProvider("blockstream", "https://blockstream.info/api", http(esplora_handler))
    balance = provider.fetch(validate(BTC))
    assert balance.amount == 5788500744
    assert balance.formatted == "57.88500744"
    assert balance.unit == "BTC"
    assert balance.decimals == 8
    assert balance.unconfirmed == 0
    assert balance.provider == "blockstream"


def test_bitcoin_pending_amount_is_reported_separately() -> None:
    payload = fixture_json("bitcoin_blockstream.json")
    payload["mempool_stats"]["funded_txo_sum"] = 250000
    provider = EsploraProvider(
        "blockstream",
        "https://blockstream.info/api",
        http(lambda method, url, body: json_response(payload)),
    )
    balance = provider.fetch(validate(BTC))
    assert balance.amount == 5788500744
    assert balance.unconfirmed == 250000
    assert balance.unconfirmed_formatted == "0.0025"


def test_bitcoin_http_error_becomes_a_provider_error() -> None:
    provider = EsploraProvider(
        "blockstream",
        "https://blockstream.info/api",
        http(lambda method, url, body: json_response({"error": "nope"}, status=503)),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(BTC))
    assert caught.value.status == 503
    assert caught.value.provider == "blockstream"


@pytest.mark.parametrize(
    "payload",
    [
        {"address": BTC},
        {"chain_stats": {"funded_txo_sum": "lots"}},
        [],
    ],
)
def test_bitcoin_malformed_response_is_not_a_zero(payload: object) -> None:
    provider = EsploraProvider(
        "blockstream",
        "https://blockstream.info/api",
        http(lambda method, url, body: json_response(payload)),
    )
    with pytest.raises(ProviderError):
        provider.fetch(validate(BTC))


def ethereum_handler(method: str, url: str, body: bytes | None) -> Response:
    name = rpc_method(body)
    return Response(200, {}, fixture_bytes(ethereum_fixture(name)), url)


def test_ethereum_balance_and_block_number() -> None:
    provider = EthereumProvider(
        "publicnode",
        "https://ethereum-rpc.publicnode.com",
        http(ethereum_handler),
    )
    balance = provider.fetch(validate(ETH))
    assert balance.formatted == "5.974594554434635565"
    assert balance.unit == "ETH"
    assert balance.decimals == 18
    assert balance.height == int("0x196ee33", 16)


def test_ethereum_rpc_error_is_reported_with_its_message() -> None:
    payload = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "invalid argument"}}
    provider = EthereumProvider(
        "publicnode",
        "https://ethereum-rpc.publicnode.com",
        http(lambda method, url, body: json_response(payload)),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(ETH))
    assert "-32602" in str(caught.value)
    assert "invalid argument" in str(caught.value)


def test_ethereum_non_hex_result_is_rejected() -> None:
    payload = {"jsonrpc": "2.0", "id": 1, "result": "five ether"}
    provider = EthereumProvider(
        "publicnode",
        "https://ethereum-rpc.publicnode.com",
        http(lambda method, url, body: json_response(payload)),
    )
    with pytest.raises(ProviderError):
        provider.fetch(validate(ETH))


def solana_handler(method: str, url: str, body: bytes | None) -> Response:
    assert rpc_method(body) == "getBalance"
    return Response(200, {}, fixture_bytes("solana_getBalance.json"), url)


def test_solana_balance_and_slot() -> None:
    provider = SolanaProvider(
        "solana-mainnet",
        "https://api.mainnet-beta.solana.com",
        http(solana_handler),
    )
    balance = provider.fetch(validate(SOL))
    assert balance.amount == 2601258151
    assert balance.formatted == "2.601258151"
    assert balance.unit == "SOL"
    assert balance.decimals == 9
    assert balance.height == 483634846


def test_solana_rpc_error_is_reported() -> None:
    payload = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "Invalid param"}}
    provider = SolanaProvider(
        "solana-mainnet",
        "https://api.mainnet-beta.solana.com",
        http(lambda method, url, body: json_response(payload)),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(SOL))
    assert "Invalid param" in str(caught.value)


@pytest.mark.parametrize(
    ("amount", "decimals", "expected"),
    [
        (0, 8, "0"),
        (1, 8, "0.00000001"),
        (100000000, 8, "1"),
        (5788500744, 8, "57.88500744"),
        (2601258151, 9, "2.601258151"),
        (10**18, 18, "1"),
        (1234500000000000000, 18, "1.2345"),
    ],
)
def test_amount_formatting_has_no_float_rounding(amount: int, decimals: int, expected: str) -> None:
    assert format_amount(amount, decimals) == expected


def test_ethereum_http_error_becomes_a_provider_error() -> None:
    provider = EthereumProvider(
        "publicnode",
        "https://ethereum-rpc.publicnode.com",
        http(lambda method, url, body: json_response({"error": "down"}, status=503)),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(ETH))
    assert caught.value.status == 503


def test_ethereum_non_json_answer_becomes_a_provider_error() -> None:
    from watchlab.http import Response

    provider = EthereumProvider(
        "publicnode",
        "https://ethereum-rpc.publicnode.com",
        http(lambda method, url, body: Response(200, {}, b"<html>", url)),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(ETH))
    assert "invalid JSON" in str(caught.value)


def test_ethereum_response_without_a_result_is_a_provider_error() -> None:
    provider = EthereumProvider(
        "publicnode",
        "https://ethereum-rpc.publicnode.com",
        http(lambda method, url, body: json_response({"jsonrpc": "2.0", "id": 1})),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(ETH))
    assert "no result" in str(caught.value)


def test_ethereum_missing_block_number_still_returns_a_balance() -> None:
    def handler(method: str, url: str, body: bytes | None):
        if rpc_method(body) == "eth_blockNumber":
            return json_response({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "busy"}})
        if rpc_method(body) == "eth_chainId":
            return json_response({"jsonrpc": "2.0", "id": 1, "result": "0x1"})
        return json_response({"jsonrpc": "2.0", "id": 1, "result": "0x10"})

    provider = EthereumProvider(
        "publicnode",
        "https://ethereum-rpc.publicnode.com",
        http(handler),
    )
    balance = provider.fetch(validate(ETH))
    assert balance.amount == 16
    assert balance.height is None


def test_solana_http_error_becomes_a_provider_error() -> None:
    provider = SolanaProvider(
        "solana-mainnet",
        "https://api.mainnet-beta.solana.com",
        http(lambda method, url, body: json_response({"error": "down"}, status=429)),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(SOL))
    assert caught.value.status == 429


def test_solana_missing_value_is_a_provider_error() -> None:
    provider = SolanaProvider(
        "solana-mainnet",
        "https://api.mainnet-beta.solana.com",
        http(lambda method, url, body: json_response({"jsonrpc": "2.0", "result": {}})),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(SOL))
    assert "value" in str(caught.value)


def test_bitcoin_non_json_answer_becomes_a_provider_error() -> None:
    from watchlab.http import Response

    provider = EsploraProvider(
        "blockstream",
        "https://blockstream.info/api",
        http(lambda method, url, body: Response(200, {}, b"not json", url)),
    )
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(BTC))
    assert "invalid JSON" in str(caught.value)


def test_bitcoin_network_failure_becomes_a_provider_error() -> None:
    from watchlab.http import TransportError

    def fail(method: str, url: str, body: bytes | None) -> None:
        raise TransportError("connection refused")

    provider = EsploraProvider("blockstream", "https://blockstream.info/api", http(fail))
    with pytest.raises(ProviderError) as caught:
        provider.fetch(validate(BTC))
    assert "connection refused" in str(caught.value)
