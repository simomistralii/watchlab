"""The library API: addresses in, balances or explicit errors out."""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from . import chains as chain_table
from .addresses import CHAINS, SOLANA, Address, InvalidAddress, family, validate
from .cache import TTLCache
from .guard import KeyMaterialRefused, assert_no_key_material, shown
from .http import HttpClient, RateLimiter, Transport
from .providers import (
    Balance,
    BitcoinCoreProvider,
    EsploraProvider,
    EvmProvider,
    History,
    Provider,
    ProviderError,
    SolanaProvider,
)
from .providers.bitcoin import split_credentials

Endpoints = Mapping[str, Sequence[tuple[str, str]]]

DEFAULT_ENDPOINTS: dict[str, Sequence[tuple[str, str]]] = {
    spec.name: spec.endpoints for spec in chain_table.CHAIN_SPECS
}

# A Bitcoin endpoint is Esplora unless its URL says it is a Bitcoin Core node.
CORE_PREFIX = "core+"
ESPLORA_PREFIX = "esplora+"


class BalanceUnavailable(Exception):
    """Every provider for this chain failed. ``errors`` says how each one failed."""

    def __init__(self, address: str, errors: Sequence[str], *, what: str = "balance") -> None:
        self.address = address
        self.errors = list(errors)
        detail = "; ".join(self.errors) if self.errors else "no provider is configured"
        article = "an" if what[0] in "aeiou" else "a"
        super().__init__(f"no provider reported {article} {what} for {address}: {detail}")


def _chain_list(chain: str | Sequence[str] | None) -> list[str] | None:
    if chain is None:
        return None
    if isinstance(chain, str):
        try:
            return chain_table.expand(chain)
        except ValueError as exc:
            raise InvalidAddress(str(exc)) from None
    names: list[str] = []
    for item in chain:
        names.extend(chain_table.expand(item))
    return [name for name in CHAINS if name in names]


@dataclass(frozen=True)
class Lookup:
    """One input address and what came back for it.

    ``input`` is the text the caller supplied. The CLI deliberately does not
    print it when ``refused`` is set, so a pasted seed phrase never lands in a
    terminal scrollback or a JSON file.
    """

    input: str
    address: Address | None = None
    balance: Balance | None = None
    error: str | None = None
    refused: bool = False

    @property
    def ok(self) -> bool:
        return self.balance is not None

    def to_dict(self) -> dict[str, Any]:
        if self.refused:
            return {"refused": True, "reason": self.error}
        payload: dict[str, Any] = {"input": shown(self.input)}
        if self.address is not None:
            payload.update(self.address.to_dict())
        if self.balance is not None:
            payload["balance"] = self.balance.to_dict()
        if self.error is not None:
            payload["error"] = self.error
        payload["ok"] = self.ok
        return payload


def _provider(chain: str, name: str, url: str, http: HttpClient, auth: str | None = None) -> Provider:
    spec = chain_table.SPECS[chain]
    if spec.family == chain_table.BITCOIN_FAMILY:
        if url.startswith(CORE_PREFIX):
            return BitcoinCoreProvider(name, url.removeprefix(CORE_PREFIX), http, headers=_auth_headers(auth))
        return EsploraProvider(name, url.removeprefix(ESPLORA_PREFIX), http)
    clean, headers = split_credentials(url)
    if auth:
        headers = {**headers, "Authorization": auth}
    if spec.family == chain_table.EVM_FAMILY:
        return EvmProvider(name, clean, http, spec, headers=headers or None)
    return SolanaProvider(name, clean, http, spec, headers=headers or None)


def _auth_headers(auth: str | None) -> dict[str, str] | None:
    return {"Authorization": auth} if auth else None


