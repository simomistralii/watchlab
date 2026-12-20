"""Every offline command in the README's console blocks runs, and prints what the README says.

A ``console`` block is a transcript: lines starting with ``$ watchlab`` are
commands and the lines after them, up to the next ``$``, are the exact output.
Commands that need the network live in ``text`` blocks instead and are not run
here; ``tests/test_e2e.py`` covers those paths against local stand-ins.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def transcripts() -> list[tuple[str, str]]:
    found = []
    for block in re.findall(r"```console\n(.*?)```", README, flags=re.DOTALL):
        command: str | None = None
        output: list[str] = []
        for line in block.splitlines():
            if line.startswith("$ "):
                if command is not None:
                    found.append((command, "\n".join(output)))
                command, output = line[2:], []
            else:
                output.append(line)
        if command is not None:
            found.append((command, "\n".join(output)))
    return [(command, output) for command, output in found if command.startswith("watchlab ")]


CASES = transcripts()


def test_the_readme_has_transcripts_to_check() -> None:
    assert len(CASES) >= 4


@pytest.mark.parametrize(("command", "expected"), CASES, ids=[command[:48] for command, _ in CASES])
def test_readme_transcript(command: str, expected: str, tmp_path: Path) -> None:
    argv = shlex.split(command)[1:]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-m", "watchlab", *argv],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert result.stdout.rstrip("\n") == expected, result.stderr
