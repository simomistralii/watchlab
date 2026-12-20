"""Solana balances over JSON-RPC: getBalance, with the slot it was read at."""

from __future__ import annotations

import json
from typing import Any

from ..addresses import SOLANA, Address
from ..http import HttpClient, HttpError, JsonError, TransportError
from .base import Balance, ProviderError, base_units, utc_now

DEFAULT_SOLANA_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("solana-mainnet", "https://api.mainnet-beta.solana.com"),
)


class SolanaProvider:
    chain = SOLANA

    def __init__(self, name: str, url: str, http: HttpClient) -> None:
        self.name = name
        self.url = url
        self.http = http

    def fetch(self, address: Address) -> Balance:
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "getBalance",
                "params": [address.value, {"commitment": "finalized"}],
            }
        ).encode("utf-8")
        try:
            data = self.http.post_json(self.url, payload)
        except HttpError as exc:
            raise ProviderError(self.name, str(exc), status=exc.status, url=self.url) from None
        except (TransportError, JsonError) as exc:
            raise ProviderError(self.name, str(exc), url=self.url) from None

        if not isinstance(data, dict):
            raise ProviderError(self.name, "expected a JSON-RPC object", url=self.url)
        if data.get("error") is not None:
            error = data["error"]
            if isinstance(error, dict):
                message = f"RPC error {error.get('code')}: {error.get('message')}"
            else:
                message = f"RPC error: {error}"
            raise ProviderError(self.name, message, url=self.url)

        result: Any = data.get("result")
        if not isinstance(result, dict):
            raise ProviderError(self.name, "getBalance returned no result object", url=self.url)
        value = base_units(result.get("value"))
        if value is None:
            raise ProviderError(
                self.name, "getBalance result has no non-negative integer value", url=self.url
            )
        context = result.get("context")
        height = base_units(context.get("slot")) if isinstance(context, dict) else None

        return Balance(
            address=address.value,
            chain=SOLANA,
            amount=value,
            unit="SOL",
            decimals=9,
            provider=self.name,
            observed_at=utc_now(),
            height=height,
        )
