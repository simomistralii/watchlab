"""Time the work watchlab does before any network call, and write the numbers down.

Run it with ``python tools/bench.py`` (add ``--quick`` for a smoke run). It times
the refusal gate and address validation for every address kind the package
accepts, with ``time.perf_counter_ns`` and the median of several repeats, then
writes ``docs/assets/bench.json``. ``tools/figures.py`` draws the chart from
that file and the README quotes it, so every number on the front page has one
source.

Nothing here touches the network: a balance lookup is bounded by the endpoint
and the one-second-per-host rate limit, not by this code, and timing someone
else's server would say nothing about watchlab.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from watchlab import __version__, detect, refusal_reason
from watchlab.addresses import eip55

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "bench.json"

ADDRESSES = {
    "Bitcoin P2PKH (Base58Check)": "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
    "Bitcoin P2SH (Base58Check)": "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf",
    "Bitcoin P2WPKH (bech32)": "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
    "Bitcoin P2TR (bech32m)": "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0",
    "Ethereum (EIP-55 checksum)": "0x9858EfFD232B4033E47d90003D41EC34EcaEda94",
    "Solana (Base58, 32 bytes)": "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk",
}
SEED = " ".join(["abandon"] * 11 + ["about"])
WIF = "5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ"


def _processor() -> str:
    fallback = platform.processor() or platform.machine()
    try:
        text = Path("/proc/cpuinfo").read_text()
    except OSError:
        return fallback  # not Linux: platform's answer is the best there is
    for line in text.splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return fallback


def _time(func: Callable[[], object], repeats: int, min_ns: int) -> float:
    """Median microseconds per call. Each repeat loops until it has run min_ns."""
    func()
    samples = []
    for _ in range(repeats):
        loops = 0
        start = time.perf_counter_ns()
        while True:
            func()
            loops += 1
            elapsed = time.perf_counter_ns() - start
            if elapsed >= min_ns:
                break
        samples.append(elapsed / loops / 1000)
    return statistics.median(samples)


def operations() -> list[tuple[str, str, Callable[[], object]]]:
    ops: list[tuple[str, str, Callable[[], object]]] = [
        ("Refusal gate", "refuse a 12-word seed phrase", lambda: refusal_reason(SEED)),
        ("Refusal gate", "refuse a WIF private key", lambda: refusal_reason(WIF)),
        (
            "Refusal gate",
            "pass a public address through",
            lambda: refusal_reason(ADDRESSES["Solana (Base58, 32 bytes)"]),
        ),
    ]
    for label, address in ADDRESSES.items():
        ops.append(("Validate", label, lambda address=address: detect(address)))  # type: ignore[misc]
    body = ADDRESSES["Ethereum (EIP-55 checksum)"][2:]
    ops.append(("Primitive", "Keccak-256 for one EIP-55 checksum", lambda: eip55(body)))
    return ops


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="one short repeat; do not write")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    repeats, min_ns = (1, 1_000_000) if args.quick else (9, 200_000_000)

    rows = []
    for group, label, func in operations():
        micros = _time(func, repeats, min_ns)
        rows.append({"group": group, "operation": label, "median_us": round(micros, 2)})
        print(f"{group:13} {label:40} {micros:10.2f} us")

    if args.quick:
        return 0
    result = {
        "note": "Median microseconds per call, from tools/bench.py. No network involved.",
        "watchlab_version": __version__,
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "platform": f"{platform.system()} {platform.machine()}",
        "processor": _processor(),
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "repeats": repeats,
        "results": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
