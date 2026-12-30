import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import PROJECT, RepoTestCase
from womp.findings import CHECKS, Check, breaks, run_checks
from womp.repo import Repo

BROKEN = {"src/a.ts": 'import "./Button";\n', "src/button.ts": ""}
FRAGILE = {"package.json": '{"scripts": {"clean": "rm -rf dist"}}'}


class Scan(RepoTestCase):
    def test_nothing_to_complain_about(self):
        self.create({"a.txt": "hello"})
        code, out, _ = self.womp()
        self.assertEqual(code, 0)
        self.assertIn("repo · 1 file · 21 checks", out)
        self.assertIn("✓ Nothing here works only on your PC.", out)

    def test_something_breaks(self):
        self.create({**BROKEN, **FRAGILE})
        code, out, _ = self.womp()
        self.assertEqual(code, 1)
        self.assertIn("✗ src/a.ts:1  case-mismatch\n", out)
        self.assertIn("they see  Module not found: Can't resolve './Button'", out)
        self.assertIn("fix       ", out)
        self.assertIn("! package.json:1  windows-npm-script\n", out)
        self.assertIn("womp womp. 1 thing works on your PC, and only there. 1 more might break elsewhere.", out)
        self.assertNotIn("\x1b", out)

    def test_risky_findings_only_fail_in_strict_mode(self):
        self.create(FRAGILE)
        code, out, _ = self.womp()
        self.assertEqual(code, 0)
        self.assertIn("Nothing breaks on other PCs, but 1 of these might.", out)
        self.assertEqual(self.womp("--strict").code, 1)

    def test_quiet(self):
        self.create(FRAGILE)
        self.assertEqual(self.womp("--quiet"), (0, "", ""))
        self.write(BROKEN)
        self.git("add", ".")
        code, out, _ = self.womp("-q")
        self.assertEqual(code, 1)
        self.assertIn("case-mismatch", out)
        self.assertNotIn("windows-npm-script", out)

    def test_many_findings_of_one_kind(self):
        self.create({name: text for n in range(9) for name, text in ((f"{n}.ts", f'import "./X{n}"\n'), (f"x{n}.ts", ""))})
        out = self.womp().out
        self.assertEqual(out.count("they see"), 4)
        self.assertIn("... and 5 more case-mismatch findings (womp --all)", out)
        self.assertEqual(self.womp("--all").out.count("they see"), 9)

    def test_only_and_skip(self):
        self.create({**BROKEN, **FRAGILE})
        self.assertIn("2 checks", self.womp("--only", "case-mismatch, ghost-file").out)
        self.assertEqual(self.womp("--skip", "case-mismatch").code, 0)
        code, _, err = self.womp("--only", "nope")
        self.assertEqual(code, 2)
        self.assertIn("there is no check called 'nope'", err)

    def test_from_a_subfolder_and_with_a_path(self):
        self.create(BROKEN)
        self.assertIn("src/a.ts:1", self.womp(cwd=self.root / "src").out)
        self.assertIn("src/a.ts:1", self.womp(str(self.root), cwd=self.folder).out)

    def test_json(self):
        self.create(BROKEN)
        code, out, _ = self.womp("--format", "json")
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual((data["repo"], data["files"], data["checks"]), ("repo", 2, 21))
        (finding,) = data["findings"]
        self.assertEqual((finding["check"], finding["severity"], finding["file"], finding["line"]),
                         ("case-mismatch", "breaks", "src/a.ts", 1))  # fmt: skip

    def test_github(self):
        self.create({"src/100%,zażółć.ts": 'import "./Button";\n', "src/button.ts": "", **FRAGILE})
        code, out, _ = self.womp("--format", "github", PYTHONIOENCODING="cp1252")
        self.assertEqual(code, 1)
        error, warning = out.splitlines()
        self.assertTrue(error.startswith("::error file=src/100%25%2Czażółć.ts,line=1,title=womp case-mismatch::imports "))
        self.assertIn("%0AThey see: Module not found", error)
        self.assertTrue(warning.startswith("::warning file=package.json,line=1,title=womp windows-npm-script::"))

    def test_colors(self):
        self.create(BROKEN)
        self.assertIn("\x1b[1;31m✗\x1b[0m", self.womp(NO_COLOR="", FORCE_COLOR="1").out)

    def test_nothing_of_the_project_is_executed(self):
        spy = f"open({str(self.folder / 'executed')!r}, 'w').close()"
        self.create({f"{name}.py": spy for name in ("json", "re", "ast", "womp/__init__", "womp/cli")})
        environment = dict(os.environ, PYTHONPATH=str(PROJECT))
        action = (PROJECT / "action.yml").read_text(encoding="utf-8")
        self.assertIn('"$PYTHONPATH/womp" --format github', action)
        done = subprocess.run([sys.executable, str(PROJECT / "womp")], cwd=self.root, env=environment, capture_output=True, check=False)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertFalse((self.folder / "executed").exists())

    @unittest.skipUnless(os.name == "nt", "only Windows looks for programs in the current folder")
    def test_git_of_the_project_is_not_started(self):
        self.create({"a": ""})
        shutil.copy(Path(os.environ["SystemRoot"], "System32", "hostname.exe"), self.root / "git.exe")
        self.assertEqual(self.womp().code, 0)

    def test_terminals_that_do_not_know_unicode(self):
        self.create({"żółw.sh": b"#!/bin/sh\r\n"})
        for encoding in ("ascii", "cp1250", "cp852", "latin-1"):
            with self.subTest(encoding):
                code, out, _ = self.womp(PYTHONIOENCODING=encoding)
                self.assertEqual(code, 1)
                self.assertIn("  x ", out)

    def test_list_and_version(self):
        self.create({"a": ""})
        listed = [line.split()[0] for line in self.womp("--list").out.splitlines()]
        self.assertEqual(listed, list(CHECKS))
        self.assertRegex(self.womp("--version").out, r"^womp \d+\.\d+\.\d+$")

    @unittest.skipIf(os.name == "nt", "needs a POSIX pipe")
    def test_reader_that_stops_early(self):
        self.create({name: text for n in range(900) for name, text in ((f"{n}.ts", f'import "./X{n}"\n'), (f"x{n}.ts", ""))})
        command = f"{sys.executable} -m womp --all | head -n 1"
        environment = dict(os.environ, PYTHONPATH=str(PROJECT))
        done = subprocess.run(command, shell=True, cwd=self.root, env=environment, capture_output=True, check=False)
        self.assertEqual(done.stderr, b"")


