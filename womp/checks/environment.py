"""Settings that live in your head, in your shell or in your home folder."""

from __future__ import annotations

import functools
import getpass
import os
import posixpath
import re
import shutil
import subprocess
from typing import Dict, FrozenSet, Iterator, List, NamedTuple, Optional, Set, Tuple

from womp.checks.references import JS, SLASHES_OR_HASHES
from womp.findings import Finding, breaks, check, listing, risky
from womp.repo import Repo, line_at

COMPOSE = ("docker-compose*.y*ml", "compose*.y*ml")

# -- environment variables ------------------------------------------------------------------------

YOUR_SHELL = "your shell"

READS_VARIABLE = (
    (
        JS,
        r"""\b(?:process\.env|import\.meta\.env|Bun\.env)(?:\.([A-Z][A-Z\d_]+)\b|\[\s*["']([A-Z][A-Z\d_]+)["']\s*\])"""
        r"""|\bDeno\.env\.get\(\s*["'](\w+)["']\s*\)""",
    ),
    (("*.py",), r"""\bos\.environ\[\s*["'](\w+)["']\s*\]|\b(?:getenv|environ\.get)\(\s*["'](\w+)["']\s*\)"""),
    (("*.rb",), r"""\bENV(?:\[\s*["'](\w+)["']\s*\]|\.fetch\(\s*["'](\w+)["']\s*\))"""),
    (("*.go",), r"""\bos\.Getenv\(\s*"(\w+)"\s*\)"""),
    (("*.rs",), r"""\benv::var(?:_os)?\(\s*"(\w+)"\s*\)\s*(?:\?|\.unwrap\(\)|\.expect\()|\benv!\(\s*"(\w+)"\s*\)"""),
    (("*.java", "*.kt"), r"""\bSystem\.getenv\(\s*"(\w+)"\s*\)"""),
    (("*.php",), r"""\b(?:getenv|env)\(\s*["'](\w+)["']\s*\)|\$_ENV\[\s*["'](\w+)["']\s*\]"""),
    (("*.cs",), r"""\bEnvironment\.GetEnvironmentVariable\(\s*"(\w+)"\s*\)"""),
    (COMPOSE, r"""\$\{([A-Z][A-Z\d_]+)\}"""),
)
DESTRUCTURED = re.compile(r"\{([^{}]+)\}\s*=\s*process\.env\b(?!\.)")
#: Code that cannot go on without the variable, and what it says then.
STOPS_WITHOUT = {
    "os.environ[": "KeyError: '{}'",
    "ENV.fetch(": 'KeyError: key not found: "{}"',
    "env!(": "environment variable `{}` not defined at compile time",
    "env::var": "environment variable not found",
}
#: `process.env.PORT || 3000`, `os.getenv("X") or "y"`, `process.env.X = "1"`: a stranger has a value too.
HAS_FALLBACK = re.compile(r"[\s)]*(?:\|\||&&|\?\?|\?[^.]|[=!]==?|or\b|and\b|in\b|is\b|=)")
#: `if (process.env.X)`, `if os.getenv("X"):`, `if v := os.Getenv("X"); v != ""`: the code knows that it may be missing.
IS_CONDITION = re.compile(r"\b(?:el)?if\b[\s(]*(?:\w+\s*:=\s*)?(?:os\.)?$|\?\s*$")
KNOWS_IT_MAY_BE_MISSING = re.compile(
    r"""["'](\w+)["']\s+(?:not\s+)?in\s+(?:os\.environ|environ|process\.env)\b|\benviron\.(?:setdefault|pop)\(\s*["'](\w+)["']"""
    r"""|\bENV\.(?:key|has_key|include|member)\?\(?\s*["'](\w+)["']|\bos\.LookupEnv\(\s*"(\w+)"\s*\)"""
)
CATCHES = re.compile(r"\bexcept\s*\(?[\w\s,]*\bKeyError\b")

