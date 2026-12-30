"""Dependencies that resolve here because of what is on this disk, not because of what is in git."""

from __future__ import annotations

import functools
import importlib.metadata
import os
import posixpath
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterator, List, NamedTuple, Optional, Set, Tuple

from womp.checks.references import JS, js_imports, python_imports
from womp.findings import Finding, breaks, check, each, listing, risky
from womp.repo import Repo, line_at, parents
from womp.shell import NPM, all_shell_code

REQUIREMENTS = ("requirements*.txt", "requirements/*.txt", "*requirements.txt")
NPM_LOCKS = ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb")
SECTIONS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
LOCAL_SPEC = re.compile(r"(?:file|link|portal|workspace|catalog):|\.{0,2}/|~/")


class Package(NamedTuple):
    path: str
    folder: str
    data: Dict[str, Any]

    def dependencies(self, *sections: str) -> Dict[str, str]:
        found: Dict[str, str] = {}
        for section in sections or SECTIONS:
            names = self.data.get(section)
            if isinstance(names, dict):
                found.update((name, str(spec)) for name, spec in names.items())
        return found


@functools.lru_cache(maxsize=None)
def packages(repo: Repo) -> List[Package]:
    return [Package(path, posixpath.dirname(path), repo.json(path)) for path in repo.named("package.json")]


def _above(repo: Repo, folder: str) -> List[Package]:
    """The package.json files that apply to a folder, nearest first."""
    by_folder = _by_folder(repo)
    return [by_folder[parent] for parent in (folder, *parents(folder)) if parent in by_folder]


@functools.lru_cache(maxsize=None)
def _by_folder(repo: Repo) -> Dict[str, Package]:
    return {package.folder: package for package in packages(repo)}


@functools.lru_cache(maxsize=None)
def _locked(repo: Repo, lock: str) -> FrozenSet[str]:
    """The names of all npm packages in a lockfile."""
    name = posixpath.basename(lock)
    if name in ("package-lock.json", "npm-shrinkwrap.json"):
        data = repo.json(lock)
        listed = data.get("packages") or data.get("dependencies") or {}
        return frozenset(key.rpartition("node_modules/")[2] for key in listed)
    text = repo.text(lock, limit=60_000_000)
    if name == "yarn.lock":
        return frozenset(re.findall(r'^"?((?:@[^/\s"]+/)?[^@\s"/]+)@', text, re.M))
    return frozenset(re.findall(r"""^[ \t]+["']?/?((?:@[^/\s'"]+/)?[^@/\s'":]+)(?:[@/][^\n]*?)?["']?:""", text, re.M))


def _locks(repo: Repo, folder: str) -> List[str]:
    """Readable lockfiles in this folder and above it."""
    folders = [package.folder for package in _above(repo, folder)]
    names = [name for name in NPM_LOCKS if name != "bun.lockb"]
    return [path for f in folders for name in names for path in [posixpath.join(f, name)] if path in repo.modes]


# -- paths that lead out of the repository ----------------------------------------------------------

LEADS_OUT = (
    (
        ("Cargo.toml", "pyproject.toml", "Gemfile", "pubspec.yaml"),
        re.compile(r"""\bpath["']?\s*(?:=>|[:=])\s*["']?((?:\.\.|~|[A-Za-z]:)[\\/][^"'\s,}]*|/(?:Users|home)/[^"'\s,}]*)"""),
    ),
    (("go.mod",), re.compile(r"=>\s*((?:\.\.?)?/\S+|[A-Za-z]:\\\S+)")),
    (("go.work",), re.compile(r"^[ \t]*(?:use[ \t]+)?(\.\./\S+|/[^/\s]\S*)", re.M)),
    # file:///${PROJECT_ROOT}/lib is fine: pip and PDM fill in the variable
    (REQUIREMENTS, re.compile(r"^[ \t]*(?:-e[ \t]*|--editable[ =]|-r[ \t]*)?((?:\.\./|/|file://(?!/?\$)|[A-Za-z]:\\)\S*)", re.M)),
    (REQUIREMENTS, re.compile(r"^[ \t]*[\w.\[\],-]+[ \t]*@[ \t]*(file://(?!/?\$)\S+)", re.M)),
    (("pyproject.toml",), re.compile(r"""^[^#\n]*["'][\w.\[\],-]+[ \t]*@[ \t]*(file://(?!/?\$)[^"'\s]+)""", re.M)),
    (("*.csproj", "*.fsproj", "*.vcxproj"), re.compile(r"""(?:Include="|<HintPath>)((?:\.\.\\|[A-Za-z]:\\)[^"<]+)""")),
    (("composer.json",), re.compile(r'"url"\s*:\s*"(\.\./[^"]+)"')),
    (("tsconfig*.json",), re.compile(r'"extends"\s*:\s*"(\.\./[^"]+)"')),
    (
        ("docker-compose*.y*ml", "compose*.y*ml"),
        re.compile(r"""^[ \t]*(?:context|build):[ \t]*["']?(\.\./[^\s"'#]*)""", re.M),
    ),
)


