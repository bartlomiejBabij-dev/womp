"""File names and links that other operating systems cannot represent."""

from __future__ import annotations

import os
import posixpath
import re
from collections import defaultdict
from typing import DefaultDict, Iterator, List

from womp.checks.references import quoted
from womp.findings import Finding, breaks, check, risky
from womp.repo import SYMLINK, GitError, Repo, fold, git

#: A link to these places is meant for the system on which it is installed, not for this computer.
SYSTEM_PATH = re.compile(r"/(?:usr|etc|s?bin|lib\w*|dev|proc|sys|run|var|opt|mnt|tmp|private)(?:/|$)")
RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.I)
ILLEGAL = re.compile(r'[<>:"|?*\\\x00-\x1f]|[. ]$')


@check("case-collision", "Two tracked names are one and the same on macOS and Windows")
def case_collision(repo: Repo) -> Iterator[Finding]:
    spellings: DefaultDict[str, List[str]] = defaultdict(list)
    for path in sorted({*repo.modes, *repo.folders}):
        spellings[fold(path)].append(path)
    for names in spellings.values():
        first, *others = names
        if not others or len(spellings.get(fold(posixpath.dirname(first)), ())) > 1:
            continue  # unique, or its folder is already reported
        other = others[0]
        if first in repo.folders:
            yield risky(
                other,
                0,
                f"{first}/ and {other}/ are one folder on macOS and Windows, but two on Linux",
                "files that seem to be neighbours on one system are missing on the other",
                f"git mv {quoted(other)} womp-tmp && git mv womp-tmp/* {quoted(first)}/",
            )
        else:
            yield breaks(
                other,
                0,
                f"differs from {first} only by upper/lower case",
                "warning: the following paths have collided ... and only one is in the working tree",
                "rename or delete one of the two",
            )


@check("windows-filename", "A file name that Windows refuses to create")
def windows_filename(repo: Repo) -> Iterator[Finding]:
    for name in sorted({*repo.modes, *repo.folders}):
        part = posixpath.basename(name)
        if RESERVED.match(part) or ILLEGAL.search(part):
            reason = "is a reserved device name" if RESERVED.match(part) else "has characters that are not allowed"
            yield breaks(
                name,
                0,
                f'"{part}" {reason} on Windows',
                f"error: invalid path '{name}'  (git clone fails)",
                f"git mv {quoted(name)} <a-portable-name>",
            )


@check("symlink", "A symbolic link that points outside of the repository")
def symlink(repo: Repo) -> Iterator[Finding]:
    for path, mode in repo.modes.items():
        if mode != SYMLINK:
            continue
        try:
            full = repo.root / path
            target = os.readlink(full) if full.is_symlink() else git("show", f":{path}", cwd=repo.root)
        except (OSError, GitError):
            continue
        target = target.replace("\\", "/")
        inside = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
        if SYSTEM_PATH.match(target):
            continue
        if posixpath.isabs(target) or re.match(r"[A-Za-z]:", target):
            what = f"is a link to the absolute path {target}"
        elif inside.startswith("../") or inside == "..":
            what = f"is a link to {target}, which is outside of the repository"
        elif repo.only_yours(inside):
            what = f"is a link to {inside}, which is on your disk but not in git"
        else:
            continue
        yield breaks(path, 0, what, "No such file or directory", "commit the real file, or link to a path inside the repository")
