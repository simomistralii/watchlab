"""The command line: a small table for a human, JSON for a script."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterable, Sequence
from typing import Any

from . import __version__
from . import chains as chain_table
from .client import CORE_PREFIX, DEFAULT_ENDPOINTS, ESPLORA_PREFIX, BalanceUnavailable, Client, Lookup
from .guard import KeyMaterialRefused, join_word_runs, shown
from .http import printable
from .providers import format_amount

NOTE = (
    "Balances come from public endpoints and can lag or be wrong. A balance is "
    "not a value in money: watchlab does no price conversion and sees only the "
    "addresses you give it."
)

HELP = f"""watchlab {__version__}: read balances of public addresses.

usage:
  watchlab ADDRESS [ADDRESS ...]     read balances
  watchlab ADDRESS --chain evm       read one 0x address on every EVM chain
  watchlab history ADDRESS           what the chain can say about its past
  watchlab validate ADDRESS [...]    check that addresses are well formed
  watchlab [validate] --file PATH    read a watchlist (- for stdin)
  watchlab providers                 list the endpoints each chain uses
  watchlab --version

chains: {", ".join(chain_table.ALL_CHAINS)} (groups: evm, all)
--rpc CHAIN=URL reads that chain from your own node instead.

Public addresses only. watchlab refuses seed phrases, private keys and
extended keys, never signs, and never derives anything.
"""


def _seconds(*, allow_zero: bool) -> Any:
    def parse(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from None
        if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
            bound = "0 or more" if allow_zero else "more than 0"
            raise argparse.ArgumentTypeError(f"{text!r} must be a finite number {bound}")
        return value

    return parse


def _count(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if not 0 <= value <= 10:
        raise argparse.ArgumentTypeError(f"{text!r} must be between 0 and 10")
    return value


def _chains(text: str) -> list[str]:
    try:
        return chain_table.expand(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _one_chain(text: str) -> str:
    name = chain_table.canonical(text)
    if name is None:
        known = ", ".join(chain_table.ALL_CHAINS)
        raise argparse.ArgumentTypeError(f"unknown chain {text!r}; expected one of {known}")
    return name


def _rpc(text: str) -> tuple[str, str]:
    chain, separator, url = text.partition("=")
    name = chain_table.canonical(chain)
    if not separator or name is None:
        raise argparse.ArgumentTypeError(f"{text!r} is not CHAIN=URL (for example bitcoin=http://127.0.0.1:8332)")
    bare = url.removeprefix(ESPLORA_PREFIX)
    if not bare.startswith(("http://", "https://")):
        raise argparse.ArgumentTypeError(f"the URL for {name} must start with http:// or https://")
    if chain_table.SPECS[name].family == chain_table.BITCOIN_FAMILY and not url.startswith(ESPLORA_PREFIX):
        # A plain URL for Bitcoin is a Bitcoin Core node; esplora+URL is an Esplora you run.
        url = CORE_PREFIX + url
    return name, url


def _network_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--provider",
        help="use only this provider (see `watchlab providers`)",
    )
    parser.add_argument(
        "--rpc",
        type=_rpc,
        action="append",
        default=[],
        metavar="CHAIN=URL",
        help="read CHAIN from your own node: a Bitcoin Core RPC URL, an EVM or Solana JSON-RPC URL, "
        "or esplora+URL for an Esplora you run (repeatable)",
    )
    parser.add_argument(
        "--timeout",
        type=_seconds(allow_zero=False),
        default=10.0,
        metavar="SECONDS",
        help="per-request timeout (default 10; a Bitcoin Core scan allows 600)",
    )
    parser.add_argument(
        "--retries",
        type=_count,
        default=2,
        metavar="N",
        help="retries for transient failures, 0 to 10 (default 2)",
    )


def _parser(command: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="watchlab" if command == "balance" else f"watchlab {command}",
        description=(
            "Read balances of public addresses. No keys, no signing, no derivation."
            if command == "balance"
            else "Check addresses without reading balances."
        ),
    )
    if command in ("balance", "validate"):
        parser.add_argument("addresses", nargs="*", metavar="ADDRESS")
        parser.add_argument("--file", metavar="PATH", help="read one address per line (- for stdin)")
        if command == "balance":
            parser.add_argument(
                "--chain",
                type=_chains,
                metavar="CHAINS",
                help="chains to read, comma separated, or evm/all (default: the address's own chain)",
            )
        else:
            parser.add_argument(
                "--chain", type=_one_chain, metavar="CHAIN", help="require this chain instead of detecting it"
            )
        parser.add_argument("--json", action="store_true", help="machine-readable output")
    if command == "balance":
        parser.add_argument("--quiet", action="store_true", help="suppress the public endpoint note")
        _network_options(parser)
        parser.add_argument(
            "--cache-ttl",
            type=_seconds(allow_zero=True),
            default=60.0,
            metavar="SECONDS",
            help="how long a balance may be reused (default 60)",
        )
        parser.add_argument(
            "--no-cache",
            action="store_true",
            help="ignore and do not fill the cache",
        )
    if command == "history":
        parser.add_argument("address", metavar="ADDRESS")
        parser.add_argument(
            "--chain",
            type=_one_chain,
            metavar="CHAIN",
            help="read this chain (an EVM address defaults to ethereum)",
        )
        parser.add_argument(
            "--limit", type=_limit, default=25, metavar="N", help="most items to show, 1 to 1000 (default 25)"
        )
        parser.add_argument(
            "--blocks",
            type=_blocks,
            default=5_000,
            metavar="N",
            help="EVM only: how many recent blocks to search for token transfers (default 5000)",
        )
        parser.add_argument(
            "--details",
            action="store_true",
            help="Solana only: fetch each transaction to show this address's SOL change (one request each)",
        )
        parser.add_argument("--json", action="store_true", help="machine-readable output")
        _network_options(parser)
    if command == "providers":
        parser.add_argument("--json", action="store_true", help="machine-readable output")
    return parser


def _bounded(low: int, high: int) -> Any:
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"{text!r} must be between {low} and {high:,}")
        return value

    return parse


_limit = _bounded(1, 1000)
_blocks = _bounded(1, 100_000)


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    lines = ["  ".join(header.ljust(widths[index]) for index, header in enumerate(headers)).rstrip()]
    for row in rows:
        lines.append("  ".join(cell.ljust(widths[index]) for index, cell in enumerate(row)).rstrip())
    return "\n".join(lines)


def _balance_rows(lookups: Sequence[Lookup]) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in lookups:
        if item.refused:
            rows.append(["-", "-", "<refused>", item.error or "refused", "-"])
            continue
        if item.balance is None:
            rows.append(
                [
                    item.address.chain if item.address else "-",
                    item.address.kind if item.address else "-",
                    item.address.value if item.address else "<invalid>",
                    "unavailable",
                    item.error or "unknown error",
                ]
            )
            continue
        balance = item.balance
        amount = f"{balance.formatted} {balance.unit}"
        if balance.unconfirmed:
            amount = f"{amount} ({balance.unconfirmed_formatted} {balance.unit} pending)"
        if balance.cached:
            amount = f"{amount} (cached)"
        rows.append(
            [
                balance.chain,
                item.address.kind if item.address else "-",
                balance.address,
                amount,
                balance.provider,
            ]
        )
    return rows


def _client(args: argparse.Namespace) -> Client:
    """Build the client for a balance run.

    A single seam, so tests can hand the CLI a recorded-response client and
    prove the command line works with no network.
    """
    endpoints: dict[str, list[tuple[str, str]]] = {}
    for chain, url in getattr(args, "rpc", []):
        endpoints.setdefault(chain, []).append(("your-node", url))
    return Client(
        timeout=args.timeout,
        max_retries=args.retries,
        cache_ttl=getattr(args, "cache_ttl", 60.0),
        endpoints=endpoints,
    )


def _run_balance(args: argparse.Namespace) -> int:
    client = _client(args)
    lookups = client.balances(
        args.addresses,
        chain=args.chain,
        provider=args.provider,
        use_cache=not args.no_cache,
    )
    if args.json:
        print(json.dumps({"results": [item.to_dict() for item in lookups]}, indent=2))
    else:
        print(_table(("CHAIN", "KIND", "ADDRESS", "BALANCE", "PROVIDER"), _balance_rows(lookups)))
        if not args.quiet:
            print(NOTE, file=sys.stderr)
    return 0 if all(item.ok for item in lookups) else 1


def _run_validate(args: argparse.Namespace) -> int:
    client = Client(min_request_interval=0)
    rows: list[list[str]] = []
    payload: list[dict[str, Any]] = []
    failures = 0
    for text in args.addresses:
        try:
            address = client.address(text, chain=args.chain)
        except KeyMaterialRefused as exc:
            failures += 1
            rows.append(["refused", "-", "-", str(exc)])
            payload.append({"refused": True, "reason": str(exc)})
        except ValueError as exc:
            failures += 1
            rows.append(["invalid", "-", "-", f"{printable(shown(text), 120)}: {exc}"])
            payload.append({"input": shown(text), "valid": False, "error": str(exc)})
        else:
            rows.append(["ok", address.chain, address.kind, address.value])
            payload.append({**address.to_dict(), "valid": True})
    if args.json:
        print(json.dumps({"results": payload}, indent=2))
    else:
        print(_table(("STATUS", "CHAIN", "KIND", "ADDRESS"), rows))
    return 0 if failures == 0 else 1


def _amount(amount: int | None, decimals: int, unit: str) -> str:
    if amount is None:
        return "-"
    sign = "+" if amount > 0 else ""
    return f"{sign}{format_amount(amount, decimals)} {unit}"


def _run_history(args: argparse.Namespace) -> int:
    client = _client(args)
    try:
        history = client.history(
            args.address,
            chain=args.chain,
            provider=args.provider,
            limit=args.limit,
            blocks=args.blocks,
            details=args.details,
        )
    except KeyMaterialRefused as exc:
        if args.json:
            print(json.dumps({"refused": True, "reason": str(exc)}, indent=2))
        else:
            print(str(exc))
        return 1
    except (BalanceUnavailable, ValueError) as exc:
        if args.json:
            print(json.dumps({"input": shown(args.address), "error": str(exc), "ok": False}, indent=2))
        else:
            print(f"{printable(shown(args.address), 120)}: {exc}")
        return 1

    if args.json:
        print(json.dumps({**history.to_dict(), "ok": True}, indent=2))
        return 0
    print(f"{history.chain}  {history.address}")
    print(f"source: {history.source} ({history.provider})")
    print(f"covers: {history.coverage}")
    if not history.items:
        print("nothing in that range")
        return 0
    has_tokens = any(item.token for item in history.items)
    headers = ["TIME (UTC)", "BLOCK", "KIND", "AMOUNT", "STATUS", "REF"] + (["TOKEN"] if has_tokens else [])
    rows = []
    for item in history.items:
        if item.token is not None:
            amount = "-" if item.amount is None else f"{item.amount:+d} (raw)".replace("+0 ", "0 ")
        else:
            amount = _amount(item.amount, history.decimals, history.unit)
        row = [
            (item.time or "-").replace("T", " ").removesuffix("Z"),
            f"{item.block}" if item.block is not None else "-",
            item.kind,
            amount,
            item.status,
            item.ref,
        ]
        if has_tokens:
            row.append(item.token or "-")
        rows.append(row)
    print()
    print(_table(headers, rows))
    return 0


def _run_providers(args: argparse.Namespace) -> int:
    rows = [
        [chain, name, endpoint]
        for chain in chain_table.ALL_CHAINS
        for name, endpoint in DEFAULT_ENDPOINTS[chain]
    ]
    if args.json:
        print(
            json.dumps(
                {
                    "providers": [
                        {"chain": chain, "name": name, "endpoint": endpoint}
                        for chain, name, endpoint in rows
                    ]
                },
                indent=2,
            )
        )
    else:
        print(_table(("CHAIN", "PROVIDER", "ENDPOINT"), rows))
    return 0


def _watchlist(lines: Iterable[str]) -> list[str]:
    return [text for line in lines if (text := line.strip()) and not text.startswith("#")]


def _addresses(args: argparse.Namespace, parser: argparse.ArgumentParser) -> list[str]:
    addresses: list[str] = []
    try:
        for value in args.addresses:
            if value == "-":
                addresses.extend(_watchlist(sys.stdin))
            else:
                addresses.append(value)
        if args.file == "-":
            addresses.extend(_watchlist(sys.stdin))
        elif args.file is not None:
            with open(args.file, encoding="utf-8-sig") as source:
                addresses.extend(_watchlist(source))
    except OSError as error:
        parser.error(f"cannot read watchlist {args.file!r}: {error.strerror or error}")
    except UnicodeError:
        parser.error(f"cannot read watchlist {args.file!r} as UTF-8")
    if not addresses:
        parser.error("provide at least one address or a non-empty watchlist")
    # A phrase split over lines or over unquoted arguments is refused whole.
    return join_word_runs(addresses)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if arguments[0] in ("--version", "-V"):
        print(f"watchlab {__version__}")
        return 0

    command = arguments[0] if arguments[0] in ("balance", "validate", "providers", "history") else "balance"
    rest = arguments[1:] if command == arguments[0] else arguments
    parser = _parser(command)
    args = parser.parse_args(rest)
    if command in ("balance", "validate"):
        args.addresses = _addresses(args, parser)

    if command == "validate":
        return _run_validate(args)
    if command == "history":
        return _run_history(args)
    if command == "providers":
        return _run_providers(args)
    return _run_balance(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
