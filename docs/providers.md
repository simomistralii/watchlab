# Providers

A provider is one address in, one `Balance` or one `ProviderError` out. Nothing
else. There is no code path that turns a failure into a zero.

## Endpoints

The chain table in `src/watchlab/chains.py` is the only list of endpoints; the
README's chain table and `watchlab providers` are both generated from it.

| Kind | Chains | Calls |
| --- | --- | --- |
| Esplora (public default, or `--rpc bitcoin=esplora+URL`) | Bitcoin | `GET /address/{address}`; history: `GET /address/{address}/txs`, then `/txs/chain/{last txid}` |
| Bitcoin Core (`--rpc bitcoin=URL`) | Bitcoin | `scantxoutset start ["addr(ADDRESS)"]`, for the balance and the unspent outputs |
| EVM JSON-RPC | Ethereum, BNB Smart Chain, Polygon, Arbitrum, Base, OP Mainnet, Avalanche | `eth_chainId` (once per endpoint), `eth_getBalance`, `eth_blockNumber`; history: `eth_getTransactionCount`, `eth_getLogs` |
| Solana JSON-RPC | Solana | `getBalance`; history: `getSignaturesForAddress`, and `getTransaction` with `--details` |

When one Solana endpoint is selected, several distinct uncached addresses
share one JSON-RPC batch of finalized `getBalance` calls. Replies are matched
by ID, so a missing or failed reply yields an error for that address. A single
lookup still uses one ordinary request. With multiple eligible endpoints,
lookups retain their per-address fallback order.

Providers are tried in table order for their chain. `--provider NAME` pins one,
and `--rpc CHAIN=URL` replaces the chain's list with your node.

## The chain-ID check

An EVM endpoint is asked `eth_chainId` before its first balance is used, and is
refused with `this endpoint serves chain ID X, not NAME (Y)` if the answer is
not the chain it was asked about. The next provider is then tried. This is what
makes a typo in `--rpc`, or a public endpoint that starts serving another
chain, an error rather than a wrong number.

## Bitcoin Core

`scantxoutset` reads the node's UTXO set for one output descriptor,
`addr(ADDRESS)`. It needs no wallet and no address index, works on a pruned
node, and returns amounts as JSON numbers in BTC, which watchlab reads as
decimals and converts to whole satoshis (anything that is not whole satoshis is
refused). A scan walks the whole set, so it is allowed 600 seconds whatever
`--timeout` says, and Bitcoin Core runs one scan at a time: a second request
while one is running gets `Scan already in progress`, which is reported as is.

Credentials in the URL (`http://user:password@host:8332`, or the cookie file's
`__cookie__:...`) are moved into an `Authorization: Basic` header; the URL that
watchlab keeps, and every error that names it, has no password in it. A `401`
or `403` adds "check the RPC user and password" to the error.

## Units

| Chain | Base unit | Decimals | Unit |
| --- | --- | --- | --- |
| Bitcoin | satoshi | 8 | BTC |
| Ethereum, Arbitrum, Base, OP Mainnet | wei | 18 | ETH |
| BNB Smart Chain | wei | 18 | BNB |
| Polygon PoS | wei | 18 | POL |
| Avalanche C-Chain | wei (nAVAX x 10^9) | 18 | AVAX |
| Solana | lamport | 9 | SOL |

Amounts are held as integers in base units and formatted with `Decimal`, never
with a float. `5788500744` satoshi formats as `57.88500744` exactly.

## Bitcoin pending amounts

Esplora reports confirmed and mempool totals separately. The confirmed balance
is `funded - spent` over chain transactions; the mempool difference is reported
as `unconfirmed` and shown as a pending figure rather than added to the total,
so a payment that has not confirmed does not look like it already left.

## Rate limits, timeouts, retries

- Requests to one host are spaced at least one second apart (token bucket per
  host, so two chains do not wait on each other).
- Every request has a timeout, 10 seconds by default (`--timeout`).
- Transient failures (`408`, `429`, `500`, `502`, `503`, `504`, network errors)
  are retried twice by default (`--retries`), with 0.5s and 1s backoff.
- `429` with `Retry-After` is honoured when the wait is 5 seconds or less. A
  longer wait is not slept through: the request fails with the status and the
  requested delay, because a CLI that hangs for two minutes is worse than one
  that says "rate limited, retry in 120s".
- A rate-limited provider is never retried in a loop.
- A `Retry-After` that is not a wait (`nan`, `inf`, a negative number, a date)
  is ignored and the normal backoff applies; it never reaches `time.sleep`.

## What an endpoint is trusted with

An endpoint is somebody else's server, so its answer is checked rather than
believed:

- A redirect is followed only from `https` to `https`. A redirect down to plain
  `http` is refused as a transport error.
