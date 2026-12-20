"""Every chain watchlab reads, in one table.

A chain is a family (how its addresses look and how its nodes are asked), a
native unit, and the public endpoints tried in order. The EVM chains share one
address format and one node interface, Ethereum JSON-RPC, so adding one is a
row here: a name, its chain ID, its unit and its endpoints. The chain ID is not
decoration: every EVM endpoint is asked for its ``eth_chainId`` before its
balance is believed, so an endpoint that serves another chain, or a ``--rpc``
pointed at the wrong node, is refused instead of printing someone else's
number.

Every default endpoint is a public node or a public Esplora instance that needs
no account and no key. ``--rpc`` replaces them with your own node.
"""

from __future__ import annotations

from dataclasses import dataclass

BITCOIN_FAMILY = "bitcoin"
EVM_FAMILY = "evm"
SOLANA_FAMILY = "solana"


@dataclass(frozen=True)
class ChainSpec:
    name: str
    title: str
    family: str
    unit: str
    decimals: int
    base_unit: str
    endpoints: tuple[tuple[str, str], ...]
    chain_id: int | None = None
    aliases: tuple[str, ...] = ()


CHAIN_SPECS: tuple[ChainSpec, ...] = (
    ChainSpec(
        "bitcoin",
        "Bitcoin",
        BITCOIN_FAMILY,
        "BTC",
        8,
        "satoshi",
        (
            ("blockstream", "https://blockstream.info/api"),
            ("mempool.space", "https://mempool.space/api"),
        ),
        aliases=("btc",),
    ),
    ChainSpec(
        "ethereum",
        "Ethereum",
        EVM_FAMILY,
        "ETH",
        18,
        "wei",
        (
            ("publicnode", "https://ethereum-rpc.publicnode.com"),
            ("cloudflare-eth", "https://cloudflare-eth.com"),
        ),
        chain_id=1,
        aliases=("eth",),
    ),
    ChainSpec(
        "bnb",
        "BNB Smart Chain",
        EVM_FAMILY,
        "BNB",
        18,
        "wei",
        (
            ("bnbchain", "https://bsc-dataseed.bnbchain.org"),
            ("publicnode-bsc", "https://bsc-rpc.publicnode.com"),
        ),
        chain_id=56,
        aliases=("bsc", "binance"),
    ),
    ChainSpec(
        "polygon",
        "Polygon PoS",
        EVM_FAMILY,
        "POL",
        18,
        "wei",
        (
            ("polygon-rpc", "https://polygon-rpc.com"),
            ("publicnode-polygon", "https://polygon-bor-rpc.publicnode.com"),
        ),
        chain_id=137,
        aliases=("matic", "pol"),
    ),
    ChainSpec(
        "arbitrum",
        "Arbitrum One",
        EVM_FAMILY,
        "ETH",
        18,
        "wei",
        (
            ("arbitrum", "https://arb1.arbitrum.io/rpc"),
            ("publicnode-arbitrum", "https://arbitrum-one-rpc.publicnode.com"),
        ),
        chain_id=42161,
        aliases=("arb",),
    ),
    ChainSpec(
        "base",
        "Base",
        EVM_FAMILY,
        "ETH",
        18,
        "wei",
        (
            ("base", "https://mainnet.base.org"),
            ("publicnode-base", "https://base-rpc.publicnode.com"),
        ),
        chain_id=8453,
    ),
    ChainSpec(
        "optimism",
        "OP Mainnet",
        EVM_FAMILY,
        "ETH",
        18,
        "wei",
        (
            ("optimism", "https://mainnet.optimism.io"),
            ("publicnode-optimism", "https://optimism-rpc.publicnode.com"),
        ),
        chain_id=10,
        aliases=("op",),
    ),
    ChainSpec(
        "avalanche",
        "Avalanche C-Chain",
        EVM_FAMILY,
        "AVAX",
        18,
        "wei",
        (
            ("avax", "https://api.avax.network/ext/bc/C/rpc"),
            ("publicnode-avalanche", "https://avalanche-c-chain-rpc.publicnode.com"),
        ),
        chain_id=43114,
        aliases=("avax",),
    ),
    ChainSpec(
        "solana",
        "Solana",
        SOLANA_FAMILY,
        "SOL",
        9,
        "lamport",
        (("solana-mainnet", "https://api.mainnet-beta.solana.com"),),
        aliases=("sol",),
    ),
)

SPECS: dict[str, ChainSpec] = {spec.name: spec for spec in CHAIN_SPECS}
EVM_CHAINS: tuple[str, ...] = tuple(spec.name for spec in CHAIN_SPECS if spec.family == EVM_FAMILY)
ALL_CHAINS: tuple[str, ...] = tuple(SPECS)

# Group names that expand to several chains on the command line.
GROUPS: dict[str, tuple[str, ...]] = {"evm": EVM_CHAINS, "all": ALL_CHAINS}

_ALIASES: dict[str, str] = {alias: spec.name for spec in CHAIN_SPECS for alias in (spec.name, *spec.aliases)}


def spec(name: str) -> ChainSpec:
    """Return the chain called ``name`` or one of its aliases (case-insensitive)."""
    canonical = _ALIASES.get(name.strip().lower())
    if canonical is None:
        raise KeyError(name)
    return SPECS[canonical]


def canonical(name: str) -> str | None:
    """The chain's own name for ``name`` or an alias, or None if there is no such chain."""
    return _ALIASES.get(name.strip().lower())


def expand(names: str) -> list[str]:
    """Turn ``"bnb,polygon"``, ``"evm"`` or ``"all"`` into chain names, in table order.

    Raises ``ValueError`` naming the first word that is not a chain or a group.
    """
    wanted: set[str] = set()
    for word in (part.strip().lower() for part in names.split(",")):
        if not word:
            continue
        if word in GROUPS:
            wanted.update(GROUPS[word])
            continue
        name = _ALIASES.get(word)
        if name is None:
            known = ", ".join([*ALL_CHAINS, *GROUPS])
            raise ValueError(f"unknown chain {word!r}; expected one of {known}")
        wanted.add(name)
    if not wanted:
        raise ValueError("no chain given")
    return [name for name in ALL_CHAINS if name in wanted]
