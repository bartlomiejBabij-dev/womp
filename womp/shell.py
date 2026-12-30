"""Everything in a repository that is handed to a shell.

Shell code is not only in .sh files. It is in package.json, in Makefiles, in CI jobs, in
Dockerfiles and in the examples of a README. This module cuts it out of all of them, so that
the checks do not have to know where it was, and can still tell the line number.
"""

from __future__ import annotations

import bisect
import functools
import json
import re
from typing import Callable, Dict, Iterable, Iterator, List, NamedTuple, Tuple

from womp.repo import Repo

SCRIPT, MAKE, CI, DOCKER, DOCS, NPM = "script", "make", "ci", "docker", "docs", "npm"
DOCKERFILES = ("Dockerfile", "Dockerfile.*", "*.Dockerfile", "Containerfile")

Piece = Tuple[int, str]  # position in the file, code


class Shell(NamedTuple):
    file: str
    kind: str
    code: str  # without comments and here-documents
    name: str  # of an npm script
    code_starts: Tuple[int, ...]  # where each piece starts in the code ...
    file_starts: Tuple[int, ...]  # ... and in the file

    def position(self, index: int) -> int:
        """Where this part of the code is in the file."""
        piece = bisect.bisect_right(self.code_starts, index) - 1
        # The code of an npm script is a JSON string, so only its beginning is known.
        return self.file_starts[piece] + (0 if self.kind == NPM else index - self.code_starts[piece])


def _shell(file: str, kind: str, pieces: Iterable[Piece], name: str = "") -> Shell:
    texts, code_starts, file_starts, length = [], [], [], 0
    for start, text in pieces:
        texts.append(text)
        code_starts.append(length)
        file_starts.append(start)
        length += len(text) + 1
    return Shell(file, kind, _without_comments("\n".join(texts)), name, tuple(code_starts), tuple(file_starts))


@functools.lru_cache(maxsize=None)
def shell_code(repo: Repo) -> Dict[str, List[Shell]]:
    """All shell code by file, in a stable order."""
    found: Dict[str, List[Shell]] = {}
    for kind, patterns, cut in SOURCES:
        for path in repo.named(*patterns):
            text = repo.text(path)
            if kind == DOCKER:  # comments may stand between the lines of one command there
                text = re.sub(r"^[ \t]*#[^\n]*\n", lambda match: " " * len(match[0]), text, flags=re.M)
            found[path] = [_shell(path, kind, cut(_join_lines(text)))]
    for path in repo.files():  # scripts without a file extension, like script/bootstrap
        if repo.modes[path] == "100755" and "." not in path.rsplit("/", 1)[-1] and path not in found:
            text = repo.text(path)
            if re.match(r"#!.*\b(?:ba|z|da|k)?sh\b", text):
                found[path] = [_shell(path, SCRIPT, [(0, _join_lines(text))])]
    for path in repo.named("package.json"):
        found[path] = [_shell(path, NPM, [(at, command)], name) for name, command, at in _npm_scripts(repo, path)]
    return {path: shells for path, shells in found.items() if any(shell.code for shell in shells)}


def all_shell_code(repo: Repo, *kinds: str) -> Iterator[Shell]:
    for shells in shell_code(repo).values():
        for shell in shells:
            if shell.kind in kinds or not kinds:
                yield shell


# -- cutting ------------------------------------------------------------------------------------


def _join_lines(text: str) -> str:
    """Make one line of a command that is spread over many with backslashes."""
    return re.sub(r"\\\r?\n", lambda match: " " * len(match[0]), text)


def _whole_file(text: str) -> Iterator[Piece]:
    yield 0, text


def _recipes(text: str) -> Iterator[Piece]:
    for match in re.finditer(r"^[ \t][ \t@+-]*(\S[^\n]*)", text, re.M):
        yield match.start(1), match[1].replace("$$", " $")


def _docker_run(text: str) -> Iterator[Piece]:
    for match in re.finditer(r"^[ \t]*RUN[ \t]+(?:--\S+[ \t]+)*([^\n]*)", text, re.M | re.I):
        yield match.start(1), match[1]


FENCE = re.compile(r"^[ \t]*```[ \t]*(?:sh|bash|zsh|shell|console|shell-session)\b[^\n]*\n(.*?)^[ \t]*```", re.M | re.S)


def _examples(text: str) -> Iterator[Piece]:
    """The commands that a README tells people to paste."""
    for fence in FENCE.finditer(text):
        prompts = list(re.finditer(r"^[ \t]*[$%][ \t]+([^\n]*)", fence[1], re.M))
        for match in prompts:
            yield fence.start(1) + match.start(1), match[1]
        if not prompts:
            yield fence.start(1), fence[1]