#: Variables that are set by the system, the terminal, a CI service or a hosting provider.
SET_BY_SYSTEM = re.compile(
    r"(?:PATH|HOME|USER|USERNAME|LOGNAME|SHELL|SHLVL|ZSH|TERM|COLORTERM|COLORFGBG|LS_COLORS|LANG|LANGUAGE|TZ|PWD|OLDPWD|INIT_CWD|"
    r"TMPDIR|TEMP|TMP|EDITOR|VISUAL|PAGER|DISPLAY|XAUTHORITY|DESKTOP_SESSION|SESSION_MANAGER|HOSTNAME|HOST|PORT|CI|DEBUG|NODE_ENV|"
    r"MODE|DEV|PROD|SSR|BASE_URL|OS|OSTYPE|COLUMNS|LINES|NO_COLOR|FORCE_COLOR|CLICOLOR\w*|ZELLIJ|STY|VIM|NVIM|INSIDE_EMACS|SNAP|"
    r"APPIMAGE|FLATPAK_ID|JOURNAL_STREAM|INVOCATION_ID|APPDATA|LOCALAPPDATA|USERPROFILE|ALLUSERSPROFILE|PUBLIC|HOMEPATH|HOMEDRIVE|"
    r"SYSTEMROOT|SYSTEMDRIVE|WINDIR|COMSPEC|PATHEXT|(?:COMMON)?PROGRAM(?:FILES|DATA|W6432)|PSMODULEPATH|COMPUTERNAME|USERDOMAIN|"
    r"ONEDRIVE|MSYSTEM|DYNO|VERCEL|NETLIFY|\w*SSL_CERT_(?:FILE|DIR)|\w+_CA_BUNDLE|\w+_PROXY|JAVA_HOME|GOPATH|GOROOT|CARGO|OUT_DIR|"
    r"TARGET|PROFILE|BROWSER|MAIL)$"
    r"|(?:LC|XDG|SSH|GPG|DBUS|WSL|WT|GITHUB|RUNNER|GITLAB|CI|CIRCLE|TRAVIS|JENKINS|VERCEL|NETLIFY|HEROKU|RENDER|RAILWAY|NPM|PNPM|"
    r"YARN|NODE|NEXT_RUNTIME|NVM|VIRTUAL_ENV|CONDA|PYTHON|PIP|UV|CARGO|RUSTUP|RUSTC|GO|TERM|TMUX|ITERM|KITTY|ALACRITTY|WEZTERM|"
    r"GHOSTTY|VTE|KONSOLE|WAYLAND|GNOME|KDE|QT|GTK|GDK|XCURSOR|VSCODE|ELECTRON|KUBERNETES|HOSTNAME|NUMBER_OF|PROCESSOR|SUDO|"
    r"PROGRAMFILES|SYSTEMD|JEST|VITEST|PYTEST|PLAYWRIGHT)_",
    re.I,
)
#: Settings of tools. People who need them know them, and everybody else gets the default.
SETTING_OF_TOOL = re.compile(
    r"(?:GIT|BUN|DENO|DOCKER|COMPOSE|BUILDKIT|ANDROID|HOMEBREW|RUST|GEM|BUNDLE|RBENV|PYENV|ASDF|MISE|VOLTA|FNM|POETRY|PIPX|SDKMAN|"
    r"GRADLE|MAVEN|JAVA|JDK|KOTLIN|DOTNET|NUGET|COMPOSER|FLUTTER|CMAKE|LLVM|LD|DYLD|PKG_CONFIG|MACOSX|CUDA|NIX|FZF|DIRENV)_"
    r"|(?:CC|CXX|CPP|AR|LD|\w*FLAGS|LIBRARY_PATH|CPATH|SDKROOT|DEVELOPER_DIR|M2_HOME|GOBIN|GOPROXY|GOPRIVATE|GO111MODULE|RUBYOPT|"
    r"RUBYLIB|PERL5LIB|WORKON_HOME|DO_NOT_TRACK)$",
    re.I,
)
WRITTEN_DOWN = (
    ".env*", "*.env", "*.env.*", "env.*", "*.example", "*.sample", "*.template", "*.dist", "*.md", "*.mdx", "*.rst",
    "*.txt", "*.adoc", "*.y*ml", "*.toml", "*.ini", "*.cfg", "*.conf", "*.json", "*.tf", "*.sh", "*.d.ts", "Dockerfile*",
    "Makefile", "justfile", "Procfile",
)  # fmt: skip
TEMPLATE = re.compile(r"(?:^|/)(?:\.env\.(?:example|sample|template|dist|defaults?|tpl)[\w.]*|(?:example|sample|template)\.env|env\.example)$")


class Usage(NamedTuple):
    file: str
    line: int
    error: str  # what the program says without the variable, or "" if it might go on


@check("undocumented-env", "The code needs an environment variable that only you know about")
def undocumented_env(repo: Repo) -> Iterator[Finding]:
    yours = _private_variables(repo)
    needed = {name: usage for name, usage in _variables(repo).items() if name in yours}
    unknown = {name: usage for name, usage in needed.items() if name not in _written_down(repo)}
    # You wrote it into the .env of this project, or the code stops without it. Otherwise it may be there for something else.
    certain = [name for name, usage in unknown.items() if usage.error or yours[name] != YOUR_SHELL]
    for report, names in ((breaks, certain), (risky, [name for name in unknown if name not in certain])):
        if names:
            first = unknown[names[0]]
            places = " and ".join(dict.fromkeys(yours[name] for name in names))
            yield report(
                first.file,
                first.line,
                f"reads {listing(names)}: set in {places}, mentioned nowhere else",
                first.error or f"{names[0]} is undefined, and an error that does not explain why",
                f"add the names (not the values) to {_template(repo) or '.env.example'}",
            )


