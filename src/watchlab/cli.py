"""The command line: a small table for a human, JSON for a script."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterable, Sequence
from typing import Any

from . import __version__
from .client import DEFAULT_ENDPOINTS, Client, Lookup
from .guard import KeyMaterialRefused, join_word_runs, shown
from .http import printable

NOTE = (
    "Balances come from public endpoints and can lag or be wrong. A balance is "
    "not a value in money: watchlab does no price conversion and sees only the "
    "addresses you give it."
)

HELP = f"""watchlab {__version__}: read balances of public addresses.

usage:
  watchlab ADDRESS [ADDRESS ...]     read balances
  watchlab validate ADDRESS [...]    check that addresses are well formed
  watchlab [validate] --file PATH    read a watchlist (- for stdin)
  watchlab providers                 list the endpoints each chain uses
  watchlab --version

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
        parser.add_argument(
            "--chain",
            choices=("bitcoin", "ethereum", "solana"),
            help="require this chain instead of detecting it",
        )
        parser.add_argument("--json", action="store_true", help="machine-readable output")
    if command == "balance":
        parser.add_argument("--quiet", action="store_true", help="suppress the public endpoint note")
        parser.add_argument(
            "--provider",
            help="use only this provider (see `watchlab providers`)",
        )
        parser.add_argument(
            "--timeout",
            type=_seconds(allow_zero=False),
            default=10.0,
            metavar="SECONDS",
            help="per-request timeout (default 10)",
        )
        parser.add_argument(
            "--retries",
            type=_count,
            default=2,
            metavar="N",
            help="retries for transient failures, 0 to 10 (default 2)",
        )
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
    if command == "providers":
        parser.add_argument("--json", action="store_true", help="machine-readable output")
    return parser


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
    return Client(
        timeout=args.timeout,
        max_retries=args.retries,
        cache_ttl=args.cache_ttl,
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


def _run_providers(args: argparse.Namespace) -> int:
    rows = [
        [chain, name, endpoint]
        for chain in ("bitcoin", "ethereum", "solana")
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

    command = arguments[0] if arguments[0] in ("balance", "validate", "providers") else "balance"
    rest = arguments[1:] if command == arguments[0] else arguments
    parser = _parser(command)
    args = parser.parse_args(rest)
    if command != "providers":
        args.addresses = _addresses(args, parser)

    if command == "validate":
        return _run_validate(args)
    if command == "providers":
        return _run_providers(args)
    return _run_balance(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
