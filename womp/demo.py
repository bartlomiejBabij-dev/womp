"""`womp demo`: a small project with typical problems, so that nobody has to break their own."""

from __future__ import annotations

import argparse
import shutil
import tempfile
from pathlib import Path
from typing import List

from womp.repo import git

FILES = {
    ".gitignore": "node_modules/\n.env\n*.local.ts\n",
    ".env": "DATABASE_URL=postgres://localhost/shop\nPAYMENT_KEY=only-on-my-pc\n",
    ".env.example": "DATABASE_URL=\n",
    ".nvmrc": "22\n",
    "Dockerfile": 'FROM node:18\nWORKDIR /app\nCOPY . .\nRUN npm install\nCMD ["npm", "start"]\n',
    "package.json": """\
{
  "name": "shop",
  "private": true,
  "scripts": {
    "build": "tsc && vite build",
    "start": "node dist/server.js"
  },
  "dependencies": {
    "react": "^19.0.0",
    "ui-kit": "file:../ui-kit"
  },
  "devDependencies": {
    "vite": "^7.0.0"
  }
}
""",
    "package-lock.json": """\
{
  "name": "shop",
  "lockfileVersion": 3,
  "requires": true,
  "packages": {
    "": {
      "name": "shop",
      "dependencies": { "react": "^19.0.0", "ui-kit": "file:../ui-kit" },
      "devDependencies": { "vite": "^7.0.0" }
    },
    "../ui-kit": { "version": "1.0.0" },
    "node_modules/react": { "version": "19.0.0" },
    "node_modules/ui-kit": { "resolved": "../ui-kit", "link": true },
    "node_modules/vite": { "version": "7.0.0", "dev": true }
  }
}
""",
    "src/App.tsx": """\
import { Button } from "./components/Button";
import { settings } from "./settings.local";

export const App = () => <Button label={settings.title} />;
""",
    "src/components/button.tsx": "export const Button = ({ label }: { label: string }) => <button>{label}</button>;\n",
    "src/settings.local.ts": 'export const settings = { title: "It works!" };\n',
    "src/pay.ts": """\
export const database = process.env.DATABASE_URL;
export const paymentKey = process.env.PAYMENT_KEY;
""",
    "scripts/deploy.sh": "#!/usr/bin/env bash\nset -euo pipefail\nnpm run build\n",
    ".github/workflows/ci.yml": """\
on: push
jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - run: ./scripts/deploy.sh
""",
}


def build(root: Path) -> Path:
    """Create the project. It is what you get after a few busy weeks on a Mac or on Windows."""
    repo = root / "shop"
    for name, content in FILES.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())
    git("init", "--quiet", cwd=repo)
    git("add", "--all", cwd=repo)
    git("update-index", "--chmod=-x", "scripts/deploy.sh", cwd=repo)
    # Renamed on a disk that ignores case: git keeps the old name and says nothing.
    components = repo / "src" / "components"
    (components / "button.tsx").rename(components / "womp-tmp")
    (components / "womp-tmp").rename(components / "Button.tsx")
    return repo


def main(argv: List[str]) -> int:
    from womp.cli import scan

    argparse.ArgumentParser(prog="womp demo", description="Look at a small broken project.").parse_args(argv)
    folder = tempfile.mkdtemp(prefix="womp-demo-")
    try:
        scan([str(build(Path(folder)))])
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print("  That was a demo in a temporary folder. Now go to one of your own projects and type: womp\n")
    return 0
