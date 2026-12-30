"""Files that are mentioned somewhere but that a stranger will not get, or not under that name.

A reference is only reported when there is proof on this machine: either the file exists here
and git does not have it, or git has it with different upper and lower case. A reference that
is broken for everybody is not a "works on my PC" problem, so it is left alone.
"""

from __future__ import annotations

import ast
import fnmatch
import functools
import posixpath
import re
import warnings
from typing import Callable, Dict, FrozenSet, Iterable, Iterator, List, NamedTuple, Optional, Pattern, Tuple
from urllib.parse import unquote

from womp.findings import BREAKS, RISKY, Finding, check
from womp.repo import Repo, fold, line_at, parents
from womp.shell import CI, DOCKERFILES, MAKE, NPM, SCRIPT, SOURCES, shell_code

JS = tuple("*.js *.jsx *.mjs *.cjs *.ts *.tsx *.mts *.cts *.vue *.svelte *.astro".split())
JS_ENDINGS = (
    ".ts .tsx .d.ts .js .jsx .mjs .cjs .mts .cts .json .vue .svelte .astro .css .scss .sass .less"
).split()
STYLES = (".css", ".scss", ".sass", ".less")
PAGES = tuple("*.html *.htm *.jsx *.tsx *.js *.vue *.svelte *.astro".split())
C_FAMILY = tuple("*.c *.h *.cc *.cpp *.cxx *.hpp *.hh *.hxx *.ino *.m *.mm".split())
CODE = (*JS, *"*.py *.rb *.php *.go *.rs *.java *.kt *.cs *.swift *.dart".split())
STATIC = re.compile(
    r"\.(?:png|jpe?g|gif|svg|webp|avif|ico|css|m?js|woff2?|ttf|otf|eot|mp[34]|webm|ogg|wav|pdf|"
    r"json|xml|txt|html?|glb|gltf|webmanifest)$",
    re.I,
)

#: Folders and names that a build creates. A stranger builds them too, so they are not "yours".
BUILD_OUTPUT = frozenset(
    "dist build out output target coverage generated gen __generated__ _generated autogen "
    ".next .nuxt .svelte-kit .astro .output .turbo .cache .angular .expo .dart_tool "
    "node_modules .venv venv __pycache__ tmp temp logs htmlcov _build storybook-static".split()
)
GENERATED_NAME = re.compile(r"[._-](?:gen|generated|pb|g|freezed)\.|_pb2|\.min\.", re.I)
#: An ignored folder with a name like this holds personal files, not build output.
PERSONAL_FOLDER = re.compile(r"secret|private|personal|local|conf|cred|key|cert|data|model|asset", re.I)

Reference = Tuple[int, str, Iterable[str]]  # position in the text, as written, possible paths


#: What a comment looks like, given the line up to the reference.
SLASHES = re.compile(r"\s*(?://|/?\*)|.*\s//\s")
HASHES = re.compile(r"\s*#|.*\s#\s")
MARKUP = re.compile(r"\s*<!--")
SLASHES_OR_HASHES = re.compile(r"\s*(?://|/?\*|#)|.*\s(?://|#)\s")


class Language(NamedTuple):
    files: Tuple[str, ...]
    find: Callable[[Repo, str, str], Iterator[Reference]]
    comment: Pattern[str]
    verb: str
    error: str
    severity: str = BREAKS


class Problem(NamedTuple):
    kind: str  # "case" or "disk"
    language: Language
    file: str
    line: int
    spec: str
    wanted: str  # the path the reference asks for
    actual: str  # the path that git (case) or the disk (disk) has


# -- JavaScript and TypeScript --------------------------------------------------------------------

#: One pattern per keyword, because Python is much faster at finding a fixed beginning than one of many.
JS_IMPORTS = tuple(
    re.compile(keyword + r"""\s*(["'`])([^"'`\n$]+)\1""")
    for keyword in (
        r"from",
        r"import(?:\s*\()?",
        r"require(?:\.resolve)?\s*\(",
        r"jest\.\w*[mM]ock\w*\s*\(",
        r"vi\.\w*[mM]ock\w*\s*\(",
        r"new\s+URL\s*\(",
    )
)


