"""Clone a target repo once, give each job a clean git worktree, and stub heavy imports.

The original clone is only used through `git worktree`; its own files are never edited.
Stubs are real files on disk (not sys.modules entries), so processes spawned by a
property's check code find them too.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO = os.path.realpath(Path(__file__).resolve().parents[2])
TARGETS = os.path.join(REPO, "targets")

# Heavy or networked packages replaced by fakes unless the target yaml lists its own under `stubs:`.
DEFAULT_STUBS = ["chromadb", "sentence_transformers", "pypdf", "anthropic", "yfinance", "tqdm", "dotenv"]

STUB_CODE = '''\
# Fake package written by workers.sandbox: every attribute and submodule is a do-nothing stand-in.
import importlib.abc
import importlib.machinery
import sys
import types


class Fake:
    def __init__(self, *args, **kwargs):
        pass

    def __call__(self, *args, **kwargs):
        return Fake()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Fake()

    def __iter__(self):
        return iter(())


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    return Fake


class _Submodules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(__name__ + "."):
            return importlib.machinery.ModuleSpec(fullname, self, is_package=True)
        return None

    def create_module(self, spec):
        module = types.ModuleType(spec.name)
        module.__getattr__ = __getattr__
        module.__path__ = []
        return module

    def exec_module(self, module):
        pass


sys.meta_path.insert(0, _Submodules())
'''


def inside(path: str | Path, folder: str = REPO) -> str:
    """Real path of `path`, refused unless it lies inside `folder` (no ../ or absolute paths elsewhere)."""
    real = os.path.realpath(path)
    if not real.startswith(folder + os.sep):
        raise ValueError(f"{path!r} must be inside {folder}")
    return real


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def load_target(target_yaml: str | Path) -> dict:
    return yaml.safe_load(Path(inside(target_yaml, TARGETS)).read_text(encoding="utf-8"))


def clone(repo_url: str, work: Path) -> Path:
    """Clone the target into work/repo the first time; later calls reuse it."""
    repo = work / "repo"
    if not (repo / ".git").exists():
        work.mkdir(parents=True, exist_ok=True)
        git("clone", "--quiet", repo_url, str(repo))
    return repo


def worktree(repo: Path, work: Path, job_id: str) -> Path:
    """Return a clean worktree for this job: created once, reset if anything in it changed."""
    wt = work / "worktrees" / re.sub(r"[^A-Za-z0-9_.-]", "_", job_id)
    if not (wt / ".git").exists():
        git("worktree", "prune", cwd=repo)
        git("worktree", "add", "--quiet", "--detach", str(wt), "HEAD", cwd=repo)
    elif git("status", "--porcelain", cwd=wt).strip():
        git("reset", "--quiet", "--hard", cwd=wt)
        git("clean", "--quiet", "-fdx", cwd=wt)
    return wt


def write_stubs(work: Path, names: list[str]) -> Path:
    """Write one fake package per name under work/stubs and return that folder."""
    stubs = work / "stubs"
    for name in names:
        init = stubs / name / "__init__.py"
        init.parent.mkdir(parents=True, exist_ok=True)
        if not init.exists() or init.read_text(encoding="utf-8") != STUB_CODE:
            init.write_text(STUB_CODE, encoding="utf-8")
    return stubs


def prepare(target_yaml: str | Path, work: str | Path, job_id: str) -> tuple[Path, Path]:
    """Clone (once), make a clean worktree for job_id and write stubs. Returns (worktree, stubs)."""
    target = load_target(target_yaml)
    work = Path(inside(work))
    wt = worktree(clone(target["repo"], work), work, job_id)
    stubs = write_stubs(work, target.get("stubs", DEFAULT_STUBS))
    return wt, stubs


def activate(wt: Path, stubs: Path) -> None:
    """Make the worktree importable, with stubs first so they win over any installed copy.

    Spawned child processes copy the parent's sys.path, so they see the same imports.
    """
    for p in (str(wt), str(stubs)):
        if p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)
