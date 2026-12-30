"""`womp try`: run a command the way a stranger would.

A stranger has what is committed and nothing else: no ignored files, no .env, no exported
variables, no dotfiles, and probably another time zone.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

import womp.checks  # noqa: F401  (registers all checks)
from womp.checks.environment import SET_BY_SYSTEM, names_in_env_file
from womp.findings import BREAKS, CHECKS, run_checks
from womp.repo import GitError, Repo, git
from womp.report import Style, amount

WINDOWS = os.name == "nt"
OUTPUT_TAIL = 200_000  # characters of output to search for the reason of a failure

#: The machine itself, the way to the internet, and certificates. Everything else is yours.
KEPT = re.compile(
    r"(?:PATH|PATHEXT|TERM|COLORTERM|TMPDIR|TEMP|TMP|SYSTEMROOT|SYSTEMDRIVE|WINDIR|COMSPEC|PROGRAM(?:FILES|DATA|W6432).*|"
    r"COMMONPROGRAM.*|PROCESSOR_.*|NUMBER_OF_PROCESSORS|OS|DOCKER_HOST|JAVA_HOME|.*_PROXY|.*CERT.*|.*CA_BUNDLE|.*CAINFO)$",
    re.I,
)
#: Programs on the PATH that keep their own files in the home folder, and download caches.
IN_HOME = {
    "ASDF_DATA_DIR": ".asdf",
    "MISE_DATA_DIR": ".local/share/mise",
    "NVM_DIR": ".nvm",
    "PYENV_ROOT": ".pyenv",
    "RBENV_ROOT": ".rbenv",
    "RUSTUP_HOME": ".rustup",
    "SDKMAN_DIR": ".sdkman",
    "UV_PYTHON_INSTALL_DIR": ".local/share/uv/python",
    "VOLTA_HOME": ".volta",
    "GOMODCACHE": "go/pkg/mod",
    "PIP_CACHE_DIR": ".cache/pip",
    "UV_CACHE_DIR": ".cache/uv",
    "npm_config_cache": ".npm",
}


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="womp try",
        usage="womp try [--dirty] [--keep] [COMMAND ...]",
        description="Run a command the way a stranger would: in a fresh clone of the last commit, with an empty "
        "home folder and without your shell variables.",
        epilog="Use quotes for more than one command: womp try 'npm ci && npm test'. "
        "Without a command, womp installs the dependencies and runs the tests, if it can tell how. "
        "The exit code is the one of the command.",
    )
    parser.add_argument("--dirty", action="store_true", help="include changes that are not committed yet")
    parser.add_argument("--keep", action="store_true", help="do not delete the clone afterwards")
    parser.add_argument("command", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    words = options.command[1:] if options.command[:1] == ["--"] else options.command

    repo = Repo()
    commit, changed = _commit(repo, options.dirty)
    command = _join(words) if words else guess(repo)
    if not command:
        raise GitError("womp cannot tell how to test this project. Tell it: womp try 'make && make test'")

    style = Style(sys.stdout)
    folder = Path(tempfile.mkdtemp(prefix="womp-"))
    keep = False
    try:
        clone = folder / repo.name
        _clone(repo, commit, clone)
        environment, hidden = stranger_environment(folder / "home", repo.root)
        style.print(f"\n  {style('womp try', 'bold')}  {command}")
        facts = f"a clone of {commit[:7]}, an empty home folder, without {amount(len(hidden), 'variable')} of your shell"
        style.print(f"  {style(facts, 'dim')}")
        if changed and not options.dirty:
            files = "1 changed file is" if changed == 1 else f"{changed} changed files are"
            note = f"{files} not committed, so a stranger does not get that. Include it with --dirty"
            style.print(f"  {style('!', 'bold', 'yellow')} {note}")
        style.print(style("  " + "─" * 72, "dim"))
        sys.stdout.flush()

        started = time.perf_counter()
        code, output = _run(command, clone, environment)
        seconds = f"({time.perf_counter() - started:.1f}s)"

        style.print(style("  " + "─" * 72, "dim"))
        if code == 0:
            style.print(f"  {style('✓ Works on the PC of a stranger.', 'bold', 'green')} {style(seconds, 'dim')}\n")
        else:
            verdict = f"Exit code {code} on the PC of a stranger."
            style.print(f"  {style('womp womp.', 'bold', 'red')} {verdict} {style(seconds, 'dim')}\n")
            _explain(style, repo, output, hidden)
        if options.keep:
            style.print(f"  The clone is still here: {clone}\n")
            keep = True
        return code
    finally:
        if not keep:
            _delete(folder)


def _join(words: List[str]) -> str:
    if len(words) == 1:
        return words[0]  # already a complete command line in quotes
    return subprocess.list2cmdline(words) if WINDOWS else " ".join(shlex.quote(word) for word in words)


def _commit(repo: Repo, dirty: bool) -> Tuple[str, int]:
    """The commit to test, and how many tracked files have changes that are not in it."""
    try:
        head = git("rev-parse", "--verify", "HEAD", cwd=repo.root).strip()
    except GitError:
        raise GitError("there is no commit yet, so there is nothing that a stranger could clone") from None
    changed = git("status", "--porcelain", "--untracked-files=no", cwd=repo.root).splitlines()
    if dirty:  # makes a commit object of the current state and touches nothing else
        nobody = {f"GIT_{who}_{what}": "womp" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        head = git("stash", "create", "womp try", cwd=repo.root, env={**os.environ, **nobody}).strip() or head
    return head, len(changed)


def _clone(repo: Repo, commit: str, clone: Path) -> None:
    # Inside of a git hook, these variables would make every command work on the original.
    of_original = git("rev-parse", "--local-env-vars", cwd=repo.root).split()
    environment = {name: value for name, value in os.environ.items() if name not in of_original}
    quiet = ("-c", f"core.hooksPath={os.devnull}", "-c", "advice.detachedHead=false")
    git(*quiet, "clone", "--quiet", "--shared", "--no-checkout", str(repo.root), str(clone), cwd=repo.root, env=environment)
    alternates = clone / ".git" / "objects" / "info" / "alternates"
    if not alternates.exists():  # git does not share the objects of a shallow repository, but --dirty needs them
        objects = repo.root / git("rev-parse", "--git-path", "objects", cwd=repo.root).strip()
        alternates.write_bytes(os.fsencode(objects.resolve().as_posix()) + b"\n")
    try:
        origin = git("remote", "get-url", "origin", cwd=repo.root).strip()
        git("remote", "set-url", "origin", origin, cwd=clone, env=environment)
    except GitError:
        pass  # this repository has no origin
    git(*quiet, "checkout", "--quiet", "--detach", commit, cwd=clone, env=environment)
    if repo.submodules:
        try:
            git(*quiet, "submodule", "update", "--quiet", "--init", "--recursive", cwd=clone, env=environment)
        except GitError as error:
            raise GitError(f"a stranger cannot download the submodules. {error}") from None


def stranger_environment(home: Path, repo_root: Path) -> Tuple[Dict[str, str], Set[str]]:
    """The variables of somebody who has just bought this computer, and the names of yours."""
    environment = {name: value for name, value in os.environ.items() if KEPT.match(name)}
    for name, folder in IN_HOME.items():
        path = os.environ.get(name) or os.path.join(os.path.expanduser("~"), folder)
        if os.path.isdir(path):
            environment[name] = path

    yours = [str(repo_root)]  # node_modules/.bin or .venv/bin of the working copy
    if os.environ.get("VIRTUAL_ENV"):
        yours.append(os.environ["VIRTUAL_ENV"])
    if os.environ.get("CONDA_PREFIX") and os.environ.get("CONDA_DEFAULT_ENV") != "base":
        yours.append(os.environ["CONDA_PREFIX"])
    if sys.prefix != sys.base_prefix:
        yours.append(sys.prefix)  # womp may be running in a virtual environment of its own
    entries = environment.get("PATH", os.defpath).split(os.pathsep)
    environment["PATH"] = os.pathsep.join(e for e in entries if e and not any(_inside(e, folder) for folder in yours))

    local, roaming = home / "AppData" / "Local", home / "AppData" / "Roaming"
    for place in (home, local, roaming) if WINDOWS else (home,):
        place.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        environment.update(USERPROFILE=str(home), LOCALAPPDATA=str(local), APPDATA=str(roaming), USERNAME="stranger")
    elsewhere = "Asia/Kathmandu" if time.strftime("%z") in ("+0000", "-0000") else "UTC"
    language = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
    environment.update(HOME=str(home), USER="stranger", LOGNAME="stranger", CI="true", TZ=elsewhere, LANG=language, LC_ALL=language)
    return environment, {name for name in os.environ if name not in environment}


def _inside(path: str, folder: str) -> bool:
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder + os.sep)


def _run(command: str, folder: Path, environment: Dict[str, str]) -> Tuple[int, str]:
    """Run a shell command, show its output as it comes, and return the end of it."""
    process = subprocess.Popen(
        command, shell=True, cwd=str(folder), env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )  # fmt: skip
    assert process.stdout is not None
    tail = b""
    try:
        while True:
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                break
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            tail = (tail + chunk)[-OUTPUT_TAIL:]
        return process.wait(), tail.decode("utf-8", "replace")
    except BaseException:
        process.kill()
        process.wait()
        raise


def guess(repo: Repo) -> Optional[str]:
    """How to install and test this project, judging by the files that are in it."""
    python = "python" if WINDOWS else "python3"
    activate = r".venv\Scripts\activate" if WINDOWS else ". .venv/bin/activate"
    tests = repo.tracked("tests") or repo.tracked("test") or bool(repo.named("test_*.py", "*_test.py"))
    pytest = " && python -m pytest" if tests else ""
    recipes: List[Tuple[str, Callable[[], str]]] = [
        ("pnpm-lock.yaml", lambda: "pnpm install --frozen-lockfile" + _npm_script(repo, "pnpm")),
        ("yarn.lock", lambda: "yarn install --frozen-lockfile" + _npm_script(repo, "yarn")),
        ("bun.lock", lambda: "bun install --frozen-lockfile" + _npm_script(repo, "bun")),
        ("package-lock.json", lambda: "npm ci" + _npm_script(repo, "npm")),
        ("package.json", lambda: "npm install" + _npm_script(repo, "npm")),
        ("uv.lock", lambda: "uv sync" + (" && uv run pytest" if tests else "")),
        ("poetry.lock", lambda: "poetry install" + (" && poetry run pytest" if tests else "")),
        ("requirements.txt", lambda: f"{python} -m venv .venv && {activate} && pip install -r requirements.txt{pytest}"),
        ("pyproject.toml", lambda: f"{python} -m venv .venv && {activate} && pip install -e .{pytest}"),
        ("Cargo.toml", lambda: "cargo test"),
        ("go.mod", lambda: "go test ./..."),
        ("gradlew", lambda: "gradlew test" if WINDOWS else "./gradlew test"),
        ("pom.xml", lambda: "mvn test"),
        ("Gemfile", lambda: "bundle install && bundle exec rake"),
        ("composer.json", lambda: "composer install && composer test"),
        ("Makefile", lambda: "make test" if re.search(r"^test\s*:", repo.text("Makefile"), re.M) else "make"),
    ]
    return next((command() for file, command in recipes if repo.tracked(file)), None)


def _npm_script(repo: Repo, tool: str) -> str:
    scripts = repo.json("package.json").get("scripts")
    for name in ("test", "build"):
        if isinstance(scripts, dict) and "no test specified" not in str(scripts.get(name, "no test specified")):
            return f" && {tool} run {name}"
    return ""


def _explain(style: Style, repo: Repo, output: str, hidden: Set[str]) -> None:
    findings, _ = run_checks(repo, CHECKS)
    serious = [finding for finding in findings if finding.severity == BREAKS][:3]
    known = " ".join(f"{finding.what} {finding.fix}" for finding in serious)
    clues = {name: reason for name, reason in _clues(repo, output, hidden) if name not in known}
    for finding in serious:
        style.print(f"  {style('✗', 'bold', 'red')} {style(finding.place, 'bold')}  {finding.what}")
        style.print(f"    {style('fix', 'dim')}  {finding.fix}\n")
    for name, reason in list(clues.items())[:6]:
        style.print(f"  {style('?', 'bold', 'yellow')} {style(name, 'bold')} {reason}\n")
    if not clues and not serious:
        style.print("  Does the same command work in your own folder? Then it only works on your PC.")
        style.print("  Look around in the clone with: womp try --keep\n")


def _clues(repo: Repo, output: str, hidden: Set[str]) -> Iterator[Tuple[str, str]]:
    """Things that the output talks about and that only you have."""
    words = set(re.findall(r"[A-Za-z_]\w{3,}", output))
    for path in repo.only_here():
        name = path.rsplit("/", 1)[-1]
        if len(name) > 3 and re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", output):
            rule = repo.ignore_rule(path)
            yield path, f"exists only on your disk ({'ignored by ' + rule[0] if rule else 'you never added it to git'})"
        if re.match(r"\.env(?:\.|$)", name):
            for variable in sorted(words.intersection(names_in_env_file(repo.text(path)))):
                yield variable, f"is set in your {path}, but a stranger does not have that file"
    for variable in sorted(words & hidden):
        if not SET_BY_SYSTEM.match(variable):
            yield variable, "is set in your shell, but not in the shell of a stranger"


def _delete(folder: Path) -> None:
    def make_writable(function: Callable[[str], object], path: str, _: object) -> None:
        try:  # read-only files stop Windows, read-only folders stop everybody
            os.chmod(os.path.dirname(path), stat.S_IRWXU)
            os.chmod(path, stat.S_IRWXU)
            function(path)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=make_writable)
    else:
        shutil.rmtree(folder, onerror=make_writable)
