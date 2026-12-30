import json
import os
from unittest import mock

from tests.helpers import RepoTestCase
from womp.findings import RISKY


def package(**content):
    return json.dumps(content, indent=2)


def npm_lock(*names, **extra):
    packages = {"": {}, **{f"node_modules/{name}": {"version": "1.0.0"} for name in names}}
    for name, entry in extra.items():
        packages[f"node_modules/{name}"] = entry
    return json.dumps({"lockfileVersion": 3, "packages": packages})


class OutsideRepo(RepoTestCase):
    def test_every_ecosystem(self):
        cases = {
            "npm": {"package.json": package(dependencies={"react": "^19", "ui": "file:../ui"})},
            "cargo": {"Cargo.toml": '[dependencies]\ncore = { path = "../core" }\n'},
            "go": {"go.mod": "module x\nreplace github.com/a/b => ../b\n"},
            "go workspace": {"go.work": "go 1.22\n// comment\nuse (\n\t.\n\t../lib\n)\n"},
            "poetry": {"pyproject.toml": 'lib = {path = "/home/me/lib"}\n'},
            "pep 621": {"pyproject.toml": '[project]\ndependencies = [\n  "lib @ file:///home/me/lib",\n]\n'},
            "pip": {"requirements.txt": "flask\n-e ../lib\n"},
            "csharp": {"a.csproj": '<ProjectReference Include="..\\Lib\\Lib.csproj" />\n'},
            "bundler": {"Gemfile": 'gem "x", path: "../x"\n'},
            "compose": {"compose.yml": "services:\n  a:\n    build: ../api\n"},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create(files)
                self.assertNotIn("pip list", self.assertFinds("outside-repo", next(iter(files))).fix)

    def test_conda_leaves_file_urls_in_requirements(self):
        self.create({"requirements.txt": "numpy @ file:///croot/numpy_1/work\npandas @ file:///croot/pandas/work\n"})
        self.assertFinds("outside-repo", "and 1 more like it", "pip list --format=freeze")

    def test_paths_inside_of_the_repository(self):
        self.create(
            {
                "packages/a/package.json": package(dependencies={"b": "file:../b"}),
                "crates/a/Cargo.toml": 'b = { path = "../b" }\n',
                "Gemfile": 'gem "x", path: "../x" if File.exist?("../x")\n',
                "go.work": "go 1.22\n\n// see ../docs\nuse ./a\n",
                "requirements.txt": "a @ file:///${PWD}/a\n-e file:///${PWD}/b\n",
                "pyproject.toml": '[project]\ndependencies = ["c @ file:///${PROJECT_ROOT}/c"]  # not "c @ file:///home/me/c"\n',
            }
        )
        self.assertFindsNothing("outside-repo")


class SshDependency(RepoTestCase):
    def test_dependencies_over_ssh(self):
        cases = {
            "npm": {"package.json": package(dependencies={"b": "^1", "a": "git+ssh://git@github.com/me/a.git"})},
            "submodule": {".gitmodules": '[submodule "a"]\n\turl = git@github.com:me/a.git\n'},
            "pip": {"requirements.txt": "a @ git+ssh://git@github.com/me/a\n"},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create(files)
                self.assertFinds("ssh-dependency", "Permission denied (publickey)", severity=RISKY)

    def test_other_addresses(self):
        files = {"package.json": package(repository="git@github.com:me/a.git", scripts={"x": "git push git@github.com:me/a"})}
        self.create(files)
        self.assertFindsNothing("ssh-dependency")


class UnlistedNpm(RepoTestCase):
    def test_installed_but_not_listed(self):
        self.create(
            {"package.json": package(dependencies={"react": "1"}), "a.js": 'import _ from "lodash/get";\nimport "react";\n'},
            untracked={
                "node_modules/lodash/package.json": "{}",
                "node_modules/react/package.json": "{}",
                "node_modules/.package-lock.json": npm_lock("react", lodash={"version": "1.0.0", "extraneous": True}),
            },
        )
        self.assertFinds("unlisted-dependency", "a.js:1", 'imports "lodash"', "npm install lodash")

    def test_missing_in_the_lockfile(self):
        self.create(
            {"package.json": package(), "pnpm-lock.yaml": "packages:\n  /react@1.0.0:\n    x: 1\n", "a.js": 'require("axios")\n'},
            untracked={"node_modules/axios/package.json": "{}"},
        )
        self.assertFinds("unlisted-dependency", 'imports "axios"')

    def test_no_proof(self):
        names = ("react", "scheduler", "events", "zod")
        self.create(
            {
                "package.json": package(name="me", dependencies={"react": "1", "zod": "1"}),
                "package-lock.json": npm_lock("react", "scheduler"),
                "a.js": "".join(f'import "{name}";\n' for name in (*names, "node:path", "me", "gone")),
            },
            untracked={f"node_modules/{name}/package.json": "{}" for name in names},
        )
        self.assertFindsNothing("unlisted-dependency")

    def test_lockfiles_that_womp_cannot_read(self):
        for files in ({}, {"bun.lockb": b"\0\1"}):
            self.setUp()
            code = {"package.json": package(dependencies={"react": "1"}), "a.js": 'import "axios"\n'}
            self.create({**code, **files}, untracked={"node_modules/axios/package.json": "{}"})
            self.assertFindsNothing("unlisted-dependency")
            self.assertFindsNothing("lockfile")

    def test_node_modules_in_git(self):
        self.create(
            {"package.json": package(), "package-lock.json": npm_lock("x"), "a.js": 'import "axios"\n', "node_modules/axios/a.js": ""}
        )
        self.assertFindsNothing("unlisted-dependency")


class UnlistedPython(RepoTestCase):
    def install(self, name, *modules, needs=(), venv=".venv"):
        site = f"{venv}/lib/python3.12/site-packages"
        info = f"{site}/{name}-1.0.dist-info"
        requires = "".join(f"Requires-Dist: {need}\n" for need in needs)
        files = {f"{site}/{module}/__init__.py": "" for module in modules}
        files[f"{info}/METADATA"] = f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n{requires}\n"
        if needs:  # old packages list their modules, new ones only their files
            files[f"{info}/top_level.txt"] = "\n".join(modules)
        else:
            files[f"{info}/RECORD"] = "\n".join([*(f"{m}/__init__.py,," for m in modules), "../../../bin/flask.py,,", "docs/a.txt,,"])
        return files

    def test_installed_but_not_listed(self):
        self.create(
            {"requirements.txt": "flask\n", "app.py": "import flask\nimport yaml\nimport werkzeug\nimport os\n"},
            untracked={
                ".venv/pyvenv.cfg": "",
                **self.install("Flask", "flask", needs=["Werkzeug>=3"]),
                **self.install("Werkzeug", "werkzeug"),
                **self.install("PyYAML", "yaml"),
            },
        )
        self.assertFinds("unlisted-dependency", "app.py:2", "installed in .venv, listed nowhere", "add to requirements.txt: PyYAML")

    def test_where_to_add_it(self):
        cases = {
            "requirements.in": ("requirements.in", "requirements.txt"),
            "pyproject.toml": ("constraints.txt", "poetry.lock", "pyproject.toml"),
            "environment.yml": ("environment.yml",),
            "requirements.txt": (),
        }
        for expected, manifests in cases.items():
            with self.subTest(expected):
                self.setUp()
                untracked = {".venv/pyvenv.cfg": "", **self.install("PyYAML", "yaml")}
                self.create({"a.py": "import yaml\n", **dict.fromkeys(manifests, "")}, untracked=untracked)
                self.assertFinds("unlisted-dependency", f"add to {expected}: PyYAML")

    def test_virtual_environment_in_another_place(self):
        self.create({"a.py": "import yaml\n"}, untracked={"../env/pyvenv.cfg": "", **self.install("PyYAML", "yaml", venv="../env")})
        with mock.patch.dict(os.environ, VIRTUAL_ENV=str(self.folder / "env")):
            self.assertFinds("unlisted-dependency", "installed in your virtual environment")
            with mock.patch("sys.prefix", str(self.folder / "env")):  # womp itself is installed there
                self.assertFindsNothing("unlisted-dependency")

    def test_everything_is_listed(self):
        self.create(
            {"pyproject.toml": 'dependencies = ["scikit_learn>=1"]\n', "a.py": "import sklearn\n", "yaml.py": "", "b.py": "import yaml\n"},
            untracked={
                ".venv/pyvenv.cfg": "",
                **self.install("scikit-learn", "sklearn"),
                **self.install("PyYAML", "yaml"),
            },
        )
        self.assertFindsNothing("unlisted-dependency")


class NpmLink(RepoTestCase):
    def test_link_to_another_folder(self):
        self.create({"package.json": package()}, untracked={"node_modules/a/x": "", "../ui/package.json": "{}"})
        modules = self.root / "node_modules"
        try:
            os.symlink(self.folder / "ui", modules / "ui", target_is_directory=True)
            os.symlink(modules / "a", modules / "b", target_is_directory=True)
            os.symlink(self.folder / "deleted", modules / "c", target_is_directory=True)
            store = self.folder / "store/links/react/19.0.0/abc/node_modules/react"
            store.mkdir(parents=True)
            os.symlink(store, modules / "react", target_is_directory=True)
        except OSError:
            self.skipTest("this system does not allow symbolic links")
        self.assertFinds("npm-link", '"ui" is linked to', severity=RISKY)
        modules.rename(self.folder / "modules")  # somebody who keeps node_modules on another disk
        os.symlink(self.folder / "modules", modules, target_is_directory=True)
        self.assertFindsNothing("npm-link")


class GlobalTool(RepoTestCase):
    def test_tool_that_is_not_in_the_lockfile(self):
        scripts = {"build": "A=1 tsc -p . && vite build", "watch": "tsc --watch"}
        files = {"package.json": package(scripts=scripts), "package-lock.json": npm_lock("vite")}
        self.create(files)
        self.assertFinds("global-tool", 'script "build" needs tsc', "npm install --save-dev typescript")

    def test_scripts_that_not_everybody_runs(self):
        self.create({"package.json": package(scripts={"deploy": "vercel --prod"}), "package-lock.json": npm_lock("react")})
        self.assertFinds("global-tool", "needs vercel", severity=RISKY)

    def test_without_a_lockfile_the_proof_is_a_global_install(self):
        self.create({"package.json": package(scripts={"test": "jest"})})
        with mock.patch("shutil.which", return_value="/usr/local/bin/jest"):
            self.assertFinds("global-tool", "needs jest")
        with mock.patch("shutil.which", return_value=None):
            self.assertFindsNothing("global-tool")

    def test_tools_that_are_installed(self):
        self.create(
            {
                "package.json": package(devDependencies={"typescript": "5"}, scripts={"a": "echo tsc"}),
                "package-lock.json": npm_lock("typescript", "prettier"),
                "packages/a/package.json": package(scripts={"build": "tsc", "format": "prettier .", "lint": "npx eslint ."}),
                "packages/cli/package.json": package(name="cli", bin={"nest": "x.js"}, scripts={"dev": "nest x && ng x"}),
                "packages/ng/package.json": package(name="@angular/cli"),
            }
        )
        self.assertFindsNothing("global-tool")


class OneOsLockfile(RepoTestCase):
    def test_native_packages_of_other_systems_are_missing(self):
        natives = {f"@rollup/rollup-{system}": "4" for system in ("darwin-arm64", "linux-x64-gnu", "win32-x64-msvc")}
        lock = npm_lock("@rollup/rollup-darwin-arm64", rollup={"version": "4.0.0", "optionalDependencies": natives})
        self.create({"package.json": package(), "package-lock.json": lock})
        self.assertFinds("one-os-lockfile", "rollup-darwin-arm64 only, not for Linux and Windows", "npm bug 4828")

    def test_native_packages_that_are_missing_for_a_reason(self):
        two = {"@x/y-darwin-arm64": "1", "@x/y-linux-x64": "1"}  # there is none for Windows
        locks = {
            "none installed": npm_lock(y={"version": "1", "optionalDependencies": {**two, "@x/y-win32-x64": "1"}}),
            "none exists": npm_lock(*two, y={"version": "1", "optionalDependencies": two}),
            "old format": json.dumps({"lockfileVersion": 1, "dependencies": {"y": {"version": "1"}}}),
        }
        for name, lock in locks.items():
            with self.subTest(name):
                self.setUp()
                self.create({"package.json": package(), "package-lock.json": lock})
                self.assertFindsNothing("one-os-lockfile")

    def test_complete_lockfile(self):
        natives = {f"@esbuild/{system}": "4" for system in ("darwin-arm64", "linux-x64", "win32-x64")}
        lock = npm_lock(*natives, esbuild={"version": "4.0.0", "optionalDependencies": natives})
        self.create({"package.json": package(), "package-lock.json": lock})
        self.assertFindsNothing("one-os-lockfile")

    def test_required_package_for_one_system(self):
        self.create({"package.json": package(dependencies={"react": "1", "@esbuild/darwin-arm64": "1"})})
        self.assertFinds("one-os-lockfile", "EBADPLATFORM", "npm install --save-optional @esbuild/darwin-arm64")
        self.write({"package.json": package(os=["darwin"], dependencies={"@esbuild/darwin-arm64": "1"})})
        self.assertFindsNothing("one-os-lockfile")

    def test_packages_for_all_systems_on_purpose(self):
        names = ("@x/y-darwin-arm64", "@x/y-linux-x64", "@x/y-win32-x64")
        self.create({"package.json": package(devDependencies=dict.fromkeys(names, "1"))})
        self.assertFindsNothing("one-os-lockfile")

    def test_requirements(self):
        cases = {
            "pywin32==306\npypiwin32==223\n": "can only be installed on Windows",
            "flask\npkg-resources==0.0.0\n": "delete this line",
            "torch==2.1.0+cu118\n": "not on PyPI",
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.setUp()
                self.create({"requirements.txt": text})
                self.assertFinds("one-os-lockfile", expected)

    def test_requirements_that_are_fine(self):
        text = '--extra-index-url https://download.pytorch.org/whl/cu118\ntorch==2.1.0+cu118\npywin32==306 ; sys_platform == "win32"\n'
        self.create({"requirements.txt": text})
        self.assertFindsNothing("one-os-lockfile")

    def test_gemfile_and_conda(self):
        self.create({"Gemfile.lock": "GEM\n\nPLATFORMS\n  arm64-darwin-23\n\nDEPENDENCIES\n"})
        self.assertFinds("one-os-lockfile", "arm64-darwin-23 only", "bundle lock --add-platform x86_64-linux")
        for text in ("GEM\n", "PLATFORMS\n  arm64-darwin-23\n  x86_64-linux\n", "PLATFORMS\n  ruby\n"):
            self.write({"Gemfile.lock": text})
            self.assertFindsNothing("one-os-lockfile")
        self.setUp()
        self.create({"environment.yml": "dependencies:\n  - numpy=1.26.4=py311h7125741_0\n"})
        self.assertFinds("one-os-lockfile", "environment.yml:2", "conda build numbers")


class Lockfile(RepoTestCase):
    def test_out_of_sync(self):
        wanted = package(dependencies={"react": "1", "zod": "3"})
        old = json.dumps({"lockfileVersion": 1, "dependencies": {"react": {"version": "1.0.0"}}})
        self.create({"package.json": wanted, "package-lock.json": old})
        self.assertFinds("lockfile", "does not know about zod")
        locks = {
            "package-lock.json": npm_lock("react"),
            "yarn.lock": '# yarn lockfile v1\n\nreact@^1.0.0:\n  version "1.0.0"\n',
            "pnpm-lock.yaml": "importers:\n  .:\n    dependencies:\n      react:\n        specifier: ^1\npackages:\n  react@1.0.0:\n    x: 1\n",
        }
        for name, text in locks.items():
            with self.subTest(name):
                self.setUp()
                self.create({"package.json": wanted, name: text})
                self.assertFinds("lockfile", "does not know about zod", f"git add {name}")

    def test_in_sync(self):
        own = {"@a/b": "1", "react": "1", "local": "file:./x", "pinned": "npm:react@1"}
        wanted = package(dependencies=own, peerDependencies={"vue": "3"})
        locks = {
            "package-lock.json": npm_lock("@a/b", "react", "pinned"),
            "yarn.lock": '"@a/b@^1":\n  version "1"\n\nreact@^1, react@^2:\n  version "1"\n\n"pinned@npm:react@1":\n  version "1"\n',
            "pnpm-lock.yaml": "importers:\n  .:\n    dependencies:\n      '@a/b':\n        specifier: 1\n      react:\n        x: 1\n"
            "      pinned:\n        specifier: npm:react@1\n",
        }
        for name, text in locks.items():
            with self.subTest(name):
                self.setUp()
                self.create({"package.json": wanted, name: text})
                self.assertFindsNothing("lockfile")

    def test_two_package_managers(self):
        self.create({"package.json": package(), "package-lock.json": npm_lock(), "yarn.lock": ""})
        self.assertFinds("lockfile", "package-lock.json and yarn.lock are both in git", severity=RISKY)

    def test_lockfile_that_is_not_shared(self):
        self.create(
            {"package.json": package(private=True), ".gitignore": "package-lock.json\n"},
            untracked={"package-lock.json": npm_lock()},
        )
        self.assertFinds("lockfile", "your package-lock.json is ignored by git (.gitignore:1)", severity=RISKY)
        self.write({"package.json": package()})  # a library: its users do not get the lockfile anyway
        self.assertFindsNothing("lockfile")
        self.write({"package.json": package(private=True), "yarn.lock": ""})  # an empty one is a marker for yarn
        self.git("add", "yarn.lock")
        self.assertFindsNothing("lockfile")


class PrivateRegistry(RepoTestCase):
    def lock(self, *hosts):
        return json.dumps({"packages": {f"node_modules/{h}": {"resolved": f"https://{h}/a/-/a-1.0.0.tgz"} for h in hosts}}, indent=1)

    def test_server_in_a_local_network(self):
        self.create({"package-lock.json": self.lock("registry.npmjs.org", "10.0.0.1", "npm.company.local")})
        self.assertFinds("private-registry", "package-lock.json:7", "getaddrinfo ENOTFOUND 10.0.0.1")
        self.write({"package-lock.json": self.lock("npm.company.local")})
        self.assertFinds("private-registry", "getaddrinfo ENOTFOUND npm.company.local")

    def test_server_of_a_company(self):
        self.create({"package-lock.json": self.lock("artifactory.company.com")})
        self.assertFinds("private-registry", "401 Unauthorized", severity=RISKY)

    def test_servers_that_are_fine(self):
        others = 'resolved "https://codeload.github.com/x"\n  resolved "https://example.com/files/x.tgz"\n'
        self.create({"package-lock.json": self.lock("registry.npmjs.org"), "a/yarn.lock": others})
        self.assertFindsNothing("private-registry")

    def test_server_that_is_configured_for_everybody(self):
        self.create({"package-lock.json": self.lock("nexus.company.com"), ".npmrc": "registry=https://nexus.company.com/npm\n"})
        self.assertFindsNothing("private-registry")
