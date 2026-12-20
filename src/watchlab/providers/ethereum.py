"""EVM chains over JSON-RPC: Ethereum, BNB Smart Chain, Polygon, Arbitrum, Base, ...

Every EVM chain answers the same node interface, so one class serves them all.
What differs is a row in :mod:`watchlab.chains`: the chain ID, the unit and the
endpoints. Before an endpoint's balance is believed, it is asked for its chain
ID (EIP-695 ``eth_chainId``) and refused if that is not the chain we meant.

History is the part a node does not give for free. An Ethereum node keeps no
index from an address to its transactions, so watchlab reports what a node can
answer honestly:

* ``eth_getTransactionCount``: how many transactions the address has *sent*,
  ever. That number is exact.
* ``eth_getLogs`` for the ERC-20/ERC-721 ``Transfer`` event, with the address
  as sender or recipient, over a window of recent blocks. Token transfers in
  that window are complete; older ones are outside it, and the coverage line
  says so.
* Plain transfers of the native coin (ETH, BNB, POL, ...) leave no log, so no
  standard node method can list them without reading every block. They are not
  listed, and the coverage line says that too.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..addresses import ETHEREUM, Address, eip55
from ..chains import SPECS, ChainSpec
from ..http import HttpClient, HttpError, JsonError, TransportError
from .base import Balance, History, HistoryItem, ProviderError, iso_time, utc_now

# JSON-RPC quantities are "0x" followed by hex digits. int(x, 16) alone would
# also take "-0x10", "1_0", " 0x10 " and full-width digits.
_QUANTITY = re.compile(r"0x[0-9a-fA-F]{1,64}")
_DATA_WORD = re.compile(r"0x[0-9a-fA-F]{64}")
_TOPIC = re.compile(r"0x0{24}[0-9a-fA-F]{40}")
_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")

# keccak256("Transfer(address,address,uint256)"): ERC-20 and ERC-721 alike.
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

DEFAULT_ETHEREUM_ENDPOINTS: tuple[tuple[str, str], ...] = SPECS[ETHEREUM].endpoints

MAX_WINDOW = 100_000
_RANGE_WORDS = ("range", "limit", "too many", "too large", "exceed", "more than", "-32005")


def quantity(value: Any) -> int | None:
    """Parse a JSON-RPC quantity strictly, or return None."""
    if isinstance(value, str) and _QUANTITY.fullmatch(value):
        return int(value, 16)
    return None


def _topic_for(address: str) -> str:
    return "0x" + "0" * 24 + address[2:].lower()


def _address_from_topic(topic: Any) -> str | None:
    if isinstance(topic, str) and _TOPIC.fullmatch(topic):
        return eip55(topic[-40:])
    return None


class EvmProvider:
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
        self.spec = spec or SPECS[ETHEREUM]
        self.chain = self.spec.name
        self.headers = headers
        self._chain_checked = False

    # ----------------------------------------------------------- plumbing

    def _call(self, method: str, params: list[Any]) -> Any:
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
        try:
            data = self.http.post_json(self.url, payload, headers=self.headers)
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

    def _verify_chain(self) -> None:
        """Refuse an endpoint that serves a different chain than the one asked for."""
        if self._chain_checked or self.spec.chain_id is None:
            return
        answer = quantity(self._call("eth_chainId", []))
        if answer is None:
            raise ProviderError(self.name, "eth_chainId did not return a chain ID", url=self.url)
        if answer != self.spec.chain_id:
            raise ProviderError(
                self.name,
                f"this endpoint serves chain ID {answer}, not {self.spec.title} ({self.spec.chain_id})",
                url=self.url,
            )
        self._chain_checked = True

    def _block_number(self) -> int | None:
        try:
            return quantity(self._call("eth_blockNumber", []))
        except ProviderError:
            return None

    # ------------------------------------------------------------- balance

    def fetch(self, address: Address) -> Balance:
        self._verify_chain()
        result = self._call("eth_getBalance", [address.value, "latest"])
        if not isinstance(result, str):
            raise ProviderError(self.name, "eth_getBalance returned a non-string result", url=self.url)
        amount = quantity(result)
        if amount is None:
            raise ProviderError(
                self.name, f"eth_getBalance returned {result[:80]!r}, not a 0x hex quantity", url=self.url
            )
        return Balance(
            address=address.value,
            chain=self.chain,
            amount=amount,
            unit=self.spec.unit,
            decimals=self.spec.decimals,
            provider=self.name,
            observed_at=utc_now(),
            # The balance is already in hand; a missing height is not a failure.
            height=self._block_number(),
        )

    # ------------------------------------------------------------- history

    def _logs(self, start: int, end: int, topics: list[Any]) -> list[Any]:
        result = self._call("eth_getLogs", [{"fromBlock": hex(start), "toBlock": hex(end), "topics": topics}])
        if not isinstance(result, list):
            raise ProviderError(self.name, "eth_getLogs returned no list", url=self.url)
        return result

    def _transfers(self, topic: str, latest: int, window: int) -> tuple[list[Any], int]:
        """Logs where ``topic`` is the sender, then the recipient; narrows the window if refused."""
        while True:
            start = max(0, latest - window + 1)
            try:
                sent = self._logs(start, latest, [TRANSFER_TOPIC, topic])
                received = self._logs(start, latest, [TRANSFER_TOPIC, None, topic])
                return sent + received, window
            except ProviderError as exc:
                lowered = exc.message.lower()
                if window <= 16 or not any(word in lowered for word in _RANGE_WORDS):
                    raise
                window //= 4

    def history(self, address: Address, *, limit: int = 25, blocks: int = 5_000) -> History:
        self._verify_chain()
        sent_count = quantity(self._call("eth_getTransactionCount", [address.value, "latest"]))
        if sent_count is None:
            raise ProviderError(self.name, "eth_getTransactionCount returned no quantity", url=self.url)
        latest = self._block_number()
        if latest is None:
            raise ProviderError(self.name, "eth_blockNumber returned no block number", url=self.url)
        asked = max(1, min(blocks, MAX_WINDOW))
        logs, window = self._transfers(_topic_for(address.value), latest, asked)
        start = max(0, latest - window + 1)

        found: dict[tuple[str, int], tuple[int, int, HistoryItem]] = {}
        for log in logs:
            entry = self._item(log, address.value)
            if entry is not None:
                found[(entry[2].ref, entry[1])] = entry
        ordered = [entry[2] for entry in sorted(found.values(), key=lambda e: (e[0], e[1]), reverse=True)]

        span = f"blocks {start:,} to {latest:,} ({latest - start + 1:,} blocks)"
        coverage = (
            f"token transfers in {span}; {sent_count:,} transactions sent in total; "
            f"plain {self.spec.unit} transfers are not indexed by nodes and are not listed"
        )
        if window < asked:
            coverage += f"; the endpoint refused a wider window, so it was cut to {window:,} blocks"
        if len(ordered) > limit:
            coverage += f"; showing the newest {limit} of {len(ordered)}"
        return History(
            address=address.value,
            chain=self.chain,
            provider=self.name,
            source="node",
            coverage=coverage,
            complete=False,
            unit=self.spec.unit,
            decimals=self.spec.decimals,
            items=tuple(ordered[:limit]),
            sent_count=sent_count,
            observed_at=utc_now(),
        )

    def _item(self, log: Any, owner: str) -> tuple[int, int, HistoryItem] | None:
        if not isinstance(log, dict) or log.get("removed") is True:
            return None
        topics = log.get("topics")
        if not isinstance(topics, list) or len(topics) < 3 or topics[0] != TRANSFER_TOPIC:
            return None
        sender, recipient = _address_from_topic(topics[1]), _address_from_topic(topics[2])
        block, index = quantity(log.get("blockNumber")), quantity(log.get("logIndex"))
        tx_hash, token = log.get("transactionHash"), log.get("address")
        if sender is None or recipient is None or block is None:
            return None
        if not isinstance(tx_hash, str) or not _DATA_WORD.fullmatch(tx_hash):
            return None
        if not isinstance(token, str) or not _ADDRESS.fullmatch(token):
            return None
        data = log.get("data")
        value: int | None
        if len(topics) == 3 and isinstance(data, str) and _DATA_WORD.fullmatch(data):
            value, noun = int(data, 16), "token"
        else:
            # ERC-721 puts the token ID in a fourth topic and sends no amount.
            value, noun = None, "nft"
        signed: int | None
        if sender == owner and recipient == owner:
            kind, signed, other = f"{noun} transfer to self", (0 if value is not None else None), owner
        elif recipient == owner:
            kind, signed, other = f"{noun} transfer in", value, sender
        else:
            kind, signed, other = f"{noun} transfer out", (-value if value is not None else None), recipient
        return (
            block,
            index or 0,
            HistoryItem(
                ref=tx_hash,
                kind=kind,
                time=iso_time(quantity(log.get("blockTimestamp"))),
                block=block,
                amount=signed,
                token=eip55(token[2:]),
                counterparty=other,
            ),
        )


class EthereumProvider(EvmProvider):
    """The Ethereum mainnet provider, kept by name for code written against 0.1."""

    def __init__(self, name: str, url: str, http: HttpClient, spec: ChainSpec | None = None) -> None:
        super().__init__(name, url, http, spec or SPECS[ETHEREUM])
