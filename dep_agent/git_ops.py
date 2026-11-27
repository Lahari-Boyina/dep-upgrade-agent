"""Git safety net: clean-tree check, work branch, commit, and rollback."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import List

from .shell import run


class GitError(RuntimeError):
    pass


class Git:
    def __init__(self, repo: Path):
        self.repo = repo

    def _git(self, *args: str):
        return run(["git", *args], cwd=self.repo)

    def ensure_repo(self) -> None:
        if not self._git("rev-parse", "--is-inside-work-tree").ok:
            raise GitError(f"{self.repo} is not a git repository")
        if not self._git("rev-parse", "--verify", "HEAD").ok:
            raise GitError("Repository has no commits yet. Commit your project first "
                           "(git add . && git commit -m init) so there is something to roll back to.")

    def ensure_clean(self) -> None:
        r = self._git("status", "--porcelain", "--untracked-files=no")
        if r.stdout.strip():
            raise GitError("Working tree has uncommitted changes; commit or stash them first.")

    def current_branch(self) -> str:
        return self._git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    def create_branch(self, prefix: str = "deps/upgrade") -> str:
        name = f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}"
        r = self._git("checkout", "-b", name)
        if not r.ok:
            raise GitError(r.output)
        return name

    def changed(self, files: List[str]) -> bool:
        return bool(self._git("status", "--porcelain", "--", *files).stdout.strip())

    def commit(self, files: List[str], message: str) -> str:
        existing = [f for f in files if (self.repo / f).exists()]
        self._git("add", "--", *existing)
        r = self._git("commit", "-m", message)
        if not r.ok:
            raise GitError(r.output)
        return self._git("rev-parse", "--short", "HEAD").stdout.strip()

    def restore(self, files: List[str]) -> None:
        """Throw away working-tree changes to the given manifest/lock files."""
        tracked = [f for f in files
                   if self._git("ls-files", "--error-unmatch", "--", f).ok]
        if tracked:
            self._git("checkout", "HEAD", "--", *tracked)
