"""What git would hand to a stranger, compared with what is on this disk.

Every check asks the same two questions: "is it tracked?" and "is it really
spelled like that?". This module answers them the same way on Linux, macOS and
Windows, including on filesystems that ignore upper and lower case.
"""

from __future__ import annotations

import fnmatch
import functools
import json
import os
import posixpath
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, NamedTuple, Optional, Set, Tuple, Union

MAX_TEXT = 1_500_000  # bytes; anything bigger is data, not source code

SYMLINK, SUBMODULE = "120000", "160000"

#: Folders with other people's code, build results, or samples for tests that are broken on purpose.
#: Names are checked there, content is not.
NOT_YOURS = re.compile(
    r"(?:^|/)(?:node_modules|bower_components|vendor|vendored|third[_-]?party|external|Pods|Carthage|\.yarn|dist|"
    r"(?:test)?[-_]*fixtures?_*|test[-_]?data|_*snapshots_*|__mocks__|corpus)/"
    r"|(?:^|/)(?:e2e|specs?|(?:\w+[-_])?tests?|__tests__)/(?:.*/)?(?:samples?|\w*cases|projects|specs|\w*examples?)/",
    re.I,
)


class GitError(Exception):
    """git is missing, or this is not a repository."""


def git(*args: str, cwd: Union[str, Path], env: Optional[Dict[str, str]] = None) -> str:
    """Run git and return its output. File names may be any bytes, so decode without losing them."""
    env = dict(os.environ if env is None else env, LC_ALL="C", GIT_OPTIONAL_LOCKS="0")
    # An fsmonitor is a program that git starts. Nobody expects that from a tool that only reads.
    command = ["git", "-c", "core.fsmonitor=", *args]
    if os.name == "nt":  # or Windows would prefer a git.exe in the current folder, which may be part of the project
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    try:
        done = subprocess.run(command, cwd=str(cwd), env=env, capture_output=True)
    except (FileNotFoundError, NotADirectoryError):  # Windows and POSIX do not agree which one it is
        if not os.path.exists(cwd):
            raise GitError(f"no such folder: {cwd}") from None
        if not os.path.isdir(cwd):
            raise GitError(f"not a folder: {cwd}") from None
        raise GitError("git is not installed, or not on your PATH") from None
    if done.returncode:
        message = done.stderr.decode("utf-8", "replace").strip()
        raise GitError(message.splitlines()[0] if message else f"git {args[0]} failed")
    return done.stdout.decode("utf-8", "surrogateescape")


def fold(path: str) -> str:
    """A path the way a case-insensitive filesystem (macOS, Windows) sees it."""
    return path.lower() if path.isascii() else unicodedata.normalize("NFC", path).lower()


def parents(path: str) -> List[str]:
    """The folder of a file, its parent, and so on up to the root (which is "")."""
    found = []
    while path.strip("/"):
        path = posixpath.dirname(path)
        found.append(path)
    return found


def parse_jsonc(text: str) -> Any:
    """JSON that may contain comments and trailing commas, like tsconfig.json."""
    string = r'("(?:\\.|[^"\\])*(?:"|\\?\Z))'  # strings and comments may be cut off, or a broken file takes forever
    text = re.sub(string + r"|//[^\n]*|/\*.*?(?:\*/|\Z)", lambda m: m.group(1) or "", text, flags=re.S)
    text = re.sub(string + r"|,(?=\s*[}\]])", lambda m: m.group(1) or "", text, flags=re.S)
    return json.loads(text)