@check("outside-repo", "A dependency that is a folder next to the repository on your disk")
def outside_repo(repo: Repo) -> Iterator[Finding]:
    for package in packages(repo):
        for name, spec in package.dependencies().items():
            match = re.match(r"(?:file|link|portal):(.+)", spec)
            if match and _leads_out(package.path, match[1]):
                yield breaks(
                    package.path,
                    line_at(repo.text(package.path), max(repo.text(package.path).find(f'"{name}"'), 0)),
                    f'"{name}" is installed from {match[1]}, outside of the repository',
                    f"npm error ENOENT: no such file or directory, open '{match[1]}/package.json'",
                    "publish the package, use its git URL, or move it into this repository",
                )
    for files, pattern in LEADS_OUT:
        for path in repo.named(*files):
            text = repo.text(path)
            matches = [
                match
                for match in pattern.finditer(text)
                if _leads_out(path, match[1]) and "exist" not in text[match.end() : text.find("\n", match.end())]
            ]
            if not matches:
                continue
            first = matches[0][1]
            more = f" (and {len(matches) - 1} more like it)" if len(matches) > 1 else ""
            from_conda = "requirements" in path and first.startswith("file://")
            yield breaks(
                path,
                line_at(text, matches[0].start(1)),
                f"needs {first}{more}, which exists only on your disk",
                f"No such file or directory: {first}",
                f"python -m pip list --format=freeze > {path}"
                if from_conda
                else "publish it, use a git URL, or move it into this repository",
            )


def _leads_out(file: str, target: str) -> bool:
    target = target.replace("\\", "/")
    if re.match(r"/|~|file:|[A-Za-z]:", target):
        return True
    return posixpath.normpath(posixpath.join(posixpath.dirname(file), target)).startswith("..")


@check("ssh-dependency", "Something is downloaded with your personal SSH key")
def ssh_dependency(repo: Repo) -> Iterator[Finding]:
    pattern = re.compile(r"""git\+ssh://[^\s"'#]+|ssh://git@[^\s"'#]+|(?<=["'=\s])git@[\w.-]+:[^\s"'#]+""")
    for path in repo.named(".gitmodules", "package.json", *REQUIREMENTS, "pyproject.toml", "Cargo.toml", "Gemfile"):
        text = repo.text(path)
        if path.endswith("package.json"):
            specs = Package(path, "", repo.json(path)).dependencies().values()
            address = next((spec for spec in specs if pattern.match(" " + spec, 1)), "")
        else:
            match = pattern.search(text)
            address = match[0] if match else ""
        if address:
            yield risky(
                path,
                line_at(text, max(text.find(address), 0)),
                f"downloads {address} over SSH",
                "git@github.com: Permission denied (publickey)",
                "use the https:// address, so that people and CI do not need your key",
            )


# -- installed here, listed nowhere -------------------------------------------------------------------

NODE_BUILTINS = frozenset(
    "assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns "
    "domain events fs http http2 https inspector module net os path perf_hooks process punycode querystring "
    "readline repl stream string_decoder sys test timers tls trace_events tty url util v8 vm wasi "
    "worker_threads zlib".split()
)


@check("unlisted-dependency", "A package is imported and installed here, but not written down")
def unlisted_dependency(repo: Repo) -> Iterator[Finding]:
    yield from each(_unlisted_npm(repo), key=lambda finding: finding.what)
    yield from _unlisted_python(repo)