def _variables(repo: Repo) -> Dict[str, Usage]:
    """Every variable that the code reads without being prepared for its absence, and where."""
    found: Dict[str, Usage] = {}
    optional: Set[str] = set()
    for files, pattern in READS_VARIABLE:
        compiled = re.compile(pattern)
        for path in repo.named(*files):
            if _is_test(path):
                continue
            text = repo.text(path)
            if not any(word in text for word in ("env", "Env", "ENV", "${")):
                continue  # much faster than the pattern
            for match in compiled.finditer(text):
                name = next(filter(None, match.groups()), "")
                line = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
                if _is_common(name) or SLASHES_OR_HASHES.match(line):
                    continue
                error = next((error.format(name) for code, error in STOPS_WITHOUT.items() if match[0].startswith(code)), "")
                if (
                    HAS_FALLBACK.match(text, match.end())
                    or IS_CONDITION.search(line[-100:])
                    or error
                    and CATCHES.search(text, match.end(), match.end() + 300)
                ):
                    optional.add(name)
                elif name not in found or error and not found[name].error:
                    found[name] = Usage(path, line_at(text, match.start()), error)
            for match in DESTRUCTURED.finditer(text) if files is JS else ():
                for part in match[1].split(","):
                    name = part.split(":")[0].strip()
                    if re.fullmatch(r"[A-Z][A-Z\d_]+", name) and not _is_common(name):
                        found.setdefault(name, Usage(path, line_at(text, match.start()), ""))
            for match in KNOWS_IT_MAY_BE_MISSING.finditer(text):
                optional.add(next(filter(None, match.groups())))
    return {name: usage for name, usage in found.items() if name not in optional}


def _is_common(name: str) -> bool:
    return bool(SET_BY_SYSTEM.match(name) or SETTING_OF_TOOL.match(name))


@functools.lru_cache(maxsize=None)
def _written_down(repo: Repo) -> FrozenSet[str]:
    """Every word that looks like a variable, in every file that is not code."""
    words: Set[str] = set()
    compose = set(repo.named(*COMPOSE))
    for path in repo.named(*WRITTEN_DOWN):
        if not path.endswith("-lock.json"):
            text = repo.text(path)
            if path in compose:
                text = re.sub(r"\$\{\w+\}", "", text)  # that is a use, not an explanation
            words.update(re.findall(r"\b[A-Za-z][A-Za-z\d]*_\w+\b|\b[A-Z][A-Z\d]{2,}\b", text))
    return frozenset(words)


def _template(repo: Repo) -> Optional[str]:
    return min((path for path in repo.files() if TEMPLATE.search(path)), key=len, default=None)


def names_in_env_file(text: str) -> List[str]:
    return re.findall(r"^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=", text, re.M)


def _private_variables(repo: Repo) -> Dict[str, str]:
    """Variables that are set on this machine: name -> where."""
    found = dict.fromkeys(os.environ, YOUR_SHELL)
    for path in repo.only_here():
        if re.match(r"\.env(?:\.|$)", posixpath.basename(path)):
            found.update((name, f"your {path}") for name in names_in_env_file(repo.text(path)))
    return found


# -- versions of Node, Python, Ruby and Go -------------------------------------------------------------


class Runtime(NamedTuple):
    label: str
    pin_files: Tuple[str, ...]
    names: str  # in .tool-versions, mise.toml, Docker images and "...-version:" in CI
    parts: int  # how many parts of the version make a difference


RUNTIMES = (
    Runtime("Node", (".nvmrc", ".node-version"), "node(?:js)?", 1),
    Runtime("Python", (".python-version", "runtime.txt"), "python", 2),
    Runtime("Ruby", (".ruby-version",), "ruby", 2),
    Runtime("Go", (), "go(?:lang)?", 2),
)
NODE_CODENAMES = dict(
    argon=4, boron=6, carbon=8, dubnium=10, erbium=12, fermium=14, gallium=16, hydrogen=18, iron=20, jod=22, krypton=24
)


