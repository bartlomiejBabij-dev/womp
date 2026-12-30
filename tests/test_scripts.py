from tests.helpers import RepoTestCase
from womp.findings import RISKY

SCRIPT = "#!/bin/sh\necho hi\n"


class NotExecutable(RepoTestCase):
    def test_every_way_to_start_a_script(self):
        cases = {
            "github": {".github/workflows/a.yml": "jobs:\n  a:\n    steps:\n      - run: ./run.sh --fast\n"},
            "github block": {".github/workflows/a.yml": "steps:\n  - name: x\n    run: |\n      cd .\n      ./run.sh\n"},
            "gitlab": {".gitlab-ci.yml": "test:\n  script:\n  - npm ci\n  - ./run.sh\n"},
            "circleci": {".circleci/config.yml": "steps:\n  - run:\n      name: x\n      command: ./run.sh\n"},
            "makefile": {"Makefile": "all:\n\t@FOO=1 ./run.sh && echo done\n"},
            "npm": {"package.json": '{"scripts": {"postinstall": "./run.sh"}}'},
            "script": {"other.sh": "set -e\nif ./run.sh; then exit; fi\n"},
            "readme": {"README.md": "Just type\n\n```console\n$ ./run.sh\nhi\n```\n"},
            "docker": {"Dockerfile": 'FROM x\nCOPY run.sh /\nENTRYPOINT ["/run.sh"]\n'},
            "docker cmd": {"Dockerfile": "FROM x\nCOPY run.sh /\nCMD ./run.sh\n"},
            "chmod of another script": {"Makefile": "all:\n\tchmod +x other/*.sh\n\t./run.sh\n"},
            "variable in another file": {"Makefile": "all:\n\t./run.sh\n", "a.sh": 'for f in *; do chmod +x "$f"; done\n'},
            "other folder": {"a.sh": "cd sub\n./run.sh\n", "sub/run.sh": SCRIPT},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create({**files, "run.sh": SCRIPT})
                self.assertFinds("not-executable", "run.sh", next(iter(files)), "git update-index --chmod=+x run.sh")

    def test_scripts_that_are_fine(self):
        callers = {
            "lists of paths": {".github/workflows/a.yml": "on:\n  push:\n    paths:\n      - scripts/run.sh\n"},
            "run by bash": {"Makefile": "all:\n\tbash scripts/run.sh\n\tx=$(sh scripts/run.sh)\n"},
            "chmod": {"Makefile": "all:\n\tchmod +x scripts/*.sh\n\tscripts/run.sh\n"},
            "chmod in a loop": {"a.sh": 'for f in scripts/*; do chmod +x "$f"; done\nscripts/run.sh\n'},
            "chmod after find": {"a.sh": "find . -name x | xargs chmod +x\nscripts/run.sh\n"},
            "chmod by find": {"a.sh": "find . -name x -exec chmod +x {} \\;\nscripts/run.sh\n"},
            "chmod in Dockerfile": {"Dockerfile": "FROM x\nRUN chmod 755 /run.sh\nENTRYPOINT /run.sh\n"},
            "arguments": {"README.md": "```sh\ndeno run -A \\\n  scripts/run.sh\n```\n"},
            "text": {"a.sh": 'echo "\nscripts/run.sh"\n# scripts/run.sh\ncat <<EOF\nscripts/run.sh\nEOF\n'},
        }
        for name, files in callers.items():
            with self.subTest(name):
                self.setUp()
                self.create({**files, "scripts/run.sh": SCRIPT})
                self.assertFindsNothing("not-executable")

    def test_executable_and_missing_scripts(self):
        files = {
            "Makefile": "all:\n\t./run.sh\n\t./generated.sh\n",
            "Dockerfile": "FROM x\nENTRYPOINT /run.sh\n",
            "a.sh": "ls \\\n  docs/a.txt\ndocs/a.txt\n",
            "docs/a.txt": "",
            "run.sh": SCRIPT,
        }
        self.create(files, executable=["run.sh"])
        self.assertFindsNothing("not-executable")

    def test_script_with_the_same_name_in_another_folder(self):
        self.create({"a.sh": "cd sub && ./run.sh\n", "run.sh": SCRIPT, "sub/run.sh": SCRIPT}, executable=["sub/run.sh"])
        self.assertFindsNothing("not-executable")
        self.write({"a.sh": "./run.sh\n"})
        self.assertFinds("not-executable", "run.sh")
        self.create({"a.sh": "cd sub && ./run.sh\n"})
        self.git("mv", "sub/run.sh", "sub/walk.sh")
        self.assertFinds("not-executable", "run.sh")


class CrlfScript(RepoTestCase):
    def test_saved_with_windows_line_endings(self):
        self.create({"run.sh": b"#!/bin/sh\r\necho hi\r\n", "Dockerfile": "FROM x\nENTRYPOINT /run.sh\n"})
        self.assertFinds("crlf-script", "run.sh:1", "bash\\r")

    def test_container_script_without_gitattributes(self):
        self.create({"Dockerfile": 'FROM x\nENTRYPOINT ["/start.sh"]\n', "docker/start.sh": SCRIPT, "a.sh": SCRIPT})
        self.assertFinds("crlf-script", "exec /start.sh", severity=RISKY)
        self.write({".gitattributes": "*.sh text eol=lf\n"})
        self.assertFindsNothing("crlf-script")

    def test_arguments_of_an_entrypoint_are_not_programs(self):
        script = "#!/usr/bin/env python\n"
        self.create({"Dockerfile": 'FROM x\nENTRYPOINT ["python3"]\nCMD ["manage.py"]\n', "manage.py": script})
        self.assertFindsNothing("crlf-script")

    def test_other_programs_in_a_container(self):
        self.create({"Dockerfile": 'FROM x\nENTRYPOINT ["/app"]\n', "app": "not a script\n"})
        self.assertFindsNothing("crlf-script")


class Bashism(RepoTestCase):
    def test_syntax_that_only_bash_has(self):
        snippets = {
            "[[ ... ]]": 'if [[ -z "$1" ]]; then exit; fi',
            "source": "source .venv/bin/activate",
            "an array": "files=(a b c)",
            "function f": "function hello {",
            "<<<": "grep x <<< $text",
            "&>": "command -v git &> /dev/null",
            "${x//a/b}": 'echo "${name//a/b}"',
            "<(...)": "diff <(ls) x",
            "pushd": "pushd build",
            "{1..9}": "for i in {1..5}; do echo; done",
        }
        for name, code in snippets.items():
            with self.subTest(name):
                self.setUp()
                self.create({"run.sh": f"#!/usr/bin/env sh\n\n{code}\n"})
                self.assertFinds("bashism", "run.sh:3", f"runs with sh, but uses {name} from bash", "#!/usr/bin/env bash")

    def test_makefile_and_npm(self):
        self.create(
            {
                "Makefile": "V := $(X)\nall:\n\t@if [[ $$A == b ]]; then echo; fi\n",
                "package.json": '{"scripts": {\n"build": "tsc",\n"x": "source .env && node ."}}',
            }
        )
        make, npm = self.check("bashism")
        self.assertEqual((make.place, npm.place), ("Makefile:3", "package.json:3"))
        self.assertEqual(npm.what, 'script "x" uses source from bash, but npm runs it with sh')
        self.assertTrue(npm.they_see.startswith("sh: source: not found"))
        self.assertTrue(make.they_see.startswith("sh: Syntax error"))

    def test_code_that_is_fine(self):
        self.create(
            {
                "bash.sh": "#!/bin/bash\n[[ a ]]\n",
                "posix.sh": "#!/bin/sh\n# [[ a ]]\necho '[[ a ]] <<< &> {1..9}'\n[ a ] && . ./x 2>&1\ncase x in [[:space:]]*) ;; esac\n"
                "awk '{ last=(n == 2) }'\ntmux start \\; source x\ncat <<EOF\n[[ a ]]\nEOF\n",
                "both.sh": '#!/bin/sh\nif [ -n "$BASH_VERSION" ]; then\n  source x\nfi\n',
                "alpine.sh": "#!/bin/sh\n[[ a ]]\n",
                "Dockerfile": "FROM alpine\nCOPY alpine.sh /\n",
                "Makefile": "SHELL := /bin/bash\nall:\n\t[[ a ]]\n",
                "sub/justfile": "x:\n    #!/usr/bin/env bash\n    [[ a ]]\n",
            }
        )
        self.assertFindsNothing("bashism")


class OneOsCommand(RepoTestCase):
    def test_options_that_differ(self):
        cases = {
            "sed -i ''": ("sed -i '' 's/a/b/' x", "macOS"),
            "sed -i": ("sed -i 's/a/b/' x; sed -i 's/c/d/' x; date -d yesterday", "Linux"),
            "date -v": ("date -v-1d", "macOS"),
            "date -d": ("date -d yesterday", "Linux"),
            "stat -c": ("stat -c %s x", "Linux"),
            "grep -P": ("grep -oP '\\d+' x", "Linux"),
            "pbcopy": ("cat x | pbcopy", "macOS"),
        }
        for name, (command, system) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create({"Makefile": f"all:\n\t{command}\n"})
                other = {"macOS": "Linux", "Linux": "macOS"}[system]
                expected = "Makefile:2", f"`{name}` works on {system} only", f"different result, on {other}"
                self.assertFinds("one-os-command", *expected, severity=RISKY)

    def test_only_scripts_that_people_are_told_to_run(self):
        code = "sed -i s/a/b/ x\n"
        readme = "```sh\n./dev.sh\ndocker run x start.sh\n```\n"
        files = {"server.sh": code, "dev.sh": code, "start.sh": code, "README.md": readme, "Dockerfile": "FROM x\nCOPY start.sh /\n"}
        self.create(files)
        self.assertFinds("one-os-command", "dev.sh:1", severity=RISKY)

    def test_code_that_is_fine(self):
        self.create(
            {
                "Makefile": "all:\n\tsed -i.bak s/a/b/ x\n\tstat -c %s x || stat -f %z x\n",
                "package.json": '{"scripts": {"a": "[ `uname` = Darwin ] && date -v-1d"}}',
            }
        )
        self.assertFindsNothing("one-os-command")


class WindowsNpmScript(RepoTestCase):
    def test_all_scripts_in_one_finding(self):
        self.create(
            {
                "package.json": '{"scripts": {"dev": "NODE_ENV=x vite", "clean": "rm -rf dist", "fmt": "prettier \'src/**\'"}}',
                "packages/a/package.json": '{"scripts": {"build": "mkdir -p out && tsc"}}',
            }
        )
        labels = "dev (NODE_ENV=x), clean (rm), fmt ('...') and 1 more"
        self.assertFinds("windows-npm-script", labels, "'NODE_ENV' is not recognized", severity=RISKY)

    def test_single_quotes(self):
        self.create({"package.json": '{"scripts": {"fmt": "prettier \'src/**\'"}}'})
        self.assertFinds("windows-npm-script", "cmd.exe does not know single quotes", severity=RISKY)

    def test_scripts_that_work_everywhere(self):
        self.create({"package.json": '{"scripts": {"a": "cross-env A=1 vite && rimraf x", "b": "echo \'a b\'", "c": "tsc -p ."}}'})
        self.assertFindsNothing("windows-npm-script")

    def test_projects_with_their_own_shell(self):
        cases = {
            "npm": {"package.json": '{"scripts": {"a": "rm -rf x"}}', ".npmrc": "script-shell=bash\n"},
            "yarn": {"package.json": '{"scripts": {"a": "rm -rf x"}}', ".yarnrc.yml": ""},
            "not for Windows": {"package.json": '{"os": ["linux", "darwin"], "scripts": {"a": "rm -rf x"}}'},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create(files)
                self.assertFindsNothing("windows-npm-script")
