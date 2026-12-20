"""Bitcoin balances from an Esplora-compatible API (Blockstream, mempool.space).

Esplora reports funded and spent totals for confirmed transactions and for the
mempool separately. Confirmed balance is funded minus spent; the mempool
difference is reported as unconfirmed rather than folded into the total, so a
pending outgoing payment does not look like it already left.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from ..addresses import BITCOIN, Address
from ..http import HttpClient, HttpError, JsonError, TransportError
from .base import Balance, ProviderError, base_units, utc_now

DEFAULT_BITCOIN_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("blockstream", "https://blockstream.info/api"),
    ("mempool.space", "https://mempool.space/api"),
)


def _totals(stats: Any, field: str, provider: str) -> int:
    """Funded minus spent. Each total must be a non-negative integer of satoshis."""
    if not isinstance(stats, dict):
        raise ProviderError(provider, f"response is missing {field!r}")
    funded = base_units(stats.get("funded_txo_sum"))
    spent = base_units(stats.get("spent_txo_sum"))
    if funded is None or spent is None:
        raise ProviderError(provider, f"{field!r} has no non-negative integer funded/spent totals")
    return funded - spent


class EsploraProvider:
    chain = BITCOIN

    def __init__(self, name: str, base_url: str, http: HttpClient) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.http = http

    def fetch(self, address: Address) -> Balance:
        url = f"{self.base_url}/address/{quote(address.value, safe='')}"
        try:
            data = self.http.get_json(url)
        except HttpError as exc:
            raise ProviderError(self.name, str(exc), status=exc.status, url=url) from None
        except (TransportError, JsonError) as exc:
            raise ProviderError(self.name, str(exc), url=url) from None

        if not isinstance(data, dict):
            raise ProviderError(self.name, "expected a JSON object", url=url)
        confirmed = _totals(data.get("chain_stats"), "chain_stats", self.name)
        if confirmed < 0:
            # More spent than ever funded is impossible on chain. Report the
            # endpoint as broken rather than print a negative balance.
            raise ProviderError(self.name, "chain_stats spends more than it funds", url=url)
        # The mempool difference may be negative: a pending payment out.
        unconfirmed = _totals(data.get("mempool_stats"), "mempool_stats", self.name)

        return Balance(
            address=address.value,
            chain=BITCOIN,
            amount=confirmed,
            unit="BTC",
            decimals=8,
            provider=self.name,
            observed_at=utc_now(),
            height=None,
            unconfirmed=unconfirmed,
        )