def _unlisted_npm(repo: Repo) -> Iterator[Finding]:
    known: Dict[str, Tuple[Set[str], List[str]]] = {}
    for path in repo.named(*JS):
        folder = posixpath.dirname(path)
        if folder not in known:
            above = _above(repo, folder)
            listed = {name for p in above for name in (*p.dependencies(), str(p.data.get("name")))}
            known[folder] = listed, [p.folder for p in above if repo.on_disk(posixpath.join(p.folder, "node_modules"))]
        listed, folders = known[folder]
        for position, spec in js_imports(repo, path) if folders else ():
            name = _npm_name(spec)
            if not name or name in listed:
                continue
            home = next((f for f in folders if repo.on_disk(posixpath.join(f, "node_modules", name))), None)
            if home is None or repo.tracked(posixpath.join(home, "node_modules", name)):
                continue
            if not _is_extraneous(repo, home, name):
                continue
            yield breaks(
                path,
                line_at(repo.text(path), position),
                f'imports "{name}", which is in your node_modules but not in package.json',
                f"Cannot find module '{name}'",
                f"npm install {name}",
            )


def _npm_name(spec: str) -> Optional[str]:
    match = re.match(r"(@[a-z\d~-][\w.~-]*/[a-z\d~-][\w.~-]*|[a-z\d~-][\w.~-]*)(?:/|$)", spec)
    return match[1] if match and match[1] not in NODE_BUILTINS else None


def _is_extraneous(repo: Repo, folder: str, name: str) -> bool:
    """True if installing from what is in git would not bring this package."""
    installed = repo.json(posixpath.join(folder, "node_modules/.package-lock.json")).get("packages") or {}
    if installed.get(f"node_modules/{name}", {}).get("extraneous"):
        return True
    locks = _locks(repo, folder)
    return bool(locks) and not any(name in _locked(repo, lock) for lock in locks)


class Distribution(NamedTuple):
    name: str
    needs: Tuple[str, ...]


