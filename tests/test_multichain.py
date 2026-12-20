"""More chains, your own node, and history.

The node answers here are written from the JSON-RPC and Esplora documentation
(Ethereum's execution API, Solana's RPC reference, Bitcoin Core's
``scantxoutset``, Blockstream's Esplora API), in the shapes those documents
give. They are not recordings of a live endpoint.
"""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from support import FakeClock, FakeTransport, json_response, no_limit, rpc_method

from watchlab import chains, cli
from watchlab.addresses import InvalidAddress, validate
from watchlab.client import Client
from watchlab.http import HttpClient, HttpError, Response
from watchlab.providers import (
    BitcoinCoreProvider,
    EsploraProvider,
    EvmProvider,
    ProviderError,
    SolanaProvider,
)
from watchlab.providers.bitcoin import split_credentials
from watchlab.providers.ethereum import TRANSFER_TOPIC

ETH = "0x9858EfFD232B4033E47d90003D41EC34EcaEda94"
OTHER = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"
TOKEN = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
BTC = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
SOL = "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk"
SIGNATURE = "5" * 87
HISTORY_SCHEMA = json.loads(
    (Path(__file__).parents[1] / "docs" / "history-schema.json").read_text(encoding="utf-8")
)


def _http(handler: Any) -> HttpClient:
    clock = FakeClock()
    return HttpClient(FakeTransport(handler), limiter=no_limit(clock), sleep=clock.sleep)


def _rpc_answer(result: Any) -> Response:
    return json_response({"jsonrpc": "2.0", "id": 1, "result": result})


def _schema(payload: Any) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(instance=payload, schema=HISTORY_SCHEMA)


# ------------------------------------------------------------- the chain table


def test_every_evm_chain_has_a_distinct_chain_id_and_https_endpoints() -> None:
    ids = [spec.chain_id for spec in chains.CHAIN_SPECS if spec.family == chains.EVM_FAMILY]
    assert len(ids) == len(set(ids)) == len(chains.EVM_CHAINS) >= 7
    assert dict(zip(chains.EVM_CHAINS, ids, strict=True)) == {
        "ethereum": 1,
        "bnb": 56,
        "polygon": 137,
        "arbitrum": 42161,
        "base": 8453,
        "optimism": 10,
        "avalanche": 43114,
    }
    for spec in chains.CHAIN_SPECS:
        assert spec.endpoints, spec.name
        assert all(url.startswith("https://") for _, url in spec.endpoints), spec.name
        assert len({name for name, _ in spec.endpoints}) == len(spec.endpoints)


def test_names_aliases_and_groups() -> None:
    assert chains.expand("bsc,MATIC") == ["bnb", "polygon"]
    assert chains.expand("evm") == list(chains.EVM_CHAINS)
    assert chains.expand("all") == list(chains.ALL_CHAINS)
    assert chains.canonical(" Arb ") == "arbitrum"
    with pytest.raises(ValueError, match="unknown chain 'dogecoin'"):
        chains.expand("bitcoin,dogecoin")
    with pytest.raises(ValueError, match="no chain"):
        chains.expand(" , ")


def test_an_evm_address_is_valid_on_every_evm_chain_and_no_other() -> None:
    assert validate(ETH).chain == "ethereum"
    assert validate(ETH.lower(), "bnb").chain == "bnb"
    assert validate(ETH, "polygon").value == ETH
    with pytest.raises(InvalidAddress, match="address is ethereum, not solana"):
        validate(ETH, "solana")
    with pytest.raises(InvalidAddress, match="address is bitcoin, not base"):
        validate(BTC, "base")


# -------------------------------------------------------------------- EVM


def _evm(chain_id: str, results: dict[str, Any], calls: list[str] | None = None) -> Any:
    def handler(method: str, url: str, body: bytes | None) -> Response:
        name = rpc_method(body)
        if calls is not None:
            calls.append(name)
        if name == "eth_chainId":
            return _rpc_answer(chain_id)
        value = results[name]
        return value if isinstance(value, Response) else _rpc_answer(value)

    return handler


