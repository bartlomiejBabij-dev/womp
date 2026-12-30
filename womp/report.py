"""Turns findings into something to read: for people, for programs, for GitHub Actions."""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from typing import Dict, Iterable, List, TextIO

from womp import __version__
from womp.findings import BREAKS, RISKY, Finding

PER_CHECK = 4  # more than this many findings of one kind are summed up, unless --all is given


class Style:
    """Colors and symbols, as far as the terminal can show them."""

    CODES = {"red": "31", "yellow": "33", "green": "32", "bold": "1", "dim": "2"}
    ASCII = {"✗": "x", "✓": "ok", "·": "-", "─": "-", "→": "->"}

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.color = _wants_color(stream)
        try:
            "".join(self.ASCII).encode(stream.encoding or "ascii")
            self.unicode = True
        except (UnicodeEncodeError, LookupError):
            self.unicode = False

    def __call__(self, text: str, *styles: str) -> str:
        if not self.color or not styles:
            return text
        return f"\x1b[{';'.join(self.CODES[style] for style in styles)}m{text}\x1b[0m"

    def print(self, text: str = "") -> None:
        if not self.unicode:
            for symbol, plain in self.ASCII.items():
                text = text.replace(symbol, plain)
        encoding = self.stream.encoding or "ascii"
        print(text.encode(encoding, "replace").decode(encoding), file=self.stream)


def _wants_color(stream: TextIO) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR") or os.environ.get("CLICOLOR_FORCE"):
        return True
    if not stream.isatty() or os.environ.get("TERM") == "dumb":
        return False
    if sys.platform == "win32":
        os.system("")  # switches the Windows console to understanding colors
    return True


def amount(number: int, thing: str) -> str:
    return f"{number} {thing}" if number == 1 else f"{number} {thing}s"


def print_header(repo: str, files: int, checks: int) -> None:
    """Printed before the checks start, because a very large repository takes a few seconds."""
    style = Style(sys.stdout)
    facts = f"{repo} · {amount(files, 'file')} · {amount(checks, 'check')}"
    style.print(f"\n  {style('womp', 'bold')}  {style(facts, 'dim')}\n")
    sys.stdout.flush()


def print_text(findings: List[Finding], seconds: float, show_all: bool, quiet: bool) -> None:
    style = Style(sys.stdout)
    shown: Counter = Counter()
    for finding in findings:
        if quiet and finding.severity != BREAKS:
            continue
        shown[finding.check] += 1
        if show_all or shown[finding.check] <= PER_CHECK:
            _print_finding(style, finding)
    for name, count in shown.items():
        if not show_all and count > PER_CHECK:
            style.print(f"  {style(f'... and {count - PER_CHECK} more {name} findings (womp --all)', 'dim')}\n")
    broken = sum(finding.severity == BREAKS for finding in findings)
    fragile = len(findings) - broken
    took = style(f"({seconds}s)", "dim")
    if broken:
        things = "1 thing works" if broken == 1 else f"{broken} things work"
        also = f" {fragile} more might break elsewhere." if fragile and not quiet else ""
        style.print(f"  {style('womp womp.', 'bold', 'red')} {things} on your PC, and only there.{also} {took}\n")
    elif not quiet and fragile:
        style.print(f"  {style('✓ Nothing breaks', 'bold', 'green')} on other PCs, but {fragile} of these might. {took}\n")
    elif not quiet:
        style.print(f"  {style('✓ Nothing here works only on your PC.', 'bold', 'green')} {took}")
        style.print(f"  {style('Want proof? Run it the way a stranger would: womp try', 'dim')}\n")


def _print_finding(style: Style, finding: Finding) -> None:
    symbol = style("✗", "bold", "red") if finding.severity == BREAKS else style("!", "bold", "yellow")
    style.print(f"  {symbol} {style(finding.place, 'bold')}  {style(finding.check, 'dim')}")
    style.print(f"    {finding.what}")
    style.print(f"    {style('they see', 'dim')}  {finding.they_see}")
    style.print(f"    {style('fix', 'dim')}       {finding.fix}\n")


def print_json(findings: List[Finding], **summary: object) -> None:
    data = {"womp": __version__, **summary, "findings": [_as_dict(finding) for finding in findings]}
    print(json.dumps(data, indent=2))


def _as_dict(finding: Finding) -> Dict[str, object]:
    return {
        "check": finding.check,
        "severity": finding.severity,
        "file": finding.file,
        "line": finding.line,
        "what": finding.what,
        "they_see": finding.they_see,
        "fix": finding.fix,
    }


def print_github(findings: Iterable[Finding]) -> None:
    """Annotations that GitHub shows next to the lines of a pull request."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # GitHub reads nothing else, not even on Windows
    for finding in findings:
        level = {BREAKS: "error", RISKY: "warning"}[finding.severity]
        where = f"file={_escape(finding.file, True)},line={finding.line or 1}"
        message = f"{finding.what}\nThey see: {finding.they_see}\nFix: {finding.fix}"
        print(f"::{level} {where},title=womp {finding.check}::{_escape(message)}")


def _escape(text: str, is_property: bool = False) -> str:
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if is_property else text
