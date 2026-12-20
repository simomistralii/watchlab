# Providers

A provider is one address in, one `Balance` or one `ProviderError` out. Nothing
else. There is no code path that turns a failure into a zero.

## Endpoints

| Chain | Provider | Endpoint | Call |
| --- | --- | --- | --- |
| Bitcoin | `blockstream` | `https://blockstream.info/api` | `GET /address/{address}` |
| Bitcoin | `mempool.space` | `https://mempool.space/api` | `GET /address/{address}` |
| Ethereum | `publicnode` | `https://ethereum-rpc.publicnode.com` | `eth_getBalance`, `eth_blockNumber` |
| Ethereum | `cloudflare-eth` | `https://cloudflare-eth.com` | `eth_getBalance`, `eth_blockNumber` |
| Solana | `solana-mainnet` | `https://api.mainnet-beta.solana.com` | `getBalance` |

Providers are tried in that order for their chain. `--provider NAME` pins one.

## Units

| Chain | Base unit | Decimals | Unit |
| --- | --- | --- | --- |
| Bitcoin | satoshi | 8 | BTC |
| Ethereum | wei | 18 | ETH |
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

## Cache

Successful balances are cached in memory for 60 seconds (`--cache-ttl`,
`--no-cache`). The cache is per `Client`, keyed by chain, address and pinned
provider. A cached result is labelled `(cached)` in the table and `"cached":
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

Set `WATCHLAB_BITCOIN_ENDPOINTS`, `WATCHLAB_ETHEREUM_ENDPOINTS` or
`WATCHLAB_SOLANA_ENDPOINTS` to replace that chain's default providers.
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

The endpoint receives the addresses you look up and is trusted for the
numbers it returns. Each successful custom balance shows its configured
URL alongside the provider, even with `--quiet`. JSON includes
`balance.endpoint` for these rows and one top-level `notice` per report.
