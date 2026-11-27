"""npm adapter: package.json + npm outdated + npm audit."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Dict, List

from ..models import Candidate
from ..shell import run
from ..versions import bump_type, is_newer
from .base import PackageManager


class NpmManager(PackageManager):
    ecosystem = "npm"

    @classmethod
    def detect(cls, project: Path) -> bool:
        return (project / "package.json").exists()

    def _npm(self, *args: str, timeout: int = 900):
        # On Windows npm is "npm.cmd", which subprocess can only find via shutil.which.
        return run([shutil.which("npm") or "npm", *args], cwd=self.project, timeout=timeout)

    def _direct_deps(self) -> set:
        pkg = json.loads((self.project / "package.json").read_text(encoding="utf-8"))
        return set(pkg.get("dependencies", {})) | set(pkg.get("devDependencies", {}))

    def outdated(self) -> Dict[str, Candidate]:
        r = self._npm("outdated", "--json")      # exits 1 when anything is outdated
        data = json.loads(r.stdout or "{}")
        out = {}
        for name, info in data.items():
            cur, latest = info.get("current"), info.get("latest")
            if cur and latest and is_newer(cur, latest):
                out[name] = Candidate(name, cur, latest, "npm", bump_type(cur, latest))
        return out

    def audit(self) -> Dict[str, Candidate]:
        r = self._npm("audit", "--json")
        try:
            vulns = json.loads(r.stdout or "{}").get("vulnerabilities", {})
        except json.JSONDecodeError:
            return {}
        direct, installed = self._direct_deps(), self._installed_versions()
        out = {}
        for name, v in vulns.items():
            fix = v.get("fixAvailable")
            if name not in direct or not isinstance(fix, dict) or fix.get("name") != name:
                continue
            ids = [str(x.get("source") or x.get("url")) for x in v.get("via", []) if isinstance(x, dict)]
            cur = installed.get(name, "0.0.0")
            out[name] = Candidate(name, cur, fix["version"], "npm", bump_type(cur, fix["version"]),
                                  vulnerable=True, vuln_ids=sorted(set(ids)))
        return out

    def _installed_versions(self) -> Dict[str, str]:
        r = self._npm("ls", "--depth=0", "--json")
        deps = json.loads(r.stdout or "{}").get("dependencies", {})
        return {k: v.get("version", "") for k, v in deps.items()}

    def drift(self):
        """npm ls exits non-zero when node_modules does not match package.json/lock."""
        r = self._npm("ls", "--depth=0")
        return {} if r.ok else {"node_modules": ("package.json", "out of sync")}

    def sync(self):
        cmd = "ci" if (self.project / "package-lock.json").exists() else "install"
        r = self._npm(cmd)
        return r.ok and not self.drift(), r.output

    def upgrade(self, c: Candidate):
        dev = c.name in json.loads((self.project / "package.json").read_text(encoding="utf-8")).get("devDependencies", {})
        args = ["install", f"{c.name}@{c.target}", "--save-exact"]
        if dev:
            args.append("--save-dev")
        r = self._npm(*args)
        return r.ok, r.output

    def rollback(self, c: Candidate):
        # git has already restored package.json / package-lock.json; resync node_modules.
        cmd = "ci" if (self.project / "package-lock.json").exists() else "install"
        r = self._npm(cmd)
        return r.ok, r.output

    def manifest_files(self) -> List[str]:
        return ["package.json", "package-lock.json"]

    def default_test_command(self) -> str:
        return "npm test --silent"
