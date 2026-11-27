"""pip adapter: requirements.txt + pip list --outdated + pip-audit."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Dict, List

from ..models import Candidate
from ..shell import run
from ..versions import bump_type, is_newer
from .base import PackageManager

PIN_RE = re.compile(r"^\s*([A-Za-z0-9_.\-\[\]]+)\s*==\s*([^\s;#]+)(.*)$")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


class PipManager(PackageManager):
    ecosystem = "pip"

    def __init__(self, project: Path, python: str = None, requirements: str = "requirements.txt", **kw):
        super().__init__(project)
        self.python = python or self._find_python()
        self.req_file = requirements

    # -- setup ---------------------------------------------------------------
    @classmethod
    def detect(cls, project: Path) -> bool:
        return (project / "requirements.txt").exists()

    def _find_python(self) -> str:
        for venv in (".venv", "venv"):
            for p in (self.project / venv / "bin" / "python",              # Linux / macOS
                      self.project / venv / "Scripts" / "python.exe"):    # Windows
                if p.exists():
                    return str(p)
        return sys.executable

    def _pip(self, *args: str, timeout: int = 600):
        return run([self.python, "-m", "pip", *args], cwd=self.project, timeout=timeout)

    def _pins(self) -> Dict[str, str]:
        pins = {}
        for line in (self.project / self.req_file).read_text(encoding="utf-8").splitlines():
            m = PIN_RE.match(line)
            if m:
                pins[norm(m.group(1).split("[")[0])] = m.group(2)
        return pins

    # -- discovery -----------------------------------------------------------
    def _latest(self, name: str):
        """Newest version on the package index (independent of what is installed)."""
        r = self._pip("index", "versions", name, "--disable-pip-version-check", timeout=120)
        m = re.match(r"^\S+ \(([^)]+)\)", r.stdout.strip())
        return m.group(1) if m else None

    def outdated(self) -> Dict[str, Candidate]:
        # Compare the PINS in requirements.txt with the index - never the installed env,
        # which can be stale after a git checkout.
        out = {}
        for key, cur in self._pins().items():
            new = self._latest(key)
            if new and is_newer(cur, new):
                out[key] = Candidate(key, cur, new, "pip", bump_type(cur, new))
        return out

    def drift(self) -> Dict[str, tuple]:
        """name -> (pinned, installed) for every pin the environment does not match."""
        installed = self._freeze()
        return {n: (v, installed.get(n)) for n, v in self._pins().items() if installed.get(n) != v}

    def sync(self):
        """Make the environment match requirements.txt exactly."""
        r = self._pip("install", "-r", self.req_file, "--disable-pip-version-check")
        return r.ok and not self.drift(), r.output

    def audit(self) -> Dict[str, Candidate]:
        pins = self._pins()
        r = run([sys.executable, "-m", "pip_audit", "-r", self.req_file, "-f", "json",
                 "--progress-spinner", "off"], cwd=self.project, timeout=900)
        try:
            data = json.loads(r.stdout)
        except json.JSONDecodeError:
            return {}
        deps = data["dependencies"] if isinstance(data, dict) else data
        out = {}
        for dep in deps:
            key = norm(dep.get("name", ""))
            vulns = dep.get("vulns") or []
            if not vulns or key not in pins:
                continue
            fixes = [f for v in vulns for f in v.get("fix_versions", [])]
            if not fixes:
                continue
            from packaging.version import Version
            target = str(max(Version(f) for f in fixes))   # covers every listed vuln
            cur = pins[key]
            out[key] = Candidate(key, cur, target, "pip", bump_type(cur, target),
                                 vulnerable=True, vuln_ids=sorted({v["id"] for v in vulns}))
        return out

    # -- actions -------------------------------------------------------------
    def _rewrite_pin(self, name: str, version: str) -> None:
        path = self.project / self.req_file
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            m = PIN_RE.match(line)
            if m and norm(m.group(1).split("[")[0]) == name:
                line = f"{m.group(1)}=={version}{m.group(3)}"
            lines.append(line)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _freeze(self) -> Dict[str, str]:
        r = self._pip("freeze", "--all", "--disable-pip-version-check")
        snap = {}
        for line in r.stdout.splitlines():
            if "==" in line:
                n, v = line.split("==", 1)
                snap[norm(n)] = v.strip()
        return snap

    def upgrade(self, c: Candidate):
        # Snapshot the FULL environment: an upgrade can also bump transitive deps.
        self._snapshot = self._freeze()
        r = self._pip("install", f"{c.name}=={c.target}", "--disable-pip-version-check")
        if r.ok:
            self._rewrite_pin(c.name, c.target)
        return r.ok, r.output

    def rollback(self, c: Candidate):
        before = getattr(self, "_snapshot", None) or {c.name: c.current}
        after = self._freeze()
        changed = [f"{n}=={v}" for n, v in before.items() if after.get(n) != v]
        added = [n for n in after if n not in before]
        outputs = []
        if added:
            outputs.append(self._pip("uninstall", "-y", *added).output)
        if changed:
            r = self._pip("install", "--no-deps", *changed, "--disable-pip-version-check")
            outputs.append(r.output)
            if not r.ok:
                return False, "\n".join(outputs)
        return self._freeze() == before, "\n".join(outputs)

    def manifest_files(self) -> List[str]:
        return [self.req_file]

    def default_test_command(self) -> str:
        return f'"{self.python}" -m pytest -q'
