"""Scripts that only run with your shell, your file permissions or your line endings."""

from __future__ import annotations

import fnmatch
import functools
import posixpath
import re
from typing import Dict, FrozenSet, Iterator, List, NamedTuple, Tuple

from womp.checks.references import quoted
from womp.findings import Finding, breaks, check, each, listing, risky
from womp.repo import Repo, git, line_at
from womp.shell import CI, DOCKERFILES, DOCS, MAKE, NPM, SCRIPT, Shell, all_shell_code, unquoted

COMMAND = r"(?:^|&&|\|\||[;|({!`]|\$\(|\b(?:if|elif|while|until|then|do|else|exec|sudo|time|nohup)[ \t])[ \t]*"

#: A path in the place where a shell expects a command.
CALL = re.compile(
    COMMAND + r"(?:\w+=(?:[^\s$(`]|\$(?!\())*[ \t]+)*(\.?[\w@+-][\w@+.-]*(?:/[\w@+.-]+)+|\./[\w@+./-]+)(?=[\s;&|)`]|$)",
    re.M,
)
CHANGES_FOLDER = re.compile(r"\bcd[ \t]+(?!-)|working-directory:|\bpushd\b")


@check("not-executable", "A script is started directly, but git does not have its executable bit")
def not_executable(repo: Repo) -> Iterator[Finding]:
    def found() -> Iterator[Finding]:
        for caller, line, script in (*_called_scripts(repo), *_container_scripts(repo)):
            if repo.modes.get(script) == "100644" and repo.text(script).startswith("#!"):
                yield breaks(
                    script,
                    0,
                    f"is not executable in git, but {caller}:{line} runs it",
                    f"{script}: Permission denied",
                    f"git update-index --chmod=+x {quoted(script)}",
                )

    return each(found(), key=lambda finding: finding.file)


def _called_scripts(repo: Repo) -> Iterator[Tuple[str, int, str]]:
    """(caller, line, script) for everything that is run by its path instead of `bash script.sh`."""
    for shell in all_shell_code(repo):
        if "/" not in shell.code:
            continue
        text = repo.text(shell.file)
        here = posixpath.dirname(shell.file)
        folders = {NPM: (here,), MAKE: (here,), CI: ("",)}.get(shell.kind, (here, ""))
        for match in CALL.finditer(unquoted(shell.code)):
            for folder in folders:
                script = posixpath.normpath(posixpath.join(folder, match[1]))
                if repo.modes.get(script) != "100644" or _gets_executable(repo, script, shell.file):
                    continue
                if CHANGES_FOLDER.search(text) and _has_executable_namesake(repo, script):
                    continue  # probably that one is meant
                yield shell.file, line_at(text, shell.position(match.start(1))), script


def _gets_executable(repo: Repo, script: str, caller: str) -> bool:
    """True if something runs `chmod +x` on this script before it is started."""
    parent, name = posixpath.split(script)
    for file, target in _chmod_targets(repo):
        folder, _, pattern = target.strip("\"'").rpartition("/")
        if "$" in pattern or "{}" in pattern or not pattern:
            if file == caller:
                return True
        elif fnmatch.fnmatch(name, pattern):
            if "*" not in pattern or not folder or "$" in folder or posixpath.basename(folder) == posixpath.basename(parent):
                return True
    return False


CHMOD = re.compile(r"\bchmod[ \t]+(?:-\w+[ \t]+)*(?:[ugoa]*\+\w*x\w*|0?[0-7]*[1357][0-7]*)(?=[ \t\n]|$)([^;&|\n]*)")


@functools.lru_cache(maxsize=None)
def _chmod_targets(repo: Repo) -> List[Tuple[str, str]]:
    return [
        (shell.file, target)
        for shell in all_shell_code(repo)
        for match in CHMOD.finditer(shell.code)
        for target in match[1].split() or [""]
    ]


def _has_executable_namesake(repo: Repo, script: str) -> bool:
    ending = "/" + posixpath.basename(script)
    return any(mode == "100755" and path.endswith(ending) for path, mode in repo.modes.items())


