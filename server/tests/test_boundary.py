"""scripts/check_boundary.py: only basic and hosted ship under directors/."""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("check_boundary", REPO / "scripts" / "check_boundary.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_repo(tmp_path: Path, extra: dict[str, str] | None = None) -> tuple[Path, list[str]]:
    root = tmp_path / "repo"
    (root / "server" / "rushcut" / "directors").mkdir(parents=True)
    shutil.copy(REPO / "server" / "pyproject.toml", root / "server" / "pyproject.toml")
    files = {
        "__init__.py": "",
        "basic.py": "class BasicDirector:\n    def plan(self): ...\n    def refine(self): ...\n",
        "hosted.py": "class HostedDirector:\n    def plan(self): ...\n    def refine(self): ...\n",
        "heuristics.py": "def plan_shorts(): ...\n",
        "llm.py": "def refine_with_llm(): ...\n",
    }
    files.update(extra or {})
    rels = []
    for name, text in files.items():
        path = root / "server" / "rushcut" / "directors" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        rels.append(f"server/rushcut/directors/{name}")
    return root, rels


def test_repo_passes_director_rule():
    mod = _load()
    assert mod.director_problems(mod.tracked_files()) == []


def test_shipped_set_is_clean(tmp_path):
    mod = _load()
    root, rels = _fake_repo(tmp_path)
    assert mod.director_problems(rels, root) == []


def test_extra_director_module_fails(tmp_path):
    mod = _load()
    root, rels = _fake_repo(tmp_path, {"fancy.py": "class Fancy: ...\n", "pkg/mod.py": ""})
    problems = mod.director_problems(rels, root)
    assert any("fancy.py" in p for p in problems)
    assert any("pkg/mod.py" in p for p in problems)


def test_helper_defining_a_director_fails(tmp_path):
    mod = _load()
    source = "class Sneaky:\n    def plan(self): ...\n    def refine(self): ...\n"
    root, rels = _fake_repo(tmp_path, {"llm.py": source})
    problems = mod.director_problems(rels, root)
    assert problems and "llm.py" in problems[0]


def test_unknown_entry_point_fails(tmp_path):
    mod = _load()
    root, rels = _fake_repo(tmp_path)
    pyproject = root / "server" / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8").replace(
        'hosted = "rushcut.directors.hosted:HostedDirector"\n',
        'hosted = "rushcut.directors.hosted:HostedDirector"\nextra = "rushcut.directors.llm:Thing"\n',
    )
    pyproject.write_text(text, encoding="utf-8")
    problems = mod.director_problems(rels, root)
    assert any("'extra'" in p for p in problems)
