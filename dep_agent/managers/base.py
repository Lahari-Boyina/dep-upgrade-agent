"""Interface every package-manager adapter implements."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List

from ..models import Candidate


class PackageManager(ABC):
    ecosystem = "base"

    def __init__(self, project: Path, **kwargs):
        self.project = project

    @classmethod
    @abstractmethod
    def detect(cls, project: Path) -> bool: ...

    @abstractmethod
    def outdated(self) -> Dict[str, Candidate]:
        """name -> Candidate for every package with a newer version."""

    @abstractmethod
    def audit(self) -> Dict[str, Candidate]:
        """name -> Candidate (vulnerable=True) with the minimum fixed version."""

    @abstractmethod
    def upgrade(self, c: Candidate) -> tuple:
        """Install c.target and update manifest files. Returns (ok, output)."""

    @abstractmethod
    def rollback(self, c: Candidate) -> tuple:
        """Return the environment to c.current. Manifests are restored by git."""

    @abstractmethod
    def drift(self) -> Dict[str, tuple]:
        """Differences between the manifest and the installed environment."""

    @abstractmethod
    def sync(self) -> tuple:
        """Reinstall so the environment matches the manifest. Returns (ok, output)."""

    def changed_packages(self) -> Dict[str, tuple]:
        """name -> (before, after) for everything the last upgrade() changed. Optional."""
        return {}

    @abstractmethod
    def manifest_files(self) -> List[str]:
        """Files (relative to project) that an upgrade may modify."""

    @abstractmethod
    def default_test_command(self) -> str: ...
