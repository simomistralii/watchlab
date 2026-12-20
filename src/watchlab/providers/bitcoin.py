"""Bitcoin: an Esplora API by default, or your own Bitcoin Core node.

Esplora (Blockstream, mempool.space, or one you run) is an address index: it
reports funded and spent totals for confirmed transactions and for the mempool
separately, and can list an address's transactions. Confirmed balance is funded
minus spent; the mempool difference is reported as unconfirmed rather than
folded into the total, so a pending outgoing payment does not look like it
already left.

Bitcoin Core keeps no address index, but every full node, pruned or not, holds
the set of unspent outputs. ``scantxoutset`` walks that set for one address
and returns the coins it holds right now. That is the balance, from your own
node, with no third party at all. It is not a history: spent coins are gone
from the set, and only an address index (Esplora, electrs, Fulcrum) can list
them. The coverage line says so.
"""

from __future__ import annotations

import base64
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from ..addresses import BITCOIN, Address
from ..chains import SPECS
from ..http import HttpClient, HttpError, JsonError, TransportError
from .base import Balance, History, HistoryItem, ProviderError, base_units, iso_time, utc_now

DEFAULT_BITCOIN_ENDPOINTS: tuple[tuple[str, str], ...] = SPECS[BITCOIN].endpoints

_TXID = re.compile(r"[0-9a-f]{64}")
ESPLORA_PAGE = 25
SATOSHI = Decimal(100_000_000)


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

    def _get(self, path: str) -> Any:
        url = f"{self.base_url}{path}"
        try:
            return self.http.get_json(url)
        except HttpError as exc:
            raise ProviderError(self.name, str(exc), status=exc.status, url=url) from None
        except (TransportError, JsonError) as exc:
            raise ProviderError(self.name, str(exc), url=url) from None

    def _summary(self, address: Address) -> dict[str, Any]:
        data = self._get(f"/address/{quote(address.value, safe='')}")
        if not isinstance(data, dict):
            raise ProviderError(self.name, "expected a JSON object")
        return data

    def fetch(self, address: Address) -> Balance:
        data = self._summary(address)
        confirmed = _totals(data.get("chain_stats"), "chain_stats", self.name)
        if confirmed < 0:
            # More spent than ever funded is impossible on chain. Report the
            # endpoint as broken rather than print a negative balance.
            raise ProviderError(self.name, "chain_stats spends more than it funds")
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

    def history(self, address: Address, *, limit: int = 25) -> History:
        """Transactions newest first: the mempool, then confirmed pages of 25."""
        summary = self._summary(address)
        stats = summary.get("chain_stats")
        total = base_units(stats.get("tx_count")) if isinstance(stats, dict) else None

        quoted = quote(address.value, safe="")
        items: list[HistoryItem] = []
        page = self._get(f"/address/{quoted}/txs")
        reached_start = False
        while True:
            if not isinstance(page, list):
                raise ProviderError(self.name, "the transaction list is not a list")
            confirmed_in_page = 0
            last_confirmed: str | None = None
            for entry in page:
                item = self._item(entry, address.value)
                if item is None:
                    continue
                items.append(item)
                if item.status == "ok":
                    confirmed_in_page += 1
                    last_confirmed = item.ref
            if confirmed_in_page < ESPLORA_PAGE or last_confirmed is None:
                reached_start = True
                break
            if len(items) >= limit:
                break
            page = self._get(f"/address/{quoted}/txs/chain/{last_confirmed}")

        shown = items[:limit]
        if reached_start and len(shown) == len(items):
            coverage = f"every transaction ({len(shown)})"
        else:
            coverage = f"the newest {len(shown)}" + (f" of {total:,} confirmed" if total is not None else "")
        return History(
            address=address.value,
            chain=BITCOIN,
            provider=self.name,
            source="indexer",
            coverage=coverage + "; from an Esplora address index, not from a node of your own",
            complete=reached_start and len(shown) == len(items),
            unit="BTC",
            decimals=8,
            items=tuple(shown),
            observed_at=utc_now(),
        )

    @staticmethod
    def _item(entry: Any, owner: str) -> HistoryItem | None:
        if not isinstance(entry, dict):
            return None
        txid = entry.get("txid")
        if not isinstance(txid, str) or not _TXID.fullmatch(txid):
            return None
        change = 0
        for output in entry.get("vout") or []:
            if isinstance(output, dict) and output.get("scriptpubkey_address") == owner:
                change += base_units(output.get("value")) or 0
        for spend in entry.get("vin") or []:
            prevout = spend.get("prevout") if isinstance(spend, dict) else None
            if isinstance(prevout, dict) and prevout.get("scriptpubkey_address") == owner:
                change -= base_units(prevout.get("value")) or 0
        status = entry.get("status")
        confirmed = isinstance(status, dict) and status.get("confirmed") is True
        return HistoryItem(
            ref=txid,
            kind="received" if change > 0 else "sent" if change < 0 else "transaction",
            time=iso_time(status.get("block_time")) if confirmed and isinstance(status, dict) else None,
            block=base_units(status.get("block_height")) if confirmed and isinstance(status, dict) else None,
            amount=change,
            status="ok" if confirmed else "pending",
        )


