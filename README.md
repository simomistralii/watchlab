<p align="center">
  <img src="docs/assets/banner.svg" alt="watchlab: public addresses in, balances out, key material refused" width="100%">
</p>

<p align="center">
  <a href="https://github.com/simomistralii/watchlab/actions/workflows/ci.yml"><img alt="tests" src="https://github.com/simomistralii/watchlab/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/simomistralii/watchlab/actions/workflows/codeql.yml"><img alt="CodeQL" src="https://github.com/simomistralii/watchlab/actions/workflows/codeql.yml/badge.svg"></a>
  <a href="https://pypi.org/project/watchlab/"><img alt="PyPI" src="https://img.shields.io/pypi/v/watchlab"></a>
  <a href="https://pypi.org/project/watchlab/"><img alt="Python versions" src="https://img.shields.io/pypi/pyversions/watchlab"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <img alt="Runtime dependencies: none" src="https://img.shields.io/badge/runtime%20dependencies-none-2ee6d6">
  <img alt="Typed: mypy strict" src="https://img.shields.io/badge/typing-mypy%20strict-4c8dff">
  <img alt="Network calls in tests: none" src="https://img.shields.io/badge/network%20in%20tests-none-9b6bff">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#the-refusal-gate">Refusal gate</a> ·
  <a href="#chains">Chains</a> ·
  <a href="#your-own-node">Your own node</a> ·
  <a href="#history">History</a> ·
  <a href="#reading-balances">Balances</a> ·
  <a href="#performance">Performance</a> ·
  <a href="#testing">Testing</a> ·
  <a href="#documentation">Docs</a>
</p>

# watchlab

**Read balances of public addresses. No seed phrases, no private keys, no signing, no derivation.**

`watchlab` takes public addresses for Bitcoin, Ethereum, BNB Smart Chain,
Polygon, Arbitrum, Base, OP Mainnet, Avalanche and Solana, checks each one
against its chain's own rules, and reads its balance and what the chain can say
about its past straight from nodes: free public nodes by default, or your own
with `--rpc`. No API keys, no accounts. A CLI prints a small table; a library
API sits underneath it.

That is the whole tool. It cannot spend, sign, sweep or derive. Paste anything
key-shaped and it refuses, says why, and sends nothing anywhere.

> A tool that takes a mnemonic, derives the addresses and then looks up their
> balances is the shape of a wallet drainer, however it is written. watchlab is
> deliberately not that: addresses in, balances out, nothing else.

| | |
| --- | --- |
| **Chains** | Bitcoin (P2PKH, P2SH, P2WPKH, P2WSH, P2TR), seven EVM chains (EIP-55), Solana |
| **Refuses** | seed phrases in any BIP-39 language and layout, WIF, BIP-38, mini keys, raw hex keys, xprv/xpub, Solana keypairs, keystores, PEM blocks |
| **Reads from** | public nodes with no key or account, each EVM node checked by chain ID; or your own node: Bitcoin Core, any EVM node, any Solana RPC |
| **History** | Solana: every transaction · EVM: transactions sent and recent token transfers · Bitcoin: your node's coins, or an Esplora index |
| **Dependencies** | none at runtime: Base58, bech32/bech32m and Keccak-256 are in the package |
| **Runs on** | Python 3.10 to 3.14, tested in CI on each |

## Quick start

```console
$ pip install watchlab
```

```console
$ watchlab --version
watchlab 0.1.0
```

Every Bitcoin address kind, an Ethereum address and a Solana key, checked
offline:

```console
$ watchlab validate 1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA 37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0 0x9858EfFD232B4033E47d90003D41EC34EcaEda94 HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk
STATUS  CHAIN     KIND     ADDRESS
ok      bitcoin   p2pkh    1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA
ok      bitcoin   p2sh     37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf
ok      bitcoin   p2wpkh   bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu
ok      bitcoin   p2tr     bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0
ok      ethereum  account  0x9858EfFD232B4033E47d90003D41EC34EcaEda94
ok      solana    ed25519  HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk
```

Anything key-shaped is refused before validation and before any network call.
The input is not echoed back, so it does not land in your scrollback:

```console
$ watchlab validate "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
STATUS   CHAIN  KIND  ADDRESS
refused  -      -     Refused: this looks like a 12-word seed phrase. watchlab only reads balances of public addresses. It never accepts seed phrases, private keys or extended keys, and nothing was sent anywhere.
```

One `0x` address is valid on every EVM chain at once:

```console
$ watchlab validate --chain bnb 0x9858EfFD232B4033E47d90003D41EC34EcaEda94
STATUS  CHAIN  KIND     ADDRESS
ok      bnb    account  0x9858EfFD232B4033E47d90003D41EC34EcaEda94
```