def test_bnb_balance_is_in_bnb_and_the_chain_id_is_checked_once() -> None:
    calls: list[str] = []
    provider = EvmProvider(
        "bsc",
        "https://bsc.example",
        _http(_evm("0x38", {"eth_getBalance": "0xde0b6b3a7640000", "eth_blockNumber": "0x10"}, calls)),
        chains.SPECS["bnb"],
    )
    address = validate(ETH, "bnb")
    first = provider.fetch(address)
    provider.fetch(address)
    assert (first.chain, first.unit, first.formatted, first.height) == ("bnb", "BNB", "1", 16)
    assert calls.count("eth_chainId") == 1


def test_an_endpoint_on_the_wrong_chain_is_refused() -> None:
    provider = EvmProvider(
        "liar", "https://x.example", _http(_evm("0x1", {"eth_getBalance": "0x5"})), chains.SPECS["polygon"]
    )
    with pytest.raises(ProviderError, match=r"serves chain ID 1, not Polygon PoS \(137\)"):
        provider.fetch(validate(ETH, "polygon"))


@pytest.mark.parametrize("answer", ["1", "0x", None, 137])
def test_a_chain_id_that_is_not_a_quantity_is_refused(answer: Any) -> None:
    provider = EvmProvider("x", "https://x.example", _http(_evm(answer, {})), chains.SPECS["polygon"])
    with pytest.raises(ProviderError, match="did not return a chain ID"):
        provider.fetch(validate(ETH, "polygon"))


def _transfer(
    sender: str, recipient: str, value: int | None, block: int, index: int, tx: str
) -> dict[str, Any]:
    topics = [TRANSFER_TOPIC, "0x" + "0" * 24 + sender[2:].lower(), "0x" + "0" * 24 + recipient[2:].lower()]
    if value is None:
        topics.append("0x" + "0" * 63 + "7")
    return {
        "address": TOKEN.lower(),
        "topics": topics,
        "data": "0x" if value is None else "0x" + f"{value:064x}",
        "blockNumber": hex(block),
        "logIndex": hex(index),
        "transactionHash": "0x" + tx * 64,
        "removed": False,
    }


def test_evm_history_lists_token_transfers_and_the_sent_count() -> None:
    sent_logs = [_transfer(ETH, OTHER, 5_000_000, 1_000, 1, "a")]
    received_logs = [
        _transfer(OTHER, ETH, 7_000_000, 1_010, 0, "b"),
        _transfer(OTHER, ETH, None, 1_005, 3, "c"),
        {**_transfer(OTHER, ETH, 1, 1_011, 0, "d"), "removed": True},
        {"garbage": True},
    ]
    seen_filters: list[Any] = []

    def handler(method: str, url: str, body: bytes | None) -> Response:
        payload = json.loads(body or b"{}")
        name = payload["method"]
        if name == "eth_chainId":
            return _rpc_answer("0x1")
        if name == "eth_getTransactionCount":
            return _rpc_answer("0x2a")
        if name == "eth_blockNumber":
            return _rpc_answer(hex(1_020))
        seen_filters.append(payload["params"][0])
        topics = payload["params"][0]["topics"]
        return _rpc_answer(sent_logs if len(topics) == 2 else received_logs)

    history = EvmProvider("node", "https://x.example", _http(handler)).history(validate(ETH), blocks=100)
    assert history.sent_count == 42
    assert history.source == "node" and history.complete is False
    assert [item.kind for item in history.items] == [
        "token transfer in",
        "nft transfer in",
        "token transfer out",
    ]
    assert [item.amount for item in history.items] == [7_000_000, None, -5_000_000]
    assert history.items[0].counterparty == OTHER
    assert history.items[0].token == TOKEN
    assert "blocks 921 to 1,020 (100 blocks)" in history.coverage
    assert "42 transactions sent in total" in history.coverage
    assert "plain ETH transfers are not indexed" in history.coverage
    assert seen_filters[0]["fromBlock"] == hex(921)
    assert seen_filters[1]["topics"][1] is None


