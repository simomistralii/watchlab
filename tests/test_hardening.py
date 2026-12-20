"""Regression tests for the review of 2026-12-20.

Each test pins a hole that was open before: key material that slipped past the
refusal gate and was echoed back as an "invalid address", endpoint answers that
crashed the client or printed a negative balance, and option values that were
accepted and then failed somewhere deeper.
"""

from __future__ import annotations

import io
import json
import os
import urllib.request
from pathlib import Path

import pytest
from support import FakeClock, FakeTransport, json_response, no_limit

from watchlab import base58, cli
from watchlab.addresses import detect
from watchlab.client import Client
from watchlab.guard import KeyMaterialRefused, refusal_reason, seed_words
from watchlab.http import (
    MAX_RESPONSE_BYTES,
    HttpClient,
    HttpError,
    TransportError,
    _HttpsOnlyRedirects,
    _read_limited,
    _retry_after,
    printable,
)
from watchlab.providers import EsploraProvider, EthereumProvider, ProviderError, SolanaProvider

ABOUT_WORDS = ["abandon"] * 11 + ["about"]

# ------------------------------------------------------------------ the guard


@pytest.mark.parametrize(
    "text",
    [
        # Numbered, comma separated, one per line: how wallets display a phrase.
        ", ".join(ABOUT_WORDS),
        ",".join(ABOUT_WORDS),
        " ".join(f"{index}. {word}" for index, word in enumerate(ABOUT_WORDS, 1)),
        " ".join(f"{index}.{word}" for index, word in enumerate(ABOUT_WORDS, 1)),
        " ".join(f"{index}) {word}" for index, word in enumerate(ABOUT_WORDS, 1)),
        "\n".join(ABOUT_WORDS),
        "\t".join(ABOUT_WORDS) + "\n",
        # BIP-39 French and Spanish lists have accents; Japanese uses U+3000.
        " ".join(["abaisser"] * 11 + ["élève"]),
        " ".join(["ábaco"] * 11 + ["abdomen"]),
        "\u3000".join(["あいこくしん"] * 11 + ["あおぞら"]),
        " ".join(["的"] * 12),
        # Electrum's older 13-word seeds and Monero's 25.
        " ".join(["abandon"] * 13),
        " ".join(["abandon"] * 25),
        " ".join(word.upper() for word in ABOUT_WORDS),
    ],
)
def test_every_way_a_seed_phrase_is_written_is_refused(text: str) -> None:
    reason = refusal_reason(text)
    assert reason is not None, text
    assert "seed phrase" in reason


def test_any_list_of_twelve_or_more_words_is_refused() -> None:
    for count in (12, 14, 16, 30):
        assert refusal_reason(" ".join(["abandon"] * count)) == f"this looks like a {count}-word seed phrase"


@pytest.mark.parametrize(
    "text",
    [
        " ".join(["abandon"] * 11),
        "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
        "send 1 btc to 1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa now please ok fine yes",
    ],
)
def test_word_lists_of_other_lengths_and_addresses_are_not_seed_phrases(text: str) -> None:
    reason = refusal_reason(text)
    assert reason is None or "seed phrase" not in reason


def test_a_phrase_split_over_entries_is_joined_and_refused() -> None:
    from watchlab.guard import join_word_runs

    words = ABOUT_WORDS
    btc = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
    joined = join_word_runs([btc, *words, btc])
    assert joined == [btc, " ".join(words), btc]
    assert refusal_reason(joined[1]) is not None
    assert join_word_runs(["nope", btc, "also"]) == ["nope", btc, "also"]
    numbered = [f"{index}. {word}" for index, word in enumerate(words, 1)]
    assert len(join_word_runs(numbered)) == 1


def test_an_unquoted_phrase_on_the_command_line_is_refused_not_echoed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["validate", *ABOUT_WORDS]) == 1
    assert cli.main(["validate", "--json", "abandon", "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"]) == 1
    out = capsys.readouterr().out
    assert "abandon" not in out
    assert "refused" in out
    assert "<words, not echoed>" in out


