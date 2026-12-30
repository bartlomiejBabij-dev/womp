# Security

## What womp does on your computer

- A scan only reads. It starts `git`, and `node --version` if the project pins a version of Node. It never runs code of the
  project, not even if git is configured to do so (`core.fsmonitor`), and it never uses the network.
- womp reads the *names* of variables in your shell and in `.env` files. It never prints their values.
- `womp try` runs the command that you give it, or the usual test command of the project. It runs as you, with access to
  your files. An empty home folder helps to find mistakes, it does not protect you. Do not use it for code that you do not
  trust.

## Report a vulnerability

Please do not open a public issue. Use
[private reporting](https://github.com/bartlomiejBabij-dev/womp/security/advisories/new) instead. Only the newest version
gets fixes.