def _build_providers(
    http: HttpClient, endpoints: Endpoints, auth: Mapping[str, str] | None = None
) -> dict[str, list[Provider]]:
    merged: dict[str, Sequence[tuple[str, str]]] = dict(DEFAULT_ENDPOINTS)
    for chain, items in endpoints.items():
        name = chain_table.canonical(chain)
        if name is None:
            raise ValueError(f"unknown chain {chain!r} in endpoints")
        merged[name] = items
    credentials = dict(auth or {})
    return {
        chain: [
            _provider(chain, name, url, http, credentials.get(chain)) for name, url in merged.get(chain, ())
        ]
        for chain in CHAINS
    }


class Client:
    """Read balances of public addresses.

    ``transport`` is injectable: pass a recorded-response transport in tests and
    nothing touches the network. ``clock`` and ``sleep`` are injectable for the
    same reason, so cache expiry and rate limiting are testable without waiting.
    """

    def __init__(
        self,
        *,
        transport: Transport | None = None,
        timeout: float = 10.0,
        max_retries: int = 2,
        cache_ttl: float = 60.0,
        cache: TTLCache | None = None,
        endpoints: Endpoints | None = None,
        auth: Mapping[str, str] | None = None,
        min_request_interval: float = 1.0,
        sleep: Any = time.sleep,
        clock: Any = time.monotonic,
    ) -> None:
        self.http = HttpClient(
            transport,
            timeout=timeout,
            max_retries=max_retries,
            limiter=RateLimiter(min_request_interval, clock=clock, sleep=sleep),
            sleep=sleep,
            clock=clock,
        )
        self.cache = cache if cache is not None else TTLCache(cache_ttl, clock=clock)
        self._providers = _build_providers(self.http, endpoints or {}, auth)

    @property
    def providers(self) -> dict[str, list[Provider]]:
        return self._providers

    def address(self, text: str, *, chain: str | None = None) -> Address:
        """Validate an address, refusing key material first."""
        assert_no_key_material(text)
        return validate(text, chain)

    def balance(
        self,
        text: str,
        *,
        chain: str | None = None,
        provider: str | None = None,
        use_cache: bool = True,
    ) -> Balance:
        """Return one balance, trying each configured provider in order."""
        address = self.address(text, chain=chain)
        providers = self._providers.get(address.chain, [])
        if provider is not None:
            providers = [item for item in providers if item.name == provider]
            if not providers:
                available = ", ".join(item.name for item in self._providers.get(address.chain, []))
                raise ValueError(
                    f"no provider named {provider!r} for {address.chain}; available: {available}"
                )

        key = (address.chain, address.value, provider or "*")
        if use_cache:
            cached = self.cache.get(key)
            if isinstance(cached, Balance):
                return cached.with_cache_flag(True)

        errors: list[str] = []
        for candidate in providers:
            try:
                balance = candidate.fetch(address)
            except ProviderError as exc:
                errors.append(str(exc))
                continue
            if use_cache:
                self.cache.set(key, balance)
            return balance

        raise BalanceUnavailable(address.value, errors)

    def balances(
        self,
        texts: Iterable[str],
        *,
        chain: str | Sequence[str] | None = None,
        provider: str | None = None,
        use_cache: bool = True,
    ) -> list[Lookup]:
        """Look up many addresses, turning every failure into a row rather than an exception.

        ``chain`` may name several chains (``["bnb", "polygon"]``, or
        ``"evm"``/``"all"`` through :func:`watchlab.chains.expand`): each
        address is then looked up on every listed chain of its own family, one
        row per chain, so one ``0x`` address can be read on every EVM chain.

        A refused or invalid address never reaches a provider, and a provider
        failure is reported as an error row. No path here produces a zero
        balance for a lookup that did not succeed.
        """
        wanted = _chain_list(chain)
        results: list[Lookup] = []
        # Keep the existing fallback order for multi-endpoint configurations.
        nodes = [p for p in self._providers.get(SOLANA, []) if provider is None or p.name == provider]
        node = nodes[0] if len(nodes) == 1 else None
        pending: dict[Address, list[int]] = {}
        for text in texts:
            try:
                assert_no_key_material(text)
                detected = validate(text)
            except KeyMaterialRefused as exc:
                results.append(Lookup(input=text, error=str(exc), refused=True))
                continue
            except ValueError as exc:
                results.append(Lookup(input=text, error=str(exc)))
                continue

            targets = [detected.chain] if wanted is None else [
                name for name in wanted if family(name) == family(detected.chain)
            ]
            if not targets:
                listed = ", ".join(wanted or ())
                results.append(Lookup(input=text, error=f"address is {detected.chain}, not {listed}"))
                continue
            for target in targets:
                address = validate(text, target)
                if target == SOLANA and isinstance(node, SolanaProvider):
                    cached = self.cache.get((target, address.value, provider or "*")) if use_cache else None
                    if isinstance(cached, Balance):
                        results.append(Lookup(text, address, cached.with_cache_flag(True)))
                    else:
                        pending.setdefault(address, []).append(len(results))
                        results.append(Lookup(text, address))
                    continue
                try:
                    balance = self.balance(text, chain=target, provider=provider, use_cache=use_cache)
                except (BalanceUnavailable, ValueError) as exc:
                    results.append(Lookup(input=text, address=address, error=str(exc)))
                    continue
                results.append(Lookup(input=text, address=address, balance=balance))
        if pending and isinstance(node, SolanaProvider):
            self._solana_balances(node, pending, results, provider, use_cache)
        return results

    def _solana_balances(
        self,
        node: SolanaProvider,
        pending: dict[Address, list[int]],
        results: list[Lookup],
        provider: str | None,
        use_cache: bool,
    ) -> None:
        """Fill the original row positions, requesting each distinct cache miss once."""
        addresses = list(pending)
        try:
            answers: list[Balance | ProviderError] = (
                [node.fetch(addresses[0])] if len(addresses) == 1 else node.fetch_many(addresses)
            )
        except ProviderError as exc:
            answers = [exc] * len(addresses)
        for address, answer in zip(addresses, answers, strict=True):
            if use_cache and isinstance(answer, Balance):
                self.cache.set((SOLANA, address.value, provider or "*"), answer)
            for offset, index in enumerate(pending[address]):
                text = results[index].input
                if isinstance(answer, ProviderError):
                    error = BalanceUnavailable(address.value, [str(answer)])
                    results[index] = Lookup(text, address, error=str(error))
                else:
                    value = answer.with_cache_flag(True) if use_cache and offset else answer
                    results[index] = Lookup(text, address, value)

    def history(
        self,
        text: str,
        *,
        chain: str | None = None,
        provider: str | None = None,
        limit: int = 25,
        blocks: int = 5_000,
        details: bool = False,
    ) -> History:
        """What the chain's providers can say about an address's past, from the first that answers.

        The result always says where it came from (``source``: your node, a
        public node or an address index) and how much it covers. Nothing here
        claims a complete history unless the source says it is complete.
        """
        address = self.address(text, chain=chain)
        candidates = self._providers.get(address.chain, [])
        if provider is not None:
            candidates = [item for item in candidates if item.name == provider]
            if not candidates:
                available = ", ".join(item.name for item in self._providers.get(address.chain, []))
                raise ValueError(
                    f"no provider named {provider!r} for {address.chain}; available: {available}"
                )
        errors: list[str] = []
        for candidate in candidates:
            try:
                if isinstance(candidate, EvmProvider):
                    return candidate.history(address, limit=limit, blocks=blocks)
                if isinstance(candidate, SolanaProvider):
                    return candidate.history(address, limit=limit, details=details)
                if isinstance(candidate, (EsploraProvider, BitcoinCoreProvider)):
                    return candidate.history(address, limit=limit)
            except ProviderError as exc:
                errors.append(str(exc))
                continue
        raise BalanceUnavailable(address.value, errors, what="history")
