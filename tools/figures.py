"""Draw the README's figures and generated sections from the code.

Nothing in these pictures is typed by hand. The banner and the pipeline call
the package itself: every verdict in the banner is what ``refusal_reason`` and
``detect`` return for that input, every refusal in the pipeline and in the
README's refusal table comes from running the gate on a sample of each key
format, and every host comes from the providers the client is built with. The
timing chart reads ``docs/assets/bench.json``, which ``tools/bench.py`` writes.

    python tools/figures.py           # rewrite docs/assets/*.svg and the README sections
    python tools/figures.py --check   # exit 1 if anything committed is stale

``tests/test_figures.py`` runs the check, so a change to the gate, the address
kinds or the endpoints fails until the pictures are regenerated.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from watchlab import base58, detect, refusal_reason
from watchlab.addresses import BITCOIN_KINDS
from watchlab.chains import CHAIN_SPECS, EVM_FAMILY
from watchlab.client import DEFAULT_ENDPOINTS

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
README = ROOT / "README.md"

SURFACE = "#0b1020"
PANEL = "#111a30"
INK = "#e8eefc"
INK_2 = "#8d9bbd"
GRID = "#1d2742"
CYAN = "#2ee6d6"
BLUE = "#4c8dff"
VIOLET = "#9b6bff"
RED = "#ff5c7a"
GREEN = "#3ddc97"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"
SANS = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"

SEED = " ".join(["abandon"] * 11 + ["about"])

# One public sample of every format the gate refuses, with how it is shown.
# All of them are published test values; none holds anything.
KEY_SAMPLES: list[tuple[str, str]] = [
    ("12-word BIP-39 phrase", SEED),
    ("the same phrase, numbered", " ".join(f"{i}. {w}" for i, w in enumerate(SEED.split(), 1))),
    ("a French BIP-39 phrase", " ".join(["abaisser"] * 11 + ["élève"])),
    ("a Japanese BIP-39 phrase", "\u3000".join(["あいこくしん"] * 11 + ["あおぞら"])),
    ("WIF private key", "5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ"),
    ("BIP-38 encrypted key", "6PRVWUbkzzsbcVac2qwfssoUJAN1Xhrg6bNk8J7Nzm5H7kxEbn2Nh2ZoGg"),
    ("mini private key", "SzavMBLoXU6kDrqtUVmffv"),
    (
        "xprv extended key",
        "xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPPqjiChkVvvNKmPGJxWUtg6LnF5"
        + "kejMRNNU3TGtRBeJgk33yuGBxrMPHi",
    ),
    (
        "xpub extended key",
        "xpub661MyMwAqRbcFtXgS5sYJABqqG9YLmC4Q1Rdap9gSE8NqtwybGhePY2gZ29ESFjqJoCu1Rupje8YtGq"
        + "sefD265TMg7usUDFdp6W1EGMcet8",
    ),
    ("64 hex characters", "0x" + "11" * 32),
    ("Solana keypair, Base58", base58.encode(bytes(range(1, 65)))),
    ("Solana keypair, byte array", json.dumps(list(range(64)))),
    ("encrypted keystore JSON", '{"version":3,"crypto":{"cipher":"aes-128-ctr"}}'),
    ("PEM or OpenSSH key block", "-----BEGIN OPENSSH PRIVATE KEY-----"),
]

ADDRESS_SAMPLES = [
    "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
    "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0",
    "0x9858EfFD232B4033E47d90003D41EC34EcaEda94",
    "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk",
    "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
    "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf",
]


def refusals() -> list[tuple[str, str]]:
    """(what was pasted, what the gate says) for every sample, straight from the gate."""
    rows = []
    for label, text in KEY_SAMPLES:
        reason = refusal_reason(text)
        if reason is None:
            raise SystemExit(f"the gate no longer refuses the {label} sample")
        rows.append((label, reason))
    return rows


def _text(x: float, y: float, body: str, *, size: float = 14, fill: str = INK, **attrs: Any) -> str:
    extra = "".join(f' {key.replace("_", "-")}="{value}"' for key, value in attrs.items())
    return f'<text x="{x:g}" y="{y:g}" font-size="{size:g}" fill="{fill}"{extra}>{escape(body)}</text>'


def _short(value: str, keep: int = 12) -> str:
    return value if len(value) <= 2 * keep + 1 else f"{value[:keep]}…{value[-keep:]}"


def _svg_open(width: int, height: int, label: str) -> list[str]:
    return [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}">'
        ),
        f"<title>{escape(label)}</title>",
    ]


def _cycle_css(count: int, seconds: float) -> str:
    """Keyframes that show item i for its 1/count share of the loop."""
    share = 100 / count
    fade = share * 0.12
    return (
        "@keyframes cycle{"
        f"0%{{opacity:0}}{fade:.2f}%{{opacity:1}}{share - fade:.2f}%{{opacity:1}}"
        f"{share:.2f}%{{opacity:0}}100%{{opacity:0}}}}"
        f".slot{{opacity:0;animation:cycle {seconds * count:g}s linear infinite}}"
    )


# ---------------------------------------------------------------------- banner


def banner() -> str:
    """Inputs stream into the gate; addresses pass, key material bounces."""
    width, height = 1200, 320
    samples: list[tuple[str, str, bool]] = []
    keys = iter(KEY_SAMPLES[i] for i in (0, 4, 7, 10, 12, 2))
    for address in ADDRESS_SAMPLES:
        found = detect(address)
        samples.append((address, f"{found.chain} · {found.kind} · read balance", True))
        label, text = next(keys)
        reason = refusal_reason(text) or ""
        samples.append((label, _gist(reason), False))
    step = 2.6
    out = _svg_open(width, height, "watchlab: public addresses in, balances out, key material refused")
    out += [
        "<defs>",
        (
            '<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{SURFACE}"/><stop offset="1" stop-color="#151036"/>'
            "</linearGradient>"
        ),
        (
            '<linearGradient id="title" x1="0" x2="1">'
            f'<stop offset="0" stop-color="{CYAN}"/><stop offset=".55" stop-color="{BLUE}"/>'
            f'<stop offset="1" stop-color="{VIOLET}"/></linearGradient>'
        ),
        (
            '<linearGradient id="beam" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0" stop-color="{CYAN}" stop-opacity="0"/>'
            f'<stop offset=".5" stop-color="{CYAN}" stop-opacity=".9"/>'
            f'<stop offset="1" stop-color="{CYAN}" stop-opacity="0"/></linearGradient>'
        ),
        (
            '<pattern id="grid" width="28" height="28" patternUnits="userSpaceOnUse">'
            f'<path d="M28 0H0V28" fill="none" stroke="{GRID}" stroke-width="1"/></pattern>'
        ),
        (
            '<filter id="glow"><feGaussianBlur stdDeviation="3.5" result="b"/>'
            '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
        ),
        "</defs>",
        "<style>",
        _cycle_css(len(samples), step),
        ".slot.first{opacity:1}",
        "@keyframes scan{0%{transform:translateY(0)}50%{transform:translateY(120px)}"
        + "100%{transform:translateY(0)}}",
        "@keyframes dash{to{stroke-dashoffset:-40}}",
        "@keyframes pulse{0%,100%{opacity:.45}50%{opacity:1}}",
        ".scan{animation:scan 3.2s ease-in-out infinite}",
        ".wire{stroke-dasharray:4 16;animation:dash 1.4s linear infinite}",
        ".pulse{animation:pulse 2.6s ease-in-out infinite}",
        "@media (prefers-reduced-motion: reduce){.scan,.wire,.pulse{animation:none}"
        + ".slot{animation:none}.slot.first{opacity:1}}",
        "</style>",
        f'<rect width="{width}" height="{height}" rx="18" fill="url(#bg)"/>',
        f'<rect width="{width}" height="{height}" rx="18" fill="url(#grid)" opacity=".6"/>',
        f'<g font-family="{SANS}">',
        _text(48, 82, "watchlab", size=56, fill="url(#title)", font_weight="800", filter="url(#glow)"),
        _text(52, 116, "Public addresses in. Balances out. Keys refused at the door.", size=19, fill=INK_2),
        "</g>",
    ]
    # Three stations: the input, the gate, the verdict.
    top = 160
    out.append(f'<g font-family="{MONO}">')
    out.append(f'<rect x="48" y="{top}" width="420" height="120" rx="12" fill="{PANEL}" stroke="{GRID}"/>')
    out.append(_text(64, top + 24, "INPUT", size=11, fill=INK_2, letter_spacing="2"))
    out.append(f'<rect x="732" y="{top}" width="420" height="120" rx="12" fill="{PANEL}" stroke="{GRID}"/>')
    out.append(_text(748, top + 24, "VERDICT", size=11, fill=INK_2, letter_spacing="2"))
    for wire_x in (478, 652):
        out.append(
            f'<path class="wire" d="M{wire_x} {top + 60}H{wire_x + 70}" stroke="{CYAN}" stroke-width="2.5"'
            ' fill="none"/>'
        )
    # The gate: a portal with a scanning beam.
    out.append(
        f'<rect x="556" y="{top - 10}" width="88" height="140" rx="16" fill="none" stroke="{BLUE}" '
        'stroke-width="2" class="pulse"/>'
    )
    out.append(f'<g class="scan"><rect x="560" y="{top - 6}" width="80" height="12" fill="url(#beam)"/></g>')
    out.append(_text(600, top + 64, "GATE", size=13, fill=INK, text_anchor="middle", font_weight="700"))
    out.append(_text(600, top + 82, "no keys", size=11, fill=INK_2, text_anchor="middle"))
    for index, (shown, verdict, passed) in enumerate(samples):
        delay = f"animation-delay:{index * step:g}s"
        first = " first" if index == 0 else ""
        colour = GREEN if passed else RED
        out.append(f'<g class="slot{first}" style="{delay}">')
        out.append(_text(64, top + 66, _short(shown, 15), size=15))
        out.append(_text(64, top + 96, "address" if passed else "key material", size=12, fill=INK_2))
        out.append(
            _text(748, top + 58, "PASS" if passed else "REFUSED", size=20, fill=colour, font_weight="700")
        )
        out.append(_text(748, top + 90, _short(verdict, 24), size=13, fill=INK))
        out.append("</g>")
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


# -------------------------------------------------------------------- pipeline




def _gist(reason: str) -> str:
    """'this is a BIP-38 encrypted private key' -> 'BIP-38 encrypted private key'."""
    text = reason.removeprefix("this is ").removeprefix("this looks like ")
    text = re.sub(r"^(a|an) ", "", text)
    return re.sub(r"\s*\([^)]*\)", "", text)


def pipeline() -> str:
    """Every stage between a pasted string and a printed balance, read from the code."""
    gate = sorted({_gist(reason) for _, reason in refusals()})
    evm = [spec.name for spec in CHAIN_SPECS if spec.family == EVM_FAMILY]
    kinds = [f"bitcoin {kind}" for kind in BITCOIN_KINDS] + [
        "0x account · EIP-55, valid on",
        *[f"  {', '.join(evm[i : i + 3])}" for i in range(0, len(evm), 3)],
        "solana ed25519",
    ]
    hosts = [
        f"{chain:<9} {urlsplit(items[0][1]).netloc}" + (f" +{len(items) - 1}" if len(items) > 1 else "")
        for chain, items in DEFAULT_ENDPOINTS.items()
    ]
    columns: list[tuple[str, str, list[str], str]] = [
        ("01", "REFUSAL GATE", gate, RED),
        ("02", "VALIDATOR", kinds, BLUE),
        ("03", "NODES", [*hosts, "", "--rpc CHAIN=URL: your own node"], VIOLET),
        (
            "04",
            "OUTPUT",
            [
                "balance table on stdout",
                "history with its coverage",
                "JSON (docs/*schema.json)",
                "note on stderr",
                "exit 0 · 1 · 2",
            ],
            GREEN,
        ),
    ]
    row_h = 21
    rows = max(len(items) for _, _, items, _ in columns)
    col_w, gap, left, top = 320, 30, 36, 96
    width = left * 2 + len(columns) * col_w + (len(columns) - 1) * gap
    height = top + 70 + rows * row_h + 64
    out = _svg_open(width, height, "The watchlab pipeline: refusal gate, validator, providers, output")
    out += [
        "<style>@keyframes dash{to{stroke-dashoffset:-36}}.wire{stroke-dasharray:4 14;"
        + "animation:dash 1.5s linear infinite}"
        + "@media (prefers-reduced-motion: reduce){.wire{animation:none}}</style>",
        f'<rect width="{width}" height="{height}" rx="16" fill="{SURFACE}"/>',
        f'<g font-family="{SANS}">',
        _text(left, 44, "From a pasted string to a balance", size=21, font_weight="700"),
        _text(
            left,
            68,
            "Each column is read from the package. "
            "Nothing reaches column 03 until columns 01 and 02 say yes.",
            size=13,
            fill=INK_2,
        ),
        "</g>",
    ]
    panel_h = 58 + rows * row_h
    for index, (number, title, items, colour) in enumerate(columns):
        x = left + index * (col_w + gap)
        out.append(
            f'<rect x="{x}" y="{top}" width="{col_w}" height="{panel_h}" rx="12" fill="{PANEL}" '
            f'stroke="{colour}" stroke-opacity=".55"/>'
        )
        out.append(f'<rect x="{x}" y="{top}" width="{col_w}" height="4" rx="2" fill="{colour}"/>')
        out.append(f'<g font-family="{SANS}">')
        out.append(_text(x + 16, top + 30, number, size=12, fill=colour, font_weight="700"))
        out.append(_text(x + 44, top + 30, title, size=13, font_weight="700", letter_spacing="1.5"))
        out.append("</g>")
        out.append(f'<g font-family="{MONO}">')
        for line, item in enumerate(items):
            y = top + 58 + line * row_h
            out.append(_text(x + 16, y, item, size=12, fill=INK, style="white-space:pre"))
        out.append("</g>")
        if index:
            mid = top + panel_h / 2
            out.append(
                f'<path class="wire" d="M{x - gap + 2} {mid:g}H{x - 4}" '
                f'stroke="{colour}" stroke-width="2.5"/>'
            )
    out.append(
        _text(
            left,
            height - 22,
            f"{len(gate)} refusals · {len(CHAIN_SPECS)} chains · "
            f"{sum(len(items) for items in DEFAULT_ENDPOINTS.values())} public endpoints · "
            "drawn by tools/figures.py",
            size=12,
            fill=INK_2,
            font_family=SANS,
        )
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ bench chart


def _format_us(value: float) -> str:
    if value >= 1000:
        return f"{value / 1000:.2f} ms"
    if value >= 100:
        return f"{value:.0f} µs"
    return f"{value:.1f} µs"


def bench_chart(data: dict[str, Any]) -> str:
    """Horizontal bars on a log scale: microseconds per call."""
    rows = data["results"]
    bar_h, gap, top, label_w, plot_w = 18, 8, 96, 330, 540
    width = label_w + plot_w + 110
    groups: list[str] = []
    for row in rows:
        if row["group"] not in groups:
            groups.append(row["group"])
    height = top + len(rows) * (bar_h + gap) + len(groups) * 22 + 80
    lo = math.floor(math.log10(min(row["median_us"] for row in rows)))
    hi = max(lo + 2, math.ceil(math.log10(max(row["median_us"] for row in rows))))

    def xpos(value: float) -> float:
        return label_w + (math.log10(max(value, 10**lo)) - lo) / (hi - lo) * plot_w

    out = _svg_open(width, height, "Median time per check, log scale, from tools/bench.py")
    out += [
        f'<rect width="{width}" height="{height}" rx="14" fill="{SURFACE}"/>',
        f'<g font-family="{SANS}">',
        _text(24, 40, "What a check costs before any network call", size=20, font_weight="700"),
        _text(
            24,
            64,
            f"Median per call, log scale · Python {data['python']} on {data['processor']} · {data['date']}",
            size=12.5,
            fill=INK_2,
        ),
    ]
    axis_bottom = height - 64
    for power in range(lo, hi + 1):
        gx = xpos(10**power)
        out.append(f'<line x1="{gx:.1f}" y1="{top - 8}" x2="{gx:.1f}" y2="{axis_bottom}" stroke="{GRID}"/>')
        label = _format_us(10**power).replace(".00", "").replace(".0", "")
        out.append(_text(gx, axis_bottom + 18, label, size=12, fill=INK_2, text_anchor="middle"))
    colours = {"Refusal gate": RED, "Validate": BLUE, "Primitive": VIOLET}
    y, current = top, None
    for row in rows:
        if row["group"] != current:
            current = row["group"]
            out.append(
                _text(24, y + 12, current.upper(), size=11, fill=INK_2, font_weight="700", letter_spacing="1")
            )
            y += 22
        value = row["median_us"]
        x1 = xpos(value)
        out.append(_text(label_w - 14, y + 13.5, row["operation"], size=13, text_anchor="end"))
        out.append(
            f'<path d="M{label_w} {y}H{x1 - 4:.1f}a4 4 0 0 1 4 4v{bar_h - 8}a4 4 0 0 1 -4 4H{label_w}Z" '
            f'fill="{colours.get(row["group"], BLUE)}"/>'
        )
        out.append(_text(x1 + 8, y + 13.5, _format_us(value), size=12))
        y += bar_h + gap
    out.append(
        _text(
            24,
            height - 18,
            "A lookup is bounded by the endpoint and the one-second-per-host limit, not by these. "
            "Regenerate with tools/bench.py, then tools/figures.py.",
            size=12,
            fill=INK_2,
        )
    )
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------- README sections

GATE_START, GATE_END = "<!-- gate:start -->", "<!-- gate:end -->"
BENCH_START, BENCH_END = "<!-- bench:start -->", "<!-- bench:end -->"


def readme_gate() -> str:
    lines = [GATE_START, "| You paste | watchlab answers |", "| --- | --- |"]
    for label, reason in refusals():
        lines.append(f"| {label} | Refused: {reason}. |")
    lines.append(GATE_END)
    return "\n".join(lines)


CHAINS_START, CHAINS_END = "<!-- chains:start -->", "<!-- chains:end -->"

HISTORY = {
    "bitcoin": "your node: the coins it holds now · Esplora: every transaction (an indexer)",
    "evm": "transactions sent (exact) · token transfers in a recent block window",
    "solana": "every transaction, from the node's own index",
}


def readme_chains() -> str:
    lines = [
        CHAINS_START,
        "| Chain | Unit | Chain ID | Public endpoints | History |",
        "| --- | --- | --- | --- | --- |",
    ]
    for spec in CHAIN_SPECS:
        hosts = ", ".join(f"`{urlsplit(url).netloc}`" for _, url in spec.endpoints)
        chain_id = str(spec.chain_id) if spec.chain_id is not None else "-"
        title = spec.title if spec.title.lower() == spec.name else f"{spec.title} (`{spec.name}`)"
        lines.append(f"| {title} | {spec.unit} | {chain_id} | {hosts} | {HISTORY[spec.family]} |")
    lines.append(CHAINS_END)
    return "\n".join(lines)


def readme_bench(data: dict[str, Any]) -> str:
    us = {row["operation"]: row["median_us"] for row in data["results"]}
    validate = [row["median_us"] for row in data["results"] if row["group"] == "Validate"]
    keccak = us["Keccak-256 for one EIP-55 checksum"]
    return "\n".join(
        [
            BENCH_START,
            (
                f"Refusing a seed phrase takes **{_format_us(us['refuse a 12-word seed phrase'])}** and "
                f"validating an address takes **{_format_us(min(validate))}** to "
                f"**{_format_us(max(validate))}**, so the gate and the validator cost nothing next to "
                "one network round trip. The slowest check is Ethereum's, because EIP-55 runs a "
                f"pure-Python Keccak-256 ({_format_us(keccak)}): the price of having no dependencies."
            ),
            "",
            (
                f"Measured by `tools/bench.py` (median of {data['repeats']} runs) with Python "
                f"{data['python']} on {data['processor']}, {data['platform']}, on {data['date']}. "
                "Your numbers will differ."
            ),
            BENCH_END,
        ]
    )


def _replace(text: str, start: str, end: str, body: str) -> str:
    first, last = text.index(start), text.index(end) + len(end)
    return text[:first] + body + text[last:]


def readme(data: dict[str, Any]) -> str:
    text = README.read_text(encoding="utf-8")
    text = _replace(text, GATE_START, GATE_END, readme_gate())
    text = _replace(text, CHAINS_START, CHAINS_END, readme_chains())
    return _replace(text, BENCH_START, BENCH_END, readme_bench(data))


def figures(data: dict[str, Any]) -> dict[str, str]:
    return {"banner.svg": banner(), "pipeline.svg": pipeline(), "bench.svg": bench_chart(data)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draw the README figures.")
    parser.add_argument("--check", action="store_true", help="fail if anything committed is out of date")
    args = parser.parse_args(argv)
    data = json.loads((ASSETS / "bench.json").read_text(encoding="utf-8"))
    stale = []
    page = readme(data)
    if args.check:
        if README.read_text(encoding="utf-8") != page:
            stale.append("README.md (generated sections)")
    else:
        README.write_text(page, encoding="utf-8")
    for name, body in figures(data).items():
        path = ASSETS / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != body:
                stale.append(name)
        else:
            path.write_text(body, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
    if stale:
        print("out of date: " + ", ".join(stale) + " (run python tools/figures.py)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