The public endpoints each chain uses, in the order they are tried:

```console
$ watchlab providers
CHAIN      PROVIDER              ENDPOINT
bitcoin    blockstream           https://blockstream.info/api
bitcoin    mempool.space         https://mempool.space/api
ethereum   publicnode            https://ethereum-rpc.publicnode.com
ethereum   cloudflare-eth        https://cloudflare-eth.com
bnb        bnbchain              https://bsc-dataseed.bnbchain.org
bnb        publicnode-bsc        https://bsc-rpc.publicnode.com
polygon    polygon-rpc           https://polygon-rpc.com
polygon    publicnode-polygon    https://polygon-bor-rpc.publicnode.com
arbitrum   arbitrum              https://arb1.arbitrum.io/rpc
arbitrum   publicnode-arbitrum   https://arbitrum-one-rpc.publicnode.com
base       base                  https://mainnet.base.org
base       publicnode-base       https://base-rpc.publicnode.com
optimism   optimism              https://mainnet.optimism.io
optimism   publicnode-optimism   https://optimism-rpc.publicnode.com
avalanche  avax                  https://api.avax.network/ext/bc/C/rpc
avalanche  publicnode-avalanche  https://avalanche-c-chain-rpc.publicnode.com
solana     solana-mainnet        https://api.mainnet-beta.solana.com
```

## How it works

Four stages, in order, and each one can stop the run. Every line in the picture
is read from the package by `tools/figures.py`, and a test fails if the picture
no longer matches the code.

<p align="center">
  <img src="docs/assets/pipeline.svg" alt="The watchlab pipeline: refusal gate, validator, providers, output, with every refusal, address kind and endpoint listed" width="100%">
</p>

```mermaid
flowchart LR
    I["pasted text"] --> G{"refusal gate<br/>guard.py"}
    G -->|"key-shaped"| R["refused<br/>not echoed, nothing sent"]
    G -->|"not a key"| V{"validator<br/>addresses.py"}
    V -->|"bad checksum, testnet,<br/>wrong chain"| X["invalid<br/>reason given"]
    V -->|"valid mainnet address"| P["nodes in order: public, or yours via --rpc<br/>EVM chain ID checked, rate-limited, retried"]
    P -->|"one answered"| B["balance<br/>integer base units"]
    P -->|"all failed"| U["unavailable<br/>never a zero"]
    P -->|"history"| H["items + coverage<br/>says what it did not see"]
```

<details>
<summary><b>The modules</b></summary>

| Module | What it does |
| --- | --- |
| `watchlab.guard` | the refusal gate: runs first, on every input, in the library and the CLI |
| `watchlab.chains` | the chain table: family, unit, chain ID and public endpoints of every chain |
| `watchlab.addresses` | Bitcoin, EVM and Solana validation, and chain detection |
| `watchlab.base58`, `bech32`, `keccak` | the encodings and the hash, on the standard library |
| `watchlab.providers` | Esplora, Bitcoin Core, EVM JSON-RPC and Solana RPC: balances and history, or an error |
| `watchlab.http` | timeouts, per-host rate limit, bounded retries, https-only redirects, a 1 MiB cap |
| `watchlab.client` | provider order, fallback, cache, one `Lookup` per input |
| `watchlab.cli` | table or JSON, exit codes, no policy of its own |

`docs/architecture.md` covers the layers and the injectable seams.

</details>

## Chains

Every row is read from `watchlab/chains.py` by `tools/figures.py`, so this
table cannot drift from the code. Every default endpoint is a public node (or,
for Bitcoin, a public Esplora index) that needs no key and no account.

<!-- chains:start -->
| Chain | Unit | Chain ID | Public endpoints | History |
| --- | --- | --- | --- | --- |
| Bitcoin | BTC | - | `blockstream.info`, `mempool.space` | your node: the coins it holds now · Esplora: every transaction (an indexer) |
| Ethereum | ETH | 1 | `ethereum-rpc.publicnode.com`, `cloudflare-eth.com` | transactions sent (exact) · token transfers in a recent block window |
| BNB Smart Chain (`bnb`) | BNB | 56 | `bsc-dataseed.bnbchain.org`, `bsc-rpc.publicnode.com` | transactions sent (exact) · token transfers in a recent block window |
| Polygon PoS (`polygon`) | POL | 137 | `polygon-rpc.com`, `polygon-bor-rpc.publicnode.com` | transactions sent (exact) · token transfers in a recent block window |
| Arbitrum One (`arbitrum`) | ETH | 42161 | `arb1.arbitrum.io`, `arbitrum-one-rpc.publicnode.com` | transactions sent (exact) · token transfers in a recent block window |
| Base | ETH | 8453 | `mainnet.base.org`, `base-rpc.publicnode.com` | transactions sent (exact) · token transfers in a recent block window |
| OP Mainnet (`optimism`) | ETH | 10 | `mainnet.optimism.io`, `optimism-rpc.publicnode.com` | transactions sent (exact) · token transfers in a recent block window |
| Avalanche C-Chain (`avalanche`) | AVAX | 43114 | `api.avax.network`, `avalanche-c-chain-rpc.publicnode.com` | transactions sent (exact) · token transfers in a recent block window |
| Solana | SOL | - | `api.mainnet-beta.solana.com` | every transaction, from the node's own index |
<!-- chains:end -->