#: The program that a container starts, in both spellings: ["/run.sh"] and /run.sh
CONTAINER_START = re.compile(r"""^[ \t]*(ENTRYPOINT|CMD)[ \t]+(?:\[[ \t]*")?(?:\./|/)?([\w@+./-]+)""", re.M | re.I)


def _container_scripts(repo: Repo) -> Iterator[Tuple[str, int, str]]:
    """Tracked scripts that a Dockerfile starts. Their place in the image differs, so go by name."""
    for dockerfile in repo.named(*DOCKERFILES):
        text = repo.text(dockerfile)
        starts = list(CONTAINER_START.finditer(text))
        # With an ENTRYPOINT, CMD is not a program but a list of arguments.
        for match in [m for m in starts if m[1].upper() == "ENTRYPOINT"] or starts:
            name = posixpath.basename(match[2])
            same = [p for p in repo.files() if p == name or p.endswith("/" + name)]
            if len(same) == 1 and "chmod" not in text:
                yield dockerfile, line_at(text, match.start(2)), same[0]


class LineEnding(NamedTuple):
    in_git: str  # lf, crlf, mixed, none, -text
    attributes: str


def _line_endings(repo: Repo, paths: List[str]) -> Dict[str, LineEnding]:
    found = {}
    for start in range(0, len(paths), 100):  # the length of a command line is limited on Windows
        output = git("--literal-pathspecs", "ls-files", "--eol", "-z", "--", *paths[start : start + 100], cwd=repo.root)
        for entry in output.split("\0"):
            info, tab, path = entry.partition("\t")
            if tab:
                found[path] = LineEnding(info.split()[0][2:], info.partition("attr/")[2].strip())
    return found


@check("crlf-script", "A shell script has Windows line endings, or will get them on Windows")
def crlf_script(repo: Repo) -> Iterator[Finding]:
    scripts = {shell.file for shell in all_shell_code(repo, SCRIPT)}
    in_containers = {script for _, _, script in _container_scripts(repo) if repo.text(script).startswith("#!/")}
    endings = _line_endings(repo, sorted(scripts | in_containers))
    fix = "echo '*.sh text eol=lf' >> .gitattributes && git add --renormalize ."
    for path in sorted(endings):
        if endings[path].in_git in ("crlf", "mixed"):
            yield breaks(path, 1, "is saved with Windows line endings (CRLF)", "bash\\r: No such file or directory", fix)
    unprotected = [
        path
        for path in sorted(in_containers & set(endings))
        if endings[path].in_git == "lf" and not re.search(r"eol=lf|-text|binary", endings[path].attributes)
    ]
    if unprotected:
        yield risky(
            unprotected[0],
            1,
            f"{listing(unprotected)} starts in a container, but git gives it CRLF line endings on Windows",
            f"exec /{posixpath.basename(unprotected[0])}: no such file or directory  (Docker on Windows)",
            fix,
        )


BASHISMS = [
    ("[[ ... ]]", re.compile(COMMAND + r"\[\[\s", re.M)),
    ("source", re.compile(COMMAND + r"source[ \t]+\S", re.M)),
    ("an array", re.compile(COMMAND + r"(?:(?:local|declare|readonly)[ \t]+)?\w+\+?=\(", re.M)),
    ("function f", re.compile(r"^[ \t]*function[ \t]+\w+[ \t]*(?:\([ \t]*\))?[ \t]*\{?[ \t]*$", re.M)),
    ("<<<", re.compile(r"[^<]<<<[^<]")),
    ("&>", re.compile(r"[ \t]&>>?[ \t]*(?=[\w/$ ])")),
    ("${x//a/b}", re.compile(r"\$\{\w+(?://|\^\^?|,,?|:\d)")),
    ("<(...)", re.compile(r"[ \t]<\([\w./]")),
    ("pushd", re.compile(COMMAND + r"(?:pushd|popd)\b", re.M)),
    ("shopt", re.compile(r"\A(?!.*\b(?:type|command -v|hash)[ \t]+shopt).*?" + COMMAND + r"shopt[ \t]", re.M | re.S)),
    ("declare", re.compile(COMMAND + r"declare[ \t]+-", re.M)),
    ("{1..9}", re.compile(r"[ \t]\{\d+\.\.\d+\}")),
]
#: On other systems than these, sh is bash. In Alpine, it at least knows the most common extensions.
DASH = "Debian and Ubuntu; on macOS, Fedora and Arch, sh is bash"


