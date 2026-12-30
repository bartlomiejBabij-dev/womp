import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from tests.helpers import RepoTestCase
from womp.repo import Repo
from womp.stranger import guess, stranger_environment

PYTHON = f'"{sys.executable}"'


class Try(RepoTestCase):
    def setUp(self):
        super().setUp()
        self.temporary = self.folder / "tmp"
        self.temporary.mkdir()

    def attempt(self, *args, **variables):
        folder = str(self.temporary)
        return self.womp("try", *args, TMPDIR=folder, TEMP=folder, TMP=folder, **variables)

    def assertNothingLeft(self):
        self.assertEqual(list(self.temporary.iterdir()), [])

    def test_command_that_works_everywhere(self):
        self.create({"a.py": "print('hello')"}, commit=True)
        code, out, _ = self.attempt(sys.executable, "a.py")
        self.assertEqual(code, 0)
        self.assertIn("hello", out)
        self.assertIn("✓ Works on the PC of a stranger.", out)
        self.assertNotIn("not committed", out)
        self.assertNothingLeft()

    def test_command_that_fails_everywhere(self):
        self.create({"a.py": "raise SystemExit(3)"}, commit=True)
        code, out, _ = self.attempt(sys.executable, "a.py")
        self.assertEqual(code, 3)
        self.assertIn("Does the same command work in your own folder?", out)

    def test_ignored_file_is_missing(self):
        self.create(
            {"a.py": "open('config.local.json')", ".gitignore": "*.local.json\n"},
            untracked={"config.local.json": "{}"},
            commit=True,
        )
        code, out, _ = self.attempt(sys.executable, "a.py")
        self.assertEqual(code, 1)
        self.assertIn("womp womp. Exit code 1 on the PC of a stranger.", out)
        self.assertIn("? config.local.json exists only on your disk (ignored by .gitignore:1)", out)
        self.assertNothingLeft()

    def test_the_reason_is_only_told_once(self):
        self.create({"a.py": "print('local_settings.py')\nimport local_settings\n"}, untracked={"local_settings.py": ""}, commit=True)
        code, out, _ = self.attempt(sys.executable, "a.py")
        self.assertEqual(code, 1)
        self.assertIn('✗ a.py:2  imports "local_settings", which was never added to git', out)
        self.assertNotIn("? local_settings.py", out)
        self.assertNotIn("Does the same command", out)

    def test_inside_of_a_git_hook(self):
        self.create({"a.py": "print('hello')"}, commit=True)
        code, out, err = self.attempt(sys.executable, "a.py", GIT_DIR=".git", GIT_INDEX_FILE=".git/index")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.git("status", "--short"), "")

    def test_variables_are_missing(self):
        self.create(
            {"a.py": "import os, sys\nprint('SHOP_TOKEN', 'SHOP_URL')\nsys.exit(0 if 'SHOP_TOKEN' in os.environ else 7)"},
            untracked={".env": "export SHOP_URL=x\n"},
            commit=True,
        )
        code, out, _ = self.attempt(f"{PYTHON} a.py", SHOP_TOKEN="secret-value")
        self.assertEqual(code, 7)
        self.assertIn("? SHOP_TOKEN is set in your shell, but not in the shell of a stranger", out)
        self.assertIn("? SHOP_URL is set in your .env, but a stranger does not have that file", out)
        self.assertNotIn("secret-value", out)

    def test_uncommitted_changes(self):
        self.create({"a.py": "print('old')"}, commit=True)
        self.write({"a.py": "print('new')"})
        out = self.attempt("--", sys.executable, "a.py").out
        self.assertIn("\nold\n", out)
        self.assertIn("1 changed file is not committed", out)
        out = self.attempt("--dirty", sys.executable, "a.py").out
        self.assertIn("\nnew\n", out)
        self.assertNotIn("not committed", out)
        self.assertEqual(self.git("stash", "list"), "")
        self.assertEqual(self.git("status", "--short"), "M a.py")
        self.assertNothingLeft()

    def test_staged_files_are_a_part_of_dirty(self):
        self.create({"a.py": ""}, commit=True)
        self.write({"new.py": "print('brand new')"})
        self.git("add", "new.py")
        self.assertIn("\nbrand new\n", self.attempt("--dirty", sys.executable, "new.py").out)

    def test_dirty_works_without_a_git_identity(self):
        self.create({"a.py": "print('old')"}, commit=True)
        self.write({"a.py": "print('new')"})
        nobody = {f"GIT_{who}_{what}": "" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        code, out, err = self.attempt("--dirty", sys.executable, "a.py", **nobody)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("\nnew\n", out)

    def test_dirty_in_a_shallow_repository(self):
        self.create({"a.py": "1"}, commit=True)
        shallow = self.folder / "shallow"
        subprocess.run(["git", "clone", "-q", "--no-local", "--depth", "1", str(self.root), str(shallow)], check=True)
        self.assertTrue((shallow / ".git/shallow").exists())
        (shallow / "a.py").write_text("print('new')")
        folder = str(self.temporary)
        result = self.womp("try", "--dirty", sys.executable, "a.py", cwd=shallow, TMPDIR=folder, TEMP=folder, TMP=folder)
        self.assertEqual(result.code, 0)
        self.assertIn("\nnew\n", result.out)

    def test_submodules_and_names_with_spaces(self):
        library = self.folder / "library"
        library.mkdir()
        for command in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *command], cwd=library, check=True)
        (library / "b.txt").write_text("from the submodule")
        subprocess.run(["git", "add", "."], cwd=library, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "x"], cwd=library, check=True)
        self.root = self.folder / "Zażółć gęślą jaźń"
        with mock.patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file"):
            self.create({"a b.py": "print(open('lib/b.txt').read())"})
            self.git("submodule", "--quiet", "add", str(library), "lib")
            self.git("commit", "-q", "-m", "x")
            code, out, _ = self.attempt(sys.executable, "a b.py", cwd=self.root / "lib" / "..")
        self.assertEqual(code, 0)
        self.assertIn("from the submodule", out)

    def test_read_only_files_are_deleted(self):
        self.create({"a.py": "import os\nos.mkdir('x')\nopen('x/y', 'w').close()\nos.chmod('x/y', 0o400)\nos.chmod('x', 0o500)"},
                    commit=True)  # fmt: skip
        self.assertEqual(self.attempt(sys.executable, "a.py").code, 0)
        self.assertNothingLeft()

    def test_keep(self):
        self.create({"a.py": ""}, commit=True)
        out = self.attempt("--keep", sys.executable, "a.py").out
        self.assertIn("The clone is still here: ", out)
        (kept,) = self.temporary.iterdir()
        self.assertTrue((kept / "repo" / "a.py").is_file())

    def test_no_commit(self):
        self.create({"a.py": ""})
        code, _, err = self.attempt("ls")
        self.assertEqual(code, 2)
        self.assertIn("there is no commit yet", err)
        self.assertNothingLeft()

    def test_no_idea_what_to_run(self):
        self.create({"a.txt": ""}, commit=True)
        code, _, err = self.attempt()
        self.assertEqual(code, 2)
        self.assertIn("womp cannot tell how to test this project", err)


