"""Refuse key material before anything else happens.

watchlab reads public addresses. It is not a wallet, and the one thing that
would turn it into a drainer is accepting a seed phrase, a private key or an
extended key and deriving from it. So the refusal is the first gate: it runs
before validation and long before any network call, and the message says what
was refused and that nothing left the machine.
"""

from __future__ import annotations

import hashlib
import json
import re

from . import base58

REFUSAL_TAIL = (
    "watchlab only reads balances of public addresses. It never accepts seed "
    "phrases, private keys or extended keys, and nothing was sent anywhere."
)

# BIP-39 uses 12 to 24 words; Electrum's older seeds have 13 and Monero's 25.
# A list of twelve or more plain words is never a public address, and a
# phrase with a word too many or too few is still most of a phrase, so any word
# list of that length is refused rather than only the exact BIP-39 counts.
SEED_WORD_COUNTS = (12, 13, 15, 18, 21, 24, 25)
MIN_SEED_WORDS = 12

EXTENDED_KEY_PREFIXES = (
    "xprv", "yprv", "zprv", "tprv", "uprv", "vprv",
    "xpub", "ypub", "zpub", "tpub", "upub", "vpub",
)

_HEX = set("0123456789abcdefABCDEF")


class KeyMaterialRefused(ValueError):
    """Raised when input looks like a seed phrase, private key or extended key."""


# Seed phrases arrive however a wallet displayed them: space separated, one per
# line, comma separated, or numbered ("1. abandon 2. abandon ..."). BIP-39 also
# has wordlists in French, Spanish, Italian, Czech, Portuguese, Japanese, Korean
# and Chinese, whose words are not ASCII, and Japanese phrases are separated by
# the ideographic space U+3000 (which ``str.split`` treats as whitespace).
_SEED_SEPARATORS = re.compile(r"[\s,;]+")
_NUMBERING = re.compile(r"^\d{1,2}[.):]?")
_BASE58 = frozenset(base58.ALPHABET)


def seed_words(text: str) -> list[str] | None:
    """Return the words of ``text`` if it reads as a word list, else None.

    Numbering before a word is ignored. Any token that is not letters (in any
    script) after its numbering makes the whole input not a word list, so an
    address, which is one token of letters and digits, never qualifies.
    """
    words: list[str] = []
    for token in _SEED_SEPARATORS.split(text):
        if not token:
            continue
        rest = _NUMBERING.sub("", token, count=1)
        if not rest:
            continue
        if not rest.isalpha():
            return None
        words.append(rest)
    return words


def _looks_like_seed_phrase(text: str) -> int | None:
    words = seed_words(text)
    if words is None or len(words) < MIN_SEED_WORDS:
        return None
    return len(words)


def join_word_runs(entries: list[str]) -> list[str]:
    """Join runs of one-word entries that together read as a phrase.

    A watchlist with a recovery phrase written one word per line, or a phrase
    typed on the command line without quotes, arrives as many one-word inputs.
    Each word alone is not key material, so each would be reported, and echoed,
    as an invalid address. Joined, the run is refused as the phrase it is.
    """
    result: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if len(run) >= MIN_SEED_WORDS:
            result.append(" ".join(run))
        else:
            result.extend(run)
        run.clear()

    for entry in entries:
        words = seed_words(entry)
        if words is not None and len(words) == 1:
            run.append(entry)
            continue
        flush()
        result.append(entry)
    flush()
    return result


def shown(text: str) -> str:
    """How an input that failed validation may be echoed back.

    Plain words cannot be an address of any chain watchlab reads, and a word
    may be part of a recovery phrase, so word-only input is never repeated.
    """
    return "<words, not echoed>" if seed_words(text) else text


def _wif_kind(text: str) -> str | None:
    try:
        payload = base58.check_decode(text)
    except base58.Base58Error:
        return None
    # version || 32-byte key, optionally with a trailing 0x01 compression flag.
    if len(payload) in (33, 34) and payload[0] in (0x80, 0xEF):
        return "this is a Wallet Import Format (WIF) private key"
    # BIP-38: 0x01 0x42 (non-EC-multiply) or 0x01 0x43 (EC-multiply), 39 bytes.
    if len(payload) == 39 and payload[:2] in (b"\x01\x42", b"\x01\x43"):
        return "this is a BIP-38 encrypted private key"
    return None


def _looks_like_solana_secret(text: str) -> bool:
    # A Solana keypair is exported as Base58 of 64 bytes (secret || public),
    # usually 86 to 88 characters. A public key is 32 bytes.
    if not 80 <= len(text) <= 90 or not set(text) <= _BASE58:
        return False
    try:
        return len(base58.decode(text)) == 64
    except base58.Base58Error:  # pragma: no cover - the alphabet was checked
        return False


def _looks_like_byte_array_key(text: str) -> bool:
    # solana-keygen writes a keypair as a JSON array of 64 byte values.
    if not (text.startswith("[") and text.endswith("]")):
        return False
    try:
        values = json.loads(text)
    except ValueError:
        return False
    return (
        isinstance(values, list)
        and len(values) in (32, 64)
        and all(type(value) is int and 0 <= value <= 255 for value in values)
    )


def _looks_like_mini_key(text: str) -> bool:
    # Casascius mini private keys: "S" + 21 or 29 Base58 characters, valid when
    # SHA256(key + "?") starts with a zero byte.
    if len(text) not in (22, 30) or not text.startswith("S") or not set(text) <= _BASE58:
        return False
    return hashlib.sha256((text + "?").encode("ascii")).digest()[0] == 0


def refusal_reason(text: str) -> str | None:
    """Return why ``text`` must be refused, or None if it is not key material."""
    stripped = text.strip()
    if not stripped:
        return None

    words = _looks_like_seed_phrase(stripped)
    if words is not None:
        return f"this looks like a {words}-word seed phrase"
    if "-----BEGIN" in stripped:
        return "this is a PEM or OpenSSH key block"
    if stripped.startswith("{") and ('"cipher"' in stripped.lower() or '"crypto"' in stripped.lower()):
        return "this is an encrypted keystore file"

    lowered = stripped.lower()
    if len(lowered) >= 100 and lowered.startswith(EXTENDED_KEY_PREFIXES):
        return f"this is an extended key ({lowered[:4]}...)"

    body = stripped[2:] if stripped[:2].lower() == "0x" else stripped
    if len(body) == 64 and set(body) <= _HEX:
        return "this is a 64-character raw private key"
    if len(body) == 128 and set(body) <= _HEX:
        return "this is a 128-character raw keypair (secret and public key)"

    wif = _wif_kind(stripped)
    if wif is not None:
        return wif
    if _looks_like_solana_secret(stripped):
        return "this is a Solana secret key (64-byte keypair in Base58)"
    if _looks_like_byte_array_key(stripped):
        return "this is a key written as a byte array"
    if _looks_like_mini_key(stripped):
        return "this is a mini private key"

    return None


def assert_no_key_material(text: str) -> None:
    """Raise :class:`KeyMaterialRefused` if ``text`` looks like key material."""
    reason = refusal_reason(text)
    if reason is not None:
        raise KeyMaterialRefused(f"Refused: {reason}. {REFUSAL_TAIL}")