@check("bashism", "bash syntax in a script that is run by plain sh")
def bashism(repo: Repo) -> Iterator[Finding]:
    for shell, fix in _posix_code(repo):
        code = unquoted(shell.code)
        used = [(match.end() - 1, name) for name, pattern in BASHISMS for match in [pattern.search(code)] if match]
        if used:
            names = [name for _, name in sorted(used)]
            what = f'script "{shell.name}"' if shell.name else "runs with sh, but"
            yield breaks(
                shell.file,
                line_at(repo.text(shell.file), shell.position(min(used)[0])),
                f"{what} uses {listing(names)} from bash" + (", but npm runs it with sh" if shell.name else ""),
                f"sh: {'source: not found' if names[0] == 'source' else 'Syntax error, or not found'}  ({DASH})",
                fix,
            )


def _posix_code(repo: Repo) -> Iterator[Tuple[Shell, str]]:
    """All code that is run by /bin/sh, and how to get bash there."""
    for shell in all_shell_code(repo, SCRIPT):
        text = repo.text(shell.file)
        plain = re.match(r"#!\s*(?:/usr)?/bin/(?:env\s+)?(?:sh|dash)\b", text)
        chosen = re.search(r"BASH_VERSION|ZSH_VERSION|Generated by GNU Autoconf|^#[ \t]*chkconfig:", text, re.M)
        if plain and not chosen and not _is_for_containers(repo, shell.file):
            yield shell, "change the first line to #!/usr/bin/env bash"
    for shell in all_shell_code(repo, MAKE):
        other_shell = r"^[ \t]*(?:export[ \t]+|override[ \t]+)?SHELL[ \t]*[:?]?=|^\.ONESHELL|^set[ \t]+shell|^[ \t]+#!"
        if not re.search(other_shell, repo.text(shell.file), re.M):
            yield shell, "add this at the top: SHELL := bash"
    if not re.search(r"^[ \t]*script-shell", repo.text(".npmrc"), re.M):
        for shell in all_shell_code(repo, NPM):
            yield shell, "use POSIX syntax, or move it into a script that starts with #!/usr/bin/env bash"


def _is_for_containers(repo: Repo, script: str) -> bool:
    """In a container, the shell and all tools are the same for everybody."""
    return posixpath.basename(script) in _dockerfile_words(repo)


@functools.lru_cache(maxsize=None)
def _dockerfile_words(repo: Repo) -> FrozenSet[str]:
    return frozenset(word for path in repo.named(*DOCKERFILES) for word in re.findall(r"[\w@+.-]+", repo.text(path)))


ONE_SYSTEM = [  # (system, option, pattern, what works everywhere)
    ("macOS", "sed -i ''", re.compile(r"\bsed[ \t]+(?:-\w+[ \t]+)*-i[ \t]+(?:''|\"\")"), "sed -i.bak ... file && rm file.bak"),
    (
        "Linux",
        "sed -i",
        re.compile(r"\bsed[ \t]+(?:-[nErsz]+[ \t]+)*-i(?:[ \t]+-[eEr]+)*[ \t]+[\"']?(?:s[^\w\s]|/|\d|\$)"),
        "sed -i.bak ... file && rm file.bak",
    ),
    ("macOS", "date -v", re.compile(r"\bdate[ \t]+(?:-[uj][ \t]+)*-[vj]"), "python3 -c 'import datetime; ...'"),
    ("Linux", "date -d", re.compile(r"\bdate[ \t]+(?:-u[ \t]+)?(?:-d|--date)\b"), "python3 -c 'import datetime; ...'"),
    ("macOS", "stat -f", re.compile(r"\bstat[ \t]+-f[ \t]*[\"']?%"), "wc -c < file for the size, ls -l for the rest"),
    ("Linux", "stat -c", re.compile(r"\bstat[ \t]+(?:-c|--format|--printf)\b"), "wc -c < file for the size, ls -l for the rest"),
    ("Linux", "grep -P", re.compile(r"\bgrep[ \t]+(?:-\w+[ \t]+)*-\w*P\w*[ \t]"), "grep -E, or perl -ne"),
    ("macOS", "pbcopy", re.compile(r"\|[ \t]*pbcopy\b"), "print the text instead"),
]
ONLY_ONE_SYSTEM = re.compile(r"uname|OSTYPE|[Dd]arwin|gsed|gdate|gstat|apt-get|\bapk add|\byum\b|\bdnf\b|/etc/\w+|systemctl")


