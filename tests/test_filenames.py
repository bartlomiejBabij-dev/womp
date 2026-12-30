import os

from tests.helpers import RepoTestCase
from womp.findings import RISKY


class CaseCollision(RepoTestCase):
    def test_two_files(self):
        self.create({"readme.md": ""}, index_only={"README.md": ""})
        self.assertFinds("case-collision", "only by upper/lower case", "paths have collided")

    def test_two_folders_are_reported_once(self):
        self.create({"src/a.ts": "", "src/b.ts": ""}, index_only={"Src/a.ts": "", "Src/c.ts": ""})
        self.assertFinds("case-collision", "one folder on macOS and Windows", severity=RISKY)

    def test_unicode(self):
        self.create({"stra\u00dfe.txt": ""}, index_only={"caf\u00e9.txt": "", "cafe\u0301.txt": ""})
        self.assertFinds("case-collision", "caf")

    def test_different_names(self):
        self.create({"a.txt": "", "b/a.txt": ""})
        self.assertFindsNothing("case-collision")


class WindowsFilename(RepoTestCase):
    def test_names_that_windows_refuses(self):
        reserved, illegal = "is a reserved device name", "has characters that are not allowed"
        cases = {"aux.c": reserved, "docs/what?.md": illegal, "docs/a:b.txt": illegal, "trailing.": illegal, "con/x.txt": reserved}
        for name, reason in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create({"ok.txt": ""}, index_only={name: ""})
                self.assertFinds("windows-filename", "invalid path", reason)

    def test_folder_is_reported_once(self):
        self.create({"ok.txt": ""}, index_only={"aux/a.c": "", "aux/b.c": ""})
        self.assertEqual(self.assertFinds("windows-filename").file, "aux")

    def test_names_that_are_fine(self):
        self.create({"console.c": "", "auxiliary/com.txt": "", "[id]/page (1).tsx": ""})
        self.assertFindsNothing("windows-filename")


class Symlink(RepoTestCase):
    def test_absolute_path(self):
        for target in ("/Users/me/data", "C:/Users/me/data"):
            self.setUp()
            self.create({"a": ""}, links={"data": target})
            self.assertFinds("symlink", f"absolute path {target}")

    def test_path_outside_of_the_repository(self):
        for target in ("../../shared", "../.."):
            self.setUp()
            self.create({"a": ""}, links={"lib/shared": target})
            self.assertFinds("symlink", "outside of the repository")

    def test_target_that_is_not_in_git(self):
        self.create({"a": ""}, links={"config.yml": "config.local.yml"}, untracked={"config.local.yml": ""})
        self.assertFinds("symlink", "not in git")

    def test_links_that_work_everywhere(self):
        links = {"b": "real/a", "real/c": "../real", "etc/link": "/usr/lib/systemd/x"}
        self.create({"real/a": "", "not-a-link.txt": "/Users/me/data"}, links=links)
        self.assertFindsNothing("symlink")

    def test_real_link_on_disk(self):
        self.create({"a": ""})
        try:
            os.symlink("/home/me/x", self.root / "x")
        except OSError:
            self.skipTest("this system does not allow symbolic links")
        self.git("add", "x")
        self.assertFinds("symlink", "/home/me/x")
