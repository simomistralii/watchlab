"""End to end: watchlab run the way a user runs it.

Every test starts a fresh process in an empty temporary directory outside the
checkout, so nothing passes by importing the source tree by accident. The
package under test is whatever ``sys.executable`` has installed: the editable
install during development, the built wheel in CI (see the last step of
``.github/workflows/ci.yml``, which sets ``WATCHLAB_E2E_INSTALLED``).

No test here reaches the internet. Two local stand-ins take its place:

* a fake HTTPS proxy, which every request from the CLI goes through and which
  refuses every tunnel. It records which hosts the CLI tried to reach, so a
  test can prove that refused input never left the machine and that a failed
  lookup is reported as a failure, never as a zero.
* a fake Esplora and JSON-RPC server on plain HTTP, which the library is
  pointed at through its ``endpoints`` argument, so the real urllib transport
  carries a real request over a real socket and parses a real answer.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import watchlab

REPO = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((REPO / "docs" / "schema.json").read_text(encoding="utf-8"))

BTC = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
P2SH = "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf"
P2WPKH = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
P2TR = "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0"
ETH = "0x9858EfFD232B4033E47d90003D41EC34EcaEda94"
SOL = "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk"
SEED = " ".join(["abandon"] * 11 + ["about"])

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")


# --------------------------------------------------------------------- helpers


def test_the_package_under_test_is_the_installed_one() -> None:
    """In CI the suite runs against the wheel; importing the checkout would be a false pass."""
    if os.environ.get("WATCHLAB_E2E_INSTALLED"):
        assert REPO / "src" not in Path(watchlab.__file__).resolve().parents, watchlab.__file__


def _env(**extra: str) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key.lower() not in ("https_proxy", "http_proxy", "all_proxy", "no_proxy", "pythonpath")
    }
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


def _console_script() -> str:
    found = shutil.which("watchlab", path=str(Path(sys.executable).parent))
    assert found, f"no 'watchlab' script next to {sys.executable}; is the package installed?"
    return found


def run(
    *args: str, cwd: Path, script: bool = False, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the CLI from ``cwd`` as ``python -I -m watchlab`` or as the installed script."""
    argv = [_console_script()] if script else [sys.executable, "-I", "-m", "watchlab"]
    return subprocess.run(
        [*argv, *args],
        cwd=cwd,
        env=env if env is not None else _env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )


def python(code: str, *, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=cwd,
        env=env if env is not None else _env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )


def _schema_check(payload: Any) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(instance=payload, schema=SCHEMA)


