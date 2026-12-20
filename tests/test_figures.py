"""The figures and generated sections on the front page come from the code, and stay that way."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"


def _run(*argv: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *argv], cwd=cwd, capture_output=True, text=True, check=False, timeout=300
    )


def test_committed_figures_and_readme_sections_match_the_code(tmp_path: Path) -> None:
    """Redraws every SVG, the refusal table and the performance paragraph in memory."""
    result = _run(str(TOOLS / "figures.py"), "--check", cwd=tmp_path)
    assert result.returncode == 0, result.stderr


def test_the_benchmark_runs(tmp_path: Path) -> None:
    result = _run(str(TOOLS / "bench.py"), "--quick", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "refuse a 12-word seed phrase" in result.stdout


def test_bench_file_covers_every_operation_the_script_times() -> None:
    data = json.loads((ROOT / "docs" / "assets" / "bench.json").read_text(encoding="utf-8"))
    script = (TOOLS / "bench.py").read_text(encoding="utf-8")
    for row in data["results"]:
        assert row["median_us"] > 0
        assert row["operation"] in script, row["operation"]


def test_readme_images_exist_and_are_svg() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in ("banner.svg", "pipeline.svg", "bench.svg"):
        assert f"docs/assets/{name}" in readme
        body = (ROOT / "docs" / "assets" / name).read_text(encoding="utf-8")
        assert body.startswith("<svg ") and body.rstrip().endswith("</svg>")
        assert "<script" not in body, "an SVG in a README must not carry script"


def test_the_banner_respects_reduced_motion() -> None:
    body = (ROOT / "docs" / "assets" / "banner.svg").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in body
