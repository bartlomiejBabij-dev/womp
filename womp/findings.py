"""The vocabulary of womp: what a finding is, and the list of all checks."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Dict, Iterable, Iterator, List, NamedTuple, Tuple

if TYPE_CHECKING:
    from womp.repo import Repo

BREAKS = "breaks"  # this will fail on another machine
RISKY = "risky"  # this fails on some machines, or some day


@dataclass(frozen=True)
class Finding:
    severity: str
    file: str
    line: int  # 0 means "the file as a whole"
    what: str  # what is wrong, in one sentence
    they_see: str  # what happens on the other machine, ideally the literal error
    fix: str  # a command to paste, or one sentence
    check: str = ""

    @property
    def place(self) -> str:
        return f"{self.file}:{self.line}" if self.line else self.file


def breaks(file: str, line: int, what: str, they_see: str, fix: str) -> Finding:
    return Finding(BREAKS, file, line, what, they_see, fix)


def risky(file: str, line: int, what: str, they_see: str, fix: str) -> Finding:
    return Finding(RISKY, file, line, what, they_see, fix)


class Check(NamedTuple):
    name: str
    summary: str
    run: Callable[["Repo"], Iterable[Finding]]


CHECKS: Dict[str, Check] = {}


def check(name: str, summary: str) -> Callable:
    """Register a function that takes a Repo and yields findings."""

    def register(function: Callable[["Repo"], Iterable[Finding]]) -> Callable:
        CHECKS[name] = Check(name, summary, function)
        return function

    return register


def run_checks(repo: "Repo", names: Iterable[str]) -> Tuple[List[Finding], List[str]]:
    """Run the named checks. Returns the findings and a note for every check that crashed."""
    findings: List[Finding] = []
    crashes: List[str] = []
    ignored = IgnoreRules(repo)
    for name in names:
        try:
            for finding in CHECKS[name].run(repo):
                finding = replace(finding, check=name)
                if not ignored.covers(finding) and finding not in findings:
                    findings.append(finding)
        except Exception as error:  # one broken check must not hide the results of the others
            crashes.append(f"{name}: {type(error).__name__}: {error}")
    findings.sort(key=lambda f: (f.severity != BREAKS, list(CHECKS).index(f.check), f.file, f.line))
    return findings, crashes


class IgnoreRules:
    """Reads .wompignore and inline `womp: ignore` comments.

    A line in .wompignore is a check name, a path pattern, or `check: pattern`.
    """

    def __init__(self, repo: "Repo") -> None:
        self.repo = repo
        self.rules: List[Tuple[str, str]] = []
        for raw in repo.text(".wompignore").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            name, colon, pattern = (part.strip() for part in line.partition(":"))
            if name in CHECKS:
                self.rules.append((name, pattern if colon and pattern else "*"))
            else:
                self.rules.append(("*", line))

    def covers(self, finding: Finding) -> bool:
        for name, pattern in self.rules:
            if name in ("*", finding.check) and _matches(finding.file, pattern):
                return True
        if finding.line:
            lines = self.repo.text(finding.file).splitlines()
            if finding.line <= len(lines):
                return bool(re.search(r"womp:\s*ignore", lines[finding.line - 1]))
        return False


def _matches(path: str, pattern: str) -> bool:
    pattern = pattern.lstrip("/")
    if pattern.endswith("/"):
        pattern += "*"
    return fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, pattern + "/*")


def listing(items: Iterable[str], limit: int = 4) -> str:
    """'a, b, c and 3 more'"""
    items = list(items)
    if len(items) <= limit:
        return " and ".join([", ".join(items[:-1]), items[-1]]) if len(items) > 1 else "".join(items)
    return f"{', '.join(items[:limit])} and {len(items) - limit} more"


def each(iterator: Iterator[Finding], key: Callable[[Finding], object]) -> Iterator[Finding]:
    """Keep the first finding for every key."""
    seen = set()
    for finding in iterator:
        if key(finding) not in seen:
            seen.add(key(finding))
            yield finding
