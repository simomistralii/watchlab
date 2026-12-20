# Security

## What watchlab is

A read-only balance viewer. It takes public addresses, validates them, and reads
their balances from public HTTP endpoints. It holds no keys, signs nothing,
derives nothing, and writes nothing except an in-memory cache.

## Reporting

Use GitHub's private vulnerability reporting: the **Security** tab of this
repository, then **Report a vulnerability**. If that button is not shown, email
**iamsimoka@gmail.com** with the subject `[security] watchlab`. Please do not open a
public issue for a vulnerability.

The [shared security policy](https://github.com/simomistralii/.github/blob/main/SECURITY.md) says what happens next.

## In scope

- Any input that makes watchlab send a seed phrase, private key, extended key or
  other secret to a provider, to disk, or to the terminal.
- Any path where a failed lookup is presented as a zero balance.
- Any input that makes watchlab sign, broadcast or construct a transaction.
- Any parsing bug that accepts an address it should reject, or rejects one it
  should accept.

## Out of scope

- A public endpoint returning a wrong or stale balance. That is a property of
  the endpoint; watchlab reports what it was told and says so in its output.
- Solana addresses that are valid Base58 of 32 bytes but were mistyped. Solana
  addresses carry no checksum, so this cannot be detected.
- Rate limiting by a provider. Respect it; the tool waits and then reports.
