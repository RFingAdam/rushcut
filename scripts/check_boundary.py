#!/usr/bin/env python3
"""Fail if private product code or terms land in this public repo.

Rushcut is the generic editing bridge. Clip selection, ranking and channel
specifics live elsewhere. Terms are stored as SHA-256 hashes so this file does
not publish the words it guards against.

Add a term:  python scripts/check_boundary.py --hash "word"
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BLOCKED_FILENAMES = {"highlights.py", "propose.py", "shorts.py"}

BLOCKED_TERM_HASHES = {
    "5f0da3ea850a2438c9dd40af234c7ce5858c077228872bbfeb6f8b06dc9a293e",
    "a92b7a6a88cf096bc7264dc1f334f64328084b6f3f2ad40b6fb6bd133da8fb1e",
    "ac6fd1e618ae39b4148ed534ecbf735d5a1185512b8923ede325a2171c0ac388",
    "bdd65dcd9f231498fa89dad79b0e7263536b90125bd7f2a4900c5f7e23552a10",
    "c810fb4ec91b45400213adbaae0464ac06bdac495740c54c5c30506d2d1b36ba",
    "d02425c564fbcc3a24fa78ccc2ea9b4d81e527b0b9a45c97a6f0f5be720628e1",
    "e520cdec7d2383a4aaffca8958b8fd8e2f4444f477b533d404de92db1cdf5399",
}

# Personal drive paths. A path under a drive root whose first folder is a
# person's name (hashed, like the terms above), or under Users\<name> with a
# real-looking account name, belongs to one machine and must not be published.
PERSONAL_DIR_HASHES = {
    "f7f376a1fcd0d0e11a10ed1b6577c99784d3a6bbe669b1d13fae43eb64634f6e",
}
GENERIC_USER_DIRS = {"public", "default", "user", "username", "you", "name", "me", "example"}
DRIVE_PATH = re.compile(r"\b[a-z]:(?:\\{1,2}|/)([^\\/\s'\"`<>:]+)(?:(?:\\{1,2}|/)([^\\/\s'\"`<>:]+))?")
TOKEN = re.compile(r"[a-z0-9_]+")
# Only two directors ship in this repo: the open `basic` director and the thin
# `hosted` client. The other files under directors/ are the package init and
# basic's private helpers; they must not become directors themselves.
DIRECTORS_DIR = "server/rushcut/directors/"
SHIPPED_DIRECTORS = {
    "basic.py": ("basic", "rushcut.directors.basic:BasicDirector"),
    "hosted.py": ("hosted", "rushcut.directors.hosted:HostedDirector"),
}
DIRECTOR_HELPERS = {"__init__.py", "heuristics.py", "llm.py"}
DIRECTOR_METHODS = {"plan", "refine"}
ENTRY_POINT_GROUP = "rushcut.directors"

SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".ico", ".gif", ".webp", ".dll", ".zip", ".ttf"}


def term_hash(word: str) -> str:
    return hashlib.sha256(word.strip().lower().encode("utf-8")).hexdigest()


def personal_drive_path(line: str) -> bool:
    for match in DRIVE_PATH.finditer(line):
        first, second = match.group(1), match.group(2)
        if term_hash(first) in PERSONAL_DIR_HASHES:
            return True
        if first == "users" and second and second not in GENERIC_USER_DIRS:
            return True
    return False


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [line for line in out.splitlines() if line]


def scan(paths: list[str]) -> list[str]:
    problems: list[str] = []
    for rel in paths:
        if Path(rel).name in BLOCKED_FILENAMES:
            problems.append(f"{rel}: filename belongs in the private repo")
        if Path(rel).suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if personal_drive_path(line):
                problems.append(f"{rel}:{lineno}: personal drive path")
            for token in TOKEN.findall(line):
                if term_hash(token) in BLOCKED_TERM_HASHES:
                    problems.append(f"{rel}:{lineno}: blocked term")
                    break
    return problems


def _defines_director(source: str) -> bool:
    """True when a module has a class with both plan() and refine()."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            methods = {
                item.name
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            if DIRECTOR_METHODS <= methods:
                return True
    return False


def director_problems(paths: list[str], root: Path = ROOT) -> list[str]:
    """Only basic.py and hosted.py may be directors under server/rushcut/directors/."""
    problems: list[str] = []
    for rel in paths:
        if not rel.startswith(DIRECTORS_DIR):
            continue
        name = rel[len(DIRECTORS_DIR):]
        if name in SHIPPED_DIRECTORS:
            continue
        if name not in DIRECTOR_HELPERS:
            problems.append(
                f"{rel}: only basic.py and hosted.py (plus their helpers) ship under {DIRECTORS_DIR}"
            )
            continue
        try:
            source = (root / rel).read_text(encoding="utf-8")
        except OSError:
            continue
        if _defines_director(source):
            problems.append(f"{rel}: helper module defines a director class (plan + refine)")
    pyproject = root / "server" / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            return problems + [f"server/pyproject.toml: invalid TOML ({exc})"]
        group = data.get("project", {}).get("entry-points", {}).get(ENTRY_POINT_GROUP, {})
        allowed = dict(SHIPPED_DIRECTORS.values())
        for ep_name, target in sorted(group.items()):
            if allowed.get(ep_name) != target:
                problems.append(
                    f"server/pyproject.toml: {ENTRY_POINT_GROUP} entry point {ep_name!r} "
                    "is not one of the shipped directors (basic, hosted)"
                )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hash", metavar="WORD", help="print the hash for a new term")
    args = parser.parse_args()
    if args.hash:
        print(term_hash(args.hash))
        return 0
    files = tracked_files()
    problems = scan(files) + director_problems(files)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f"{len(problems)} boundary problem(s)", file=sys.stderr)
        return 1
    print("boundary check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