class Trouble(RepoTestCase):
    def assertFails(self, expected, *args, **options):
        code, out, err = self.womp(*args, **options)
        self.assertEqual((code, out), (2, ""))
        self.assertIn(expected, err)

    def test_wrong_place(self):
        self.root.mkdir()
        (self.root / "file").write_text("")
        self.assertFails("is not inside a git repository", GIT_CEILING_DIRECTORIES=str(self.folder))
        self.assertFails("no such folder: nope", "nope")
        self.assertFails("not a folder: file" if os.name != "nt" else "file", "file")

    def test_repository_without_files(self):
        self.root.mkdir()
        self.git("init", "--quiet")
        self.assertFails("git does not track any files here yet")

    def test_bare_repository(self):
        self.root.mkdir()
        self.git("init", "--quiet", "--bare")
        self.assertFails("bare repository")

    def test_repository_of_somebody_else(self):
        self.create({"a": ""})
        self.assertFails("git config --global --add safe.directory '", GIT_TEST_ASSUME_DIFFERENT_OWNER="1")

    def test_git_is_missing(self):
        self.create({"a": ""})
        if os.name == "nt":
            self.skipTest("Windows looks for programs in more places than the PATH")
        self.assertFails("git is not installed", PATH="/nonexistent")

    def test_a_check_that_crashes_does_not_hide_the_others(self):
        def crash(repo):
            raise ZeroDivisionError("oops")

        self.create({"a": ""})
        checks = {"bad": Check("bad", "", crash), "good": Check("good", "", lambda repo: [breaks("a", 0, "x", "y", "z")])}
        with mock.patch.dict(CHECKS, checks):
            findings, crashes = run_checks(Repo(self.root), ["bad", "good"])
        self.assertEqual([finding.check for finding in findings], ["good"])
        self.assertEqual(crashes, ["bad: ZeroDivisionError: oops"])


class Ignore(RepoTestCase):
    def test_wompignore(self):
        cases = {
            "case-mismatch": 0,
            "case-mismatch: src/*  # we know": 0,
            "src/": 0,
            "src": 0,
            "/src/a.ts": 0,
            "case-mismatch: other/*": 1,
            "ghost-file": 1,
            "# case-mismatch": 1,
        }
        for rule, expected in cases.items():
            with self.subTest(rule):
                self.setUp()
                self.create({**BROKEN, ".wompignore": f"\n{rule}\n"})
                self.assertEqual(self.womp().code, expected)

    def test_comment_in_the_line(self):
        self.create({"src/a.ts": 'import "./Button"; // womp: ignore\n', "src/button.ts": ""})
        self.assertEqual(self.womp().code, 0)


class Demo(RepoTestCase):
    def test_demo_shows_the_same_on_every_computer(self):
        self.root.mkdir()
        code, out, _ = self.womp("demo")
        self.assertEqual(code, 0)
        found = re.findall(r"^  [✗!] .*  ([\w-]+)$", out, re.M)
        expected = "case-mismatch ghost-file not-executable outside-repo global-tool undocumented-env runtime-mismatch"
        self.assertEqual(found, expected.split())
        self.assertIn("6 things work on your PC, and only there. 1 more might break elsewhere.", out)


class Documentation(unittest.TestCase):
    def test_readme_lists_every_check(self):
        readme = (PROJECT / "README.md").read_text(encoding="utf-8")
        for name in CHECKS:
            self.assertIn(f"| `{name}` |", readme)
        self.assertIn(f"{len(CHECKS)} checks", readme)