class _RefusingProxy(socketserver.ThreadingTCPServer):
    """Reads one CONNECT line per connection, records the host, and refuses."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        self.hosts: list[str] = []
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _ProxyHandler)


class _ProxyHandler(socketserver.StreamRequestHandler):
    server: _RefusingProxy

    def handle(self) -> None:
        line = self.rfile.readline(65536).decode("latin-1").strip()
        while self.rfile.readline(65536).strip():
            pass
        parts = line.split()
        if len(parts) >= 2:
            with self.server.lock:
                self.server.hosts.append(parts[1])
        self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")


@pytest.fixture
def proxy() -> Iterator[_RefusingProxy]:
    server = _RefusingProxy()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _via(proxy: _RefusingProxy) -> dict[str, str]:
    url = f"http://127.0.0.1:{proxy.server_address[1]}"
    return _env(HTTPS_PROXY=url, https_proxy=url, HTTP_PROXY=url, http_proxy=url)


# ---------------------------------------------------------- install and help


@pytest.mark.parametrize("script", [False, True])
def test_version_from_outside_the_checkout(tmp_path: Path, script: bool) -> None:
    result = run("--version", cwd=tmp_path, script=script)
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"watchlab {watchlab.__version__}\n"


@pytest.mark.parametrize("flag", [[], ["-h"], ["--help"], ["help"]])
def test_help_lists_every_command(tmp_path: Path, flag: list[str]) -> None:
    result = run(*flag, cwd=tmp_path)
    assert result.returncode == 0
    for command in ("watchlab ADDRESS", "watchlab validate", "watchlab providers", "--version"):
        assert command in result.stdout
    assert "refuses seed phrases" in result.stdout


# ------------------------------------------------------------------- validate


def test_validate_every_address_kind(tmp_path: Path) -> None:
    result = run("validate", BTC, P2SH, P2WPKH, P2TR, ETH, SOL, cwd=tmp_path)
    assert result.returncode == 0, result.stdout
    kinds = [line.split()[2] for line in result.stdout.splitlines()[1:]]
    assert kinds == ["p2pkh", "p2sh", "p2wpkh", "p2tr", "account", "ed25519"]
    assert result.stderr == ""


def test_validate_json_follows_the_schema(tmp_path: Path) -> None:
    result = run("validate", "--json", BTC, ETH.lower(), "nope", SEED, cwd=tmp_path)
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    _schema_check(payload)
    first, second, third, fourth = payload["results"]
    assert first["valid"] is True and first["kind"] == "p2pkh"
    assert second["address"] == ETH, "the lower-case form comes back checksummed"
    assert third["valid"] is False
    assert fourth == {"refused": True, "reason": fourth["reason"]}
    assert "abandon" not in result.stdout


def test_validate_uppercase_bech32_is_normalised(tmp_path: Path) -> None:
    result = run("validate", "--json", P2WPKH.upper(), cwd=tmp_path)
    assert result.returncode == 0
    assert json.loads(result.stdout)["results"][0]["address"] == P2WPKH


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx", "testnet"),
        ("mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn", "testnet"),
        ("0x9858EfFD232B4033E47d90003D41EC34EcaEdA94", "EIP-55 checksum mismatch"),
        ("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNb", "not a Bitcoin or Solana address"),
        ("bc1zw508d6qejxtdg4y5r3zarvaryvaxxpcs", "witness version 2"),
        ("0x123", "40 hex characters"),
        ("", "empty address"),
    ],
)
def test_validate_explains_what_is_wrong(tmp_path: Path, text: str, fragment: str) -> None:
    result = run("validate", text, cwd=tmp_path)
    assert result.returncode == 1
    assert fragment in result.stdout
    assert "Traceback" not in result.stdout + result.stderr


def test_validate_chain_must_match(tmp_path: Path) -> None:
    ok = run("validate", "--chain", "solana", SOL, cwd=tmp_path)
    wrong = run("validate", "--chain", "ethereum", SOL, cwd=tmp_path)
    assert ok.returncode == 0
    assert wrong.returncode == 1
    assert "address is solana, not ethereum" in wrong.stdout


# ------------------------------------------------------------------- refusal


KEY_SHAPED = [
    SEED,
    "\n".join(SEED.split()),
    " ".join(f"{index}. {word}" for index, word in enumerate(SEED.split(), 1)),
    " ".join(["abaisser"] * 11 + ["élève"]),
    "5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ",
    "0x" + "ab" * 32,
    "6PRVWUbkzzsbcVac2qwfssoUJAN1Xhrg6bNk8J7Nzm5H7kxEbn2Nh2ZoGg",
    "xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPPqjiChkVvvNKmPGJxWUtg6LnF5"
    + "kejMRNNU3TGtRBeJgk33yuGBxrMPHi",
    json.dumps(list(range(64))),
]


@pytest.mark.parametrize("secret", KEY_SHAPED)
def test_key_material_is_refused_unechoed_and_never_sent(
    tmp_path: Path, proxy: _RefusingProxy, secret: str
) -> None:
    for argv in (["validate", secret], [secret], ["--json", secret], ["balance", "--quiet", secret]):
        result = run(*argv, cwd=tmp_path, env=_via(proxy))
        assert result.returncode == 1, argv
        assert "Refused:" in result.stdout or '"refused": true' in result.stdout
        assert "nothing was sent anywhere" in result.stdout
        for fragment in {secret[:12], secret[-12:]}:
            assert fragment not in result.stdout + result.stderr
    assert proxy.hosts == [], "refused input must never reach the network"


def test_a_watchlist_on_stdin_with_a_phrase_one_word_per_line(tmp_path: Path, proxy: _RefusingProxy) -> None:
    watchlist = "\n".join(["# my addresses", BTC, *SEED.split(), SOL, ""])
    result = subprocess.run(
        [sys.executable, "-I", "-m", "watchlab", "--json", "--retries", "0", "-"],
        cwd=tmp_path,
        env=_via(proxy),
        input=watchlist,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    assert result.returncode == 1
    assert "abandon" not in result.stdout + result.stderr
    rows = json.loads(result.stdout)["results"]
    _schema_check({"results": rows})
    assert [row.get("refused", False) for row in rows] == [False, True, False]
    assert "12-word seed phrase" in rows[1]["reason"]
    assert all(
        host.split(":")[0] in ("blockstream.info", "mempool.space", "api.mainnet-beta.solana.com")
        for host in proxy.hosts
    )


def test_a_batch_with_a_refused_row_still_checks_the_others(tmp_path: Path) -> None:
    result = run("validate", BTC, SEED, SOL, cwd=tmp_path)
    assert result.returncode == 1
    statuses = [line.split()[0] for line in result.stdout.splitlines()[1:]]
    assert statuses == ["ok", "refused", "ok"]


# -------------------------------------------------------------- the network


def test_a_failed_lookup_is_an_error_never_a_zero(tmp_path: Path, proxy: _RefusingProxy) -> None:
    result = run("--json", "--retries", "0", BTC, cwd=tmp_path, env=_via(proxy))
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    _schema_check(payload)
    row = payload["results"][0]
    assert row["ok"] is False
    assert "balance" not in row
    assert "blockstream" in row["error"] and "mempool.space" in row["error"]
    assert sorted(proxy.hosts) == ["blockstream.info:443", "mempool.space:443"]


def test_the_table_says_unavailable_and_the_note_goes_to_stderr(
    tmp_path: Path, proxy: _RefusingProxy
) -> None:
    result = run("--retries", "0", ETH, cwd=tmp_path, env=_via(proxy))
    assert result.returncode == 1
    header, row = result.stdout.splitlines()
    assert header.split() == ["CHAIN", "KIND", "ADDRESS", "BALANCE", "PROVIDER"]
    assert "unavailable" in row
    assert " 0 ETH" not in row
    assert "public endpoints" in result.stderr
    quiet = run("--quiet", "--retries", "0", ETH, cwd=tmp_path, env=_via(proxy))
    assert quiet.stderr == ""


def test_provider_flag_limits_which_hosts_are_contacted(tmp_path: Path, proxy: _RefusingProxy) -> None:
    result = run("--provider", "mempool.space", "--retries", "0", BTC, cwd=tmp_path, env=_via(proxy))
    assert result.returncode == 1
    assert proxy.hosts == ["mempool.space:443"]


def test_each_chain_goes_to_its_own_endpoints(tmp_path: Path, proxy: _RefusingProxy) -> None:
    run("--provider", "solana-mainnet", "--retries", "0", SOL, cwd=tmp_path, env=_via(proxy))
    run("--provider", "publicnode", "--retries", "0", ETH, cwd=tmp_path, env=_via(proxy))
    assert proxy.hosts == ["api.mainnet-beta.solana.com:443", "ethereum-rpc.publicnode.com:443"]


def test_an_unknown_provider_is_reported_per_row(tmp_path: Path, proxy: _RefusingProxy) -> None:
    result = run("--provider", "nope", BTC, cwd=tmp_path, env=_via(proxy))
    assert result.returncode == 1
    assert "no provider named 'nope' for bitcoin" in result.stdout
    assert proxy.hosts == []


def test_retries_are_bounded(tmp_path: Path, proxy: _RefusingProxy) -> None:
    started = time.monotonic()
    result = run("--provider", "blockstream", "--retries", "2", BTC, cwd=tmp_path, env=_via(proxy))
    assert result.returncode == 1
    assert proxy.hosts == ["blockstream.info:443"] * 3
    assert time.monotonic() - started < 60


@pytest.mark.parametrize(
    "argv",
    [
        ["--timeout", "0", BTC],
        ["--timeout", "-3", BTC],
        ["--retries", "-1", BTC],
        ["--cache-ttl", "nan", BTC],
        ["--chain", "dogecoin", BTC],
        ["validate"],
        ["validate", "--nope", BTC],
    ],
)
def test_usage_errors_exit_2_without_a_traceback(tmp_path: Path, argv: list[str]) -> None:
    result = run(*argv, cwd=tmp_path)
    assert result.returncode == 2, result.stdout
    assert "Traceback" not in result.stderr
    assert result.stderr.strip().splitlines()[-1].startswith("watchlab")


# -------------------------------------------------------------- providers


def test_providers_table_and_json_agree(tmp_path: Path) -> None:
    table = run("providers", cwd=tmp_path)
    as_json = run("providers", "--json", cwd=tmp_path)
    assert table.returncode == as_json.returncode == 0
    rows = [line.split() for line in table.stdout.splitlines()[1:]]
    providers = json.loads(as_json.stdout)["providers"]
    listed = [[item["chain"], item["name"], item["endpoint"]] for item in providers]
    assert rows == listed
    assert all(endpoint.startswith("https://") for _, _, endpoint in listed)


# ----------------------------------------------- the library over a socket


class _FakeChains(BaseHTTPRequestHandler):
    """Answers like Esplora (GET) and like Ethereum/Solana JSON-RPC (POST)."""

    def log_message(self, *args: object) -> None:
        return None

    def _send(self, status: int, payload: object, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.startswith("/flaky/"):
            self._send(503, {"error": "busy"}, {"Retry-After": "nan"})
            return
        stats = {"funded_txo_sum": 7_000_000_000, "spent_txo_sum": 1_211_499_256}
        self._send(200, {"chain_stats": stats, "mempool_stats": {"funded_txo_sum": 0, "spent_txo_sum": 0}})

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = request["method"]
        if self.path == "/core":
            # Bitcoin Core: Basic auth, amounts as JSON numbers in BTC.
            if self.headers.get("Authorization") != "Basic " + base64.b64encode(b"u:p").decode():
                self._send(401, {"result": None, "error": {"code": -1, "message": "unauthorized"}})
                return
            unspents = [{"txid": "ab" * 32, "vout": 0, "amount": 0.5, "height": 800_000}]
            result = {"success": True, "height": 870_000, "unspents": unspents, "total_amount": 0.5}
            self._send(200, {"result": result, "error": None, "id": "watchlab"})
        elif method == "eth_chainId":
            self._send(200, {"jsonrpc": "2.0", "id": 1, "result": {"/bnb": "0x38"}.get(self.path, "0x1")})
        elif method == "eth_getBalance":
            self._send(200, {"jsonrpc": "2.0", "id": 1, "result": hex(10**18 + 5)})
        elif method == "eth_blockNumber":
            self._send(200, {"jsonrpc": "2.0", "id": 1, "result": "0x1"})
        elif method == "eth_getTransactionCount":
            self._send(200, {"jsonrpc": "2.0", "id": 1, "result": "0x7"})
        elif method == "eth_getLogs":
            self._send(200, {"jsonrpc": "2.0", "id": 1, "result": []})
        elif method == "getBalance":
            result = {"context": {"slot": 9}, "value": 2_500_000_000}
            self._send(200, {"jsonrpc": "2.0", "id": 1, "result": result})
        elif method == "getSignaturesForAddress":
            entries = [{"signature": "4" * 88, "slot": 9, "blockTime": 1_700_000_000, "err": None}]
            self._send(200, {"jsonrpc": "2.0", "id": 1, "result": entries})
        else:
            self._send(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "\x1b[31mno"}})


@pytest.fixture
def chains() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeChains)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_the_library_reads_balances_over_real_sockets(tmp_path: Path, chains: str) -> None:
    code = f"""