COMMAND_KEY = re.compile(
    r"([ \t]*(?:-[ \t]+)?)(?:run|script|before_script|after_script|command|bash)[ \t]*:[ \t]*([|>][-+\d]*[ \t\r]*$)?"
)


def _ci_commands(text: str) -> Iterator[Piece]:
    """The values of `run:`, `script:` and so on. Lists of paths look similar, but nothing runs them."""
    start, column, is_block = 0, -1, False  # the column of the key that we are in
    for line in text.split("\n"):
        indent = len(line) - len(line.lstrip())
        inside = column >= 0 and (not line.strip() or indent > column or line.startswith("- ", column) and indent == column)
        key = None if inside and is_block else COMMAND_KEY.match(line)
        if key:
            column, is_block = len(key[1]), bool(key[2])
            yield start + key.end(), line[key.end() :]
        elif inside:
            skip = indent + (2 if line.startswith("- ", indent) else 0)
            yield start + skip, line[skip:]
        else:
            column = -1
        start += len(line) + 1


SOURCES: Tuple[Tuple[str, Tuple[str, ...], Callable[[str], Iterator[Piece]]], ...] = (
    (SCRIPT, ("*.sh", "*.bash", "*.zsh", "*.ksh"), _whole_file),
    (MAKE, ("Makefile", "makefile", "GNUmakefile", "*.mk", "justfile"), _recipes),
    (
        CI,
        (".github/workflows/*.y*ml", "action.y*ml", ".gitlab-ci.yml", ".circleci/config.yml", "azure-pipelines*.y*ml"),
        _ci_commands,
    ),
    (DOCKER, DOCKERFILES, _docker_run),
    (DOCS, ("*.md", "*.mdx", "*.markdown"), _examples),
)


def _npm_scripts(repo: Repo, path: str) -> Iterator[Tuple[str, str, int]]:
    scripts = repo.json(path).get("scripts")
    text = repo.text(path)
    start = max(text.find('"scripts"'), 0)
    for name, command in scripts.items() if isinstance(scripts, dict) else ():
        if isinstance(command, str):
            key = re.compile(re.escape(json.dumps(name, ensure_ascii=False)) + r"\s*:").search(text, start)
            yield name, command, key.start() if key else start


# -- quotes and comments --------------------------------------------------------------------------

TOKEN = re.compile(
    r"""(?P<other>\\.|\$\#|\$\{\#)"""
    r"""|(?P<quoted>'[^']*'|"(?:\\.|[^"\\])*")"""
    r"""|(?P<comment>(?<![^\s;&|(])\#[^\n]*)"""
    r"""|(?<!<)<<-?[ \t]*(?P<quote>["']?)(?P<here>\w+)(?P=quote)""",
    re.S,
)
EXPANSION = re.compile(r"\$\{[^}]*\}|\$\([^)]*\)")


def _blank(text: str) -> str:
    return re.sub(r"[^\n]+", lambda match: " " * len(match[0]), text)


def _without_comments(code: str) -> str:
    """Blank comments and the text of here-documents."""
    parts: List[str] = []
    position = done = 0
    ends = _lines(code) if "<<" in code else {}
    for match in iter(lambda: TOKEN.search(code, position), None):
        start, position = match.start(), match.end()
        if match["here"]:
            start = code.find("\n", position) + 1 or len(code)
            candidates = ends.get(match["here"], ())
            index = bisect.bisect_left(candidates, start)
            if index == len(candidates):
                continue  # not a here-document after all
            position = candidates[index]
        elif match["comment"] is None:
            continue
        parts += [code[done:start], _blank(code[start:position])]
        done = position
    return "".join([*parts, code[done:]])


def _lines(text: str) -> Dict[str, List[int]]:
    """Where to find a line with this text and nothing else."""
    found: Dict[str, List[int]] = {}
    start = 0
    for line in text.split("\n"):
        found.setdefault(line.strip(), []).append(start)
        start += len(line) + 1
    return found


@functools.lru_cache(maxsize=4096)
def unquoted(code: str) -> str:
    """Blank the text inside of quotes, but not the ${expansions} in it."""

    def replacement(match: "re.Match[str]") -> str:
        text = match["quoted"]
        if text is None:
            return "  " if match[0][0] == "\\" else match[0]
        if text[0] == "'":
            return _blank(text)
        parts, done = [], 0
        for expansion in EXPANSION.finditer(text):
            parts += [_blank(text[done : expansion.start()]), expansion[0]]
            done = expansion.end()
        return "".join([*parts, _blank(text[done:])])

    return TOKEN.sub(replacement, code)
