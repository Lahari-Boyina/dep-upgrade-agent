"""Shared data types for the dependency upgrade agent."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

BUMP_ORDER = {"patch": 0, "minor": 1, "major": 2}


@dataclass
class Candidate:
    """One package that the agent may try to upgrade."""

    name: str
    current: str
    target: str
    ecosystem: str                      # "pip" or "npm"
    bump: str = "minor"                 # patch | minor | major
    vulnerable: bool = False
    vuln_ids: List[str] = field(default_factory=list)

    @property
    def priority(self) -> tuple:
        # Vulnerable packages first, then the smallest (safest) bumps.
        return (0 if self.vulnerable else 1, BUMP_ORDER.get(self.bump, 3), self.name.lower())


@dataclass
class Result:
    """Outcome of attempting one upgrade."""

    candidate: Candidate
    status: str                         # upgraded | rolled_back | skipped | failed
    detail: str = ""
    commit: Optional[str] = None
    test_output_tail: str = ""
    ai_log: List[str] = field(default_factory=list)
