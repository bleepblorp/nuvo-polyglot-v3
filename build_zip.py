#!/usr/bin/env python3
"""Build a sideload-ready zip of the nuvo-polyglot-v3 project for PG3x.

Excludes: .git, tests, __pycache__, .pytest_cache, .venv, .hermes,
*.egg-info, build, dist, uv.lock, *.pyc.
"""
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path("/home/bertram/projects/nuvo-polyglot-v3")
OUT = ROOT / "nuvo-polyglot-v3-0.2.0.zip"

EXCLUDE_DIRS = {
    ".git", ".pytest_cache", ".venv", ".hermes", ".mypy_cache",
    "__pycache__", "tests", "build", "dist",
    "node_modules",
}
EXCLUDE_FILES = {
    "uv.lock",
}
EXCLUDE_EXTS = {".pyc", ".pyo", ".egg-info"}


def should_skip(path: Path) -> bool:
    parts = set(path.relative_to(ROOT).parts)
    if parts & EXCLUDE_DIRS:
        return True
    if path.name in EXCLUDE_FILES:
        return True
    if any(path.name.endswith(ext) for ext in EXCLUDE_EXTS):
        return True
    return False


def main():
    files = []
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        if should_skip(p):
            continue
        files.append(p)
    print(f"Including {len(files)} files:")
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            arc = p.relative_to(ROOT)
            zf.write(p, arcname=str(arc))
            print(f"  {arc}")
    print(f"\nWrote {OUT} ({OUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
