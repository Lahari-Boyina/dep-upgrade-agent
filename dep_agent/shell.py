"""Thin wrapper around subprocess so every command is logged the same way."""
from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Union

log = logging.getLogger("dep_agent")


@dataclass
class CmdResult:
    code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def output(self) -> str:
        return (self.stdout + "\n" + self.stderr).strip()


def run(cmd: Union[List[str], str], cwd: Path, timeout: Optional[int] = None,
        shell: bool = False) -> CmdResult:
    log.debug("$ %s", cmd if isinstance(cmd, str) else " ".join(cmd))
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                           timeout=timeout, shell=shell)
        return CmdResult(p.returncode, p.stdout, p.stderr)
    except subprocess.TimeoutExpired as e:
        return CmdResult(124, e.stdout or "", f"TIMEOUT after {timeout}s")
    except FileNotFoundError as e:
        return CmdResult(127, "", str(e))
