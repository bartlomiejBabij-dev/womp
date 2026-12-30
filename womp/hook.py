"""`womp hook`: run womp before every push."""

from __future__ import annotations

import argparse
import os
import shutil
from typing import List

from womp.repo import GitError, Repo, git

MARK = "Installed by womp"
SCRIPT = f"""\
#!/bin/sh
# {MARK} (https://github.com/bartlomiejBabij-dev/womp). Remove it with: womp hook --remove
command -v womp >/dev/null 2>&1 || exit 0
womp --quiet
[ $? -eq 1 ] || exit 0  # 1 means that womp found something, anything else is a problem of womp
echo "Not pushed. To push anyway: git push --no-verify" >&2
exit 1
"""


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(prog="womp hook", description="Run womp before every git push.")
    parser.add_argument("--remove", action="store_true", help="remove the hook again")
    options = parser.parse_args(argv)
    repo = Repo()
    if repo.tracked(".husky") and not options.remove:
        raise GitError("this repository uses husky. Run this instead: echo 'womp --quiet' >> .husky/pre-push")
    path = repo.root / git("rev-parse", "--git-path", "hooks/pre-push", cwd=repo.root).strip()
    installed = path.is_file() and MARK in path.read_text(encoding="utf-8", errors="replace")
    common = repo.root / git("rev-parse", "--git-common-dir", cwd=repo.root).strip()
    inside = [os.path.realpath(folder) for folder in (repo.root, common)]
    if not installed and not os.path.realpath(path).startswith(tuple(folder + os.sep for folder in inside)):
        raise GitError(f"your hooks are in {path.parent}, for all repositories. Add this line to pre-push there: womp --quiet")
    if options.remove:
        if not installed:
            raise GitError("there is no womp hook in this repository")
        path.unlink()
        print("Removed. womp no longer runs before a push.")
        return 0
    if path.exists() and not installed:
        raise GitError(f"there already is a hook. Add this line to {path}: womp --quiet")
    if not shutil.which("womp"):
        raise GitError("the hook runs `womp`, but that is not on your PATH. Install it first, see the README")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(SCRIPT.encode())
    path.chmod(0o755)
    print("Done. womp now runs before every push from this repository.")
    return 0