@check("one-os-command", "A command for everybody has an option that only macOS or only Linux knows")
def one_os_command(repo: Repo) -> Iterator[Finding]:
    advertised = " ".join(shell.code for shell in all_shell_code(repo, NPM, MAKE, DOCS))
    for shell in all_shell_code(repo, NPM, MAKE, SCRIPT):
        name = posixpath.basename(shell.file)
        if shell.kind == SCRIPT and (name not in advertised or _is_for_containers(repo, name)):
            continue  # nobody is told to run it: it is probably for a server
        if ONLY_ONE_SYSTEM.search(repo.text(shell.file)):
            continue  # it checks where it runs, or it is meant for one system
        used = {option: (pattern.search(shell.code), system, instead) for system, option, pattern, instead in ONE_SYSTEM}
        for option, (match, system, instead) in used.items():
            tool = option.split()[0]
            other = next((o for o in used if o != option and o.split()[0] == tool), "")
            if match and not (other and used[other][0]):  # with both variants, it tries one after the other
                yield risky(
                    shell.file,
                    line_at(repo.text(shell.file), shell.position(match.start())),
                    f"`{option}` works on {system} only",
                    f"an error, or a different result, on {'Linux' if system == 'macOS' else 'macOS'}",
                    f"this works on both: {instead}",
                )
                break


POSIX_ONLY = re.compile(
    r"(?:^|&&|\|\||;)\s*(?:(?!cross-env)([A-Za-z_]\w*=\S+)\s+\S|((?:rm|cp|mv|cat|touch|export|source|chmod)\s|mkdir\s+-p))"
)
SINGLE_QUOTES = re.compile(r"(?:^|&&|\|\||;)(?!\s*echo\b)[^&|;]*?\s('[^']*[\s*{}|&<>][^']*')")


@check("windows-npm-script", "npm scripts that do not work in the Windows command prompt")
def windows_npm_script(repo: Repo) -> Iterator[Finding]:
    if repo.tracked(".yarnrc.yml") or re.search(r"^[ \t]*(?:script-shell|shell-emulator)", repo.text(".npmrc"), re.M):
        return  # these bring their own shell
    broken = []
    for shell in all_shell_code(repo, NPM):
        if any(system in ("!win32", "linux", "darwin") for system in repo.json(shell.file).get("os") or ()):
            continue
        match = POSIX_ONLY.search(shell.code)
        reason = (match[1] or match[2]).strip() if match else ""
        quotes = None if match else SINGLE_QUOTES.search(shell.code)
        if match or quotes:
            broken.append((shell, reason or "'...'"))
    if broken:
        shell, reason = broken[0]
        labels = [f"{shell.name} ({reason})" for shell, reason in broken]
        yield risky(
            shell.file,
            line_at(repo.text(shell.file), shell.position(0)),
            f"npm run {listing(labels, 3)} will not work on Windows",
            f"'{reason.split('=')[0]}' is not recognized as an internal or external command"
            if reason != "'...'"
            else "No files matching the pattern: cmd.exe does not know single quotes",
            "use cross-env for variables, shx for rm and cp, and \\\" instead of '",
        )
