"""Solana over JSON-RPC: getBalance for the balance, getSignaturesForAddress for history.

Unlike an Ethereum node, a Solana RPC node keeps an index from an address to
the transactions that touched it, so the history here is the chain's own list,
newest first, paged with ``before`` until the limit or the address's first
transaction. With ``details`` each transaction is also fetched, to read how
much SOL this address gained or lost in it.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..addresses import SOLANA, Address
from ..chains import SPECS, ChainSpec
from ..http import HttpClient, HttpError, JsonError, TransportError
from .base import Balance, History, HistoryItem, ProviderError, base_units, iso_time, utc_now

DEFAULT_SOLANA_ENDPOINTS: tuple[tuple[str, str], ...] = SPECS[SOLANA].endpoints

# A signature is 64 bytes in Base58: 87 or 88 characters.
_SIGNATURE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{64,90}")
PAGE = 1000


class SolanaProvider:
    def __init__(
        self,
        name: str,
        url: str,
        http: HttpClient,
        spec: ChainSpec | None = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.url = url
        self.http = http
        self.spec = spec or SPECS[SOLANA]
        self.chain = self.spec.name
        self.headers = headers

    def _post(self, payload: bytes) -> Any:
        try:
            return self.http.post_json(self.url, payload, headers=self.headers)
        except HttpError as exc:
            raise ProviderError(self.name, str(exc), status=exc.status, url=self.url) from None
        except (TransportError, JsonError) as exc:
            raise ProviderError(self.name, str(exc), url=self.url) from None

    def _call(self, method: str, params: list[Any]) -> Any:
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
        return self._result(self._post(payload))

    def _result(self, data: Any) -> Any:
        if not isinstance(data, dict):
            raise ProviderError(self.name, "expected a JSON-RPC object", url=self.url)
        if data.get("error") is not None:
            error = data["error"]
            if isinstance(error, dict):
                message = f"RPC error {error.get('code')}: {error.get('message')}"
            else:
                message = f"RPC error: {error}"
            raise ProviderError(self.name, message, url=self.url)
        return data.get("result")

    def fetch(self, address: Address) -> Balance:
        result = self._call("getBalance", [address.value, {"commitment": "finalized"}])
        return self._balance(address, result)

    def fetch_many(self, addresses: list[Address]) -> list[Balance | ProviderError]:
        """Match replies by ID. A missing reply fails only that lookup."""
        requests = [
            {
                "jsonrpc": "2.0",
                "id": index,
                "method": "getBalance",
                "params": [address.value, {"commitment": "finalized"}],
            }
            for index, address in enumerate(addresses, 1)
        ]
        data = self._post(json.dumps(requests).encode("utf-8"))
        if not isinstance(data, list):
            raise ProviderError(self.name, "expected a JSON-RPC batch", url=self.url)
        replies: dict[int, Any] = {}
        for reply in data:
            key = reply.get("id") if isinstance(reply, dict) else None
            if type(key) is not int or not 1 <= key <= len(addresses) or key in replies:
                raise ProviderError(self.name, "invalid or duplicate batch response ID", url=self.url)
            replies[key] = reply

        results: list[Balance | ProviderError] = []
        for index, address in enumerate(addresses, 1):
            try:
                if index not in replies:
                    raise ProviderError(self.name, "missing getBalance reply", url=self.url)
                results.append(self._balance(address, self._result(replies[index])))
            except ProviderError as exc:
                results.append(exc)
        return results

    def _balance(self, address: Address, result: Any) -> Balance:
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
            chain=self.chain,
            amount=value,
            unit=self.spec.unit,
            decimals=self.spec.decimals,
            provider=self.name,
            observed_at=utc_now(),
            height=height,
        )

    def history(self, address: Address, *, limit: int = 25, details: bool = False) -> History:
        items: list[HistoryItem] = []
        before: str | None = None
        reached_start = False
        while len(items) < limit:
            options: dict[str, Any] = {"limit": min(PAGE, limit - len(items)), "commitment": "finalized"}
            if before is not None:
                options["before"] = before
            page = self._call("getSignaturesForAddress", [address.value, options])
            if not isinstance(page, list):
                raise ProviderError(self.name, "getSignaturesForAddress returned no list", url=self.url)
            for entry in page:
                item = self._item(entry)
                if item is not None:
                    items.append(item)
            if len(page) < options["limit"]:
                reached_start = True
                break
            last = page[-1].get("signature") if isinstance(page[-1], dict) else None
            if not isinstance(last, str) or not _SIGNATURE.fullmatch(last):
                break
            before = last

        if details:
            items = [self._with_amount(item, address.value) for item in items]

        coverage = (
            f"every transaction since the address's first ({len(items)})"
            if reached_start
            else f"the newest {len(items)} transactions; older ones exist past --limit"
        )
        return History(
            address=address.value,
            chain=self.chain,
            provider=self.name,
            source="node",
            coverage=coverage,
            complete=reached_start,
            unit=self.spec.unit,
            decimals=self.spec.decimals,
            items=tuple(items),
            observed_at=utc_now(),
        )

    @staticmethod
    def _item(entry: Any) -> HistoryItem | None:
        if not isinstance(entry, dict):
            return None
        signature = entry.get("signature")
        if not isinstance(signature, str) or not _SIGNATURE.fullmatch(signature):
            return None
        return HistoryItem(
            ref=signature,
            kind="transaction",
            time=iso_time(entry.get("blockTime")),
            block=base_units(entry.get("slot")),
            status="ok" if entry.get("err") is None else "failed",
        )

    def _with_amount(self, item: HistoryItem, owner: str) -> HistoryItem:
        """Read the transaction and take this address's SOL change from its balances."""
        transaction = self._call(
            "getTransaction",
            [item.ref, {"encoding": "json", "maxSupportedTransactionVersion": 0, "commitment": "finalized"}],
        )
        if not isinstance(transaction, dict):
            return item
        meta, body = transaction.get("meta"), transaction.get("transaction")
        if not isinstance(meta, dict) or not isinstance(body, dict):
            return item
        message = body.get("message")
        keys = message.get("accountKeys") if isinstance(message, dict) else None
        if not isinstance(keys, list):
            return item
        loaded = meta.get("loadedAddresses")
        if isinstance(loaded, dict):
            keys = keys + list(loaded.get("writable") or []) + list(loaded.get("readonly") or [])
        if owner not in keys:
            return item
        index = keys.index(owner)
        pre, post = meta.get("preBalances"), meta.get("postBalances")
        if not isinstance(pre, list) or not isinstance(post, list) or index >= min(len(pre), len(post)):
            return item
        before, after = base_units(pre[index]), base_units(post[index])
        if before is None or after is None:
            return item
        return HistoryItem(
            ref=item.ref,
            kind=item.kind,
            time=item.time,
            block=item.block,
            amount=after - before,
            status=item.status,
        )