`--chain` takes one chain, a comma list, an alias (`bsc`, `matic`, `arb`, `op`,
`avax`, `btc`, `eth`, `sol`) or a group: `evm` for every EVM chain and `all` for
everything. Each address is read on the listed chains of its own kind, so
`watchlab --chain evm 0x...` prints one row per EVM chain.

Before an EVM endpoint's answer is believed, watchlab asks it for its chain ID
(`eth_chainId`) and refuses it if that is not the chain it was asked about. A
public endpoint that changes what it serves, or a `--rpc` pointed at the wrong
node, gives an error instead of another chain's number.

## Your own node

`--rpc CHAIN=URL` replaces a chain's public endpoints with a node you run, so
nothing goes through anyone else's service. It can be repeated, one per chain.

```text
$ watchlab --rpc "bitcoin=http://$(cat ~/.bitcoin/.cookie)@127.0.0.1:8332" bc1q...
$ watchlab --rpc bnb=http://127.0.0.1:8545 --chain bnb 0x...
$ watchlab history --rpc solana=http://127.0.0.1:8899 7xKX...
```

| Chain | What `--rpc` takes | How watchlab asks it |
| --- | --- | --- |
| Bitcoin | a Bitcoin Core RPC URL, with `user:password@` or the cookie file's `__cookie__:...@` | `scantxoutset` over your node's own UTXO set: no address index, no wallet, works on a pruned node; a scan takes tens of seconds to a few minutes, so it is allowed 600 |
| Bitcoin | `esplora+URL` for an Esplora or electrs you run | the same Esplora calls as the public default |
| EVM chains | any Ethereum JSON-RPC URL (Geth, Erigon, Nethermind, Reth, bsc, bor, ...) | `eth_chainId`, `eth_getBalance`, `eth_getTransactionCount`, `eth_getLogs` |
| Solana | any Solana JSON-RPC URL | `getBalance`, `getSignaturesForAddress`, `getTransaction` |

The password is moved out of the URL into an `Authorization` header and is
never printed, not even in an error. It is still on your command line, where
other users of the machine can see it in the process list; the cookie file is
the safer choice on a shared machine.

## History

`watchlab history ADDRESS` reports what the chain's nodes can say about an
address's past, and says in a `covers:` line how much of it that is. It never
calls a partial answer complete.

| Chain | What you get | Why it stops there |
| --- | --- | --- |
| Solana | every transaction, newest first, with time and status; `--details` adds this address's SOL change in each (one request per transaction) | nothing: Solana nodes keep an index from address to transactions |
| EVM chains | the exact number of transactions the address has **sent**, and every ERC-20 and ERC-721 transfer in or out over the last `--blocks` blocks (default 5,000) | an Ethereum node keeps no index from an address to its transactions; plain ETH/BNB/POL transfers leave no log, so no standard node call can list them without reading every block; the line says so |
| Bitcoin, your node | the coins the address holds right now, one row per unspent output | spent outputs are not in the UTXO set; only an address index (Esplora, electrs, Fulcrum) has them |
| Bitcoin, default | every transaction, received and sent, from the public Esplora index | it is an indexer, not your node, and the output says `source: indexer` |

If a node refuses a wide `eth_getLogs` range, watchlab narrows the window and
says how far it got. Token amounts are in the token's own base units, marked
`(raw)`, because a token's decimals live in its contract, not in the log.

`--json` output follows [docs/history-schema.json](docs/history-schema.json).

## The refusal gate

Wallets display a recovery phrase in many ways, and people paste it the way
they saw it. The gate refuses every one of these before anything else runs. The
table is written by `tools/figures.py` from what the gate returns for a public
sample of each format:

