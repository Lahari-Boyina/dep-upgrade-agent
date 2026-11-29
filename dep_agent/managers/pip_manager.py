"""pip adapter: requirements.txt + pip index + pip-audit.

Supported requirement styles
  name==1.2.3          exact pin     -> "current" is the pin;      upgrade rewrites the pin
  name>=1.2[,<3]       minimum       -> "current" is what's installed in the project env;
                                        upgrade raises the minimum (upper bounds are respected)
Anything else (bare names, ~=, URLs, -r/-e lines) is left alone.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

from ..models import Candidate
from ..shell import run
from ..versions import bump_type
from .base import PackageManager

log = logging.getLogger("dep_agent")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass
class ReqLine:
    name: str              # normalised
    kind: str              # "pin" | "min"
    version: str           # the == or >= version written in the file
    upper: SpecifierSet    # remaining constraints (e.g. <3, !=2.1) that targets must satisfy
    full: SpecifierSet     # the whole specifier, for drift checks


def parse_line(line: str) -> Optional[ReqLine]:
    text = re.split(r"\s+#", line, maxsplit=1)[0].strip()
    if not text or text.startswith(("#", "-")) or "://" in text or " @ " in text:
        return None
    try:
        req = Requirement(text)
    except InvalidRequirement:
        return None
    specs = list(req.specifier)
    ops = [s.operator for s in specs]
    if ops == ["=="] and "*" not in specs[0].version:
        return ReqLine(norm(req.name), "pin", specs[0].version, SpecifierSet(), req.specifier)
    if ops.count(">=") == 1 and not set(ops) & {"==", "~=", "==="}:
        low = next(s for s in specs if s.operator == ">=")
        rest = SpecifierSet(",".join(str(s) for s in specs if s is not low))
        return ReqLine(norm(req.name), "min", low.version, rest, req.specifier)
    return None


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

    def _lines(self) -> List[str]:
        return (self.project / self.req_file).read_text(encoding="utf-8").splitlines()

    def _reqs(self) -> Dict[str, ReqLine]:
        out = {}
        for line in self._lines():
            r = parse_line(line)
            if r:
                out[r.name] = r
        return out

    def _freeze(self) -> Dict[str, str]:
        r = self._pip("freeze", "--all", "--disable-pip-version-check")
        snap = {}
        for line in r.stdout.splitlines():
            if "==" in line:
                n, v = line.split("==", 1)
                snap[norm(n)] = v.strip()
        return snap

    def _current(self) -> Dict[str, str]:
        """name -> version in use: the pin for == lines, the installed version for >= lines."""
        installed = self._freeze()
        cur = {}
        for name, r in self._reqs().items():
            v = r.version if r.kind == "pin" else installed.get(name)
            if v:
                cur[name] = v
        return cur

    # -- discovery -----------------------------------------------------------
    def _available(self, name: str) -> List[Version]:
        r = self._pip("index", "versions", name, "--disable-pip-version-check", timeout=120)
        m = re.search(r"Available versions:\s*(.+)", r.stdout)
        vs = []
        for raw in (m.group(1).split(",") if m else []):
            try:
                vs.append(Version(raw.strip()))
            except InvalidVersion:
                pass
        return vs

    def _best_target(self, r: ReqLine, cur: str, minimum: Optional[Version] = None) -> Optional[str]:
        allowed = [v for v in self._available(r.name)
                   if not v.is_prerelease and v > Version(cur) and v in r.upper
                   and (minimum is None or v >= minimum)]
        return str(max(allowed)) if allowed else None

    def outdated(self) -> Dict[str, Candidate]:
        reqs, cur = self._reqs(), self._current()
        out = {}
        for name, r in reqs.items():
            if name not in cur:
                continue
            target = self._best_target(r, cur[name])
            if target:
                out[name] = Candidate(name, cur[name], target, "pip", bump_type(cur[name], target))
        return out

    def audit(self) -> Dict[str, Candidate]:
        reqs, cur = self._reqs(), self._current()
        if not cur:
            return {}
        # Audit exactly the versions in use - fast, and no throwaway venv needed.
        with tempfile.TemporaryDirectory() as tmp:
            frozen = Path(tmp) / "in-use.txt"
            frozen.write_text("".join(f"{n}=={v}\n" for n, v in cur.items()), encoding="utf-8")
            res = run([sys.executable, "-m", "pip_audit", "-r", str(frozen), "--no-deps",
                       "--disable-pip", "-f", "json", "--progress-spinner", "off"],
                      cwd=self.project, timeout=900)
        try:
            data = json.loads(res.stdout)
        except json.JSONDecodeError:
            log.warning("[pip] security audit failed: %s", res.output[-300:])
            return {}
        out = {}
        for dep in (data["dependencies"] if isinstance(data, dict) else data):
            name = norm(dep.get("name", ""))
            vulns = dep.get("vulns") or []
            fixes = [Version(f) for v in vulns for f in v.get("fix_versions", [])]
            if not vulns or name not in reqs or not fixes:
                continue
            minimum = max(fixes)                                  # covers every listed vuln
            target = self._best_target(reqs[name], cur[name], minimum)
            if not target:
                log.warning("[pip] %s: security fix %s is outside the allowed range %s - skipped",
                            name, minimum, reqs[name].upper or "(none)")
                continue
            out[name] = Candidate(name, cur[name], str(minimum), "pip", bump_type(cur[name], str(minimum)),
                                  vulnerable=True, vuln_ids=sorted({v["id"] for v in vulns}))
        return out

    def drift(self) -> Dict[str, tuple]:
        """name -> (wanted, installed) where the env does not satisfy requirements.txt."""
        installed = self._freeze()
        out = {}
        for name, r in self._reqs().items():
            have = installed.get(name)
            ok = have is not None and (have == r.version if r.kind == "pin"
                                       else r.full.contains(have, prereleases=True))
            if not ok:
                out[name] = (str(r.full), have)
        return out

    def sync(self):
        r = self._pip("install", "-r", self.req_file, "--disable-pip-version-check")
        return r.ok and not self.drift(), r.output

    # -- actions -------------------------------------------------------------
    def _rewrite(self, name: str, version: str) -> None:
        path = self.project / self.req_file
        lines = self._lines()
        for i, line in enumerate(lines):
            r = parse_line(line)
            if r and r.name == name:
                op = "==" if r.kind == "pin" else ">="
                lines[i] = re.sub(rf"{op}\s*{re.escape(r.version)}", f"{op}{version}", line, count=1)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def upgrade(self, c: Candidate):
        # Snapshot the FULL environment: an upgrade can also bump transitive deps.
        self._snapshot = self._freeze()
        r = self._pip("install", f"{c.name}=={c.target}", "--disable-pip-version-check")
        if r.ok:
            self._rewrite(c.name, c.target)
        return r.ok, r.output

    def changed_packages(self) -> Dict[str, tuple]:
        before, after = getattr(self, "_snapshot", None) or {}, self._freeze()
        return {n: (before.get(n, "-"), v) for n, v in after.items() if before.get(n) != v}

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