def _unlisted_python(repo: Repo) -> Iterator[Finding]:
    site = _site_packages(repo)
    if not site:
        return
    provided: Dict[str, List[Distribution]] = {}
    installed: Dict[str, Distribution] = {}
    for found in importlib.metadata.distributions(path=[str(site)]):
        name = found.metadata["Name"]
        if name:
            needs = tuple(_canonical(re.split(r"[^\w.-]", need, maxsplit=1)[0]) for need in found.requires or ())
            distribution = Distribution(name, needs)
            installed[_canonical(name)] = distribution
            for module in _modules(found):
                provided.setdefault(module, []).append(distribution)

    manifests = repo.named(
        *REQUIREMENTS, "*.in", "constraints*.txt", "pyproject.toml", "setup.py", "setup.cfg", "tox.ini", "Pipfile*",
        "*.lock", "environment*.y*ml", "meta.yaml",
    )  # fmt: skip
    written = _canonical("\n".join(repo.text(path, limit=20_000_000) for path in manifests))
    listed = {name for name in installed if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", written)}
    todo = list(listed)
    while todo:  # whatever a listed package needs is installed for everybody
        for need in installed.get(todo.pop(), Distribution("", ())).needs:
            if need not in listed:
                listed.add(need)
                todo.append(need)

    own = {posixpath.basename(folder) for folder in repo.folders}
    own |= {posixpath.basename(path)[:-3] for path in repo.named("*.py")}
    unlisted = {
        module: sources[0].name
        for module, sources in provided.items()
        if module not in own and not any(_canonical(source.name) in listed for source in sources)
    }
    missing: Dict[str, Tuple[str, int, str]] = {}
    mentions = re.compile(rf"\bimport\s+.*?\b(?:{'|'.join(map(re.escape, unlisted))})\b|\bfrom\s+(?:{'|'.join(map(re.escape, unlisted))})\b")
    for path in repo.named("*.py") if unlisted else ():
        for module, level, line, _ in python_imports(repo.text(path)) if mentions.search(repo.text(path)) else ():
            top = module.split(".")[0]
            if not level and top in unlisted:
                missing.setdefault(unlisted[top], (path, line, top))
    if missing:
        path, line, top = next(iter(missing.values()))
        target = next((m for m in manifests if not re.search(r"\.lock$|constraints", m)), "requirements.txt")
        yield breaks(
            path,
            line,
            f"imports {listing(top for _, _, top in missing.values())}: installed in {_short(repo, site)}, listed nowhere",
            f"ModuleNotFoundError: No module named '{top}'",
            f"add to {target}: {' '.join(sorted(missing))}",
        )


def _canonical(text: str) -> str:
    return re.sub(r"[-_.]+", "-", text).lower()


def _short(repo: Repo, site: Path) -> str:
    try:
        return site.relative_to(repo.root).parts[0]
    except ValueError:
        return "your virtual environment"


def _site_packages(repo: Repo) -> Optional[Path]:
    """The virtual environment of this project, not the one womp itself may be running in."""
    places = [repo.root / name for name in (".venv", "venv", "env", ".env", "virtualenv")]
    active = os.environ.get("VIRTUAL_ENV")
    if active and Path(active) != Path(sys.prefix):
        places.append(Path(active))
    for place in places:
        if (place / "pyvenv.cfg").is_file():
            for site in (*sorted(place.glob("lib/python*/site-packages")), place / "Lib" / "site-packages"):
                if site.is_dir():
                    return site
    return None


def _modules(distribution: importlib.metadata.Distribution) -> Set[str]:
    names = set((distribution.read_text("top_level.txt") or "").split())
    if not names:
        for file in distribution.files or ():
            if file.suffix in (".py", ".so", ".pyd") and ".." not in file.parts:
                names.add(file.parts[0].split(".")[0])
    return names


@check("npm-link", "node_modules has a link to a folder outside of the repository (npm link)")
def npm_link(repo: Repo) -> Iterator[Finding]:
    root = os.path.realpath(repo.root) + os.sep
    for package in packages(repo):
        modules = repo.root / package.folder / "node_modules"
        if not (os.path.realpath(modules) + os.sep).startswith(root):
            continue  # all of node_modules is somewhere else
        for entry in (entry for pattern in ("*", "@*/*") for entry in sorted(modules.glob(pattern))):
            target = os.path.realpath(entry)  # follows the junctions of Windows, too
            # pnpm can keep all packages in one place: .../links/react/19.0.0/<hash>/node_modules/react
            if not target.startswith(root) and "node_modules" not in Path(target).parts and os.path.isdir(target):
                name = entry.relative_to(modules).as_posix()
                yield risky(
                    package.path,
                    0,
                    f'"{name}" is linked to {target} in your node_modules',
                    f"the published {name}, without the changes in your copy",
                    f"npm unlink --no-save {name} && npm install",
                )


# -- tools that are installed globally ----------------------------------------------------------------

#: Commands that people often install with `npm install -g`, and the packages that provide them.
TOOLS = {
    tool: tuple(providers.split())
    for tool, providers in {
        "tsc": "typescript", "eslint": "eslint", "prettier": "prettier", "jest": "jest", "vitest": "vitest",
        "mocha": "mocha", "vite": "vite", "next": "next", "nuxt": "nuxt nuxi", "webpack": "webpack webpack-cli",
        "rollup": "rollup", "esbuild": "esbuild", "parcel": "parcel parcel-bundler", "tsx": "tsx", "tsup": "tsup",
        "ts-node": "ts-node", "nodemon": "nodemon", "rimraf": "rimraf", "cross-env": "cross-env", "shx": "shx",
        "concurrently": "concurrently", "npm-run-all": "npm-run-all npm-run-all2", "run-s": "npm-run-all npm-run-all2",
        "run-p": "npm-run-all npm-run-all2", "turbo": "turbo", "nx": "nx", "lerna": "lerna", "gulp": "gulp gulp-cli",
        "grunt": "grunt grunt-cli", "ng": "@angular/cli", "nest": "@nestjs/cli", "vue-cli-service": "@vue/cli-service",
        "react-scripts": "react-scripts", "expo": "expo expo-cli", "prisma": "prisma", "drizzle-kit": "drizzle-kit",
        "knex": "knex", "sequelize": "sequelize-cli", "sass": "sass", "stylelint": "stylelint",
        "tailwindcss": "tailwindcss @tailwindcss/cli", "postcss": "postcss-cli", "babel": "@babel/cli babel-cli",
        "playwright": "playwright @playwright/test", "cypress": "cypress", "nyc": "nyc", "c8": "c8",
        "http-server": "http-server", "serve": "serve", "live-server": "live-server", "json-server": "json-server",
        "pm2": "pm2", "firebase": "firebase-tools", "wrangler": "wrangler", "vercel": "vercel", "netlify": "netlify-cli",
        "serverless": "serverless", "husky": "husky", "lint-staged": "lint-staged", "changeset": "@changesets/cli",
        "typedoc": "typedoc", "storybook": "storybook", "biome": "@biomejs/biome", "xo": "xo", "standard": "standard",
        "dotenv": "dotenv-cli", "electron": "electron", "electron-builder": "electron-builder", "tauri": "@tauri-apps/cli",
    }.items()
}  # fmt: skip


#: Scripts that everybody runs, unlike "deploy" or "release".
FOR_EVERYBODY = re.compile(
    r"(?:pre|post)?(?:install|prepare|start|dev|develop|serve|build|test|lint|check|type-?check|format|compile|watch)(?::|$)"
)


@check("global-tool", "An npm script uses a tool that only a global install provides")
def global_tool(repo: Repo) -> Iterator[Finding]:
    own = {str(package.data.get("name")) for package in packages(repo)}
    for package in packages(repo):
        if isinstance(package.data.get("bin"), dict):
            own.update(package.data["bin"])
    reported = set()
    for shell in all_shell_code(repo, NPM):
        folder = posixpath.dirname(shell.file)
        for part in re.split(r"&&|\|\||[;|&]", shell.code):
            words = [word for word in part.split() if not re.match(r"\w+=", word)]
            tool = words[0] if words else ""
            providers = TOOLS.get(tool, ())
            if not providers or tool in own or not own.isdisjoint(providers) or (folder, tool) in reported:
                continue
            if _is_installed(repo, folder, tool, providers):
                continue
            reported.add((folder, tool))
            yield (breaks if FOR_EVERYBODY.match(shell.name) else risky)(
                shell.file,
                line_at(repo.text(shell.file), shell.position(0)),
                f'script "{shell.name}" needs {tool}, but {providers[0]} is not in the dependencies',
                f"sh: {tool}: command not found",
                f"npm install --save-dev {providers[0]}",
            )


def _is_installed(repo: Repo, folder: str, tool: str, providers: Tuple[str, ...]) -> bool:
    """True if a stranger gets this tool from `npm install`, or if there is no proof that they do not."""
    above = _above(repo, folder)
    if any(not package.dependencies().keys().isdisjoint(providers) for package in above):
        return True
    locks = _locks(repo, folder)
    if locks:
        return any(not _locked(repo, lock).isdisjoint(providers) for lock in locks)
    modules = [posixpath.join(package.folder, "node_modules") for package in above]
    installed = [folder for folder in modules if repo.on_disk(folder)]
    if installed:
        return any(repo.on_disk(posixpath.join(folder, ".bin", tool)) for folder in installed)
    return not shutil.which(tool)


# -- dependencies that exist for one operating system only ---------------------------------------------

SYSTEMS = {  # name -> how npm packages with native code call it
    "Linux": re.compile(r"linux-x64"),
    "macOS": re.compile(r"darwin-arm64"),
    "Windows": re.compile(r"win32-x64"),
}
NATIVE_NPM = re.compile(r"[-/](?:darwin|linux|win32|windows)-(?:x64|arm64|ia32|x86_64|aarch64)\b|^fsevents$")
UBUNTU_ONLY = "python-apt ubuntu-advantage-tools ubuntu-drivers-common ufw cloud-init command-not-found distro-info "
UBUNTU_ONLY += "python-debian ssh-import-id systemd-python unattended-upgrades dbus-python"
PIP_ONE_OS = {
    **dict.fromkeys("pywin32 pypiwin32 pywinpty windows-curses win32-setctime winshell".split(), "Windows"),
    **dict.fromkeys("pyobjc pyobjc-core pyobjc-framework-cocoa rumps".split(), "macOS"),
    **dict.fromkeys(UBUNTU_ONLY.split(), "Ubuntu"),
    "pkg-resources": "old Debian and Ubuntu systems",
}


@check("one-os-lockfile", "Dependencies were locked on one operating system and fail on others")
def one_os_lockfile(repo: Repo) -> Iterator[Finding]:
    for path in repo.named("package-lock.json", "npm-shrinkwrap.json"):
        yield from _one_os_npm_lock(repo, path)
    for package in packages(repo):
        found = {name: NATIVE_NPM.search(name) for name in package.dependencies("dependencies", "devDependencies")}
        native = [name for name, match in found.items() if match]
        systems = {match[0].replace("windows", "win32")[:6] for match in found.values() if match}
        if len(systems) == 1 and not package.data.get("os"):  # with more, somebody wants to have all of them
            text = repo.text(package.path)
            yield breaks(
                package.path,
                line_at(text, max(text.find(f'"{native[0]}"'), 0)),
                f"{listing(native)} is a required dependency, but it exists for one system only",
                f"npm error code EBADPLATFORM: Unsupported platform for {native[0]}",
                f"npm install --save-optional {' '.join(native)}",
            )
    for path in repo.named(*REQUIREMENTS):
        yield from _one_os_requirements(repo, path)
    for path in repo.named("Gemfile.lock"):
        platforms = re.search(r"^PLATFORMS\n((?:  .+\n?)+)", repo.text(path), re.M)
        if platforms and not re.search(r"ruby|linux", platforms[1]):
            yield breaks(
                path,
                line_at(repo.text(path), platforms.start()),
                f"is locked for {listing(platforms[1].split())} only",
                "Your bundle only supports platforms ... but your local platform is x86_64-linux",
                "bundle lock --add-platform x86_64-linux",
            )
    for path in repo.named("environment*.y*ml"):
        builds = re.search(r"^[ \t]*-[ \t]*[\w.-]+=[\w.]+=\w+[ \t\r]*$", repo.text(path), re.M)
        if builds:
            yield breaks(
                path,
                line_at(repo.text(path), builds.start() + 1),
                "pins conda build numbers, which are different on every operating system",
                "ResolvePackageNotFound / PackagesNotFoundError",
                f"conda env export --from-history > {path}",
            )


def _one_os_npm_lock(repo: Repo, path: str) -> Iterator[Finding]:
    """npm sometimes drops the native packages of all other systems (github.com/npm/cli/issues/4828)."""
    locked = _locked(repo, path)
    for key, entry in (repo.json(path).get("packages") or {}).items():
        optional = entry.get("optionalDependencies") if isinstance(entry, dict) else None
        natives = [name for name in optional or () if NATIVE_NPM.search(name)]
        present = [name for name in natives if name in locked]
        if not present:
            continue
        missing = [
            (system, names[0])
            for system, pattern in SYSTEMS.items()
            for names in [[name for name in natives if pattern.search(name)]]
            if names and locked.isdisjoint(names)
        ]
        if missing:
            tool = key.rpartition("node_modules/")[2] or str(repo.json(path).get("name"))
            yield breaks(
                path,
                0,
                f"has {tool} for {listing((n.rsplit('/')[-1] for n in present), 2)} only, not for {listing(s for s, _ in missing)}",
                f"Error: Cannot find module {missing[0][1]}  (npm ci on {missing[0][0]})",
                f"rm -rf node_modules {posixpath.basename(path)} && npm install   # npm bug 4828",
            )
            return


def _one_os_requirements(repo: Repo, path: str) -> Iterator[Finding]:
    text = repo.text(path)
    for match in re.finditer(r"^[ \t]*([\w.-]+)[^\n;#]*(;?)", text, re.M):
        system = PIP_ONE_OS.get(_canonical(match[1]))
        if system and not match[2]:
            yield breaks(
                path,
                line_at(text, match.start(1)),
                f"{match[0].strip()} can only be installed on {system}",
                f"ERROR: No matching distribution found for {match[0].strip()}",
                f'{match[1]} ... ; sys_platform == "win32"' if system == "Windows" else "delete this line, pip freeze added it",
            )
            break
    local = re.search(r"^[ \t]*([\w.-]+==[\w.]+\+[\w.]+)", text, re.M)
    if local and not re.search(r"^[ \t]*(?:--extra-index-url|--index-url|-i|--find-links|-f)\b", text, re.M):
        yield breaks(
            path,
            line_at(text, local.start(1)),
            f"{local[1]} is a special build that is not on PyPI",
            f"ERROR: No matching distribution found for {local[1]}",
            "remove the part after +, or add the --extra-index-url you installed it from",
        )


# -- lockfiles ----------------------------------------------------------------------------------------

OUT_OF_SYNC = {
    "package-lock.json": ("npm ci can only install packages when your package.json and package-lock.json are in sync", "npm install"),
    "npm-shrinkwrap.json": ("npm ci can only install packages when your package.json and lockfile are in sync", "npm install"),
    "yarn.lock": ("The lockfile needs to be updated, but yarn is not allowed to do that in CI", "yarn install"),
    "pnpm-lock.yaml": ("ERR_PNPM_OUTDATED_LOCKFILE: pnpm-lock.yaml is not up to date with package.json", "pnpm install"),
    "bun.lock": ("error: lockfile had changes, but lockfile is frozen", "bun install"),
}  # fmt: skip


@check("lockfile", "A lockfile that is out of sync, duplicated or not shared")
def lockfile(repo: Repo) -> Iterator[Finding]:
    for package in packages(repo):
        here = [name for name in NPM_LOCKS if posixpath.join(package.folder, name) in repo.modes]
        rivals = {name.split(".")[0].replace("npm-shrinkwrap", "package-lock") for name in here}
        if len(rivals) > 1:
            yield risky(
                posixpath.join(package.folder, here[1]),
                0,
                f"{listing(here)} are both in git",
                "different versions than you, depending on which package manager they use",
                "keep the one you use and delete the other",
            )
        for name in here[:1]:
            path = posixpath.join(package.folder, name)
            locked = _locked(repo, path)
            wanted = package.dependencies("dependencies", "devDependencies")
            missing = [n for n, spec in wanted.items() if n not in locked and not LOCAL_SPEC.match(spec)]
            if missing and locked:
                error, command = OUT_OF_SYNC[name]
                yield breaks(
                    path,
                    0,
                    f"does not know about {listing(missing)} from package.json",
                    error,
                    f"{command} && git add {path}",
                )
        if not here and package.data.get("private"):
            for name in NPM_LOCKS:
                path = posixpath.join(package.folder, name)
                rule = repo.ignore_rule(path) if repo.on_disk(path) else None
                if rule:
                    yield risky(
                        package.path,
                        0,
                        f"your {name} is ignored by git ({rule[0]})",
                        "newer versions of the dependencies than the ones you tested with",
                        f"remove that rule and git add {path}",
                    )


PRIVATE_HOST = re.compile(
    r"^(?:localhost|127\.|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)|\.(?:local|corp|internal|lan|intranet|test)$"
)
REGISTRY = re.compile(r"artifactory|nexus|jfrog|codeartifact|verdaccio|registry|^npm|^pypi|pkgs\.|packages?\.")
PUBLIC_REGISTRY = re.compile(
    r"(?:^|\.)(?:npmjs\.(?:org|com)|yarnpkg\.com|npmmirror\.com|jsr\.io|pypi\.org|pythonhosted\.org|pytorch\.org|"
    r"github\.com|githubusercontent\.com|gitlab\.com|bitbucket\.org)$"
)
CONFIGURES_REGISTRY = (
    ".npmrc", ".yarnrc", ".yarnrc.yml", "package.json", "pnpm-workspace.yaml", "bunfig.toml", "pyproject.toml", "Pipfile",
    "uv.toml", "poetry.toml", "pip.conf", "*.md",
)  # fmt: skip


@check("private-registry", "A lockfile downloads packages from a server that is only in your own settings")
def private_registry(repo: Repo) -> Iterator[Finding]:
    download = re.compile(r"""(?:resolved|tarball|registry|url)["']?\s*[:=]?\s*["']?https?://(?:[^/\s"'@]+@)?([\w.-]+)""")
    for path in repo.named(*NPM_LOCKS[:4], "bun.lock", "poetry.lock", "uv.lock"):
        text = repo.text(path, limit=60_000_000)
        hosts = {match[1].lower(): match.start(1) for match in reversed(list(download.finditer(text)))}
        for host, position in sorted(hosts.items(), key=lambda item: item[1]):
            is_private = PRIVATE_HOST.search(host)
            if PUBLIC_REGISTRY.search(host) or not (is_private or REGISTRY.search(host)):
                continue
            if any(host in repo.text(config) for config in repo.named(*CONFIGURES_REGISTRY)):
                continue
            yield (breaks if is_private else risky)(
                path,
                line_at(text, position),
                f"downloads packages from {host}, which nothing else in the repository mentions",
                f"getaddrinfo ENOTFOUND {host}" if is_private else f"401 Unauthorized, or a timeout, from {host}",
                "it comes from your personal settings: remove it there, then create the lockfile again",
            )
            break