def split_credentials(url: str) -> tuple[str, dict[str, str]]:
    """Move ``user:password@`` out of a URL into a Basic auth header.

    The URL that is kept, and so every error message that names it, carries no
    password. Bitcoin Core's cookie file holds ``__cookie__:password``, so
    ``http://$(cat ~/.bitcoin/.cookie)@127.0.0.1:8332`` works too.
    """
    parts = urlsplit(url)
    if not parts.username and not parts.password:
        return url, {}
    user, password = unquote(parts.username or ""), unquote(parts.password or "")
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, "")), {
        "Authorization": f"Basic {token}"
    }


class BitcoinCoreProvider:
    """A Bitcoin Core node's own UTXO set, read with ``scantxoutset``."""

    chain = BITCOIN
    # A scan reads the whole UTXO set: tens of seconds to a few minutes.
    SCAN_TIMEOUT = 600.0

    def __init__(self, name: str, url: str, http: HttpClient) -> None:
        self.name = name
        self.url, self.headers = split_credentials(url)
        self.http = http

    def _scan(self, address: Address) -> dict[str, Any]:
        payload = json.dumps(
            {
                "jsonrpc": "1.0",
                "id": "watchlab",
                "method": "scantxoutset",
                "params": ["start", [f"addr({address.value})"]],
            }
        ).encode("utf-8")
        try:
            data = self.http.post_json(
                self.url,
                payload,
                headers=self.headers,
                timeout=max(self.http.timeout, self.SCAN_TIMEOUT),
                exact=True,
            )
        except HttpError as exc:
            hint = " (check the RPC user and password)" if exc.status in (401, 403) else ""
            raise ProviderError(self.name, f"{exc}{hint}", status=exc.status, url=self.url) from None
        except (TransportError, JsonError) as exc:
            raise ProviderError(self.name, str(exc), url=self.url) from None
        if not isinstance(data, dict):
            raise ProviderError(self.name, "expected a JSON-RPC object", url=self.url)
        error = data.get("error")
        if error is not None:
            message = error.get("message") if isinstance(error, dict) else error
            raise ProviderError(self.name, f"RPC error: {message}", url=self.url)
        result = data.get("result")
        if not isinstance(result, dict) or result.get("success") is not True:
            raise ProviderError(self.name, "scantxoutset did not finish", url=self.url)
        return result

    def _satoshi(self, amount: Any) -> int:
        try:
            value = Decimal(amount) * SATOSHI if isinstance(amount, (Decimal, int)) else None
        except InvalidOperation:  # pragma: no cover - Decimal * int does not raise
            value = None
        if isinstance(amount, bool) or value is None or value < 0 or value != value.to_integral_value():
            raise ProviderError(self.name, "scantxoutset returned an amount that is not whole satoshis")
        return int(value)

    def fetch(self, address: Address) -> Balance:
        result = self._scan(address)
        return Balance(
            address=address.value,
            chain=BITCOIN,
            amount=self._satoshi(result.get("total_amount")),
            unit="BTC",
            decimals=8,
            provider=self.name,
            observed_at=utc_now(),
            height=base_units(result.get("height")),
        )

    def history(self, address: Address, *, limit: int = 25) -> History:
        result = self._scan(address)
        unspents = result.get("unspents")
        if not isinstance(unspents, list):
            raise ProviderError(self.name, "scantxoutset returned no unspent list")
        items = []
        for coin in unspents:
            if not isinstance(coin, dict):
                continue
            txid, vout = coin.get("txid"), base_units(coin.get("vout"))
            if not isinstance(txid, str) or not _TXID.fullmatch(txid) or vout is None:
                continue
            items.append(
                HistoryItem(
                    ref=f"{txid}:{vout}",
                    kind="unspent output",
                    block=base_units(coin.get("height")),
                    amount=self._satoshi(coin.get("amount")),
                )
            )
        items.sort(key=lambda item: item.block or 0, reverse=True)
        height = base_units(result.get("height"))
        coverage = (
            f"the {len(items)} unspent outputs in your node's UTXO set"
            + (f" at height {height:,}" if height is not None else "")
            + "; spent outputs are not in the set, so this is what the address holds, not its history"
        )
        if len(items) > limit:
            coverage += f"; showing the newest {limit}"
        return History(
            address=address.value,
            chain=BITCOIN,
            provider=self.name,
            source="node",
            coverage=coverage,
            complete=False,
            unit="BTC",
            decimals=8,
            items=tuple(items[:limit]),
            observed_at=utc_now(),
        )
