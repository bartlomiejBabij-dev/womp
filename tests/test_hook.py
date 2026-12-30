import os
import shlex
import subprocess
import sys

from tests.helpers import PROJECT, RepoTestCase

BROKEN = {"src/a.ts": 'import "./Button";\n', "src/button.ts": ""}


class Hook(RepoTestCase):
    def setUp(self):
        super().setUp()
        programs = self.folder / "bin"
        programs.mkdir()
        python, project = shlex.quote(sys.executable.replace("\\", "/")), shlex.quote(PROJECT.as_posix())
        (programs / "womp").write_bytes(f'#!/bin/sh\nPYTHONPATH={project} exec {python} -m womp "$@"\n'.encode())
        (programs / "womp").chmod(0o755)
        (programs / "womp.bat").write_text("")  # Windows only finds programs with an extension
        self.path = str(programs) + os.pathsep + os.environ["PATH"]

    @property
    def hook(self):
        return self.root / ".git" / "hooks" / "pre-push"

    def run_hook(self, *args, **variables):
        return self.womp("hook", *args, **{"PATH": self.path, **variables})

    def push(self, *args):
        command = ["git", "push", "-q", *args, "origin", "HEAD:main"]
        environment = dict(os.environ, PATH=self.path, PYTHONIOENCODING="utf-8")
        return subprocess.run(command, cwd=self.root, env=environment, capture_output=True, check=False)

    def test_push_is_stopped_until_it_is_fixed(self):
        self.create(BROKEN, commit=True)
        subprocess.run(["git", "init", "-q", "--bare", str(self.folder / "remote")], check=True)
        self.git("remote", "add", "origin", str(self.folder / "remote"))
        self.assertEqual(self.run_hook(), (0, "Done. womp now runs before every push from this repository.\n", ""))
        self.assertEqual(self.run_hook().code, 0)  # twice does no harm

        done = self.push()
        self.assertNotEqual(done.returncode, 0)
        output = (done.stdout + done.stderr).decode("utf-8", "replace")
        self.assertIn("case-mismatch", output)
        self.assertIn("To push anyway: git push --no-verify", output)

        self.write({"src/a.ts": 'import "./button";\n'})
        self.git("commit", "-q", "-a", "-m", "fix")
        self.assertEqual(self.push().returncode, 0)

        self.assertEqual(self.run_hook("--remove").code, 0)
        self.assertFalse(self.hook.exists())
        self.assertIn("there is no womp hook", self.run_hook("--remove").err)

    def test_a_problem_of_womp_does_not_stop_anybody(self):
        self.create({"a": ""}, commit=True)
        subprocess.run(["git", "init", "-q", "--bare", str(self.folder / "remote")], check=True)
        self.git("remote", "add", "origin", str(self.folder / "remote"))
        self.assertEqual(self.run_hook().code, 0)
        (self.folder / "bin/womp").write_bytes(b"#!/bin/sh\nexit 2\n")
        self.assertEqual(self.push().returncode, 0)

    def test_push_without_womp(self):
        self.create(BROKEN, commit=True)
        self.assertEqual(self.run_hook().code, 0)
        self.assertIn("command -v womp >/dev/null 2>&1 || exit 0", self.hook.read_text())
        self.hook.unlink()
        if os.name != "nt":
            only_git = os.pathsep.join(part for part in self.path.split(os.pathsep) if not os.path.exists(part + "/womp"))
            code, _, err = self.run_hook(PATH=only_git)
            self.assertEqual(code, 2)
            self.assertIn("not on your PATH", err)
            self.assertFalse(self.hook.exists())

    def test_hooks_of_others_are_never_touched(self):
        self.create({"a": ""})
        self.hook.parent.mkdir(exist_ok=True)
        self.hook.write_text("#!/bin/sh\nmake test\n")
        code, _, err = self.run_hook()
        self.assertEqual(code, 2)
        self.assertIn("there already is a hook", err)
        self.assertEqual(self.run_hook("--remove").code, 2)
        self.assertEqual(self.hook.read_text(), "#!/bin/sh\nmake test\n")

    def test_shared_hooks(self):
        self.create({"a": ""})
        self.git("config", "core.hooksPath", str(self.folder / "all-hooks"))
        code, _, err = self.run_hook()
        self.assertEqual(code, 2)
        self.assertIn("for all repositories", err)
        self.assertFalse((self.folder / "all-hooks").exists())

    def test_husky(self):
        self.create({".husky/pre-commit": "npm test\n"})
        code, _, err = self.run_hook()
        self.assertEqual(code, 2)
        self.assertIn("echo 'womp --quiet' >> .husky/pre-push", err)
        self.assertIn("there is no womp hook", self.run_hook("--remove").err)