def test_a_phrase_one_word_per_line_in_a_watchlist_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    watchlist = tmp_path / "watchlist.txt"
    lines = ["# mine", "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa", *ABOUT_WORDS]
    watchlist.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert cli.main(["validate", "--file", str(watchlist)]) == 1
    out = capsys.readouterr().out
    assert "abandon" not in out
    statuses = [line.split()[0] for line in out.splitlines()[1:]]
    assert statuses == ["ok", "refused"]


def test_seed_words_drops_numbering_and_rejects_mixed_tokens() -> None:
    assert seed_words("1. abandon 2) about") == ["abandon", "about"]
    assert seed_words("abandon 1A1zP1eP5Q") is None
    assert seed_words("") == []


def test_a_solana_secret_key_in_base58_is_refused() -> None:
    for _ in range(20):
        secret = base58.encode(os.urandom(64))
        assert refusal_reason(secret) == "this is a Solana secret key (64-byte keypair in Base58)"


@pytest.mark.parametrize("size", [32, 64])
def test_a_key_written_as_a_byte_array_is_refused(size: int) -> None:
    array = json.dumps(list(os.urandom(size)))
    assert refusal_reason(array) == "this is a key written as a byte array"
    assert refusal_reason(array.replace(" ", "")) == "this is a key written as a byte array"


@pytest.mark.parametrize(
    "text",
    ["[1, 2, 3]", "[" + ", ".join(["300"] * 64) + "]", "[" + ", ".join(["true"] * 32) + "]", "[nope"],
)
def test_other_arrays_are_not_keys(text: str) -> None:
    assert refusal_reason(text) is None


def test_testnet_wif_and_bip38_and_mini_keys_are_refused() -> None:
    testnet_wif = base58.check_encode(b"\xef" + bytes(range(1, 33)) + b"\x01")
    assert refusal_reason(testnet_wif) == "this is a Wallet Import Format (WIF) private key"
    # BIP-38 test vector 1 (no EC multiply, no compression).
    assert refusal_reason("6PRVWUbkzzsbcVac2qwfssoUJAN1Xhrg6bNk8J7Nzm5H7kxEbn2Nh2ZoGg") == (
        "this is a BIP-38 encrypted private key"
    )
    # The 22-character mini key from the Bitcoin wiki.
    assert refusal_reason("SzavMBLoXU6kDrqtUVmffv") == "this is a mini private key"
    # Same shape, wrong check byte: not a mini key.
    assert refusal_reason("SzavMBLoXU6kDrqtUVmffw") is None


def test_a_128_hex_keypair_and_a_pem_block_inside_text_are_refused() -> None:
    assert "128-character" in str(refusal_reason("ab" * 64))
    assert "PEM" in str(refusal_reason("key:\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3Bl"))


@pytest.mark.parametrize(
    "address",
    [
        "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
        "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf",
        "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
        "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0",
        "0x9858EfFD232B4033E47d90003D41EC34EcaEda94",
        "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk",
        "11111111111111111111111111111111",
        "So11111111111111111111111111111111111111112",
    ],
)
def test_real_addresses_pass_the_gate(address: str) -> None:
    assert refusal_reason(address) is None
    detect(address)


def test_random_solana_addresses_are_never_mistaken_for_keys() -> None:
    for _ in range(500):
        address = base58.encode(os.urandom(32))
        assert refusal_reason(address) is None, address


def test_the_cli_never_echoes_a_refused_phrase(capsys: pytest.CaptureFixture[str]) -> None:
    phrase = " ".join(f"{index}. {word}" for index, word in enumerate(ABOUT_WORDS, 1))
    assert cli.main(["validate", phrase]) == 1
    assert cli.main(["validate", "--json", phrase]) == 1
    out = capsys.readouterr().out
    assert "abandon" not in out
    assert "refused" in out