- A response body larger than 1 MiB is refused unread. A balance answer is a
  few hundred bytes.
- Amounts must be non-negative integers: JSON `true`, floats, strings and
  negative totals are refused. An Ethereum quantity must be `0x` followed by
  hex digits; `-0x10`, `0x1_0`, `" 0x10"` and full-width digits are refused even
  though Python's `int(x, 16)` would take them. Esplora's mempool difference may
  be negative (a pending payment out); its confirmed total may not.
- Text from an endpoint (an error body, an RPC message) has its control
  characters removed and is cut to one line before it is printed, so an
  endpoint cannot move the cursor, clear the screen or retitle the terminal.

## Cache

Successful balances are cached in memory for 60 seconds (`--cache-ttl`,
`--no-cache`). The cache is per `Client`, keyed by chain, address and pinned
provider. A CLI run is one `Client`, so on the command line the cache only
spares a second request for an address passed twice; a long-lived library
`Client` gets the full benefit. A cached result is labelled `(cached)` in the table and `"cached":
true` in JSON. Nothing is written to disk.

## Errors

| Failure | What you see |
| --- | --- |
| Provider returns a 5xx after retries | `unavailable`, with the provider and status |
| Provider is rate limiting | `unavailable`, with `HTTP 429` and the requested wait |
| Response is not JSON, or the shape is wrong | `unavailable`, naming the missing field |
| RPC returns an `error` object | `unavailable`, with the RPC code and message |
| Every provider for the chain fails | exit code 1, each provider's error listed |

The command exits 0 only when every address produced a balance.

## Custom endpoints in the CLI

Set `WATCHLAB_<CHAIN>_ENDPOINTS` to replace that chain's default providers,
for any chain in the table: `WATCHLAB_BITCOIN_ENDPOINTS`,
`WATCHLAB_ETHEREUM_ENDPOINTS`, `WATCHLAB_BNB_ENDPOINTS`,
`WATCHLAB_POLYGON_ENDPOINTS`, `WATCHLAB_ARBITRUM_ENDPOINTS`,
`WATCHLAB_BASE_ENDPOINTS`, `WATCHLAB_OPTIMISM_ENDPOINTS`,
`WATCHLAB_AVALANCHE_ENDPOINTS` and `WATCHLAB_SOLANA_ENDPOINTS`. For Bitcoin
these are Esplora servers; EVM endpoints still go through the chain-ID check.
For example, to try two local Esplora servers in order:

```sh
export WATCHLAB_BITCOIN_ENDPOINTS='local=http://localhost:3000/api,backup=http://localhost:3001/api'
watchlab providers
```

Use comma-separated `name=url` pairs with distinct names made of ASCII
letters, digits, dots, underscores and hyphens. Only HTTP and HTTPS are
accepted. Prefer HTTPS outside localhost. Use public URLs without user
credentials, query strings or fragments. Never put secrets in the path.
Unset the variable to restore the defaults. Validation stays offline.

`--rpc CHAIN=URL` on the command line wins over the setting for its chain. It
is the way to reach a Bitcoin Core node.

## Credentials for your own node

A URL never carries a password, here or in `--rpc`: it would end up in your
shell history and in the process list, where anyone on the machine can read it.
A URL with a username or password in it is refused, by name, with the two
variables to use instead. Two variables supply the credential, one per chain:

```sh
# The secret itself, as user:password.
export WATCHLAB_BITCOIN_RPC_AUTH='rpcuser:rpcpassword'

# Or a file that holds it, which is the shape Bitcoin Core's cookie already has.
export WATCHLAB_BITCOIN_RPC_COOKIE="$HOME/.bitcoin/.cookie"

watchlab --rpc bitcoin=http://127.0.0.1:8332 bc1q...
```

`WATCHLAB_<CHAIN>_RPC_AUTH` and `WATCHLAB_<CHAIN>_RPC_COOKIE` work for every
chain in the table, so `WATCHLAB_ETHEREUM_RPC_COOKIE` reads a file holding the
credential for an Ethereum node you run. Set only one of the two for a chain;
both is a usage error. The tool reads the value, sends it as an `Authorization`
header to that chain's node, and prints one line saying which chain it applied
to and which variable it came from, on stderr. The credential itself is never
printed: not in the table, not in `--json`, not in an error message. JSON gains
`"auth": {"bitcoin": "WATCHLAB_BITCOIN_RPC_AUTH"}` so a script can see that a
credential was used without seeing it.

The endpoint receives the addresses you look up and is trusted for the
numbers it returns. Each successful custom balance shows its configured
URL alongside the provider, even with `--quiet`. JSON includes
`balance.endpoint` for these rows and one top-level `notice` per report. The
same holds for `--rpc` endpoints and for `watchlab history`, whose JSON gains
`endpoint` and `notice` when the answer came from a configured endpoint.