def test_evm_history_narrows_the_window_when_the_node_refuses_it() -> None:
    windows: list[int] = []

    def handler(method: str, url: str, body: bytes | None) -> Response:
        payload = json.loads(body or b"{}")
        name = payload["method"]
        if name == "eth_chainId":
            return _rpc_answer("0x1")
        if name == "eth_getTransactionCount":
            return _rpc_answer("0x0")
        if name == "eth_blockNumber":
            return _rpc_answer(hex(50_000))
        query = payload["params"][0]
        span = int(query["toBlock"], 16) - int(query["fromBlock"], 16) + 1
        windows.append(span)
        if span > 2_000:
            return json_response(
                {"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": "block range too large"}}
            )
        return _rpc_answer([])

    history = EvmProvider("node", "https://x.example", _http(handler)).history(validate(ETH), blocks=20_000)
    assert windows[0] == 20_000
    assert windows[-1] == 1_250
    assert "cut to 1,250 blocks" in history.coverage
    assert history.items == ()


def test_evm_history_does_not_hide_other_errors() -> None:
    handler = _evm(
        "0x1",
        {
            "eth_getTransactionCount": "0x1",
            "eth_blockNumber": "0x10",
            "eth_getLogs": json_response(
                {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "nope"}}
            ),
        },
    )
    with pytest.raises(ProviderError, match="nope"):
        EvmProvider("node", "https://x.example", _http(handler)).history(validate(ETH))


# ---------------------------------------------------------------- Solana


def _signature(index: int) -> str:
    return str(index % 9 + 1) * 88


def test_solana_history_pages_until_the_first_transaction() -> None:
    pages = [
        [
            {"signature": _signature(i), "slot": 100 - i, "blockTime": 1_700_000_000 + i, "err": None}
            for i in range(3)
        ],
        [{"signature": _signature(7), "slot": 90, "blockTime": None, "err": {"InstructionError": [0, "x"]}}],
    ]
    befores: list[Any] = []

    def handler(method: str, url: str, body: bytes | None) -> Response:
        payload = json.loads(body or b"{}")
        befores.append(payload["params"][1].get("before"))
        return _rpc_answer(pages[len(befores) - 1])

    from watchlab.providers import solana as solana_module

    original = solana_module.PAGE
    solana_module.PAGE = 3
    try:
        history = SolanaProvider("sol", "https://x.example", _http(handler)).history(validate(SOL), limit=10)
    finally:
        solana_module.PAGE = original
    assert befores == [None, _signature(2)]
    assert history.complete is True
    assert len(history.items) == 4
    assert history.items[0].time == "2023-11-14T22:13:20Z"
    assert history.items[-1].status == "failed"
    assert history.items[-1].time is None
    assert "every transaction since the address's first (4)" in history.coverage


def test_solana_history_stops_at_the_limit_and_says_so() -> None:
    entries = [{"signature": _signature(i), "slot": 10, "err": None} for i in range(5)]
    provider = SolanaProvider("sol", "https://x.example", _http(lambda m, u, b: _rpc_answer(entries)))
    history = provider.history(validate(SOL), limit=5)
    assert history.complete is False
    assert "the newest 5 transactions" in history.coverage


def test_solana_details_read_the_change_from_the_transaction() -> None:
    def handler(method: str, url: str, body: bytes | None) -> Response:
        if rpc_method(body) == "getSignaturesForAddress":
            return _rpc_answer([{"signature": SIGNATURE, "slot": 5, "err": None}])
        return _rpc_answer(
            {
                "meta": {"preBalances": [10, 2_000_000_000], "postBalances": [9, 1_500_000_000]},
                "transaction": {"message": {"accountKeys": ["Other1111111111111111111111111111", SOL]}},
            }
        )

    history = SolanaProvider("sol", "https://x.example", _http(handler)).history(validate(SOL), details=True)
    assert history.items[0].amount == -500_000_000


# ---------------------------------------------------------------- Bitcoin


