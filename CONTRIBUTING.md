# Contributing

Thank you for making "works on my PC" a little rarer. Small pull requests are the best ones, and first ones are welcome.

## Set up

There is nothing to install. You need Python 3.9 or newer, and git.

```sh
git clone https://github.com/bartlomiejBabij-dev/womp
cd womp
make test                        # or: python3 -m unittest discover -s tests -t .
python3 -m womp ../some-project  # try your copy on something real
```

## The one rule

**A finding needs proof.** womp is only useful as long as people trust it, and one false alarm costs more trust than ten
good findings earn. So a check always compares two facts, for example "line 3 imports this file" and "git does not have
this file". If a check could be wrong about a normal project, it has to be silent.

- `breaks(...)`: this fails on another computer, and you can say how. It stops a push.
- `risky(...)`: this fails on some computers, or some day. It is only shown.

Style and taste belong into a linter.

## Where things are

| Place | What it does |
| --- | --- |
| `womp/checks/` | the checks, one module per topic |
| `womp/repo.py` | what git has and what is on the disk: `modes`, `text()`, `named()`, `only_yours()`, `ignore_rule()` |
| `womp/shell.py` | finds shell code in scripts, Dockerfiles, Makefiles, npm scripts and workflows |
| `womp/stranger.py` | `womp try` |
| `tests/helpers.py` | builds small repositories for tests |

## Write a check

A check is a function that gets a `Repo` and yields findings. This is a complete one:

```python
@check("big-file", "A file that is too large for GitHub")
def big_file(repo: Repo) -> Iterator[Finding]:
    for path in repo.modes:
        size = os.path.getsize(repo.root / path) if repo.on_disk(path) else 0
        if size > 100 * 2**20:
            yield breaks(
                path,
                0,  # the line, or 0 for the whole file
                f"has {size // 2**20} MB, more than GitHub accepts",
                "remote: error: this exceeds GitHub's file size limit of 100.00 MB",
                f"git lfs migrate import --include={quoted(path)}",
            )
```

The last three texts are what is wrong, the error that the others see (please copy a real one), and a fix to paste.

Then:

1. Write a test that it finds the problem, and at least as many tests for things that look similar and are fine:

   ```python
   class BigFile(RepoTestCase):
       def test_small_file(self):
           self.create({"a.bin": "small"})
           self.assertFindsNothing("big-file")
   ```

2. Add a line to the table in the README. A test reminds you if you forget.
3. Look for false alarms in 119 popular repositories. The first run downloads about 15 GB, later ones take a minute or two:

   ```sh
   python3 -m tools.popular ~/popular-repositories --only big-file
   ```

   Read every single finding. Each false one is a new test.

## Rules for the code

- Only the standard library, and nothing newer than Python 3.9. womp has to run on the computer of somebody who has
  nothing installed.
- A scan never changes a file, never uses the network, and never runs anything of the project.
- It has to work on Linux, macOS and Windows. CI tests all three.
- Large repositories stay fast. Look for a plain text with `in` before you use a regular expression, and avoid patterns
  that can backtrack. `tests/test_speed.py` has some nasty files.
- Short, plain English in all messages. They are read by people who are already annoyed.

## Release

For maintainers:

1. Change the version in `womp/__init__.py`, and describe the changes in `CHANGELOG.md`.
2. Create a release on GitHub with a tag like `v1.2.0`.

The workflow in `.github/workflows/release.yml` tests it, builds the files, adds them to the release and moves the tag
`v1`, which the GitHub Action uses. If the repository variable `PUBLISH_TO_PYPI` is `true`, it goes to PyPI as well.

## Be kind

Everybody here has broken a build. Assume good intentions, criticize code and not people, and help newcomers.
