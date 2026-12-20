"""What a provider is: one address in, one balance or one exception out."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Protocol

from ..addresses import Address
from ..http import printable


class ProviderError(Exception):
    """A provider could not produce a balance, and said why."""

    def __init__(
        self,
        provider: str,
        message: str,
        *,
        status: int | None = None,
        url: str | None = None,
    ) -> None:
        self.provider = provider
        # Endpoint text is printed to a terminal; strip anything that could
        # drive it, and keep one provider's story to one readable line.
        message = printable(message, 300)
        self.message = message
        self.status = status
        self.url = url
        super().__init__(f"{provider}: {message}")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def base_units(value: Any) -> int | None:
    """Return ``value`` if it is a non-negative integer amount, else None.

    JSON ``true`` is an ``int`` to Python, and a negative balance is not a
    balance, so both are rejected rather than shown.
    """
    if type(value) is not int or value < 0:
        return None
    return value


def format_amount(amount: int, decimals: int) -> str:
    """Render base units as a decimal string, without float rounding."""
    value = Decimal(amount).scaleb(-decimals)
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


@dataclass(frozen=True)
class Balance:
    """A balance in base units, with enough context to judge how fresh it is.

    ``amount`` is confirmed balance in the chain's smallest unit (satoshi, wei,
    lamport). It is not a price and this package never converts it to money.
    """

    address: str
    chain: str
    amount: int
    unit: str
    decimals: int
    provider: str
    observed_at: str
    height: int | None = None
    unconfirmed: int | None = None
    cached: bool = False

    @property
    def formatted(self) -> str:
        return format_amount(self.amount, self.decimals)

    @property
    def unconfirmed_formatted(self) -> str | None:
        if self.unconfirmed is None:
            return None
        return format_amount(self.unconfirmed, self.decimals)

    def to_dict(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "chain": self.chain,
            "amount": self.amount,
            "unit": self.unit,
            "decimals": self.decimals,
            "formatted": self.formatted,
            "unconfirmed": self.unconfirmed,
            "unconfirmed_formatted": self.unconfirmed_formatted,
            "provider": self.provider,
            "observed_at": self.observed_at,
            "height": self.height,
            "cached": self.cached,
        }

    def with_cache_flag(self, cached: bool) -> Balance:
        return Balance(
            address=self.address,
            chain=self.chain,
            amount=self.amount,
            unit=self.unit,
            decimals=self.decimals,
            provider=self.provider,
            observed_at=self.observed_at,
            height=self.height,
            unconfirmed=self.unconfirmed,
            cached=cached,
        )


class Provider(Protocol):
    name: str
    chain: str

    def fetch(self, address: Address) -> Balance: ...


def iso_time(seconds: Any) -> str | None:
    """A Unix time from an endpoint as ISO 8601 UTC, or None if it is not a time."""
    if type(seconds) is not int or seconds < 0:
        return None
    try:
        moment = datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return moment.isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class HistoryItem:
    """One thing that happened to an address, as one source reported it.

    ``amount`` is the change for this address in base units when the source
    says it (negative for money out), or None when it does not. ``token`` is the
    contract address for a token transfer, None for the native coin.
    """

    ref: str
    kind: str
    time: str | None = None
    block: int | None = None
    amount: int | None = None
    token: str | None = None
    counterparty: str | None = None
    status: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "kind": self.kind,
            "time": self.time,
            "block": self.block,
            "amount": self.amount,
            "token": self.token,
            "counterparty": self.counterparty,
            "status": self.status,
        }


@dataclass(frozen=True)
class History:
    """What one source could say about an address's past, and how much of it that is.

    ``source`` is ``node`` when a full node answered from its own data and
    ``indexer`` when the answer came from an address index such as Esplora.
    ``complete`` is True only when the source says this is every item there is.
    ``coverage`` says in words what was looked at, so a partial answer is never
    mistaken for the whole history.
    """

    address: str
    chain: str
    provider: str
    source: str
    coverage: str
    complete: bool
    unit: str
    decimals: int
    items: tuple[HistoryItem, ...] = ()
    sent_count: int | None = None
    observed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "chain": self.chain,
            "provider": self.provider,
            "source": self.source,
            "coverage": self.coverage,
            "complete": self.complete,
            "unit": self.unit,
            "decimals": self.decimals,
            "sent_count": self.sent_count,
            "observed_at": self.observed_at,
            "items": [item.to_dict() for item in self.items],
        }