def _tx(txid: str, *, out: int = 0, spent: int = 0, height: int | None = 100) -> dict[str, Any]:
    status = {"confirmed": height is not None}
    if height is not None:
        status |= {"block_height": height, "block_time": 1_700_000_000}
    return {
        "txid": txid,
        "status": status,
        "vin": [{"prevout": {"scriptpubkey_address": BTC, "value": spent}}] if spent else [],
        "vout": [
            {"scriptpubkey_address": BTC, "value": out},
            {"scriptpubkey_address": "bc1other", "value": 9},
        ],
    }


def test_esplora_history_pages_and_nets_each_transaction() -> None:
    first = [_tx("f" * 64, out=500, height=None)] + [
        _tx(f"{i:064x}", out=100, height=200 - i) for i in range(25)
    ]
    second = [_tx("e" * 64, spent=40, out=10, height=50)]
    paths: list[str] = []

    def handler(method: str, url: str, body: bytes | None) -> Response:
        paths.append(url.removeprefix("https://esplora.example/api"))
        if url.endswith("/txs"):
            return json_response(first)
        if "/txs/chain/" in url:
            return json_response(second)
        return json_response({"chain_stats": {"tx_count": 26}})

    history = EsploraProvider("esplora", "https://esplora.example/api", _http(handler)).history(
        validate(BTC), limit=100
    )
    assert paths[-1] == f"/address/{BTC}/txs/chain/{24:064x}"
    assert history.source == "indexer" and history.complete is True
    assert history.items[0].status == "pending" and history.items[0].amount == 500
    assert history.items[-1].amount == -30 and history.items[-1].kind == "sent"
    assert "not from a node of your own" in history.coverage


def test_credentials_leave_the_url_and_never_reach_a_message() -> None:
    url, headers = split_credentials("http://alice:s%40cret@127.0.0.1:8332/")
    assert url == "http://127.0.0.1:8332/"
    assert base64.b64decode(headers["Authorization"].split()[1]) == b"alice:s@cret"
    assert split_credentials("https://node.example") == ("https://node.example", {})
    error = HttpError(401, "http://alice:secret@127.0.0.1:8332/", "")
    assert "secret" not in str(error) and "alice" not in str(error)


def _core(result: Any, seen: list[Any] | None = None, status: int = 200) -> BitcoinCoreProvider:
    def handler(method: str, url: str, body: bytes | None) -> Response:
        if seen is not None:
            seen.append(json.loads(body or b"{}"))
        if status != 200:
            return json_response({"result": None, "error": {"code": -1, "message": "no"}}, status=status)
        return Response(200, {}, json.dumps({"result": result, "error": None}).encode(), url)

    return BitcoinCoreProvider("my-node", "http://u:p@127.0.0.1:8332", _http(handler))


def test_bitcoin_core_balance_is_exact_satoshis_from_the_utxo_set() -> None:
    seen: list[Any] = []
    result = {
        "success": True,
        "height": 870_000,
        "unspents": [],
        "total_amount": 0.00012345,
    }
    balance = _core(result, seen).fetch(validate(BTC))
    assert balance.amount == 12_345 and balance.formatted == "0.00012345" and balance.height == 870_000
    assert seen[0]["method"] == "scantxoutset"
    assert seen[0]["params"] == ["start", [f"addr({BTC})"]]


def test_bitcoin_core_decodes_amounts_as_decimals() -> None:
    # 0.1 + 0.2 style float error would break a satoshi count; the node's own digits are kept.
    provider = _core({"success": True, "total_amount": 20999999.97690000, "unspents": []})
    assert provider.fetch(validate(BTC)).amount == 2_099_999_997_690_000
    assert provider._satoshi(Decimal("0.3")) == 30_000_000


@pytest.mark.parametrize("amount", [0.000000001, -1, True, "1", None])
def test_bitcoin_core_rejects_an_amount_that_is_not_whole_satoshis(amount: Any) -> None:
    with pytest.raises(ProviderError, match="whole satoshis"):
        _core({"success": True, "total_amount": amount}).fetch(validate(BTC))


