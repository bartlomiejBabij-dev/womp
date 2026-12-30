"""Builds small git repositories to run the checks on."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Union
from unittest import mock

import womp.checks  # noqa: F401  (registers all checks)
from womp.findings import BREAKS, Finding, run_checks
from womp.repo import Repo

#: Do not let the git settings of the developer (line endings, hooks, signing) change a result.
CLEAN_GIT = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}
Files = Dict[str, Union[str, bytes]]
PROJECT = Path(__file__).resolve().parent.parent


class Result(NamedTuple):
    code: int
    out: str
    err: str


class RepoTestCase(unittest.TestCase):
    def setUp(self) -> None:
        patch = mock.patch.dict(os.environ, CLEAN_GIT)
        patch.start()
        self.addCleanup(patch.stop)
        folder = tempfile.mkdtemp(prefix="womp-test-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.folder = Path(folder).resolve()
        self.root = self.folder / "repo"

    def git(self, *args: str, input: bytes = b"") -> str:
        done = subprocess.run(["git", *args], cwd=self.root, input=input, capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr.decode())
        return done.stdout.decode().strip()

    def write(self, files: Files) -> None:
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode() if isinstance(content, str) else content)

    def create(
        self,
        tracked: Files,
        *,
        untracked: Files = {},
        executable: Iterable[str] = (),
        index_only: Files = {},
        links: Dict[str, str] = {},
        commit: bool = False,
    ) -> None:
        """Make a repository. `index_only` is for names that not every disk can store."""
        self.root.mkdir(exist_ok=True)
        self.git("init", "--quiet")
        self.write(tracked)
        self.git("add", "--all", "--force")
        for name, content in index_only.items():
            data = content.encode() if isinstance(content, str) else content
            self._add_to_index("100644", data, name)
        for name, target in links.items():
            self._add_to_index("120000", target.encode(), name)
        for name in executable:
            self.git("update-index", "--chmod=+x", name)
        self.write(untracked)
        if commit:
            self.git("commit", "--quiet", "--message", "test")

    def _add_to_index(self, mode: str, content: bytes, name: str) -> None:
        blob = self.git("hash-object", "-w", "--stdin", input=content)
        entry = f"{mode} {blob}\t{name}\0".encode()  # through stdin, because macOS rewrites accents in arguments
        self.git("-c", "core.protectNTFS=false", "update-index", "-z", "--add", "--index-info", input=entry)

    def womp(self, *args: str, cwd: Optional[Path] = None, **variables: str) -> Result:
        """Run the real program in a process of its own."""
        environment = dict(os.environ, PYTHONPATH=str(PROJECT), PYTHONIOENCODING="utf-8", NO_COLOR="1")
        environment.update(variables)
        command = [sys.executable, "-m", "womp", *args]
        done = subprocess.run(command, cwd=cwd or self.root, env=environment, capture_output=True, check=False)
        out, err = done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")
        self.assertNotIn("Traceback", err)
        self.assertNotIn("a check crashed", err)
        return Result(done.returncode, out.replace("\r\n", "\n"), err.replace("\r\n", "\n"))

    def check(self, name: str) -> List[Finding]:
        findings, crashes = run_checks(Repo(self.root), [name])
        self.assertEqual(crashes, [])
        return findings

    def assertFinds(self, name: str, *expected: str, severity: str = BREAKS) -> Finding:
        """Exactly one finding, with all of these texts in it."""
        findings = self.check(name)
        self.assertEqual(len(findings), 1, findings)
        text = "\n".join([findings[0].place, findings[0].what, findings[0].they_see, findings[0].fix])
        for part in expected:
            self.assertIn(part, text)
        self.assertEqual(findings[0].severity, severity)
        return findings[0]

    def assertFindsNothing(self, name: str) -> None:
        self.assertEqual(self.check(name), [])