@functools.lru_cache(maxsize=None)
def js_imports(repo: Repo, path: str) -> Tuple[Tuple[int, str], ...]:
    """(position, what is imported) for every import and require in a file."""
    text = repo.text(path)
    matches = [match for pattern in JS_IMPORTS for match in pattern.finditer(text)]
    is_word = re.compile(r"\w")
    return tuple(sorted((m.start(2), m[2]) for m in matches if not is_word.match(text[m.start() - 1 : m.start()])))


def javascript(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    folder = posixpath.dirname(path)
    for position, written in js_imports(repo, path):
        spec = written.partition("?")[0]
        if spec.startswith("."):
            yield position, written, _js_candidates(repo, [posixpath.join(folder, spec)])
        else:
            targets = list(_aliased(repo, folder, spec))
            if targets:
                yield position, written, _js_candidates(repo, targets)


def _js_candidates(repo: Repo, targets: Iterable[str]) -> Iterator[str]:
    for target in map(posixpath.normpath, targets):
        if target in repo.folders or target == ".":  # importing a folder means the index file in it
            yield target + "/package.json"
        else:
            yield target
        stem, ending = posixpath.splitext(target)
        if ending in (".js", ".jsx", ".mjs", ".cjs"):  # TypeScript: './x.js' means x.ts
            yield from (stem + e for e in (".ts", ".tsx", ".d.ts", ".mts", ".cts", ".jsx"))
        yield from (target + e for e in JS_ENDINGS)
        yield from (target + "/index" + e for e in JS_ENDINGS)


@functools.lru_cache(maxsize=None)
def _aliases(repo: Repo) -> List[Tuple[str, str, List[str]]]:
    """Import aliases from every tsconfig.json: (folder it applies to, "@/*", ["src/*"])."""
    found = []
    for config in repo.named("tsconfig*.json", "jsconfig*.json"):
        folder = posixpath.dirname(config)
        options = repo.json(config).get("compilerOptions")
        if not isinstance(options, dict):
            continue
        base = posixpath.join(folder, str(options.get("baseUrl", ".")))
        paths = options.get("paths")
        for alias, targets in (paths.items() if isinstance(paths, dict) else ()):
            if isinstance(targets, list) and alias != "*":
                found.append((folder, alias, [posixpath.join(base, str(t)) for t in targets]))
    return found


@functools.lru_cache(maxsize=None)
def _aliases_for(repo: Repo, folder: str) -> List[Tuple[str, bool, List[str]]]:
    """(prefix, may continue, targets) for the files in one folder."""
    return [
        (alias.partition("*")[0], "*" in alias, targets)
        for home, alias, targets in _aliases(repo)
        if not home or (folder + "/").startswith(home + "/")
    ]


def _aliased(repo: Repo, folder: str, spec: str) -> Iterator[str]:
    matched = False
    for prefix, star, targets in _aliases_for(repo, folder):
        if spec.startswith(prefix) if star else spec == prefix:
            matched = True
            for target in targets:
                yield target.replace("*", spec[len(prefix) :], 1) if star else target
    if not matched and spec.startswith(("@/", "~/")):  # the default of Next.js, Nuxt and Vite
        for home in (folder, *parents(folder)):
            if repo.tracked(posixpath.join(home, "package.json")):
                for source in ("src", "app", ""):
                    yield posixpath.join(home, source, spec[2:])
                return


# -- web pages, styles and documentation ------------------------------------------------------------

HTML_LINK = re.compile(r"""\b(?:src|href|poster|data-src)\s*=\s*(["'])([^"'{}<>$\n]+)\1""")
CSS_LINK = re.compile(r"""(?:@(?:import|use|forward)\s+(?:url\(\s*)?|\burl\(\s*)(["']?)([^"')\s]+)\1""")
MARKDOWN_LINK = re.compile(r"""\]\([ \t]*<?([^()\s>]+)>?(?:[ \t]+["'][^()\n]*)?\)""")


def web_page(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    for match in HTML_LINK.finditer(text):
        url = _local_url(match[2])
        if STATIC.search(url):
            yield match.start(2), match[2], _url_candidates(path, url)


def stylesheet(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    for match in CSS_LINK.finditer(text):
        url = _local_url(match[2])
        folder, name = posixpath.split(url)
        spellings = [url] + [url + e for e in STYLES]
        spellings += [posixpath.join(folder, "_" + name + e) for e in ("", *STYLES)]
        spellings += [posixpath.join(url, index + e) for index in ("index", "_index") for e in STYLES]
        yield match.start(2), match[2], [c for s in spellings for c in _url_candidates(path, s)]


def document(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    links = [(m.start(1), m[1]) for m in MARKDOWN_LINK.finditer(text)]
    links += [(m.start(2), m[2]) for m in HTML_LINK.finditer(text)]
    for position, link in links:
        url = _local_url(link)
        if url:
            folder = "" if url.startswith("/") else posixpath.dirname(path)
            yield position, link, [posixpath.join(folder, url.lstrip("/"))]


def _local_url(link: str) -> str:
    """The path part of a link, or "" if the link leaves the repository."""
    if re.match(r"[a-zA-Z][\w+.-]*:|//", link):
        return ""
    return unquote(re.split(r"[?#]", link, maxsplit=1)[0]).replace("\\", "/")


def _url_candidates(path: str, url: str) -> List[str]:
    if not url.startswith("/"):
        return [posixpath.join(posixpath.dirname(path), url)]
    url = url.lstrip("/")
    return [posixpath.join(f, web, url) for f in parents(path) for web in ("public", "static", "")]


# -- Python -------------------------------------------------------------------------------------


def python(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    """Only modules that are missing in git: Python checks the case of names on every system."""
    names = _python_files_only_here(repo)
    if not names or not names.search(text):
        return
    offsets = [0] + [match.end() for match in re.finditer("\n", text)]
    for module, level, line, members in python_imports(text):
        roots = [parents(path)[level - 1]] if 0 < level <= len(parents(path)) else [*parents(path), "src"]
        folder = module.replace(".", "/")
        endings = (".py", "/__init__.py", ".pyi", ".so", ".pyx")
        candidates = [posixpath.join(root, folder) + ending for root in roots for ending in endings]
        found = repo.locate(candidates) if module else None
        if found and found.kind == "disk":
            yield offsets[line - 1], "." * level + module, [found.path]
            continue
        for member in members:  # from package import module
            for root in roots:
                home = posixpath.normpath(posixpath.join(root, folder))
                file = posixpath.normpath(posixpath.join(home, member + ".py"))
                if repo.only_yours(file) and not _mentions(repo, posixpath.join(home, "__init__.py"), member):
                    yield offsets[line - 1], "." * level + ".".join(filter(None, (module, member))), [file]


@functools.lru_cache(maxsize=None)
def _python_files_only_here(repo: Repo) -> Optional[Pattern[str]]:
    """Finds the names of all Python files and folders that are not in git."""
    names = set()
    for path in repo.only_here():
        name = posixpath.basename(path.rstrip("/"))
        if (path.endswith("/") or name.endswith((".py", ".pyi", ".so", ".pyx"))) and name not in BUILD_OUTPUT:
            names.add(name.split(".")[0])
    names.discard("")
    return re.compile(rf"\b(?:{'|'.join(map(re.escape, sorted(names)))})\b") if names else None


def _mentions(repo: Repo, path: str, word: str) -> bool:
    return bool(re.search(rf"\b{re.escape(word)}\b", repo.text(path)))


class PythonImport(NamedTuple):
    module: str
    level: int  # the number of leading dots
    line: int
    members: Tuple[str, ...]  # what comes after `from module import`


def python_imports(text: str) -> Iterator[PythonImport]:
    """Every import that has no fallback. Nothing if the file does not parse."""
    if "import" not in text:
        return
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return
    todo: List[ast.AST] = [tree]
    while todo:
        node = todo.pop()
        if isinstance(node, ast.Import):
            for name in node.names:
                yield PythonImport(name.name, 0, node.lineno, ())
        elif isinstance(node, ast.ImportFrom):
            yield PythonImport(node.module or "", node.level, node.lineno, tuple(name.name for name in node.names))
        elif isinstance(node, ast.Try) and _forgives_import_errors(node):
            todo += node.orelse + node.finalbody
        elif isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test):
            todo += node.orelse
        elif isinstance(node, (ast.stmt, ast.Module, ast.excepthandler)):
            todo += ast.iter_child_nodes(node)


def _forgives_import_errors(node: ast.Try) -> bool:
    for handler in node.handlers:
        caught = ast.dump(handler.type) if handler.type else "'Exception'"
        if re.search(r"'(?:ImportError|ModuleNotFoundError|Exception|BaseException)'", caught):
            return True
    return False


# -- C and C++ ------------------------------------------------------------------------------------

C_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]+"([^"\n]+)"', re.M)


@functools.lru_cache(maxsize=None)
def _by_name(repo: Repo) -> Tuple[FrozenSet[str], Dict[str, str]]:
    """All file names, and a path for each folded name: nobody tells us the include paths."""
    return (
        frozenset(posixpath.basename(path) for path in repo.modes),
        {fold(posixpath.basename(path)): path for path in repo.modes},
    )


def c_include(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    names, by_name = _by_name(repo)
    for match in C_INCLUDE.finditer(text):
        spec = posixpath.normpath(match[1].replace("\\", "/"))
        if posixpath.basename(spec) in names:
            continue  # somewhere there is a file with exactly this name: assume it is found
        candidates = [posixpath.join(root, spec) for root in (*parents(path), "include", "src")]
        twin = by_name.get(fold(posixpath.basename(spec)), "")
        if fold("/" + twin).endswith(fold("/" + spec)):
            candidates.append(twin[: len(twin) - len(spec)] + spec)
        yield match.start(1), match[1], candidates


# -- shell, build files and Docker ------------------------------------------------------------------

RUNS_SCRIPT = re.compile(
    r"""(?:\b(?:bash|sh|zsh|source|python[\d.]*|node|tsx|ts-node|ruby|perl|php|bun|deno[ \t]+run|pwsh)[ \t]+(?:--?\S+[ \t]+)*"""
    r"""|(?<![\w/.$@{}*-])(?=\./))["']?"""
    r"""((?:\.{0,2}/)?(?:[\w@.-]+/)*[\w@-][\w@.-]*\.(?:sh|bash|zsh|py|[mc]?js|[mc]?ts|rb|pl|php|ps1))(?![\w/*-])"""
)
WRITES_IT = re.compile(r"(?:>|\s-o|--out[\w-]*)[\s=]*[\"']?$|\b(?:rm|rimraf|del|touch|echo|cp|mv)\s[^;&|\n]*$")


def commands(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    """Scripts that are started by other scripts, a Makefile, a CI job, package.json or a README."""
    here = posixpath.dirname(path)
    for shell in shell_code(repo).get(path, ()):
        folders = {NPM: (here,), MAKE: (here,), CI: ("",)}.get(shell.kind, (here, ""))
        for match in RUNS_SCRIPT.finditer(shell.code):
            line_start = shell.code.rfind("\n", 0, match.start(1)) + 1
            if not WRITES_IT.search(shell.code, max(line_start, match.start(1) - 300), match.start(1)):
                yield shell.position(match.start(1)), match[1], [posixpath.join(folder, match[1]) for folder in folders]


SHELL_SOURCE = re.compile(r"""^[ \t]*(?:source|\.)[ \t]+["']?((?:\.{1,2}/)?[\w./-]+)["']?[ \t]*(?:$|[;#&])""", re.M)


def shell_source(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    for shell in shell_code(repo).get(path, ()):
        for match in SHELL_SOURCE.finditer(shell.code):
            spec = match[1]
            guarded = re.search(r"-[efrs]\s+[\"']?" + re.escape(spec), shell.code)
            if not guarded and not posixpath.basename(spec).startswith(".env"):
                yield shell.position(match.start(1)), spec, [posixpath.join(root, spec) for root in (posixpath.dirname(path), "")]


def docker_copy(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    flat = re.sub(r"\\\r?\n", lambda m: " " * len(m[0]), text)
    contexts = parents(path)
    for match in re.finditer(r"^[ \t]*(?:COPY|ADD)[ \t]+(.+)$", flat, re.M | re.I):
        arguments = match[1]
        if "--from" in arguments:
            continue
        words = re.findall(r'[^\s"\[\],]+', re.sub(r"--\S+", " ", arguments))
        for source in words[:-1]:
            source = source.lstrip("/")
            position = match.start(1) + arguments.find(source)
            if re.search(r"[*?\[]", source):
                patterns = [posixpath.normpath(posixpath.join(c, source)) for c in contexts]
                if any(fnmatch.filter(repo.modes, pattern) for pattern in patterns):
                    continue
                here = [p for pattern in patterns for p in fnmatch.filter(repo.only_here(), pattern)]
                yield position, source, here[:1]
            else:
                yield position, source, [posixpath.join(c, source) for c in contexts]


COMPOSE_FILE = re.compile(
    r"""^[ \t]*(?:env_file:[ \t]*|-[ \t]+)["']?(\.{0,2}/?[\w./-]*\.env[\w.-]*|\.{1,2}/[^:"'\s$]+(?=:/))["']?""", re.M
)


def compose_file(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    """env_file entries and single files that are mounted into a container."""
    folder = posixpath.dirname(path)
    for match in COMPOSE_FILE.finditer(text):
        target = posixpath.normpath(posixpath.join(folder, match[1]))
        name = posixpath.basename(target)
        if name.startswith(".env") and any(
            p.startswith(posixpath.join(posixpath.dirname(target), ".env")) for p in repo.modes
        ):
            continue  # there is a template next to it, so a stranger knows what to do
        if (repo.root / target).is_file():
            yield match.start(1), match[1], [target]


# -- data and configuration that is opened while the program runs -------------------------------------

DATA_FILE = re.compile(
    r"""\([ \t]*(?:[\w.]+\([ \t]*)?(?:__dirname[ \t]*[,+][ \t]*)?[rbf]?(["'])([^"'\n{}$]{3,200}\.(?:json|ya?ml|toml|ini|cfg|"""
    r"""conf|pem|key|crt|cer|p12|properties|csv|tsv|xlsx?|parquet|pkl|onnx|pth?|h5))\1"""
    r"""(?!\s*,\s*["'][wax]|\s*\)\s*\.\s*(?:write|touch|unlink|mkdir))"""
)
READS = re.compile(r"(?:[oO]pen|[rR]ead|[lL]oad|Path|include_str!|include_bytes!|[cC]redentials?)\w*\s*$")


def opened_file(repo: Repo, path: str, text: str) -> Iterator[Reference]:
    for match in DATA_FILE.finditer(text):
        spec = match[2]
        if READS.search(text, max(0, match.start() - 40), match.start()):
            roots = ("", posixpath.dirname(path))
            yield match.start(2), spec, [posixpath.join(root, spec.lstrip("/")) for root in roots]


# -- putting it together ------------------------------------------------------------------------------

SHELL_FILES = tuple(pattern for _, patterns, _ in SOURCES for pattern in patterns)
LANGUAGES = (
    Language(JS, javascript, SLASHES, "imports", "Module not found: Can't resolve '{spec}'"),
    Language(("*.py",), python, HASHES, "imports", "ModuleNotFoundError: No module named '{spec}'"),
    Language(PAGES, web_page, SLASHES, "links to", "404 Not Found: {spec}"),
    Language(("*.css", "*.scss", "*.sass", "*.less", "*.vue"), stylesheet, SLASHES, "links to", "404 Not Found: {spec}"),
    Language(C_FAMILY, c_include, SLASHES, "includes", "fatal error: {spec}: No such file or directory"),
    Language(SOURCES[0][1], shell_source, HASHES, "sources", "{spec}: No such file or directory"),
    Language((*SHELL_FILES, "package.json"), commands, HASHES, "runs", "{spec}: No such file or directory"),
    Language(DOCKERFILES, docker_copy, HASHES, "copies", 'failed to solve: "/{spec}": not found'),
    Language(("docker-compose*.y*ml", "compose*.y*ml"), compose_file, HASHES, "needs", "{spec}: no such file or directory"),
    Language(("*.md", "*.mdx", "*.markdown"), document, MARKUP, "links to", "404 on GitHub: {spec}", RISKY),
    Language(CODE, opened_file, SLASHES_OR_HASHES, "opens", "No such file or directory: {spec}", RISKY),
)  # fmt: skip


@functools.lru_cache(maxsize=None)
def _problems(repo: Repo) -> List[Problem]:
    """Every reference that goes wrong elsewhere, at most once per file it points at."""
    found: Dict[Tuple[str, str], Problem] = {}
    for language in LANGUAGES:
        for path in repo.named(*language.files):
            text = repo.text(path)
            for position, spec, candidates in language.find(repo, path, text):
                problem = _judge(repo, language, path, text, position, spec, candidates)
                if problem:
                    found.setdefault((problem.kind, problem.actual), problem)
    return list(found.values())


def _judge(
    repo: Repo, language: Language, path: str, text: str, position: int, spec: str, candidates: Iterable[str]
) -> Optional[Problem]:
    located = repo.locate(candidates)
    if not located or located.kind == "tracked":
        return None
    if located.kind == "case" and located.first in _stems(repo):
        return None  # a file with exactly this name and an extension we do not know
    if located.kind == "disk" and _is_generated(repo, located.path):
        return None
    line = text[text.rfind("\n", 0, position) + 1 : position]
    if language.comment.match(line) or _is_optional(text, position):
        return None
    return Problem(located.kind, language, path, line_at(text, position), spec, located.wanted, located.path)


@functools.lru_cache(maxsize=None)
def _stems(repo: Repo) -> FrozenSet[str]:
    return frozenset(
        posixpath.join(posixpath.dirname(path), posixpath.basename(path).split(".")[0]) for path in repo.modes
    )


def _is_generated(repo: Repo, path: str) -> bool:
    if not BUILD_OUTPUT.isdisjoint(path.split("/")[:-1]) or GENERATED_NAME.search(path):
        return True
    rule = repo.ignore_rule(path)
    if rule:
        pattern = re.sub(r"/\*+$", "", rule[1]).strip("/")
        for folder in parents(path)[:-1]:
            name = posixpath.basename(folder)
            if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(folder, pattern):
                return not PERSONAL_FOLDER.search(name)
    return bool(re.search(r"generated|do not edit", repo.text(path)[:600], re.I))


def _is_optional(text: str, position: int) -> bool:
    """True inside `try { ... }` or right after a check whether the file exists."""
    before = text[max(0, position - 400) : position]
    if re.search(r"exists(?:Sync)?\s*\(|is_?file\s*\(|FileNotFoundError|ENOENT", before + text[position : position + 200], re.I):
        return True
    start = before.rfind("try")
    opened = before.find("{", start) if start >= 0 else -1
    return opened >= 0 and before.count("{", opened) > before.count("}", opened)


@check("case-mismatch", "A file is mentioned with different upper/lower case than git has")
def case_mismatch(repo: Repo) -> Iterator[Finding]:
    for problem in _problems(repo):
        if problem.kind != "case":
            continue
        wanted, actual = problem.wanted.split("/"), problem.actual.split("/")
        depth = next((i for i, (w, a) in enumerate(zip(wanted, actual)) if w != a), len(actual) - 1)
        theirs, yours = "/".join(actual[: depth + 1]), "/".join(wanted[: depth + 1])
        if not repo.on_disk(yours):
            fix = f"spell it the way git does: {problem.actual}"
        elif depth == len(actual) - 1:
            fix = f"git mv -f {quoted(theirs)} {quoted(yours)}"
        else:
            fix = f"git mv {quoted(theirs)} womp-tmp && git mv womp-tmp {quoted(yours)}"
        yield Finding(
            problem.language.severity,
            problem.file,
            problem.line,
            f'{problem.language.verb} "{problem.spec}", but git has "{actual[depth]}"',
            f"{problem.language.error.format(spec=problem.spec)}  (on Linux)",
            fix,
        )


@check("ghost-file", "Code needs a file that exists on your disk but not in git")
def ghost_file(repo: Repo) -> Iterator[Finding]:
    for problem in _problems(repo):
        if problem.kind != "disk":
            continue
        rule = repo.ignore_rule(problem.actual)
        if rule:
            reason = f"which git ignores ({rule[0]})"
            fix = f"commit {problem.actual}, or commit a template and mention it in the README"
        else:
            reason = "which was never added to git"
            fix = f"git add {quoted(problem.actual)}"
        yield Finding(
            problem.language.severity,
            problem.file,
            problem.line,
            f'{problem.language.verb} "{problem.spec}", {reason}',
            problem.language.error.format(spec=problem.spec),
            fix,
        )


def quoted(path: str) -> str:
    return path if re.fullmatch(r"[\w@%+=:,./-]+", path) else '"' + path.replace('"', '\\"') + '"'