def test_the_client_refuses_before_any_request() -> None:
    def explode(method: str, url: str, body: bytes | None) -> None:
        raise AssertionError("refused input reached a provider")

    client = Client(transport=FakeTransport(explode), min_request_interval=0)  # type: ignore[arg-type]
    for text in (",".join(ABOUT_WORDS), base58.encode(os.urandom(64))):
        with pytest.raises(KeyMaterialRefused):
            client.balance(text)


# ------------------------------------------------------------------- http


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "-1", "-0.5", "soon", ""])
def test_a_retry_after_that_is_not_a_wait_is_ignored(value: str) -> None:
    assert _retry_after({"Retry-After": value}) is None


def test_retry_after_zero_and_positive_are_kept() -> None:
    assert _retry_after({"retry-after": "0"}) == 0.0
    assert _retry_after({"Retry-After": "2.5"}) == 2.5


@pytest.mark.parametrize("value", ["nan", "-3", "inf"])
def test_a_nonsense_retry_after_does_not_crash_the_client(value: str) -> None:
    responses = [json_response({}, status=429, headers={"Retry-After": value}), json_response({"ok": 1})]
    clock = FakeClock()
    client = HttpClient(
        FakeTransport(lambda m, u, b: responses.pop(0)),
        max_retries=2,
        limiter=no_limit(clock),
        sleep=clock.sleep,
    )
    assert client.get_json("https://x.example/a") == {"ok": 1}
    assert clock.sleeps == [0.5]


def test_error_bodies_are_stripped_of_terminal_control_codes() -> None:
    error = HttpError(500, "https://x.example/a", "\x1b[2J\x1b]0;pwned\x07boom\r\nagain")
    assert "\x1b" not in str(error)
    assert "\x07" not in str(error)
    assert "boom" in str(error)
    assert printable("a\x00b\x9bc\n\td", 100) == "a b c d"
    assert printable("x" * 50, 10) == "xxxxxxx..."


def test_provider_errors_are_printable() -> None:
    error = ProviderError("p", "RPC error 1: \x1b[31mred\x1b[0m")
    assert "\x1b" not in str(error)
    assert "red" in str(error)


def test_a_huge_response_body_is_refused() -> None:
    assert _read_limited(io.BytesIO(b"x" * 10)) == b"x" * 10
    with pytest.raises(TransportError, match="larger than"):
        _read_limited(io.BytesIO(b"x" * (MAX_RESPONSE_BYTES + 1)))