def line_at(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


class Located(NamedTuple):
    kind: str  # "tracked", "case" (git spells it differently) or "disk" (exists only on this machine)
    path: str  # the file that is really there
    wanted: str  # the path that was asked for
    first: str  # the most literal of the paths that were asked for


class Repo:
    def __init__(self, start: Union[str, Path] = ".") -> None:
        try:
            top = git("rev-parse", "--show-toplevel", cwd=start).rstrip("\r\n")
        except GitError as error:
            if "not a git repository" in str(error):
                raise GitError(
                    f"{Path(start).resolve()} is not inside a git repository.\n"
                    "womp compares your disk with what git would give to a stranger, so it needs one."
                ) from None
            owned = re.search(r"dubious ownership in repository at '(.*)'", str(error))
            if owned:  # typical for containers that mount the folder of somebody else
                raise GitError(
                    f"{owned[1]} belongs to another user, so git does not open it. If you trust it, tell git once:\n"
                    f"git config --global --add safe.directory '{owned[1]}'"
                ) from None
            if "work tree" in str(error):
                raise GitError(f"{Path(start).resolve()} is a bare repository, without files to look at") from None
            raise
        self.root = Path(top)
        self._root = str(self.root)
        self.name = self.root.name

        #: Everything git would hand over: path -> mode.
        self.modes: Dict[str, str] = {}
        for entry in git("ls-files", "--stage", "-z", cwd=self.root).split("\0"):
            if entry:
                info, path = entry.split("\t", 1)
                self.modes[path] = info.split(" ", 1)[0]
        if not self.modes:
            raise GitError("git does not track any files here yet. Add them first: git add .")
        self.submodules = [path for path, mode in self.modes.items() if mode == SUBMODULE]
        #: git knows these paths, but not what is behind them.
        self._links = {path for path, mode in self.modes.items() if mode in (SUBMODULE, SYMLINK)}

        self.folders: Set[str] = set()
        for path in self.modes:
            parent = posixpath.dirname(path)
            while parent and parent not in self.folders:
                self.folders.add(parent)
                parent = posixpath.dirname(parent)

        self._twins: Dict[str, str] = {fold(folder): folder for folder in self.folders}
        self._twins.update((fold(path), path) for path in self.modes)

    # -- choosing files ----------------------------------------------------------------------

    @functools.lru_cache(maxsize=None)
    def files(self) -> Tuple[str, ...]:
        """Tracked regular files that are your own work, in a stable order."""
        yours = {folder for folder in self.folders if not NOT_YOURS.search(folder + "/")} | {""}
        return tuple(
            path
            for path, mode in sorted(self.modes.items())
            if mode not in (SYMLINK, SUBMODULE) and posixpath.dirname(path) in yours
        )

    @functools.lru_cache(maxsize=None)
    def named(self, *patterns: str) -> Tuple[str, ...]:
        """Files whose name (or whole path, if the pattern has a slash) matches a pattern."""
        simple = tuple(p[1:] for p in patterns if re.fullmatch(r"\*\.[\w.]+", p))  # "*.py" is all we need to look at
        others = [p for p in patterns if p[1:] not in simple]
        by_name = re.compile("|".join(fnmatch.translate(p) for p in others if "/" not in p) or "(?!)")
        by_path = re.compile("|".join(fnmatch.translate(p) for p in others if "/" in p) or "(?!)")
        if not others:
            return tuple(path for path in self.files() if path.endswith(simple))
        return tuple(
            path
            for path in self.files()
            if path.endswith(simple) or by_name.match(path.rsplit("/", 1)[-1]) or by_path.match(path)
        )

    # -- reading files -----------------------------------------------------------------------

    @functools.lru_cache(maxsize=8192)
    def text(self, path: str, limit: int = MAX_TEXT) -> str:
        """The file as text. Empty if it is missing, binary or enormous."""
        try:
            with open(os.path.join(self._root, path), "rb") as file:
                data = file.read(limit + 1)
        except (OSError, ValueError):
            return ""
        if len(data) > limit or b"\0" in data[:8000]:
            return ""
        return data.decode("utf-8-sig", "replace")

    @functools.lru_cache(maxsize=None)
    def json(self, path: str) -> Dict[str, Any]:
        """The file as a JSON object. Empty if it is missing or broken: that is not womp's problem."""
        text = self.text(path, limit=60_000_000)
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            try:
                data = parse_jsonc(text)
            except (ValueError, RecursionError):
                return {}
        return data if isinstance(data, dict) else {}

    # -- what is where -----------------------------------------------------------------------

    def tracked(self, path: str) -> bool:
        """True if a stranger gets this file or folder."""
        if path in self.modes or path in self.folders or path in ("", "."):
            return True
        return bool(self._links) and self._behind_link(posixpath.dirname(path))

    @functools.lru_cache(maxsize=None)
    def _behind_link(self, folder: str) -> bool:
        return not self._links.isdisjoint([folder, *parents(folder)])

    def twin(self, path: str) -> Optional[str]:
        """The tracked path that differs from this one only by case, if there is one."""
        found = self._twins.get(fold(path))
        return found if found != path else None

    @functools.lru_cache(maxsize=None)
    def _listdir(self, folder: str) -> FrozenSet[str]:
        try:
            names = os.listdir(os.path.join(self._root, folder))
        except (OSError, ValueError):
            return frozenset()
        return frozenset(unicodedata.normalize("NFC", name) for name in names)

    def on_disk(self, path: str) -> bool:
        """True if this exact spelling exists here, even when the filesystem would not care."""
        folder, _, name = path.rpartition("/")
        if unicodedata.normalize("NFC", name) not in self._listdir(folder):
            return False
        return not folder or self.on_disk(folder)

    def only_yours(self, path: str) -> bool:
        """True if this file or folder exists here, but not in git."""
        yours = self._only_here_set()
        if not yours or path not in yours and not self._in_your_folder(posixpath.dirname(path)):
            return False
        return self.on_disk(path)

    @functools.lru_cache(maxsize=None)
    def _in_your_folder(self, folder: str) -> bool:
        return not self._only_here_set().isdisjoint([folder, *parents(folder)])

    def locate(self, candidates: Iterable[str]) -> Optional[Located]:
        """Find out what a reference really points at, or None when it is broken for everybody."""
        missing: List[str] = []
        for candidate in candidates:
            path = posixpath.normpath(candidate)
            if self.tracked(path):
                return Located("tracked", path, path, path)
            missing.append(path)
        for path in missing:
            twin = self.twin(path)
            # On macOS and Windows, git does not notice when only the case of a name changes.
            if twin and not (self.on_disk(path) and self.on_disk(twin)):
                return Located("case", twin, path, missing[0])
            if self.only_yours(path):
                return Located("disk", path, path, missing[0])
        return None

    @functools.lru_cache(maxsize=None)
    def ignore_rule(self, path: str) -> Optional[Tuple[str, str]]:
        """Which rule hides this file from git: (".gitignore:7", "*.local.ts")."""
        try:
            answer = git("-c", "core.quotePath=false", "check-ignore", "-v", "--no-index", "--", path, cwd=self.root)
        except GitError:
            return None
        rule = re.match(r"(.*?):(\d+):(.*)\t", answer)
        if not rule or rule[3].startswith("!"):
            return None
        source = re.sub(r"\\(.)", r"\1", rule[1][1:-1]) if rule[1].startswith('"') else rule[1]
        source = Path(source).as_posix()
        for folder, short in ((self.root, ""), (Path(os.path.expanduser("~")), "~/")):
            if source.startswith(folder.as_posix() + "/"):
                source = short + source[len(folder.as_posix()) + 1 :]
                break
        return f"{source}:{rule[2]}", rule[3]

    @functools.lru_cache(maxsize=None)
    def only_here(self) -> List[str]:
        """Files and folders (with a trailing slash) that exist on this disk but not in git."""
        out = git("ls-files", "--others", "--directory", "-z", cwd=self.root)
        return [path for path in out.split("\0") if path]

    @functools.lru_cache(maxsize=None)
    def _only_here_set(self) -> FrozenSet[str]:
        return frozenset(unicodedata.normalize("NFC", path.rstrip("/")) for path in self.only_here())
