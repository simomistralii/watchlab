# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses
[semantic versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added: more chains, your own node, history

- Seven EVM chains from one table (`src/watchlab/chains.py`): Ethereum, BNB
  Smart Chain, Polygon PoS, Arbitrum One, Base, OP Mainnet and Avalanche
  C-Chain, each with two free public JSON-RPC endpoints. `--chain` takes a
  comma list, aliases, `evm` or `all`, and one `0x` address is read on every
  chain listed.
- Every EVM endpoint is asked for its chain ID before its answer is used, and
  refused if it serves another chain.
- `--rpc CHAIN=URL` reads a chain from your own node: Bitcoin Core (through
  `scantxoutset`, no address index or wallet needed), any EVM node, any Solana
  RPC, or an Esplora you run (`esplora+URL`). Passwords in the URL go into an
  `Authorization` header and are never printed.
- `watchlab history ADDRESS`: every Solana transaction; on EVM chains the
  exact count of transactions sent and the ERC-20/ERC-721 transfers in a recent
  block window; on Bitcoin your node's unspent outputs or the Esplora
  transaction list. Each answer says where it came from and what it covers, and
  its JSON follows `docs/history-schema.json`.

### Security

- The refusal gate now refuses key material that used to pass it and then be
  echoed back as an "invalid address": seed phrases in the non-English BIP-39
  wordlists (French, Spanish, Japanese with ideographic spaces, Chinese and the
  rest), numbered, comma-separated or one-word-per-line phrases, 13- and
  25-word phrases, testnet WIF keys, BIP-38 encrypted keys, Casascius mini keys,
  128-character hex keypairs, and Solana keypairs in Base58 or as a byte array.
- A phrase written one word per line in a watchlist, or typed without quotes
  on the command line, arrived as twelve one-word inputs that were each
  echoed back as an invalid address. Runs of twelve or more one-word entries
  are now joined and refused as one phrase, any list of twelve or more words is
  refused, and a word-only input that fails validation is never echoed.
- Text from an endpoint (error bodies, RPC messages) is stripped of control
  characters before it is printed, so an endpoint cannot drive the terminal.
- Redirects are followed only from https to https, and a response body over
  1 MiB is refused unread.

### Fixed

- A `Retry-After` of `nan`, `inf` or a negative number crashed the client in
  `time.sleep`; it is now ignored and the normal backoff applies.
- `http.client` errors such as `IncompleteRead` escaped as tracebacks; they are
  now transport errors and the next provider is tried.
- Negative or boolean amounts from an endpoint were shown as balances. Esplora
  totals, Solana lamports and slots must now be non-negative integers, and an
  Ethereum quantity must be `0x` plus hex digits (`-0x10`, `0x1_0` and
  full-width digits were accepted by `int(x, 16)`).
- `--timeout 0`, `--timeout -1`, `--retries -1` and `--cache-ttl nan` were
  accepted and failed later, or were ignored; they are now usage errors (exit 2).
- The README said `tests/test_readme.py` checked its console blocks; the file
  did not exist. It does now.

### Added

- `tests/test_e2e.py`: the installed CLI and library driven from outside the
  checkout, through a local refusing proxy and a local fake Esplora/JSON-RPC
  server, with no internet. CI runs it against the built wheel.
- `tests/test_readme.py`, `tests/test_figures.py` and `tests/test_hardening.py`.
- `tools/bench.py` and `tools/figures.py`, which write the README's banner,
  pipeline diagram, timing chart, refusal table and performance paragraph from
  the code.
- CodeQL, Dependabot, issue and pull request templates. CI runs on Python 3.14
  and checks that the figures are current.

## [0.1.0] - 2026-12-20

### Added

- Address validation with no third-party dependencies:
  - Bitcoin P2PKH and P2SH (Base58Check, versions 0x00 and 0x05), P2WPKH and
    P2WSH (bech32, witness version 0), and P2TR (bech32m, witness version 1).
  - Ethereum account addresses, including EIP-55 checksum verification against
    a Keccak-256 implementation that ships in the package.
  - Solana ed25519 public keys in Base58, checked for exactly 32 bytes.
- A refusal gate that runs before validation and before any network call:
  seed phrases (12/15/18/21/24 words), WIF keys, extended keys (xprv/xpub and
  friends), 64-character hex private keys, encrypted keystores and PEM blocks
  are refused with a reason. Refused input is never echoed by the CLI.
- Read-only balance providers: Blockstream Esplora and mempool.space for
  Bitcoin, public JSON-RPC endpoints for Ethereum (`eth_getBalance`) and Solana
  (`getBalance`), with per-host rate limiting, request timeouts, bounded
  retries, `Retry-After` handling, and provider fallback.
- A 60-second TTL cache so a repeated lookup does not hammer a public endpoint.
- `watchlab` CLI with a table and `--json` output, plus `watchlab validate` and
  `watchlab providers`.
- A library API: `Client.balance`, `Client.balances`, `validate`, `detect`.
- Tests that run entirely offline against recorded endpoint responses, with
  sockets blocked by an autouse fixture.
- CI on Python 3.10 through 3.13: ruff, mypy (strict), pytest with branch
  coverage, build, `twine check`, and a wheel install checked in a clean venv.

### Notes

- A balance is not a value in money. This package does no price conversion.
- Public endpoints can be stale or wrong; a failed lookup is reported as an
  error, never as a zero balance.
