"""The command line: `womp`, `womp try`, `womp hook` and `womp demo`."""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import List, Optional

import womp.checks  # noqa: F401  (registers all checks)
from womp import __version__, demo, hook, report, stranger
from womp.findings import BREAKS, CHECKS, run_checks
from womp.repo import GitError, Repo

OK, FOUND, FAILED = 0, 1, 2

DESCRIPTION = """\
womp - Works On My PC. Finds what breaks on everyone else's.

  womp [PATH]          look for things in a repository that only work on this machine
  womp try [COMMAND]   run a command the way a stranger would: fresh clone, empty home
  womp hook            run womp before every git push
  womp demo            see what womp finds in a small broken project
"""
EPILOG = """\
exit codes: 0 nothing breaks, 1 something does, 2 womp could not run.
To silence a finding, put `womp: ignore` in a comment on that line, or add a line to
.wompignore: a check name, a path pattern, or both like this: `home-path: scripts/*`.
"""


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    commands = {"try": stranger.main, "hook": hook.main, "demo": demo.main}
    try:
        if argv and argv[0] in commands:
            return commands[argv[0]](argv[1:])
        return scan(argv)
    except GitError as error:
        print(f"womp: {error}", file=sys.stderr)
        return FAILED
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:  # `womp | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return OK


def scan(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="womp", description=DESCRIPTION, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("path", nargs="?", default=".", help="a folder inside the repository (default: this one)")
    parser.add_argument("--only", metavar="CHECKS", type=_check_names, help="run only these checks, separated by commas")
    parser.add_argument("--skip", metavar="CHECKS", type=_check_names, default=[], help="do not run these checks")
    parser.add_argument("--strict", action="store_true", help="exit with 1 for risky findings too")
    parser.add_argument("--all", action="store_true", help="show every finding, not just the first few of a kind")
    parser.add_argument("-q", "--quiet", action="store_true", help="print only what breaks, and nothing if all is well")
    parser.add_argument("--format", choices=("text", "json", "github"), default="text", help="output format")
    parser.add_argument("--list", action="store_true", help="list all checks")
    parser.add_argument("--version", action="version", version=f"womp {__version__}")
    options = parser.parse_args(argv)
    if options.list:
        for check in CHECKS.values():
            print(f"{check.name:20} {check.summary}")
        return OK

    started = time.perf_counter()
    repo = Repo(options.path)
    names = [name for name in options.only or CHECKS if name not in options.skip]
    if options.format == "text" and not options.quiet:
        report.print_header(repo.name, len(repo.modes), len(names))
    findings, crashes = run_checks(repo, names)
    seconds = round(time.perf_counter() - started, 2)
    if options.format == "json":
        report.print_json(findings, repo=repo.name, files=len(repo.modes), checks=len(names), seconds=seconds)
    elif options.format == "github":
        report.print_github(findings)
    else:
        report.print_text(findings, seconds, options.all, options.quiet)
    for crash in crashes:
        print(f"womp: a check crashed, please report it: {crash}", file=sys.stderr)
    return FOUND if any(f.severity == BREAKS or options.strict for f in findings) else OK


def _check_names(text: str) -> List[str]:
    names = [name.strip() for name in text.split(",") if name.strip()]
    for name in names:
        if name not in CHECKS:
            raise argparse.ArgumentTypeError(f"there is no check called '{name}' (see womp --list)")
    return names
