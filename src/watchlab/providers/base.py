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