import json
from watchlab import Client
client = Client(
    endpoints={{
        "bitcoin": [("flaky", "{chains}/flaky"), ("local-esplora", "{chains}/api")],
        "ethereum": [("local-eth", "{chains}/eth")],
        "solana": [("local-sol", "{chains}/sol")],
    }},
    min_request_interval=0,
    max_retries=1,
)
rows = client.balances(["{BTC}", "{ETH}", "{SOL}", "{SEED}", "nope"])
print(json.dumps({{"results": [row.to_dict() for row in rows]}}))
"""
    result = python(code, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    _schema_check(payload)
    btc, eth, sol, refused, invalid = payload["results"]
    assert btc["balance"]["formatted"] == "57.88500744"
    assert btc["balance"]["provider"] == "local-esplora", "the flaky provider fell through"
    assert eth["balance"]["formatted"] == "1.000000000000000005"
    assert eth["balance"]["height"] == 1
    assert sol["balance"]["formatted"] == "2.5"
    assert sol["balance"]["height"] == 9
    assert refused == {"refused": True, "reason": refused["reason"]}
    assert invalid["ok"] is False


def test_the_readme_library_example_runs(tmp_path: Path, chains: str) -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    start = readme.index("```python\nfrom watchlab import")
    example = readme[start + len("```python\n") : readme.index("```", start + 10)]
    patched = example.replace(
        "client = Client()",
        f'client = Client(min_request_interval=0, endpoints={{"bitcoin": [("x", "{chains}/api")],'
        f' "ethereum": [("y", "{chains}/eth")]}})',
    )
    assert patched != example, "the README example no longer builds a Client()"
    result = python(patched, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "5788500744 BTC"
    assert lines[1] == "57.88500744"
    assert lines[2:] == ["True 1.000000000000000005", lines[3]]
    assert lines[3].startswith("False not a Bitcoin or Solana address")


# ------------------------------------------------- your own node, over sockets


def test_cli_reads_bnb_from_your_own_node(tmp_path: Path, chains: str) -> None:
    result = run("--json", "--rpc", f"bnb={chains}/bnb", "--chain", "bsc", ETH, cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    row = json.loads(result.stdout)["results"][0]
    _schema_check({"results": [row]})
    assert (row["chain"], row["balance"]["unit"], row["balance"]["formatted"]) == (
        "bnb",
        "BNB",
        "1.000000000000000005",
    )
    assert row["balance"]["provider"] == "your-node"


def test_cli_refuses_a_node_that_serves_another_chain(tmp_path: Path, chains: str) -> None:
    result = run("--quiet", "--rpc", f"polygon={chains}/eth", "--chain", "polygon", ETH, cwd=tmp_path)
    assert result.returncode == 1
    assert "serves chain ID 1, not Polygon PoS (137)" in result.stdout
    assert " POL" not in result.stdout.split("unavailable")[0].split(ETH)[-1]


def test_cli_reads_bitcoin_from_your_own_core_node(tmp_path: Path, chains: str) -> None:
    host = chains.removeprefix("http://")
    ok = run("--json", "--rpc", f"bitcoin=http://u:p@{host}/core", BTC, cwd=tmp_path)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    balance = json.loads(ok.stdout)["results"][0]["balance"]
    assert (balance["amount"], balance["height"], balance["provider"]) == (50_000_000, 870_000, "your-node")

    denied = run(
        "--quiet", "--retries", "0", "--rpc", f"bitcoin=http://u:wrong@{host}/core", BTC, cwd=tmp_path
    )
    assert denied.returncode == 1
    assert "check the RPC user and password" in denied.stdout
    assert "wrong" not in denied.stdout + denied.stderr, "a password must never be printed"


def test_cli_history_from_your_own_nodes(tmp_path: Path, chains: str) -> None:
    host = chains.removeprefix("http://")
    sol = run("history", "--json", "--rpc", f"solana={chains}/sol", SOL, cwd=tmp_path)
    assert sol.returncode == 0, sol.stderr
    payload = json.loads(sol.stdout)
    assert payload["complete"] is True and payload["items"][0]["ref"] == "4" * 88

    btc = run("history", "--rpc", f"bitcoin=http://u:p@{host}/core", BTC, cwd=tmp_path)
    assert btc.returncode == 0, btc.stdout + btc.stderr
    assert "unspent output" in btc.stdout and "+0.5 BTC" in btc.stdout
    assert "not its history" in btc.stdout

    evm = run("history", "--rpc", f"bnb={chains}/bnb", "--chain", "bnb", "--blocks", "10", ETH, cwd=tmp_path)
    assert evm.returncode == 0, evm.stdout + evm.stderr
    assert "7 transactions sent in total" in evm.stdout
    assert "nothing in that range" in evm.stdout