@check("runtime-mismatch", "Your pinned version, Docker and CI do not agree on a language version")
def runtime_mismatch(repo: Repo) -> Iterator[Finding]:
    for runtime in RUNTIMES:
        pins = _pinned(repo, runtime)
        docker = _in_docker(repo, runtime)
        ci = _in_ci(repo, runtime)
        sources = [*pins[:1], *docker[:1], *ci[:1]]
        yours = _installed_node() if runtime.label == "Node" and pins and not os.environ.get("CI") else ""
        if yours and yours not in pins[0][1]:
            sources.append(("on your PC", {yours}))
        clash = next(((a, b) for i, a in enumerate(sources) for b in sources[i + 1 :] if a[1].isdisjoint(b[1])), None)
        if clash:
            facts = [f"{_versions(versions)} {'in ' if '.' in path or '/' in path or path[0].isupper() else ''}{path}" for path, versions in sources]
            pin = pins[0][0] if pins else (*runtime.pin_files, ".tool-versions")[0]
            yield risky(
                clash[0][0],
                0,
                f"{runtime.label} versions disagree: {', '.join(facts)}",
                f"a different {runtime.label} than you have, with other features and other bugs",
                f"decide for one version, and let CI read it from {pin}",
            )


def _versions(versions: Set[str]) -> str:
    return "/".join(sorted(versions, key=lambda v: [int(p) for p in v.split(".")]))


def _short_version(runtime: Runtime, text: str) -> str:
    """"v18.17.1" -> "18" for Node, "3.11.4" -> "3.11" for Python. Empty for "latest"."""
    codename = NODE_CODENAMES.get(text.strip().rpartition("/")[2].lower()) if runtime.label == "Node" else None
    match = re.match(r"\D{0,8}(\d{1,9}(?:\.\d{1,9})*)(?!\.?\d*\.?[x*])", str(codename or text.strip()))
    parts = match[1].split(".") if match else []
    return ".".join(parts[: runtime.parts]) if len(parts) >= runtime.parts else ""


def _pinned(repo: Repo, runtime: Runtime) -> List[Tuple[str, Set[str]]]:
    found = []
    for path in runtime.pin_files:
        if path in repo.modes:
            lines = [line for line in repo.text(path).splitlines() if line.strip() and not line.startswith("#")]
            found.append((path, {_short_version(runtime, line) for line in lines} - {""}))
    for path in (".tool-versions", "mise.toml", ".mise.toml"):
        match = re.search(rf"^{runtime.names}\s*(?:=\s*)?[\"']?([\w./]+)", repo.text(path), re.M) if path in repo.modes else None
        if match:
            found.append((path, {_short_version(runtime, match[1])} - {""}))
    volta = repo.json("package.json").get("volta") if runtime.label == "Node" else None
    if isinstance(volta, dict) and volta.get("node"):
        found.append(("package.json", {_short_version(runtime, str(volta["node"]))}))
    return [(path, versions) for path, versions in found if versions]


def _in_docker(repo: Repo, runtime: Runtime) -> List[Tuple[str, Set[str]]]:
    found = []
    for path in repo.named("Dockerfile"):
        if path.count("/") <= 1:
            images = re.findall(rf"^FROM\s+(?:--\S+\s+)?(?:[\w.-]+/)*{runtime.names}:([\w.-]+)", repo.text(path), re.M | re.I)
            versions = {_short_version(runtime, tag) for tag in images}
            if versions and "" not in versions:
                found.append((path, versions))
    return found


def _in_ci(repo: Repo, runtime: Runtime) -> List[Tuple[str, Set[str]]]:
    """All versions in all workflows together, or nothing if one of them is not a plain number."""
    versions: Set[str] = set()
    first = ""
    for path in repo.named(".github/workflows/*.y*ml"):
        if "-version-file:" in repo.text(path):
            return []  # it reads the pinned version
        for match in re.finditer(
            rf"^[ \t]*(?:-[ \t]*)?[\"']?{runtime.names}(?:[-_]?versions?)?[\"']?:[ \t]*([^\n#]*)((?:\n[ \t]*-[^\n]*)*)", repo.text(path), re.M
        ):
            value = match[1] if match[1].strip() else match[2]
            if "${{" in value:
                continue
            for item in re.findall(r"[^\s,\[\]'\"-][^\s,\[\]'\"]*", value):
                version = _short_version(runtime, item)
                if not version:
                    return []
                versions.add(version)
                first = first or path
    return [(first, versions)] if versions else []


@functools.lru_cache(maxsize=None)
def _installed_node() -> str:
    node = shutil.which("node")
    if not node or not os.path.isabs(node):  # Windows also looks in the current folder, but that is the project
        return ""
    try:
        answer = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return _short_version(RUNTIMES[0], answer)