class StrangerEnvironment(RepoTestCase):
    def test_what_is_left(self):
        self.root.mkdir()
        venv, conda, own = (str(self.folder / name) for name in ("venv", "conda", "own"))
        folders = [str(self.root), str(self.root / "node_modules/.bin"), "", venv, conda, own, str(self.folder)]
        yours = {
            "PATH": os.pathsep.join(os.path.join(folder, "bin") if folder in (venv, conda, own) else folder for folder in folders),
            "VIRTUAL_ENV": venv, "CONDA_PREFIX": conda, "CONDA_DEFAULT_ENV": "mine", "NVM_DIR": str(self.root),
            "SDKMAN_DIR": "/deleted", "SECRET": "1", "HTTPS_PROXY": "x", "PYTHONPATH": "x", "AWS_PROFILE": "x",
        }  # fmt: skip
        with mock.patch.dict(os.environ, yours), mock.patch("sys.prefix", own):
            environment, hidden = stranger_environment(self.folder / "home", self.root)
        self.assertEqual(environment["PATH"], str(self.folder))
        self.assertEqual(environment["NVM_DIR"], str(self.root))
        self.assertNotIn("SDKMAN_DIR", environment)
        self.assertEqual(environment["HTTPS_PROXY"], "x")
        self.assertEqual(environment["HOME"], str(self.folder / "home"))
        self.assertEqual(list(Path(environment["HOME"]).rglob("*.*")), [])
        self.assertTrue({"SECRET", "PYTHONPATH", "AWS_PROFILE", "VIRTUAL_ENV"} <= hidden)
        self.assertTrue(hidden.isdisjoint(environment))

    def test_the_base_environment_of_conda_is_a_normal_program(self):
        with mock.patch.dict(os.environ, PATH=str(self.folder), CONDA_PREFIX=str(self.folder), CONDA_DEFAULT_ENV="base"):
            environment, _ = stranger_environment(self.folder / "home", self.root)
        self.assertEqual(environment["PATH"], str(self.folder))

    def test_user_without_a_home_folder(self):
        with mock.patch("os.path.expanduser", side_effect=lambda path: path):  # a container with an unknown user
            environment, _ = stranger_environment(self.folder / "home", self.root)
        self.assertEqual(environment["HOME"], str(self.folder / "home"))

    def test_a_stranger_lives_somewhere_else(self):
        for yours, theirs in (("+0000", "Asia/Kathmandu"), ("+0100", "UTC")):
            with mock.patch("time.strftime", return_value=yours):
                self.assertEqual(stranger_environment(self.folder / "home", self.root)[0]["TZ"], theirs)


class Guess(RepoTestCase):
    def test_common_projects(self):
        scripts = '{"scripts": {"test": "x", "build": "y"}}'
        no_tests = '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1", "build": "y"}}'
        cases = {
            "npm ci && npm run test": {"package.json": scripts, "package-lock.json": "{}"},
            "npm install && npm run build": {"package.json": no_tests},
            "npm install": {"package.json": "{}"},
            "pnpm install --frozen-lockfile && pnpm run test": {"package.json": scripts, "pnpm-lock.yaml": ""},
            "yarn install --frozen-lockfile": {"package.json": "{}", "yarn.lock": ""},
            "uv sync && uv run pytest": {"uv.lock": "", "pyproject.toml": "", "tests/a.py": ""},
            "uv sync": {"uv.lock": "", "pyproject.toml": ""},
            "poetry install && poetry run pytest": {"poetry.lock": "", "app/test_a.py": ""},
            "poetry install": {"poetry.lock": ""},
            "cargo test": {"Cargo.toml": ""},
            "go test ./...": {"go.mod": ""},
            "make test": {"Makefile": "all:\n\ntest: all\n"},
            "make": {"Makefile": "all:\n"},
        }
        for expected, files in cases.items():
            with self.subTest(expected):
                self.setUp()
                self.create(files)
                self.assertEqual(guess(Repo(self.root)), expected)
        self.setUp()
        self.create({"requirements.txt": "", "tests/test_a.py": ""})
        command = guess(Repo(self.root)) or ""
        self.assertIn(" -m venv .venv && ", command)
        self.assertTrue(command.endswith("pip install -r requirements.txt && python -m pytest"))