def test_redirects_may_not_leave_https() -> None:
    handler = _HttpsOnlyRedirects()
    request = urllib.request.Request("https://a.example/x")
    with pytest.raises(TransportError, match="redirect"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://a.example/x")
    followed = handler.redirect_request(request, None, 302, "Found", {}, "https://b.example/x")
    assert followed is not None
    assert followed.full_url == "https://b.example/x"


def test_an_incomplete_read_is_a_transport_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import http.client

    from watchlab.http import UrllibTransport

    def broken(self: object, request: object, data: object = None, timeout: object = None) -> object:
        raise http.client.IncompleteRead(b"part")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", broken)
    with pytest.raises(TransportError, match="IncompleteRead"):
        UrllibTransport().send("GET", "https://x.example/a")


# -------------------------------------------------------------- providers


def _esplora(payload: object) -> EsploraProvider:
    clock = FakeClock()
    http = HttpClient(
        FakeTransport(lambda m, u, b: json_response(payload)), limiter=no_limit(clock), sleep=clock.sleep
    )
    return EsploraProvider("esplora", "https://esplora.example/api", http)


def _rpc(provider: type, payload: object) -> EthereumProvider | SolanaProvider:
    """Answer every call with ``payload``, except the chain-ID check, which says mainnet."""
    from support import rpc_method

    def answer(method: str, url: str, body: bytes | None) -> object:
        if rpc_method(body) == "eth_chainId":
            return json_response({"jsonrpc": "2.0", "id": 1, "result": "0x1"})
        return json_response(payload)

    clock = FakeClock()
    http = HttpClient(FakeTransport(answer), limiter=no_limit(clock), sleep=clock.sleep)  # type: ignore[arg-type]
    return provider("rpc", "https://rpc.example", http)  # type: ignore[no-any-return]


BTC = detect("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")
ETH = detect("0x9858EfFD232B4033E47d90003D41EC34EcaEda94")
SOL = detect("HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk")


def _stats(funded: object, spent: object) -> dict[str, object]:
    return {"funded_txo_sum": funded, "spent_txo_sum": spent}


@pytest.mark.parametrize(
    "chain_stats",
    [_stats(True, False), _stats(-5, 0), _stats(10, -1), _stats(10.0, 0), _stats("10", 0), _stats(5, 6)],
)
def test_esplora_rejects_totals_that_are_not_a_balance(chain_stats: dict[str, object]) -> None:
    provider = _esplora({"chain_stats": chain_stats, "mempool_stats": _stats(0, 0)})
    with pytest.raises(ProviderError):
        provider.fetch(BTC)


def test_esplora_still_reports_a_pending_outgoing_payment() -> None:
    provider = _esplora({"chain_stats": _stats(100, 0), "mempool_stats": _stats(0, 30)})
    balance = provider.fetch(BTC)
    assert balance.amount == 100
    assert balance.unconfirmed == -30


@pytest.mark.parametrize(
    "result", ["-0x10", "0x", "10", " 0x10", "0x1_0", "0x\uff11", "0xg", "0x" + "f" * 65, 16, None]
)
def test_ethereum_accepts_only_a_0x_hex_quantity(result: object) -> None:
    provider = _rpc(EthereumProvider, {"jsonrpc": "2.0", "id": 1, "result": result})
    with pytest.raises(ProviderError):
        provider.fetch(ETH)


def test_ethereum_reads_a_valid_quantity() -> None:
    from support import rpc_method

    def answer(method: str, url: str, body: bytes | None) -> object:
        result = "0x1" if rpc_method(body) == "eth_chainId" else "0xDE0B6B3A7640000"
        return json_response({"jsonrpc": "2.0", "id": 1, "result": result})

    clock = FakeClock()
    http = HttpClient(FakeTransport(answer), limiter=no_limit(clock), sleep=clock.sleep)  # type: ignore[arg-type]
    assert EthereumProvider("rpc", "https://rpc.example", http).fetch(ETH).formatted == "1"


@pytest.mark.parametrize("value", [True, -1, 1.5, "5", None])
def test_solana_rejects_a_value_that_is_not_lamports(value: object) -> None:
    provider = _rpc(SolanaProvider, {"jsonrpc": "2.0", "result": {"context": {"slot": 1}, "value": value}})
    with pytest.raises(ProviderError):
        provider.fetch(SOL)


def test_solana_ignores_a_slot_that_is_not_a_slot() -> None:
    provider = _rpc(SolanaProvider, {"jsonrpc": "2.0", "result": {"context": {"slot": True}, "value": 7}})
    balance = provider.fetch(SOL)
    assert balance.amount == 7
    assert balance.height is None


# -------------------------------------------------------------------- cli


@pytest.mark.parametrize(
    "argv",
    [
        ["--timeout", "-1", "x"],
        ["--timeout", "0", "x"],
        ["--timeout", "nan", "x"],
        ["--timeout", "soon", "x"],
        ["--retries", "-1", "x"],
        ["--retries", "11", "x"],
        ["--retries", "two", "x"],
        ["--cache-ttl", "-5", "x"],
        ["--cache-ttl", "inf", "x"],
    ],
)
def test_bad_option_values_are_usage_errors(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(argv)
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    assert "must be" in err or "not a" in err, err
    assert "Traceback" not in err


def test_an_invalid_address_is_echoed_without_control_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", "bad\x1b[2Jaddress"]) == 1
    assert "\x1b" not in capsys.readouterr().out