def test_bitcoin_core_explains_a_failed_login_and_an_unfinished_scan() -> None:
    with pytest.raises(ProviderError, match="check the RPC user and password"):
        _core(None, status=401).fetch(validate(BTC))
    with pytest.raises(ProviderError, match="did not finish"):
        _core({"success": False}).fetch(validate(BTC))


def test_bitcoin_core_history_is_the_unspent_outputs_and_says_so() -> None:
    result = {
        "success": True,
        "height": 900,
        "total_amount": 0.0003,
        "unspents": [
            {"txid": "a" * 64, "vout": 1, "amount": 0.0001, "height": 10},
            {"txid": "b" * 64, "vout": 0, "amount": 0.0002, "height": 20},
            {"txid": "nope", "vout": 0, "amount": 1, "height": 1},
        ],
    }
    history = _core(result).history(validate(BTC))
    assert [item.ref for item in history.items] == ["b" * 64 + ":0", "a" * 64 + ":1"]
    assert [item.amount for item in history.items] == [20_000, 10_000]
    assert history.source == "node" and history.complete is False
    assert "not its history" in history.coverage


# ------------------------------------------------------------------ client


def _many_chains(method: str, url: str, body: bytes | None) -> Response:
    """Each EVM endpoint is a host named after its chain ID; polygon's first one lies."""
    host = url.split("//")[1].split("/")[0]
    name = rpc_method(body)
    if name == "eth_chainId":
        if host == "liar.example":
            return _rpc_answer("0x1")
        return _rpc_answer(hex(int(host.split(".")[0])))
    if name == "eth_getBalance":
        return _rpc_answer(hex(int(host.split(".")[0]) * 10**18))
    return _rpc_answer("0x1")


def _offline_client(**extra: Any) -> Client:
    endpoints = {
        spec.name: [("node", f"https://{spec.chain_id}.example")]
        for spec in chains.CHAIN_SPECS
        if spec.family == chains.EVM_FAMILY
    }
    endpoints["polygon"] = [("liar", "https://liar.example"), ("honest", "https://137.example")]
    clock = FakeClock()
    return Client(
        transport=FakeTransport(_many_chains),
        endpoints=endpoints | extra,
        min_request_interval=0,
        sleep=clock.sleep,
        clock=clock,
    )


def test_one_address_on_every_evm_chain() -> None:
    lookups = _offline_client().balances([ETH], chain="evm")
    assert [item.address.chain for item in lookups if item.address] == list(chains.EVM_CHAINS)
    assert all(item.ok for item in lookups)
    polygon = next(item for item in lookups if item.address and item.address.chain == "polygon")
    assert polygon.balance is not None
    assert (polygon.balance.formatted, polygon.balance.unit, polygon.balance.provider) == (
        "137",
        "POL",
        "honest",
    )


def test_a_chain_list_matches_each_address_to_its_own_family() -> None:
    lookups = _offline_client().balances([ETH, BTC], chain="bnb,base")
    assert [(item.address.chain if item.address else None, item.ok) for item in lookups] == [
        ("bnb", True),
        ("base", True),
        (None, False),
    ]
    assert lookups[2].error == "address is bitcoin, not bnb, base"


def test_unknown_chains_in_endpoints_or_lists_are_errors() -> None:
    with pytest.raises(ValueError, match="unknown chain"):
        Client(endpoints={"dogecoin": [("x", "https://x")]})
    with pytest.raises(ValueError, match="unknown chain 'dogecoin'"):
        _offline_client().balances([ETH], chain="dogecoin")


def test_client_history_falls_through_to_the_next_provider() -> None:
    def handler(method: str, url: str, body: bytes | None) -> Response:
        if "bad" in url:
            return json_response({}, status=500)
        return _rpc_answer([{"signature": SIGNATURE, "slot": 1, "err": None}])

    clock = FakeClock()
    client = Client(
        transport=FakeTransport(handler),
        endpoints={"solana": [("bad", "https://bad.example"), ("good", "https://good.example")]},
        min_request_interval=0,
        max_retries=0,
        sleep=clock.sleep,
        clock=clock,
    )
    history = client.history(SOL)
    assert history.provider == "good"
    with pytest.raises(ValueError, match="no provider named 'x'"):
        client.history(SOL, provider="x")


