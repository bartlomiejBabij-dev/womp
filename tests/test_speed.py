import time

from tests.helpers import RepoTestCase
from womp.findings import CHECKS, run_checks
from womp.repo import Repo

#: Files that once made a regular expression of womp run for ages, or crashed a check.
NASTY = {
    ".github/workflows/a.yml": ["\t", " ", "-", "a", "- "],
    "requirements.txt": ["\n", "\n\t"],
    "go.work": ["\n", "\r\n"],
    "docker-compose.yml": ["\n"],
    "package.json": ['\\"', '"\\', "[", "/*"],
    "a.ipynb": ['"\\', "["],
    "a.md": ["](", "[a](", "```sh\n"],
    "a.sh": ["<<a\n", "./a.sh ", "'", '"', "\\\n"],
    ".nvmrc": ["1", "1."],
    "a.js": ["{A", "import ", "from ", "require("],
}


class Speed(RepoTestCase):
    def test_nasty_files(self):
        for name, fragments in NASTY.items():
            self.setUp()
            self.create({name: "", "a.sh": "echo\n"}, untracked={".env": "A=1", "b.py": "", "b.json": ""})
            for fragment in fragments:
                with self.subTest(name=name, fragment=fragment):
                    self.write({name: fragment * (30_000 // len(fragment))})
                    started = time.perf_counter()
                    _, crashes = run_checks(Repo(self.root), CHECKS)
                    self.assertEqual(crashes, [])
                    self.assertLess(time.perf_counter() - started, 3)
