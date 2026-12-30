from tests.helpers import RepoTestCase
from womp.repo import Repo, line_at
from womp.shell import shell_code, unquoted


class ShellCode(RepoTestCase):
    def assertRuns(self, files, expected):
        """`expected`: every line of code and the number of the line that it is in."""
        self.create(files)
        repo = Repo(self.root)
        found = {}
        for path, shells in shell_code(repo).items():
            for shell in shells:
                start = 0
                for line in shell.code.split("\n"):
                    if line.strip():
                        position = shell.position(start + len(line) - len(line.lstrip()))
                        found[line.strip()] = line_at(repo.text(path), position)
                    start += len(line) + 1
        self.assertEqual(found, expected)

    def test_script(self):
        text = "#!/bin/sh\necho 1 # comment\necho 2 \\\n  more\ncat <<EOF\nnot code\nEOF\necho '#' $# ${#x}\n"
        lines = {"echo 1": 2, "echo 2     more": 3, "cat <<EOF": 5, "EOF": 7, "echo '#' $# ${#x}": 8}
        self.assertRuns({"a.sh": text}, lines)

    def test_things_that_look_like_here_documents(self):
        text = "EOF\nx=$((1 << n))\ngrep a <<< EOF\ncat <<EOF"
        self.assertRuns({"a.sh": text}, {"EOF": 1, "x=$((1 << n))": 2, "grep a <<< EOF": 3, "cat <<EOF": 4})

    def test_script_without_an_extension(self):
        self.create({"run": "#!/usr/bin/env bash\nls\n", "tool": "#!/usr/bin/env python\nls\n"}, executable=["run", "tool"])
        self.assertEqual(list(shell_code(Repo(self.root))), ["run"])

    def test_makefile(self):
        text = "x := $(shell ls)\nall: a b\n\t@echo $$HOME\n\t-rm x\nifdef Y\n\tls\nendif\n"
        self.assertRuns({"Makefile": text}, {"echo  $HOME": 3, "rm x": 4, "ls": 6})

    def test_workflow(self):
        text = """\
on:
  push:
    paths:
      - ./not-a-command.sh
jobs:
  a:
    steps:
      - name: ./not-a-command.sh
        run: one
      - run: |
          two  # comment

          three
        env:
          X: ./not-a-command.sh
      - uses: x/y
        with:
          run: four
"""
        self.assertRuns({".github/workflows/a.yml": text}, {"one": 9, "two": 11, "three": 13, "four": 18})

    def test_gitlab(self):
        text = "a:\n  script:\n    - one\n    - two\n  only:\n    - main\nb:\n  before_script:\n  - three\n  image: x\n"
        self.assertRuns({".gitlab-ci.yml": text}, {"one": 3, "two": 4, "three": 9})

    def test_dockerfile(self):
        text = "FROM x\nRUN --mount=type=cache a && \\\n  # comment\n  b\nCOPY c d\n"
        self.create({"Dockerfile": text})
        (shell,) = shell_code(Repo(self.root))["Dockerfile"]
        self.assertEqual(shell.code.split(), ["a", "&&", "b"])

    def test_readme(self):
        text = "Text\n```sh\none # comment\n```\n```console\n$ two\noutput\n```\n```python\nthree\n```\n"
        self.assertRuns({"README.md": text}, {"one": 3, "two": 6})

    def test_npm_scripts(self):
        text = '{\n "x": 1,\n "scripts": {\n  "build:all": "tsc",\n  "test": "jest"\n }\n}'
        self.assertRuns({"package.json": text}, {"tsc": 4, "jest": 5})

    def test_unquoted(self):
        code = """a 'b c' "d $(e) ${f}" \\' g"""
        self.assertEqual(unquoted(code).split(), ["a", "$(e)", "${f}", "g"])
        self.assertEqual(len(unquoted(code)), len(code))
