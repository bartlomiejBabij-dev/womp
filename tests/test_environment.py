import json
import os
from unittest import mock

from tests.helpers import RepoTestCase
from womp.checks import environment
from womp.findings import BREAKS, RISKY


class UndocumentedEnv(RepoTestCase):
    def test_every_language(self):
        cases = {
            "a.ts": "const x = process.env.STRIPE_KEY;",
            "b.ts": "const { STRIPE_KEY } = process.env;",
            "c.ts": 'new Stripe(process.env["STRIPE_KEY"]!)',
            "d.vue": "import.meta.env.STRIPE_KEY",
            "e.py": 'os.environ["STRIPE_KEY"]',
            "f.py": 'os.getenv("STRIPE_KEY")',
            "g.rb": 'ENV.fetch("STRIPE_KEY")',
            "h.go": 'os.Getenv("STRIPE_KEY")',
            "i.rs": 'env::var("STRIPE_KEY").unwrap()',
            "j.java": 'System.getenv("STRIPE_KEY");',
            "k.php": "getenv('STRIPE_KEY');",
            "l.cs": 'Environment.GetEnvironmentVariable("STRIPE_KEY");',
            "compose.yml": "x: ${STRIPE_KEY}",
        }
        for name, code in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create({name: f"\n{code}\n"}, untracked={".env": "OTHER=1\nSTRIPE_KEY=secret-value\n"})
                finding = self.assertFinds("undocumented-env", f"{name}:2", "reads STRIPE_KEY: set in your .env", ".env.example")
                self.assertNotIn("secret-value", str(finding))
        self.write({".env.sample": "OTHER="})
        self.git("add", ".env.sample")
        self.assertFinds("undocumented-env", "to .env.sample")

    def test_variable_that_is_only_in_the_shell(self):
        stops = {
            "a.py": ('os.getenv("DEPLOY_REGION")\nos.environ["DEPLOY_REGION"]', "KeyError: 'DEPLOY_REGION'"),
            "b.rb": ('ENV["DEPLOY_REGION"]\nENV.fetch("DEPLOY_REGION")', 'KeyError: key not found: "DEPLOY_REGION"'),
            "c.rs": ('\nenv!("DEPLOY_REGION")', "`DEPLOY_REGION` not defined at compile time"),
            "d.rs": ('\nenv::var("DEPLOY_REGION").unwrap()', "environment variable not found"),
        }
        for name, (code, error) in stops.items():
            with self.subTest(name):
                self.setUp()
                self.create({name: code})
                self.assertFindsNothing("undocumented-env")
                with mock.patch.dict(os.environ, DEPLOY_REGION="x"):
                    self.assertFinds("undocumented-env", f"{name}:2", "set in your shell", error)
        self.setUp()
        self.create({"a.js": "new Client(process.env.DEPLOY_REGION);"})
        with mock.patch.dict(os.environ, DEPLOY_REGION="x"):  # perhaps it is there for something else
            self.assertFinds("undocumented-env", "set in your shell", severity=RISKY)

    def test_proof_and_suspicion_are_reported_separately(self):
        code = 'os.environ["A_KEY"]\nos.getenv("B_KEY")\nos.getenv("C_KEY")\n'
        self.create({"a.py": code}, untracked={".env": "B_KEY=1\n"})
        with mock.patch.dict(os.environ, A_KEY="1", B_KEY="1", C_KEY="1"):
            sure, maybe = self.check("undocumented-env")
        self.assertIn("reads A_KEY and B_KEY: set in your shell and your .env,", sure.what)
        self.assertIn("reads C_KEY: set in your shell,", maybe.what)
        self.assertEqual((sure.severity, maybe.severity, maybe.line), (BREAKS, RISKY, 3))

    def test_variables_that_everybody_has(self):
        names = "no_proxy SystemRoot WT_SESSION SSL_CERT_FILE GIT_SSH ANDROID_HOME CFLAGS npm_config_x PATH".split()
        self.create({"a.py": "".join(f'os.environ["{name}"]\n' for name in names)}, untracked={".env": "PATH=x\n"})
        with mock.patch.dict(os.environ, {name: "x" for name in names if name != "PATH"}):
            self.assertFindsNothing("undocumented-env")

    def test_variables_that_strangers_know_about(self):
        cases = {
            "template": ({"a.js": "process.env.API_KEY", ".env.example": "API_KEY=\n"}),
            "readme": ({"a.js": "process.env.API_KEY", "README.md": "Set `API_KEY` first."}),
            "fallback": ({"a.js": "process.env.API_KEY || 'x'; process.env.API_KEY"}),
            "python fallback": ({"a.py": 'os.environ.get("API_KEY", "x")\nos.getenv("API_KEY") or 1\n'}),
            "condition": ({"a.js": "if (process.env.API_KEY) { }"}),
            "python condition": ({"a.py": 'if os.getenv("API_KEY"):\n    os.environ["API_KEY"]\n'}),
            "go condition": ({"a.go": 'if key := os.Getenv("API_KEY"); key != "" {'}),
            "ruby condition": ({"a.rb": 'x(ENV["API_KEY"]) if ENV.key?("API_KEY")'}),
            "membership": ({"a.py": 'os.environ["API_KEY"] if "API_KEY" in os.environ else 1'}),
            "lookup": ({"a.go": 'key, ok := os.LookupEnv("API_KEY")\nos.Getenv("API_KEY")\n'}),
            "exception": ({"a.py": 'try:\n    x = os.environ["API_KEY"]\nexcept (TypeError, KeyError):\n    x = 1\n'}),
            "result": ({"a.rs": 'env::var("API_KEY").ok(); env::var("API_KEY").unwrap_or_default();'}),
            "assignment": ({"a.js": "process.env.API_KEY = 'x'; x(process.env.API_KEY)"}),
            "default": ({"a.py": 'os.environ.setdefault("API_KEY", "x")\nos.environ["API_KEY"]\n'}),
            "comment": ({"a.js": "// process.env.API_KEY"}),
            "test": ({"a.test.js": "process.env.API_KEY"}),
            "types": ({"a.d.ts": "process.env.API_KEY"}),
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create(files, untracked={".env": "API_KEY=x\n"})
                self.assertFindsNothing("undocumented-env")


class RuntimeMismatch(RepoTestCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(environment, "_installed_node", return_value="22")
        patch.start()
        self.addCleanup(patch.stop)

    def workflow(self, text):
        return {".github/workflows/ci.yml": f"steps:\n  - with:\n      {text}\n"}

    def test_versions_that_disagree(self):
        cases = {
            "docker": ({".nvmrc": "v22.1.0\n", "Dockerfile": "FROM node:18-alpine\n"}, "22 in .nvmrc, 18 in Dockerfile"),
            "ci": ({".nvmrc": "lts/jod\n", **self.workflow("node-version: '20'")}, "22 in .nvmrc, 20 in .github"),
            "python": ({".python-version": "3.12\n", "Dockerfile": "FROM python:3.9.1\n"}, "Python versions disagree: 3.12"),
            "go": ({".tool-versions": "golang 1.22.1\n", **self.workflow("go-version: 1.20")}, "Go versions disagree"),
            "pc": ({".node-version": "24"}, "24 in .node-version, 22 on your PC"),
            "volta": ({"package.json": '{"volta": {"node": "20.1.0"}}', "Dockerfile": "FROM node:22\n"}, "20 in package.json"),
            "matrix": (
                {".nvmrc": "22", **self.workflow("node: [18, 20]\n  - with:\n      node-version: ${{ matrix.node }}")},
                "18/20 in .github",
            ),
        }
        for name, (files, expected) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create(files)
                with mock.patch.dict(os.environ, CI=""):
                    finding = self.assertFinds("runtime-mismatch", expected, severity=RISKY)
                self.assertEqual("on your PC" in finding.what, name in ("pc", "volta"))

    def test_versions_that_agree(self):
        cases = {
            "same": {".nvmrc": "22", "Dockerfile": "FROM node:22.3\n", **self.workflow("node-version: [20, 22]")},
            "unknown": {".nvmrc": "lts/*", "Dockerfile": "FROM node:latest\n"},
            "from file": {".nvmrc": "22", **self.workflow("node-version-file: .nvmrc\n      node-version: 18")},
            "only docker": {"Dockerfile": "FROM node:18 AS a\nFROM node:20\n"},
            "other image": {".nvmrc": "22", "Dockerfile": "FROM alpine:3\n"},
            "other language": {".python-version": "3.12", "package.json": '{"volta": {}}'},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create(files)
                self.assertFindsNothing("runtime-mismatch")

    def test_the_node_of_a_ci_machine_does_not_matter(self):
        self.create({".nvmrc": "24"})
        with mock.patch.dict(os.environ, CI="true"):
            self.assertFindsNothing("runtime-mismatch")


class InstalledNode(RepoTestCase):
    def test_no_node(self):
        environment._installed_node.cache_clear()
        self.addCleanup(environment._installed_node.cache_clear)
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(environment._installed_node(), "")

    def test_version_of_this_computer(self):
        environment._installed_node.cache_clear()
        self.addCleanup(environment._installed_node.cache_clear)
        answer = mock.Mock(stdout="v22.24.0\n")
        for place, expected in ((str(self.folder / "node"), "22"), (os.path.join(".", "node.exe"), "")):
            environment._installed_node.cache_clear()
            with mock.patch("shutil.which", return_value=place), mock.patch("subprocess.run", return_value=answer):
                self.assertEqual(environment._installed_node(), expected)


class HomePath(RepoTestCase):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(environment, "_login", return_value="kasia"), mock.patch.dict(os.environ, CI="")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_your_own_home_folder(self):
        notebook = {"cells": [{"cell_type": "code", "source": ["x = 1\n", 'open("/home/kasia/x")'], "outputs": []}]}
        cases = {
            "a.py:2": '\nopen("/home/kasia/data.csv")\nopen("/home/kasia/b.csv")',
            "b.json:1": '{"url": "https://a", "path": "/Users/kasia/x/y"}',
            "c.cs:1": '"C:\\\\Users\\\\kasia\\\\x"',
            "d.ipynb": json.dumps(notebook),
        }
        for place, text in cases.items():
            with self.subTest(place):
                self.setUp()
                self.create({place.split(":")[0]: text})
                self.assertEqual(self.assertFinds("home-path", "your home folder").place, place)

    def test_the_home_folder_of_a_ci_service(self):
        self.create({"ci.py": 'cache = "/home/kasia/.cache/x"\n'})
        with mock.patch.dict(os.environ, CI="true"):
            self.assertFindsNothing("home-path")

    def test_home_folders_of_others(self):
        code = 'x = "/Users/ola/Documents/x"\ny = "/Users/ola/Desktop"\n'
        self.create({"a.py": code.replace("ola", "bartek"), "b.py": 'x = "/home/ola/projects/x"\n'})
        self.assertFinds("home-path", "/Users/bartek/Documents", "and 1 more file like this", severity=RISKY)

    def test_paths_that_are_fine(self):
        outputs = [{"output_type": "stream", "text": ["/home/kasia/x/y"]}]
        self.create(
            {
                "Dockerfile": "RUN mkdir -p /home/app/.cache /home/esphome/.local/bin\n",
                "a.py": '# /home/kasia/x\nurl = "https://example.com/home/kasia/x"\nx = "/home/user/projects"\n',
                "README.md": "/home/kasia/x",
                "tests/test_a.py": '"/home/kasia/x"',
                "a.js": "// /home/kasia/x/y\nx() // see /home/kasia/x/y\n",
                "b.ipynb": json.dumps(
                    {
                        "cells": [
                            {"cell_type": "code", "source": "print(x)", "outputs": outputs},
                            {"cell_type": "markdown", "source": "/home/kasia/x/y"},
                        ]
                    }
                ),
            }
        )
        self.assertFindsNothing("home-path")
