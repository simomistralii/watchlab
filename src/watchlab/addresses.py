"""Address validation for Bitcoin, Ethereum and Solana.

Each chain is validated by its own rules, not by shape alone:

* Bitcoin: Base58Check with version 0x00 (P2PKH) or 0x05 (P2SH), or a SegWit
  address whose checksum constant must match its witness version (Bech32 for
  version 0, Bech32m for version 1).
* Ethereum: 40 hex characters, with the EIP-55 mixed-case checksum verified
  whenever the input is not all one case.
* Solana: Base58 of exactly 32 bytes. There is no checksum, so a mistyped
  address is a valid address; that is a property of Solana, not a bug here.

Ethereum, BNB Smart Chain, Polygon, Arbitrum, Base, OP Mainnet and Avalanche's
C-Chain share one address format, so a ``0x`` address is valid on all of them
at once. Detection reports it as Ethereum; asking for another EVM chain by name
returns the same address on that chain.

Testnet and regtest addresses are refused with an explicit message rather than
silently looked up on mainnet.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import base58, bech32, chains
from .keccak import keccak_256

BITCOIN = "bitcoin"
ETHEREUM = "ethereum"
SOLANA = "solana"
CHAINS = chains.ALL_CHAINS

MAINNET = "mainnet"

_HEX = set("0123456789abcdefABCDEF")

BITCOIN_KINDS = {
    "p2pkh": "Base58Check, version 0x00 (legacy, starts with 1)",
    "p2sh": "Base58Check, version 0x05 (starts with 3)",
    "p2wpkh": "SegWit v0, 20-byte program (bech32, bc1q)",
    "p2wsh": "SegWit v0, 32-byte program (bech32, bc1q)",
    "p2tr": "Taproot, SegWit v1, 32-byte program (bech32m, bc1p)",
}


class InvalidAddress(ValueError):
    """Raised when text is not a valid mainnet address for its chain."""


@dataclass(frozen=True)
class Address:
    """A validated public address. ``value`` is the canonical display form."""

    value: str
    chain: str
    kind: str
    network: str = MAINNET

    def to_dict(self) -> dict[str, str]:
        return {
            "address": self.value,
            "chain": self.chain,
            "kind": self.kind,
            "network": self.network,
        }


def eip55(body: str) -> str:
    """Return the EIP-55 checksummed form of a 40-character hex address body."""
    lowered = body.lower()
    digest = keccak_256(lowered.encode("ascii")).hex()
    checksummed = "".join(
        char.upper() if int(digest[index], 16) >= 8 else char
        for index, char in enumerate(lowered)
    )
    return "0x" + checksummed


def bitcoin(text: str) -> Address:
    """Validate a mainnet Bitcoin address."""
    lowered = text.lower()
    if lowered.startswith("tb1"):
        raise InvalidAddress("this is a Bitcoin testnet address; watchlab reads mainnet only")
    if lowered.startswith("bcrt1"):
        raise InvalidAddress("this is a Bitcoin regtest address; watchlab reads mainnet only")
    if lowered.startswith("bc1"):
        try:
            witness_version, program = bech32.decode_segwit("bc", text)
        except bech32.Bech32Error as exc:
            raise InvalidAddress(f"invalid SegWit address: {exc}") from None
        if witness_version == 0:
            kind = "p2wpkh" if len(program) == 20 else "p2wsh"
        elif witness_version == 1:
            if len(program) != 32:
                raise InvalidAddress(
                    f"a version 1 (taproot) program must be 32 bytes, got {len(program)}"
                )
            kind = "p2tr"
        else:
            raise InvalidAddress(
                f"witness version {witness_version} is not supported; watchlab decodes v0 and v1"
            )
        return Address(lowered, BITCOIN, kind)

    try:
        payload = base58.check_decode(text)
    except base58.Base58Error as exc:
        raise InvalidAddress(f"not a Base58Check Bitcoin address: {exc}") from None
    if len(payload) != 21:
        raise InvalidAddress(f"a Bitcoin Base58Check payload is 21 bytes, got {len(payload)}")
    version = payload[0]
    if version == 0x00:
        kind = "p2pkh"
    elif version == 0x05:
        kind = "p2sh"
    elif version in (0x6F, 0xC4):
        raise InvalidAddress("this is a Bitcoin testnet address; watchlab reads mainnet only")
    else:
        raise InvalidAddress(f"unknown Bitcoin address version 0x{version:02x}")
    return Address(text, BITCOIN, kind)


def ethereum(text: str) -> Address:
    """Validate an Ethereum account address, including its EIP-55 checksum."""
    body = text[2:] if text[:2].lower() == "0x" else text
    if len(body) != 40:
        raise InvalidAddress(
            f"an Ethereum address is 40 hex characters, got {len(body)}"
        )
    if not set(body) <= _HEX:
        raise InvalidAddress("an Ethereum address contains only hex characters")
    canonical = eip55(body)
    lowered = body.lower()
    if body != lowered and body != lowered.upper() and body != canonical[2:]:
        raise InvalidAddress(
            f"EIP-55 checksum mismatch; the checksummed form of this address is {canonical}"
        )
    return Address(canonical, ETHEREUM, "account")


def solana(text: str) -> Address:
    """Validate a Solana ed25519 public key in Base58."""
    try:
        raw = base58.decode(text)
    except base58.Base58Error as exc:
        raise InvalidAddress(f"not Base58: {exc}") from None
    if len(raw) != 32:
        raise InvalidAddress(
            f"a Solana address is 32 bytes of Base58, this decodes to {len(raw)}"
        )
    return Address(text, SOLANA, "ed25519")


def detect(text: str) -> Address:
    """Validate ``text`` and infer its chain.

    Order matters in one place only: Base58Check is tried before Solana's bare
    Base58, because a Solana key can start with ``1`` or ``3``. A wrong
    Base58Check checksum is a 1-in-2^32 coincidence, and the checksum decides.
    """
    if not isinstance(text, str):
        raise InvalidAddress("address must be text")
    candidate = text.strip()
    if not candidate:
        raise InvalidAddress("empty address")
    if any(char.isspace() for char in candidate):
        raise InvalidAddress("expected one address, got text containing whitespace")

    if candidate[:2].lower() == "0x" or (len(candidate) == 40 and set(candidate) <= _HEX):
        return ethereum(candidate)

    lowered = candidate.lower()
    if lowered.startswith(("bc1", "tb1", "bcrt1")):
        return bitcoin(candidate)

    try:
        return bitcoin(candidate)
    except InvalidAddress as bitcoin_error:
        message = str(bitcoin_error)
        if "testnet" in message or "regtest" in message:
            # A Base58 testnet address must not be reported as "not Bitcoin".
            raise
        try:
            return solana(candidate)
        except InvalidAddress as solana_error:
            raise InvalidAddress(
                f"not a Bitcoin or Solana address: {bitcoin_error}; {solana_error}"
            ) from None


def family(chain: str) -> str:
    """The address family of a chain: bitcoin, evm or solana."""
    return chains.spec(chain).family


def validate(text: str, chain: str | None = None) -> Address:
    """Validate ``text``, optionally requiring a specific chain.

    An EVM address is valid on every EVM chain, so asking for ``bnb`` with a
    ``0x`` address returns that address on BNB Smart Chain.
    """
    address = detect(text)
    if chain is not None:
        wanted = chains.canonical(chain)
        if wanted is None:
            raise InvalidAddress(f"unknown chain {chain!r}; expected one of {', '.join(CHAINS)}")
        if family(address.chain) != family(wanted):
            raise InvalidAddress(f"address is {address.chain}, not {wanted}")
        if address.chain != wanted:
            address = Address(address.value, wanted, address.kind, address.network)
    return address
