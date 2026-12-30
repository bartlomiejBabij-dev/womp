from tests.helpers import RepoTestCase
from womp.findings import RISKY


class CaseMismatch(RepoTestCase):
    def test_import_spelled_differently_than_in_git(self):
        self.create({"src/App.tsx": 'import { B } from "./Button";\n', "src/button.tsx": ""})
        self.assertFinds("case-mismatch", "src/App.tsx:1", 'git has "button.tsx"', "Can't resolve './Button'")

    def test_file_renamed_here_but_not_in_git(self):
        self.create({"src/App.tsx": 'import { B } from "./Button";\n', "src/button.tsx": ""})
        (self.root / "src/button.tsx").rename(self.root / "src/tmp")
        (self.root / "src/tmp").rename(self.root / "src/Button.tsx")
        self.assertFinds("case-mismatch", "git mv -f src/button.tsx src/Button.tsx")

    def test_folder_renamed_here_but_not_in_git(self):
        self.create({"src/App.tsx": 'import x from "./Parts/x";\n', "src/parts/x.ts": ""})
        (self.root / "src/parts").rename(self.root / "src/tmp")
        (self.root / "src/tmp").rename(self.root / "src/Parts")
        self.assertFinds("case-mismatch", 'git has "parts"', "git mv src/parts womp-tmp && git mv womp-tmp src/Parts")

    def test_every_language(self):
        cases = {
            "html": ({"index.html": '<img src="img/Logo.png">\n', "img/logo.png": ""}, "Logo.png"),
            "public folder": ({"src/A.jsx": '<img src="/Logo.svg" />\n', "public/logo.svg": ""}, "Logo.svg"),
            "css": ({"a.css": "b { background: url(img/Bg.png) }\n", "img/bg.png": ""}, "Bg.png"),
            "sass partial": ({"a.scss": '@use "Colors";\n', "_colors.scss": ""}, "Colors"),
            "c": ({"main.c": '#include "Motor.h"\n', "motor.h": ""}, "Motor.h: No such file"),
            "c with folder": ({"main.c": '#include "hw/Motor.h"\n', "include/hw/motor.h": ""}, "hw/Motor.h"),
            "c anywhere": ({"main.c": '#include "hw/Motor.h"\n', "drivers/a/hw/motor.h": ""}, "drivers/a/hw/motor.h"),
            "alias": (
                {
                    "tsconfig.json": '{ // comment\n "compilerOptions": {"baseUrl": ".", "paths": {"#lib/*": ["src/lib/*"]},}}',
                    "src/a.ts": 'import "#lib/Util"\n',
                    "src/lib/util.ts": "",
                },
                "#lib/Util",
            ),
            "alias in a package": (
                {
                    "packages/a/tsconfig.json": '{"compilerOptions": {"paths": {"#/*": ["./*"]}}}',
                    "packages/a/x/a.ts": 'import "#/Util"\n',
                    "packages/a/util.ts": "",
                },
                "#/Util",
            ),
            "default alias": ({"package.json": "{}", "src/a.ts": 'import "@/Util"\n', "src/util.ts": ""}, "@/Util"),
            "typescript with .js": ({"a.ts": 'import "./Util.js"\n', "util.ts": ""}, "./Util.js"),
            "with extension": ({"a.ts": 'import "./Theme.css"\n', "theme.css": ""}, "./Theme.css"),
            "folder with index": ({"a.ts": 'import "./Parts"\n', "parts/index.ts": ""}, "./Parts"),
            "build folder": ({"a.ts": 'import "./Build/x"\n', "build/x.ts": ""}, "./Build/x"),
            "after a try": ({"a.js": 'try { x() } catch {}\nrequire("./Util")\n', "util.js": ""}, "a.js:2"),
            "shell": ({"a.sh": "source ./Lib.sh\n", "lib.sh": ""}, "Lib.sh"),
            "shell without extension": ({"a.sh": "\n. ./Common\n", "common": ""}, "a.sh:2"),
            "npm script": ({"package.json": '{"scripts": {"x": "node Run.js"}}', "run.js": ""}, "Run.js"),
            "ci job": ({".github/workflows/x.yml": "run: python Tool.py\n", "tool.py": ""}, "Tool.py"),
            "dockerfile": ({"Dockerfile": "FROM x\nCOPY Conf.d /etc/\n", "conf.d/a": ""}, "Conf.d"),
        }
        for name, (files, expected) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create(files)
                self.assertFinds("case-mismatch", expected)

    def test_links_in_documentation_are_only_risky(self):
        for name, link in (("README.md", "docs/Guide.md"), ("docs/x/a.md", "../Guide.md#top"), ("docs/b.md", "/docs/Guide.md")):
            with self.subTest(link):
                self.setUp()
                self.create({name: f"\n[guide]({link})\n", "docs/guide.md": ""})
                self.assertFinds("case-mismatch", f"{name}:2", "404 on GitHub", severity=RISKY)

    def test_correct_references(self):
        self.create(
            {
                "src/App.tsx": 'import "./button";\nimport "./Button";\nimport "react";\nimport "./gone";\n// import "./BUTTON"\n',
                "src/button.ts": "",
                "src/other/Button.tsx": "",
                "main.c": '#include "lwip/udp.h"\n',
                "src/Udp.h": "",
                "page.html": '<a href="https://example.com/Logo.png">x</a><img src="{{ Logo }}">\n',
            }
        )
        findings = self.check("case-mismatch")
        self.assertEqual([f.what for f in findings], ['imports "./Button", but git has "button.ts"'])
        self.assertFindsNothing("ghost-file")

    def test_things_that_only_look_like_references(self):
        cases = {
            "comments": {"a.ts": '// import "./Util"\n/* import "./Util" */\n * from "./Util"\n', "a.sh": "# ./Util.ts\n"},
            "other functions": {"a.ts": 'myrequire("./Util"); Array_from("./Util")\n'},
            "pages": {"a.html": '<a href="/Util">x</a><a href="Util">x</a>\n', "util/x.html": ""},
            "other servers": {"a.html": '<img src="//example.com/Util.png">\n', "example.com/util.png": ""},
            "extension we do not know": {"a.ts": 'import "./Data"\n', "Data.xyz": "", "data.ts": ""},
            "alias that leads elsewhere": {
                "package.json": "{}",
                "tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["lib/*"], "*": ["x/*"], "y": "broken"}}}',
                "a.ts": 'import "@/Util"\n',
                "src/util.ts": "",
            },
            "alias of a neighbour": {
                "packages/b/tsconfig.json": '{"compilerOptions": {"paths": {"#/*": ["./*"]}}}',
                "packages/a/tsconfig.json": '{"extends": "x"}',
                "packages/a/a.ts": 'import "#/Util"\n',
                "packages/b/util.ts": "",
            },
            "no project": {"a.ts": 'import "@/Util"\n'},
            "package with a short name": {"package.json": "{}", "a.ts": 'import "x/Util"\n', "src/util.ts": ""},
            "header that exists somewhere": {"a.c": '#include "x/Motor.h"\n', "b/Motor.h": "", "c/x/motor.h": ""},
            "other build stage": {"Dockerfile": "FROM x AS a\nFROM y\nCOPY --from=a /Util.ts /x\n"},
            "output": {"a.sh": "node x.js > ./Util.sh\nrm -f ./Util.sh\ntsc --outFile ./Util.js\n", "util.sh": "", "util.js": ""},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create({"util.ts": "", **files})
                self.assertFindsNothing("case-mismatch")

    def test_two_files_that_differ_by_case(self):
        self.create({"a.ts": 'import "./Util";\n', "util.ts": ""}, untracked={"Util.ts": ""})
        if len(list(self.root.glob("*til.ts"))) == 2:  # only possible on Linux
            self.assertFinds("ghost-file", "Util.ts")
            self.assertFindsNothing("case-mismatch")

    def test_tests_of_other_tools_are_broken_on_purpose(self):
        self.create({"test/cases/case-sensitive/index.js": 'import "./A"\n', "test/cases/case-sensitive/a.js": ""})
        self.assertFindsNothing("case-mismatch")


class GhostFile(RepoTestCase):
    def test_ignored_file_is_imported(self):
        self.create(
            {"src/a.ts": 'import "./settings.local";\n', ".gitignore": "node_modules\n*.local.ts\n"},
            untracked={"src/settings.local.ts": ""},
        )
        self.assertFinds("ghost-file", "src/a.ts:1", ".gitignore:2", "commit src/settings.local.ts")
        self.assertFindsNothing("case-mismatch")

    def test_there_is_an_example(self):
        self.create({"a.ts": 'import "./settings";\n', "settings.example.ts": ""}, untracked={"settings.ts": ""})
        self.assertFinds("ghost-file", "settings.ts")

    def test_file_was_never_added(self):
        self.create({"src/a.ts": 'import "./new";\n'}, untracked={"src/new.ts": ""})
        self.assertFinds("ghost-file", "never added to git", "git add src/new.ts")

    def test_index_of_a_folder(self):
        for code, index in (('import "./parts"', "parts/index.ts"), ('import "."', "index.ts")):
            with self.subTest(code):
                self.setUp()
                self.create({"a.ts": code, "parts/x.ts": ""}, untracked={index: ""})
                self.assertFinds("ghost-file", f"git add {index}")
        self.setUp()
        self.create({"a.ts": 'import "./lib"', "lib/package.json": "{}"}, untracked={"lib/index.js": ""})
        self.assertFindsNothing("ghost-file")  # package.json may point somewhere else

    def test_python_modules(self):
        cases = {
            "module": ("import secret_settings\n", "secret_settings.py", "'secret_settings'"),
            "package": ("import helpers.text\n", "helpers/text.py", "'helpers.text'"),
            "from package": ("from app import local\n", "app/local.py", "'app.local'"),
            "relative": ("from . import local\n", "app/local.py", "'.local'"),
            "relative module": ("from .local import x\n", "app/local.py", "'.local'"),
            "other error": ("\ntry:\n    import local\nexcept KeyError:\n    pass\n", "local.py", "'local'"),
            "condition": ("\nif x:\n    import local\n", "local.py", "'local'"),
        }
        for name, (code, missing, expected) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.create({"app/__init__.py": "", "app/main.py": code}, untracked={missing: ""})
                self.assertFinds("ghost-file", "app/main.py:", expected)

    def test_python_names_that_are_not_modules(self):
        self.create(
            {
                "app/__init__.py": "from app.config import *\nlocal = 1\n",
                "app/config.py": "",
                "a.py": "from app import Config, local\n",
                "app/b.py": "from . import other\n",
            },
            untracked={"app/local.py": "", "other.py": ""},
        )
        self.assertFindsNothing("ghost-file")
        self.assertFindsNothing("case-mismatch")

    def test_python_package_is_reported_once(self):
        self.create({"a.py": "from helpers import text\n"}, untracked={"helpers/__init__.py": "", "helpers/text.py": ""})
        self.assertFinds("ghost-file", "'helpers'")

    def test_python_imports_with_a_fallback(self):
        self.create(
            {
                "a.py": "try:\n    import local\nexcept ImportError:\n    local = None\n",
                "b.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import local\n",
                "d.py": "try:\n    import local\nexcept:\n    pass\n",
                "c.py": "def broken(:\n    import local\n",
            },
            untracked={"local.py": ""},
        )
        self.assertFindsNothing("ghost-file")

    def test_docker_and_compose(self):
        self.create(
            {
                "Dockerfile": "FROM x\nCOPY --chown=me . .\nCOPY package.json \\\n  certs/dev.pem /app/\n",
                "package.json": "{}",
                "compose.yml": "services:\n  web:\n    env_file: prod.env\n    volumes:\n      - ./my.cnf:/etc/my.cnf\n",
            },
            untracked={"certs/dev.pem": "x", "prod.env": "A=1", "my.cnf": "x"},
        )
        places = {finding.place: finding.what for finding in self.check("ghost-file")}
        self.assertEqual(set(places), {"Dockerfile:4", "compose.yml:3", "compose.yml:5"})

    def test_docker_wildcards(self):
        self.create({"Dockerfile": "FROM x\nCOPY *.pem certs/*.crt /x/\n", "certs/a.crt": ""}, untracked={"dev.pem": "", "certs/b.crt": ""})
        self.assertFinds("ghost-file", "Dockerfile:2", "dev.pem")

    def test_env_file_for_compose(self):
        files = {"compose.yml": "services:\n  web:\n    env_file: .env\n"}
        self.create(files, untracked={".env": "A=1"})
        self.assertFinds("ghost-file", "compose.yml:3")
        self.write({".env.example": ""})
        self.git("add", ".env.example")
        self.assertFindsNothing("ghost-file")
        self.write({"compose.yml": files["compose.yml"].replace(".env", "prod.env"), "prod.env": ""})
        self.assertFinds("ghost-file", "prod.env")

    def test_scripts_with_a_plan_b(self):
        code = "source ./.env\nif [ -f ./secrets ]; then\n  . ./secrets\nfi\n"
        self.create({"a.sh": code}, untracked={".env": "", "secrets": ""})
        self.assertFindsNothing("ghost-file")

    def test_file_that_is_opened_at_runtime(self):
        self.create({"load.py": 'data = json.load(open("data/users.json"))\n'}, untracked={"data/users.json": "[]"})
        self.assertFinds("ghost-file", "data/users.json", severity=RISKY)
        self.write({"load.py": 'print("data/users.json")\nurl("data/users.json")\nopen("http://x/data/users.json")\n'})
        self.assertFindsNothing("ghost-file")

    def test_ignored_folders(self):
        cases = {"src/api_client": False, "api_client/": False, "src/config/": True, "secrets": True}
        for rule, is_personal in cases.items():
            with self.subTest(rule):
                self.setUp()
                folder = "src/" + rule.strip("/").split("/")[-1]
                self.create({"a.ts": f'import "./{folder}/x";\n', ".gitignore": rule}, untracked={f"{folder}/x.ts": ""})
                self.assertEqual(len(self.check("ghost-file")), is_personal)

    def test_things_that_a_stranger_can_create(self):
        self.create(
            {
                ".gitignore": "dist/\n*.pb.ts\nout.json\n",
                "a.ts": 'import "./dist/x";\nimport "./api.pb";\nimport "./gen/y";\nimport "./made";\n',
                "b.py": 'if os.path.exists("cache.json"):\n    x = open("cache.json")\nopen("out.json", "w")\n',
                "c.js": 'let x; try { x = require("./maybe") } catch {}\n',
            },
            untracked={
                "dist/x.ts": "",
                "api.pb.ts": "",
                "gen/y.ts": "",
                "made.ts": "// This file is generated. Do not edit.\n",
                "cache.json": "",
                "out.json": "",
                "maybe.js": "",
            },
        )
        self.assertFindsNothing("ghost-file")

    def test_symlinked_folder(self):
        self.create({"a.ts": 'import "./linked/x";\n', "real/x.ts": ""}, links={"linked": "real"})
        self.write({"linked/x.ts": ""})  # what the link looks like when it is checked out
        self.assertFindsNothing("ghost-file")

    def test_broken_for_everybody(self):
        self.create({"a.ts": 'import "./does-not-exist";\n'})
        self.assertFindsNothing("ghost-file")