<!-- gate:start -->
| You paste | watchlab answers |
| --- | --- |
| 12-word BIP-39 phrase | Refused: this looks like a 12-word seed phrase. |
| the same phrase, numbered | Refused: this looks like a 12-word seed phrase. |
| a French BIP-39 phrase | Refused: this looks like a 12-word seed phrase. |
| a Japanese BIP-39 phrase | Refused: this looks like a 12-word seed phrase. |
| WIF private key | Refused: this is a Wallet Import Format (WIF) private key. |
| BIP-38 encrypted key | Refused: this is a BIP-38 encrypted private key. |
| mini private key | Refused: this is a mini private key. |
| xprv extended key | Refused: this is an extended key (xprv...). |
| xpub extended key | Refused: this is an extended key (xpub...). |
| 64 hex characters | Refused: this is a 64-character raw private key. |
| Solana keypair, Base58 | Refused: this is a Solana secret key (64-byte keypair in Base58). |
| Solana keypair, byte array | Refused: this is a key written as a byte array. |
| encrypted keystore JSON | Refused: this is an encrypted keystore file. |
| PEM or OpenSSH key block | Refused: this is a PEM or OpenSSH key block. |
<!-- gate:end -->

What it will not do, by design:

- No seed phrases, in any BIP-39 language, numbered, comma separated, one per
  line or typed without quotes. Any list of twelve or more words is refused,
  not parsed.
- No private keys: WIF (mainnet and testnet), BIP-38, mini keys, raw 64- and
  128-character hex, Solana keypairs in Base58 or as a byte array, encrypted
  keystores, PEM blocks.
- No extended keys: `xprv`/`xpub` and the `y`, `z`, `t`, `u`, `v` variants,
  because deriving from them is the same act with extra steps.
- No signing, no transactions, no wallet files, no address generation.
- No price conversion. A balance is not a value in money.
- No accounts, no tracking, no telemetry. It sees only the addresses you pass it.
- No testnet. Testnet and regtest addresses are refused with a message rather
  than looked up on mainnet.

## Reading balances

```text
$ watchlab 1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa 0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045 HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk
CHAIN     KIND     ADDRESS                                       BALANCE                   PROVIDER
bitcoin   p2pkh    1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa            57.88500744 BTC           blockstream
ethereum  account  0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045    5.974594554434635565 ETH  publicnode
solana    ed25519  HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk  2.601258151 SOL           solana-mainnet
```

That output is from a real run; your numbers will differ. The note about public
endpoints goes to stderr, so the table on stdout stays easy to parse.

| Flag | Meaning |
| --- | --- |
| `--file PATH` | append a UTF-8 watchlist after positional addresses; `--file -` or a bare `-` reads standard input |
| `--json` | machine-readable output, following [docs/schema.json](docs/schema.json) |
| `--chain CHAINS` | chains to read: one, a comma list, an alias, `evm` or `all` |
| `--rpc CHAIN=URL` | read that chain from your own node (repeatable) |
| `--provider NAME` | use only one provider (see `watchlab providers`) |
| `--timeout SECONDS` | per-request timeout, more than 0, default 10 |
| `--retries N` | retries for transient failures, 0 to 10, default 2 |
| `--cache-ttl SECONDS` | reuse a balance for this long, default 60 |
| `--no-cache` | ignore and do not fill the cache |
| `--quiet` | no public-endpoint note on stderr |

A watchlist is one public address per line. Blank lines and lines starting with
`#` are skipped, and `watchlab validate --file watchlist.txt` checks a file
offline. Lines that are only words (a recovery phrase written one word per
line, say) are joined and put through the refusal gate as one input, so a
phrase in a watchlist is refused as a phrase and no word of it is printed.

Exit codes: `0` every address produced a balance, `1` something was refused,
invalid or unavailable, `2` usage error.

<details>
<summary><b>What it cannot promise</b></summary>

- A public endpoint can be stale, wrong, or behind. A balance is what one
  endpoint said at one moment.
- A failed lookup is an error, never a zero. If every provider fails you get
  exit code 1 and the reason, because a fake zero is worse than no answer.
- Solana addresses have no checksum, so a mistyped Solana address is still a
  valid address. Bitcoin and Ethereum are checksummed and typos are caught.
- The endpoints see the addresses you ask about and your IP address. watchlab
  sends nothing else, but it cannot make a lookup private.

</details>

<details>
<summary><b>Library</b></summary>

```python
from watchlab import Client, InvalidAddress, KeyMaterialRefused

client = Client()
balance = client.balance("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")
print(balance.amount, balance.unit)      # 5788500744 BTC  (amount is in satoshi)
print(balance.formatted)                 # 57.88500744

for item in client.balances(["0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "nope"]):
    print(item.ok, item.error or item.balance.formatted)
```

