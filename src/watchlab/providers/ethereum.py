"""Ethereum balances over JSON-RPC: eth_getBalance at the latest block."""

from __future__ import annotations

import json
import re
from typing import Any

from ..addresses import ETHEREUM, Address
from ..http import HttpClient, HttpError, JsonError, TransportError
from .base import Balance, ProviderError, utc_now

# JSON-RPC quantities are "0x" followed by hex digits. int(x, 16) alone would
# also take "-0x10", "1_0", " 0x10 " and full-width digits.
_QUANTITY = re.compile(r"0x[0-9a-fA-F]{1,64}")

DEFAULT_ETHEREUM_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("publicnode", "https://ethereum-rpc.publicnode.com"),
    ("cloudflare-eth", "https://cloudflare-eth.com"),
)


class EthereumProvider:
    chain = ETHEREUM

    def __init__(self, name: str, url: str, http: HttpClient) -> None:
        self.name = name
        self.url = url
        self.http = http

    def _call(self, method: str, params: list[Any]) -> Any:
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        ).encode("utf-8")
        try:
            data = self.http.post_json(self.url, payload)
        except HttpError as exc:
            raise ProviderError(self.name, str(exc), status=exc.status, url=self.url) from None
        except (TransportError, JsonError) as exc:
            raise ProviderError(self.name, str(exc), url=self.url) from None
        if not isinstance(data, dict):
            raise ProviderError(self.name, "expected a JSON-RPC object", url=self.url)
        error = data.get("error")
        if error is not None:
            if isinstance(error, dict):
                message = f"RPC error {error.get('code')}: {error.get('message')}"
            else:
                message = f"RPC error: {error}"
            raise ProviderError(self.name, message, url=self.url)
        if "result" not in data:
            raise ProviderError(self.name, "JSON-RPC response has no result", url=self.url)
        return data["result"]

    def fetch(self, address: Address) -> Balance:
        result = self._call("eth_getBalance", [address.value, "latest"])
        if not isinstance(result, str):
            raise ProviderError(self.name, "eth_getBalance returned a non-string result", url=self.url)
        if _QUANTITY.fullmatch(result) is None:
            raise ProviderError(
                self.name, f"eth_getBalance returned {result[:80]!r}, not a 0x hex quantity", url=self.url
            )
        amount = int(result, 16)

        height: int | None = None
        try:
            block = self._call("eth_blockNumber", [])
            if isinstance(block, str) and _QUANTITY.fullmatch(block):
                height = int(block, 16)
        except ProviderError:
            # The balance is already in hand; a missing height is not a failure.
            height = None

        return Balance(
            address=address.value,
            chain=ETHEREUM,
            amount=amount,
            unit="ETH",
            decimals=18,
            provider=self.name,
            observed_at=utc_now(),
            height=height,
        )
