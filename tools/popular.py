"""Look for false alarms: run womp on popular repositories and print what it says about them.

    python3 -m tools.popular FOLDER [womp options, for example: --only bashism]

The clones stay in FOLDER, so that the next run is fast. They need about 15 GB. Nothing in them is executed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

PROJECT = Path(__file__).resolve().parent.parent
MARKS = {"breaks": "✗", "risky": "!"}


def clone(name: str, folder: Path) -> Path:
    target = folder / name.replace("/", "__")
    if not target.exists():
        command = ["git", "-c", f"core.hooksPath={os.devnull}", "clone", "--quiet", "--depth", "1", f"https://github.com/{name}.git", str(target)]
        environment = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1", GIT_TERMINAL_PROMPT="0")
        subprocess.run(command, env=environment, check=True)
    return target


def scan(repo: Path, options: List[str]) -> List[Dict[str, str]]:
    command = [sys.executable, "-m", "womp", "--format", "json", *options, str(repo)]
    # As on a CI machine: your own home folder and Node version do not matter for the projects of others.
    environment = dict(os.environ, PYTHONPATH=str(PROJECT), CI="true")
    done = subprocess.run(command, env=environment, stdout=subprocess.PIPE, check=False)
    return json.loads(done.stdout)["findings"]


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1].startswith("-"):
        print(__doc__)
        return 2
    folder, options = Path(sys.argv[1]).resolve(), sys.argv[2:]
    folder.mkdir(parents=True, exist_ok=True)
    names = (PROJECT / "tools" / "popular.txt").read_text(encoding="utf-8").split()
    count: Counter = Counter()

    def visit(name: str) -> None:
        try:
            findings = scan(clone(name, folder), options)
        except (subprocess.CalledProcessError, ValueError) as error:
            print(f"{name}: skipped: {error}", file=sys.stderr)
            return
        count["repositories"] += 1
        count["repositories where something breaks"] += any(finding["severity"] == "breaks" for finding in findings)
        for finding in findings:
            count[f"{MARKS[finding['severity']]} {finding['check']}"] += 1
            place = f"{finding['file']}:{finding['line']}"
            print(f"{MARKS[finding['severity']]} {name}  {finding['check']}  {place}\n    {finding['what']}", flush=True)

    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        list(pool.map(visit, names))
    print()
    for what, number in count.most_common():
        print(f"{number:5} {what}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