The client raises `KeyMaterialRefused` for key-shaped input, `InvalidAddress`
for a bad address and `BalanceUnavailable` when every provider fails. The batch
form returns a `Lookup` per input instead of raising, so one bad row does not
sink the table. `Client(endpoints={"bnb": [("mine", "http://127.0.0.1:8545")]})`
points a chain at your own node (`core+URL` for a Bitcoin Core node), and
`client.history(address, chain="solana")` returns a `History` with its items,
its `source` and its `coverage`.

</details>

<details>
<summary><b>Address validation</b></summary>

| Chain | Accepted |
| --- | --- |
| Bitcoin | P2PKH and P2SH (Base58Check), P2WPKH and P2WSH (bech32), P2TR (bech32m) |
| EVM chains | 40 hex characters, EIP-55 checksum verified when mixed case; one address is valid on all of them |
| Solana | Base58 of exactly 32 bytes |

The details, including which witness versions are refused and why the checksum
constant has to match the version, are in [docs/addresses.md](docs/addresses.md).

</details>

<details>
<summary><b>Providers, limits and what an endpoint is trusted with</b></summary>

Requests are spaced at least one second apart per host, time out after 10
seconds, retry transient failures twice, and honour a short `Retry-After`
instead of looping. Redirects may not leave https, a body over 1 MiB is refused,
amounts must be non-negative integers, and endpoint text is stripped of control
characters before it reaches your terminal. All of it is in
[docs/providers.md](docs/providers.md).

</details>

## Performance

<!-- bench:start -->
Refusing a seed phrase takes **4.5 µs** and validating an address takes **4.8 µs** to **312 µs**, so the gate and the validator cost nothing next to one network round trip. The slowest check is Ethereum's, because EIP-55 runs a pure-Python Keccak-256 (310 µs): the price of having no dependencies.

Measured by `tools/bench.py` (median of 9 runs) with Python 3.13.18 on Intel(R) Xeon(R) Processor @ 2.30GHz, Linux x86_64, on 2026-12-20. Your numbers will differ.
<!-- bench:end -->

<p align="center">
  <img src="docs/assets/bench.svg" alt="Median time per check on a log scale, from tools/bench.py" width="88%">
</p>

## Testing

```console
$ pip install -e ".[dev]"
$ pytest
$ ruff check .
$ mypy
```

The suite makes no calls to the internet. Every provider is tested against
responses recorded from the real endpoints, and an autouse fixture blocks
`socket.connect`, so a test that reaches for the network fails rather than
passing slowly.

`tests/test_e2e.py` is the end-to-end layer: every test starts a fresh process
in an empty directory outside the checkout and drives the installed `watchlab`
the way a user does. A local fake proxy stands in for the internet: it records
which hosts the CLI tried to reach and refuses them all, which proves that key
material never leaves the machine, that each chain goes only to its own
endpoints, that retries are bounded, and that a failed lookup is reported as a
failure and never as a zero. A local fake Esplora and JSON-RPC server answers
the library over real sockets, and the library example in this README runs
against it.

`tests/test_readme.py` runs every command in this README's `console` blocks that
needs no network and compares the output byte for byte, so the documentation
cannot drift from the tool. `tests/test_figures.py` redraws every figure and
generated section on this page and fails if a committed one is stale.

CI runs ruff, mypy in strict mode and the suite with branch coverage on Python
3.10 through 3.14, builds and checks the distributions, installs the wheel in a
clean environment, and runs the end-to-end suite against that wheel from outside
the checkout, failing if it imported the source tree by mistake. CodeQL scans
the code and the workflows, and Dependabot keeps the actions current.

## Documentation

| Read | For |
| --- | --- |
| [`docs/addresses.md`](docs/addresses.md) | every address rule, and why the checksum constant must match the witness version |
| [`docs/providers.md`](docs/providers.md) | endpoints, units, rate limits, retries, and what an endpoint is trusted with |
| [`docs/architecture.md`](docs/architecture.md) | the layers, the injectable seams, and why there are no dependencies |
| [`docs/schema.json`](docs/schema.json), [`docs/history-schema.json`](docs/history-schema.json) | the JSON Schemas for `--json` output |
| [`tools/bench.py`](tools/bench.py), [`tools/figures.py`](tools/figures.py) | the timings and figures on this page, and how to regenerate them |
| [`CHANGELOG.md`](CHANGELOG.md), [`SECURITY.md`](SECURITY.md) | what changed, how to report a problem |

## License

MIT. See [LICENSE](LICENSE).