# --------------------------------------------------------------------- cli


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    built: list[Any] = []

    def build(args: Any) -> Client:
        built.append(args)
        rpc = {chain: [("your-node", url)] for chain, url in args.rpc}
        return _offline_client(**rpc)

    monkeypatch.setattr(cli, "_client", build)
    return built


def test_cli_reads_one_address_on_every_evm_chain(
    offline: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--quiet", "--chain", "evm", ETH]) == 0
    rows = capsys.readouterr().out.splitlines()[1:]
    assert [row.split()[0] for row in rows] == list(chains.EVM_CHAINS)
    assert "137 POL" in rows[2]


def test_cli_rpc_options_are_parsed(offline: list[Any]) -> None:
    cli.main(
        [
            "--quiet",
            "--rpc",
            "bitcoin=http://u:p@127.0.0.1:8332",
            "--rpc",
            "BTC=esplora+https://my.example/api",
            "--rpc",
            "bsc=http://127.0.0.1:8545",
            ETH,
        ]
    )
    assert offline[0].rpc == [
        ("bitcoin", "core+http://u:p@127.0.0.1:8332"),
        ("bitcoin", "esplora+https://my.example/api"),
        ("bnb", "http://127.0.0.1:8545"),
    ]


@pytest.mark.parametrize(
    "argv",
    [
        ["--rpc", "bitcoin", ETH],
        ["--rpc", "dogecoin=http://x", ETH],
        ["--rpc", "bnb=ftp://x", ETH],
        ["--chain", "evm,nope", ETH],
        ["history", ETH, "--limit", "0"],
        ["history", ETH, "--blocks", "100001"],
        ["history", ETH, "--chain", "evm"],
        ["history"],
    ],
)
def test_cli_rejects_bad_chain_and_rpc_values(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(argv)
    assert stopped.value.code == 2
    assert "Traceback" not in capsys.readouterr().err


def test_cli_history_table_and_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def handler(method: str, url: str, body: bytes | None) -> Response:
        name = rpc_method(body)
        if name == "eth_chainId":
            return _rpc_answer("0x38")
        if name == "eth_getTransactionCount":
            return _rpc_answer("0x3")
        if name == "eth_blockNumber":
            return _rpc_answer(hex(5_000))
        topics = json.loads(body or b"{}")["params"][0]["topics"]
        return _rpc_answer([] if len(topics) == 2 else [_transfer(OTHER, ETH, 25, 4_990, 0, "c")])

    clock = FakeClock()

    def build(args: Any) -> Client:
        return Client(
            transport=FakeTransport(handler),
            endpoints={"bnb": [("node", "https://bsc.example")]},
            min_request_interval=0,
            sleep=clock.sleep,
            clock=clock,
        )

    monkeypatch.setattr(cli, "_client", build)
    assert cli.main(["history", ETH, "--chain", "bsc", "--blocks", "50"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"bnb  {ETH}"
    assert "source: node (node)" in out
    assert "blocks 4,951 to 5,000 (50 blocks)" in out
    assert "token transfer in" in out and "+25 (raw)" in out and TOKEN in out

    assert cli.main(["history", "--json", ETH, "--chain", "bnb"]) == 0
    payload = json.loads(capsys.readouterr().out)
    _schema(payload)
    assert payload["sent_count"] == 3 and payload["items"][0]["amount"] == 25


def test_cli_history_refuses_and_reports_errors(
    offline: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    phrase = " ".join(["abandon"] * 11 + ["about"])
    assert cli.main(["history", phrase]) == 1
    assert cli.main(["history", "--json", phrase]) == 1
    assert cli.main(["history", "--json", "nope"]) == 1
    out = capsys.readouterr().out
    assert "abandon" not in out
    documents = [json.loads(part + "}") for part in out[out.index("{") :].split("\n}")[:-1]]
    for document in documents:
        _schema(document)
    assert documents[0]["refused"] is True
    assert documents[1]["ok"] is False and documents[1]["input"] == "<words, not echoed>"
