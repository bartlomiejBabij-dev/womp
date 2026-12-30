# womp 🎺

**Works On My PC.** One command that finds what breaks on everyone else's: before CI does, before your teammates do.

[![CI](https://github.com/bartlomiejBabij-dev/womp/actions/workflows/ci.yml/badge.svg)](https://github.com/bartlomiejBabij-dev/womp/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/bartlomiejBabij-dev/womp)](https://github.com/bartlomiejBabij-dev/womp/releases/latest)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

![womp shows four things in a small project that work on one PC only, with the error that others see and the fix](assets/demo.svg)

## Quick start

```sh
pipx install git+https://github.com/bartlomiejBabij-dev/womp
cd your-project
womp
```

No `pipx`? womp is also a single file. All it needs is Python 3.9 or newer, and git:

```sh
curl -fsSLO https://github.com/bartlomiejBabij-dev/womp/releases/latest/download/womp.pyz
python3 womp.pyz your-project
```

With [uv](https://docs.astral.sh/uv/) you do not install anything. This shows what womp finds in a small broken project:

```sh
uvx --from git+https://github.com/bartlomiejBabij-dev/womp womp demo
```

## The problem

The tests pass. You push. CI is red. Or a new colleague writes: "`npm ci` fails, is that normal?"

The cause is usually small and boring:

- You renamed `button.tsx` to `Button.tsx`. macOS and Windows do not care, so git kept the old name. Linux cares.
- A file is on your disk, but an old line in `.gitignore` keeps it out of git.
- `deploy.sh` runs, because *your* copy is executable.
- The API key has been in your shell since 2023. Nobody ever wrote that down.

Your linter is silent, because the code is fine. A fresh clone on your laptop is not enough either, because it is
still your laptop. So you find out the slow way: push, wait, read the log, fix one thing, push again.

## The solution

womp compares what git has, what is on your disk, and what the code asks for. Where these do not fit together, it tells
you what is wrong, **which error the others will see**, and how to fix it.

## Why womp?

- **Useful in the first 30 seconds.** No configuration, no account, no API key, no dependencies.
- **Proof, not opinions.** Every finding is a contradiction between two facts, not a matter of style. In 111 of 119
  popular repositories womp found nothing that breaks. In the other 8 it found [real bugs](#found-in-the-wild).
- **Fast.** Flask takes 0.04 seconds, React a little over 1, and Next.js with its 37,825 files less than 9.
- **All languages in one tool.** JavaScript, TypeScript, Python, Go, Rust, Ruby, Java, C#, PHP, and what holds them
  together: shell scripts, npm scripts, Dockerfiles, Makefiles, lockfiles and CI workflows.
- **It only reads.** A scan changes nothing, sends nothing, and runs nothing of your project.

## What womp finds

`womp` runs 21 checks. These are the errors that you will not see, but others will:

| Check | What it finds | What the others see |
| --- | --- | --- |
| `case-mismatch` | an import or path with different upper/lower case than git has | `Module not found: Can't resolve './components/Button'` |
| `ghost-file` | a file that the code needs, but that is not in git | `ENOENT: no such file or directory` |
| `case-collision` | two file names that are the same on macOS and Windows | `the following paths have collided` |
| `windows-filename` | a file name that Windows refuses, like `aux.c` | `error: invalid path 'aux.c'`, and no clone |
| `symlink` | a symbolic link that points out of the repository | a link to nowhere |
| `not-executable` | a script that is started directly, but is not executable in git | `Permission denied` |
| `crlf-script` | a shell script with Windows line endings | `bash\r: No such file or directory` |
| `bashism` | bash syntax in a script that runs with plain `sh` | `[[: not found`, or silently wrong results |
| `one-os-command` | options that only macOS or only Linux knows, like `sed -i ''` | `sed: can't read` |
| `windows-npm-script` | npm scripts that `cmd.exe` cannot run, like `NODE_ENV=test jest` | `'NODE_ENV' is not recognized` |
| `outside-repo` | a dependency in a folder next to the repository | `open '../ui-kit/package.json'`: no such file |
| `ssh-dependency` | a dependency that is downloaded with your SSH key | `Permission denied (publickey)` |
| `unlisted-dependency` | a package that you installed, but never wrote down | `ModuleNotFoundError`, `Cannot find module` |
| `npm-link` | a forgotten `npm link` | the published package, without your changes |
| `global-tool` | an npm script with a tool that you installed globally | `sh: tsc: command not found` |
| `one-os-lockfile` | a lockfile that was made for one operating system | `Cannot find module @rollup/rollup-linux-x64-gnu` |
| `lockfile` | a lockfile that is out of sync, duplicated or ignored | `npm ci can only install packages when...` |
| `private-registry` | a lockfile that downloads from your company's server | `getaddrinfo ENOTFOUND npm.company.local` |
| `undocumented-env` | a variable that only your shell or your `.env` has | `STRIPE_KEY is undefined` |
| `runtime-mismatch` | `.nvmrc`, Docker, CI and your PC with different versions | features that are missing, bugs that you do not have |
| `home-path` | `/Users/you/...` in the code | `No such file or directory: /Users/you/data.csv` |

`✗` means that it breaks elsewhere, and womp exits with 1. `!` means that it might. With `--strict`, that counts as well.

## Is it enough to scan? Try it as a stranger

`womp try` runs a command the way a stranger would: in a fresh clone of your last commit, with an empty home folder and
without the variables, aliases and virtual environments that you collected over the years. It takes seconds and needs no
Docker. Without a command, womp looks at the project and picks the usual ones.

```console
$ npm test
# pass 1
# fail 0

$ womp try

  womp try  npm ci && npm run test
  a clone of b3001b3, an empty home folder, without 38 variables of your shell
  ────────────────────────────────────────────────────────────────────────
  ...
  Error: STRIPE_KEY is not set
      at Object.<anonymous> (src/pay.js:2:17)
  ...
  # pass 0
  # fail 1
  ────────────────────────────────────────────────────────────────────────
  womp womp. Exit code 1 on the PC of a stranger. (0.7s)

  ? STRIPE_KEY is set in your shell, but not in the shell of a stranger
```

```sh
womp try 'make && make test'     # your own commands
womp try --dirty                 # include changes that are not committed yet
womp try --keep                  # keep the clone, to look around in it
```

It is a clean room, not a safe: the command runs as you, so do not use it for code that you do not trust.

## Never think of it again

**Before every push.** `womp hook` installs a git hook that stops a push when something breaks elsewhere.
`womp hook --remove` removes it.

**In GitHub Actions.** Findings appear next to the lines of a pull request:

```yaml
- uses: actions/checkout@v7
- uses: bartlomiejBabij-dev/womp@v1
```

CI only has what is in git, so it cannot compare that with your disk. Use it together with the hook, not instead of it.

**With [pre-commit](https://pre-commit.com).** Run `pre-commit install --hook-type pre-push` once, after adding this:

```yaml
- repo: https://github.com/bartlomiejBabij-dev/womp
  rev: v1.0.0
  hooks:
    - id: womp
```

**In your own scripts.** `womp --format json` prints everything as JSON. Exit codes: 0 nothing breaks, 1 something does, 2
womp could not run.

## When womp is wrong

Put `womp: ignore` in a comment on that line, or add a line to `.wompignore`:

```sh
windows-npm-script      # a check, everywhere
examples/*              # all checks, in these files
home-path: scripts/*    # one check, in these files
```

Then please [tell us](https://github.com/bartlomiejBabij-dev/womp/issues/new?template=false-alarm.yml). A false alarm is
a bug.

## Found in the wild

On December 26, 2026, womp scanned the newest commit of [119 popular repositories](tools/popular.txt) with 723,591 files.
These are great projects with thousands of eyes on them. If it happens to them, it happens to everybody:

| Project | Line | What happens elsewhere |
| --- | --- | --- |
| Jest | [`{1..499}` in an `sh` script][jest] | On Debian and Ubuntu, one file is called `{1..499}.test.js`. The other 498 are missing. |
| Home Assistant | [`source` in an `sh` script][hass] | `source: not found` on Debian and Ubuntu, and the script stops |
| Storybook | [`[[ $REPLY =~ ... ]]` in an `sh` script][storybook] | You answer `y`, and nothing is deleted |
| Discourse | [`[[ -z ... ]]` in an `sh` script][discourse] | The check for a missing variable never fires, and the script goes on without it |
| Hugo | [`&> /dev/null` in a Makefile][hugo] | "clang-format not found", although it is installed |
| nvm | [`[[ ... =~ ... ]]` in an npm script][nvm] | A check that always passes, no matter what it looks at |
| Cal.com | [`import "../webhooks.tokens"`][calcom] | Git has `Webhooks.tokens.ts`, so Linux cannot find it |
| Gradio | [143 URLs in a `package-lock.json`][gradio] | `npm ci` wants to download from a server in somebody's private network |

[jest]: https://github.com/jestjs/jest/blob/89890de7de2c8375a890720e7a27d085059c758c/benchmarks/test-file-overhead/prepare.sh#L2
[hass]: https://github.com/home-assistant/core/blob/645fd911675c42207394b90971677c23d46378ea/script/bootstrap#L10
[storybook]: https://github.com/storybookjs/storybook/blob/6d462d75cebc8b5cd281d6315a50a397437de03e/scripts/clean-merged-branches.sh#L42
[discourse]: https://github.com/discourse/discourse/blob/0251c030af58829c98771eb4434427f2b7f71fde/spec/regenerate_swagger_docs#L2
[hugo]: https://github.com/gohugoio/hugo/blob/6db7f67a95e7fe431df9c2b83e88aa4befdd832e/internal/warpc/genwebp/deps/clib/Makefile#L87
[nvm]: https://github.com/nvm-sh/nvm/blob/16b74e58f04b71f298642b497ec73409cd7a9443/package.json#L18
[calcom]: https://github.com/calcom/cal.com/blob/f54cedca20f59de526c432f06d26e26ecd71b9ee/packages/features/di/webhooks/services/Webhook.service.ts#L9
[gradio]: https://github.com/gradio-app/gradio/blob/9482133f6e64dfa87af9af30e16c01a877c60395/client/js/package-lock.json#L34

A clone from GitHub shows only half of it. The other half (ignored files, forgotten packages, variables, `npm link`) is
on the disk of the person who wrote the code. That is why womp is made to run on yours.

## Questions

**Isn't that what CI is for?** Yes, and CI is still right when womp is wrong. But CI tells you after the push, one problem
at a time, and only about the systems that it runs on. womp needs a second or two, and does it before you push.

**We use Docker, so we are fine, right?** Better, but not fine. A file that is not in git, a variable that nobody wrote
down and a lockfile with a private server are missing in the container as well.

**What does womp not see?** Everything it has no proof for: paths that are put together at run time, a database that only
you have, a certificate that expired everywhere else. For these, there is `womp try`.

**Why the name?** "Works On My PC", and the sound of a sad trombone when it does not work on theirs.

## Contributing

Something worked on your PC and broke elsewhere? That is the next check.
[Tell the story](https://github.com/bartlomiejBabij-dev/womp/issues/new?template=it-worked-on-my-pc.yml), or write the
check yourself: most of them have 20 to 40 lines, and [CONTRIBUTING.md](CONTRIBUTING.md) shows how.

## License

[MIT](LICENSE)
