"""Draw assets/demo.svg, the terminal in the README, from what womp really prints."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path
from typing import Iterator
from unittest import mock

from womp import demo

PROJECT = Path(__file__).resolve().parent.parent
COLORS = {"31": "#ff7b72", "33": "#e3b341", "32": "#56d364", "2": "#8b949e"}
SIZE, LINE, MARGIN = 14, 20, 20
WIDTH = 840


def real_output() -> str:
    """The demo project without its less spectacular problems, so that the picture is not too long."""
    package = json.loads(demo.FILES["package.json"])
    del package["dependencies"]["ui-kit"]
    package["devDependencies"]["typescript"] = "^5.0.0"
    files = {**demo.FILES, "package.json": json.dumps(package, indent=2)}
    for name in (".nvmrc", "package-lock.json"):
        del files[name]
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(demo, "FILES", files):
        repo = demo.build(Path(folder))
        environment = dict(os.environ, PYTHONPATH=str(PROJECT), PYTHONIOENCODING="utf-8", FORCE_COLOR="1")
        environment.pop("NO_COLOR", None)
        done = subprocess.run([sys.executable, "-m", "womp"], cwd=repo, env=environment, capture_output=True, check=False)
    return done.stdout.decode("utf-8").replace("\r\n", "\n")


def spans(line: str) -> Iterator[str]:
    """Turn the color codes of a terminal into tspan elements."""
    first, *parts = re.split(r"\x1b\[([\d;]*)m", line)
    yield escape(first, quote=False)
    for codes, text in zip(parts[::2], parts[1::2]):
        styles = [f'fill="{COLORS[code]}"' for code in codes.split(";") if code in COLORS]
        styles += ['font-weight="bold"'] if "1" in codes.split(";") else []
        yield f"<tspan {' '.join(styles)}>{escape(text, quote=False)}</tspan>" if styles else escape(text, quote=False)


def picture(output: str) -> str:
    lines = ["  \x1b[32m$\x1b[0m womp", *output.rstrip("\n").split("\n")]
    top = 3 * MARGIN
    height = top + len(lines) * LINE + MARGIN // 2
    rows = "\n".join(
        f'  <text x="{MARGIN - 8}" y="{top + number * LINE}">{"".join(spans(line))}</text>' for number, line in enumerate(lines) if line
    )
    dots = "".join(f'<circle cx="{MARGIN + 4 + 20 * n}" cy="22" r="6" fill="{c}"/>' for n, c in enumerate(("#ff5f57", "#febc2e", "#28c840")))
    return f"""\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}" role="img" aria-labelledby="t">
  <title id="t">Output of womp: four things in a small project that work on one PC only, with the error that others see and the fix</title>
  <style>text {{ font: {SIZE}px ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; fill: #e6edf3; white-space: pre }}</style>
  <rect x=".5" y=".5" width="{WIDTH - 1}" height="{height - 1}" rx="10" fill="#0d1117" stroke="#30363d"/>
  {dots}
{rows}
</svg>
"""


if __name__ == "__main__":
    target = PROJECT / "assets" / "demo.svg"
    target.write_bytes(picture(real_output()).encode("utf-8"))
    print(f"Drawn: {target.relative_to(PROJECT)}")
