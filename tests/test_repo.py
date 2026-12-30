import json
import os
from unittest import mock

from tests.helpers import RepoTestCase
from womp.repo import GitError, Repo, fold, line_at, parents, parse_jsonc


class Texts(RepoTestCase):
    def test_parse_jsonc(self):
        text = '{\n // comment\n "a": "http://x", /* more\n */ "b": [1, 2,], "c": "\\"//,}",\n}'
        self.assertEqual(parse_jsonc(text), {"a": "http://x", "b": [1, 2], "c": '"//,}'})

    def test_paths(self):
        self.assertEqual(parents("a/b/c.txt"), ["a/b", "a", ""])
        self.assertEqual(parents(""), [])
        self.assertEqual(fold("Caf\u00c9/A"), fold("cafe\u0301/a"))
        self.assertEqual(line_at("a\nb\nc", 4), 3)


class WhatIsWhere(RepoTestCase):
    def setUp(self):
        super().setUp()
        self.create(
            {
                ".gitignore": "# comment\n*.log\nbuild/\n!keep.log\n",
                "src/Main.py": "",
                "keep.log": "",
                "Caf\u00e9/x.txt": "",
            },
            untracked={"debug.log": "", "build/out/a.js": "", "new/deep/file.txt": ""},
            links={"link": "src"},
        )
        self.repo = Repo(self.root)

    def test_tracked(self):
        for path in ("src", "src/Main.py", "", ".", "keep.log", "link", "link/Main.py"):
            self.assertTrue(self.repo.tracked(path), path)
        for path in ("debug.log", "src/main.py", "SRC", "build", "new"):
            self.assertFalse(self.repo.tracked(path), path)

    def test_twin(self):
        self.assertEqual(self.repo.twin("SRC/main.py"), "src/Main.py")
        self.assertEqual(self.repo.twin("Src"), "src")
        self.assertEqual(self.repo.twin("CAFE\u0301/X.txt"), "Caf\u00e9/x.txt")
        self.assertIsNone(self.repo.twin("src/Main.py"))
        self.assertIsNone(self.repo.twin("nope"))

    def test_on_disk_is_exact_even_if_the_disk_is_not(self):
        self.assertTrue(self.repo.on_disk("src/Main.py"))
        self.assertFalse(self.repo.on_disk("src/main.py"))
        self.assertFalse(self.repo.on_disk("Src/Main.py"))

    def test_only_yours(self):
        for path in ("debug.log", "build", "build/out/a.js", "new/deep", "new/deep/file.txt"):
            self.assertTrue(self.repo.only_yours(path), path)
        for path in ("src/Main.py", "keep.log", "nope.log", "build/nope"):
            self.assertFalse(self.repo.only_yours(path), path)

    def test_ignore_rule(self):
        self.assertEqual(self.repo.ignore_rule("debug.log"), (".gitignore:2", "*.log"))
        self.assertEqual(self.repo.ignore_rule("build/out/a.js"), (".gitignore:3", "build/"))
        self.assertIsNone(self.repo.ignore_rule("new/deep/file.txt"))
        self.assertIsNone(self.repo.ignore_rule("keep.log"))

    def test_git_does_not_start_other_programs(self):
        spy = self.folder / "spy.sh"
        spy.write_bytes(f"#!/bin/sh\ntouch '{(self.folder / 'started').as_posix()}'\n".encode())
        spy.chmod(0o755)
        self.git("config", "core.fsmonitor", spy.as_posix())
        self.womp()
        self.assertFalse((self.folder / "started").exists())
        if os.name == "posix" and os.access(spy, os.X_OK):
            self.git("status")  # git itself does start it
            self.assertTrue((self.folder / "started").exists())

    def test_ignore_rule_for_all_repositories(self):
        home = {"HOME": str(self.folder), "USERPROFILE": str(self.folder)}
        (self.folder / "my-ignore").write_text("\n*.txt\n")
        self.git("config", "core.excludesFile", str(self.folder / "my-ignore"))
        with mock.patch.dict(os.environ, home):
            place, rule = self.repo.ignore_rule("new/deep/file.txt") or ("", "")
        self.assertEqual(rule, "*.txt")
        self.assertEqual(place, "~/my-ignore:2")

    def test_locate(self):
        def locate(*candidates):
            found = self.repo.locate(candidates)
            return found and (found.kind, found.path)

        self.assertEqual(locate("nope", "src/../src/Main.py"), ("tracked", "src/Main.py"))
        self.assertEqual(locate("src/main.py"), ("case", "src/Main.py"))
        self.assertEqual(locate("nope", "debug.log"), ("disk", "debug.log"))
        self.assertIsNone(locate("nope", "../outside", "/etc/passwd"))


class Files(RepoTestCase):
    def test_other_people_s_code_is_left_alone(self):
        ours = {"a.py": "", "lib/b.py": "", "tests/test_a.py": "", "contest/samples.py": ""}
        theirs = {"node_modules/x/a.py": "", "vendor/a.py": "", "tests/fixtures/a.py": "", "test/cases/x/a.py": ""}
        self.create({**ours, **theirs}, links={"link.py": "a.py"})
        self.assertEqual(set(Repo(self.root).files()), set(ours))

    def test_named(self):
        names = ("Dockerfile", "a/Dockerfile.dev", "a/x.py", ".github/workflows/x.yml", "x.yml", "Dockerfile.d/x")
        self.create(dict.fromkeys(names, ""))
        repo = Repo(self.root)
        self.assertEqual(repo.named("Dockerfile", "Dockerfile.*"), ("Dockerfile", "a/Dockerfile.dev"))
        self.assertEqual(repo.named("*.py", ".github/workflows/*.y*ml"), (".github/workflows/x.yml", "a/x.py"))

    def test_text_that_is_not_text(self):
        files = {"binary": b"a\0b", "bom": "\ufeffhi".encode(), "latin": b"caf\xe9", "big": b"x" * 2_000_000}
        self.create(files)
        repo = Repo(self.root)
        self.assertEqual([repo.text(name) for name in ("binary", "bom", "latin", "big", "missing")], ["", "hi", "caf\ufffd", "", ""])
        self.assertEqual(repo.json("binary"), {})

    def test_strange_names(self):
        if os.name == "nt":
            self.skipTest("Windows does not allow these names")
        names = ["new\nline.py", "tab\t.py", 'quote".py', " space .py", "-dash.py", "emoji \U0001f3ba.py"]
        self.create({name: "" for name in names})
        expected = set(names)
        try:
            (self.root / os.fsdecode(b"latin \xe9.py")).touch()
            expected.add("latin \udce9.py")
        except OSError:
            pass  # the disks of macOS only take names in UTF-8
        self.git("add", ".")
        self.assertEqual(set(Repo(self.root).files()), expected)
        data = json.loads(self.womp("--format", "json").out)
        self.assertEqual({(f["check"], f["file"]) for f in data["findings"]}, {("windows-filename", name) for name in names[:3]})
        self.assertEqual(self.womp().code, 1)

    def test_linked_worktree(self):
        self.create({"a.ts": 'import "./B";\n', "b.ts": ""}, commit=True)
        self.git("worktree", "add", "-q", str(self.folder / "tree"))
        self.assertEqual(self.womp(cwd=self.folder / "tree").code, 1)

    def test_not_a_repository(self):
        with self.assertRaisesRegex(GitError, "no such folder"):
            Repo(self.root)