# -- your home folder -----------------------------------------------------------------------------------

HOME_PATH = re.compile(
    r"(?<![\w.:/])(?:/Users/|/home/)([A-Za-z][\w.-]*)/([\w.-]+)"
    r"|(?<!\w)[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2}([A-Za-z][\w. -]*?)[\\/]{1,2}([\w.-]+)"
)
#: What people keep in their home folder. Users of a container have /home/app/.cache, but no Desktop.
PERSONAL = re.compile(
    r"(?:documents|desktop|downloads|pictures|onedrive|dropbox|projects?|repos?|repositories|code|coding|dev|develop|"
    r"development|workspaces?|src|sources?|git|github|gitlab|sites|(?:ana|mini)conda\d?|catkin_ws)$",
    re.I,
)
SAMPLE_USER = re.compile(
    r"(?:user|username|you|your.*|me|my.*|name|xxx+|foo|bar|baz|john|jane|jdoe|j?doe|johndoe|john\.doe|alice|bob|example|"
    r"tester|testuser|test|runner|runneradmin|ubuntu|ec2-user|debian|centos|\w*admin\w*|root|node|app|appuser|vscode|"
    r"codespace|gitpod|circleci|travis|jenkins|docker|deploy|deployer|git|linuxbrew|shared|public|default|developer|dev|"
    r"vagrant|pi|coder|workspace|build|builder|nonroot|nobody|jovyan|site|some.*|\w*user\w*|container|service|web|sandbox|agent|"
    r"demo|\w)$",
    re.I,
)
NOT_CODE = (
    ".md", ".mdx", ".rst", ".txt", ".adoc", ".log", ".csv", ".tsv", ".svg", ".lock", ".snap", ".patch", ".diff", ".ipynb",
    ".html", ".po", ".min.js", ".map", ".out", ".ai", ".eps", ".pdf", "-lock.json", "-lock.yaml",
)  # fmt: skip


@check("home-path", "The path to somebody's home folder is written into the code")
def home_path(repo: Repo) -> Iterator[Finding]:
    # A CI service has a home folder too, and scripts that are made for it may use that.
    me = set() if os.environ.get("CI") else {os.path.basename(os.path.expanduser("~")).lower(), _login()} - {"", "root"}
    others: List[Tuple[str, int, str]] = []
    for path in repo.files():
        if path.endswith(NOT_CODE) and not path.endswith(".ipynb") or _is_test(path):
            continue
        text = _notebook_code(repo, path) if path.endswith(".ipynb") else repo.text(path)
        if "/Users/" not in text and "/home/" not in text and "Users\\" not in text:
            continue
        text = re.split(r"#\[(?:cfg\()?test", text, maxsplit=1)[0]  # tests are part of the file in Rust
        for match in HOME_PATH.finditer(text):
            user, folder = (match[1] or match[3]).lower(), match[2] or match[4] or ""
            line = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
            if SLASHES_OR_HASHES.match(line):
                continue
            number = 0 if path.endswith(".ipynb") else line_at(text, match.start())
            if user in me:
                yield breaks(
                    path,
                    number,
                    f"has {match[0]} written into it, which is your home folder",
                    f"No such file or directory: {match[0]}",
                    "use a path relative to the repository, or ask the system for the home folder",
                )
                break
            if PERSONAL.match(folder) and not SAMPLE_USER.match(user):
                others.append((path, number, match[0]))
                break
    if others:
        path, number, example = others[0]
        more = f" (and {len(others) - 1} more file{'s' if len(others) > 2 else ''} like this)" if len(others) > 1 else ""
        yield risky(
            path,
            number,
            f"has {example} written into it, somebody's home folder{more}",
            f"No such file or directory: {example}",
            "use a path relative to the repository, or an argument",
        )


def _login() -> str:
    try:
        return getpass.getuser().lower()
    except Exception:  # no such user in a container: KeyError, ImportError or OSError
        return ""


def _notebook_code(repo: Repo, path: str) -> str:
    cells = repo.json(path).get("cells")
    sources = [cell.get("source", "") for cell in cells or () if isinstance(cell, dict) and cell.get("cell_type") == "code"]
    return "\n".join("".join(source) for source in sources)


def _is_test(path: str) -> bool:
    return bool(
        re.search(
            r"(?:^|/)(?:\w*tests?|\w*[-_]tests?|specs?|__tests__|e2e|examples?|docs?|benchmarks?|mock[\w-]*|spec-data)/"
            r"|[._-](?:test|spec|mock)s?\.|(?:^|/)tests?[._]|_test\.",
            path,
        )
    )
