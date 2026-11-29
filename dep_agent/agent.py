"""The core loop: discover -> plan -> (upgrade -> test -> commit | rollback) per package."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

from .git_ops import Git
from .managers import detect
from .models import BUMP_ORDER, Candidate, Result
from .shell import run

log = logging.getLogger("dep_agent")


class RollbackError(RuntimeError):
    """Raised when the environment could not be returned to a green state."""


class UpgradeAgent:
    def __init__(self, project: Path, test_cmd: Optional[str] = None, max_bump: str = "major",
                 only_vulnerable: bool = False, dry_run: bool = False, use_branch: bool = True,
                 test_timeout: int = 1800, python: Optional[str] = None,
                 exclude: Optional[List[str]] = None, fixer=None):
        self.project = project.resolve()
        self.test_cmd = test_cmd
        self.max_bump = max_bump
        self.only_vulnerable = only_vulnerable
        self.dry_run = dry_run
        self.use_branch = use_branch
        self.test_timeout = test_timeout
        self.exclude = {e.lower() for e in (exclude or [])}
        self.git = Git(self.project)
        self.managers = detect(self.project, python=python)
        self.branch: Optional[str] = None
        self.fixer = fixer                  # optional AIFixer (step 8c)

    # Step 1+2: find outdated and vulnerable packages, merge them --------------
    def discover(self) -> List[Candidate]:
        plan: List[Candidate] = []
        for m in self.managers:
            log.info("[%s] checking for outdated packages...", m.ecosystem)
            outdated = m.outdated()
            log.info("[%s] running security audit...", m.ecosystem)
            vulnerable = m.audit()
            merged = {} if self.only_vulnerable else dict(outdated)
            for name, v in vulnerable.items():
                # Prefer the security fix version; if latest is newer, keep latest but mark vulnerable.
                base = merged.get(name)
                if base:
                    base.vulnerable, base.vuln_ids = True, v.vuln_ids
                else:
                    merged[name] = v
            plan.extend(merged.values())
        plan = [c for c in plan if c.name.lower() not in self.exclude]
        plan = [c for c in plan if c.vulnerable or BUMP_ORDER[c.bump] <= BUMP_ORDER[self.max_bump]]
        return sorted(plan, key=lambda c: c.priority)

    # Step 4: test runner ------------------------------------------------------
    def run_tests(self, manager) -> tuple:
        cmd = self.test_cmd or manager.default_test_command()
        r = run(cmd, cwd=self.project, timeout=self.test_timeout, shell=True)
        return r.ok, r.output

    def baseline_ok(self) -> bool:
        for m in self.managers:
            ok, out = self.run_tests(m)
            if not ok:
                log.error("Baseline tests FAIL before any upgrade - fix them first.\n%s", out[-2000:])
                return False
        return True

    # Step 3-5: one-by-one upgrade with rollback ------------------------------
    def apply(self, c: Candidate) -> Result:
        m = next(x for x in self.managers if x.ecosystem == c.ecosystem)
        files = m.manifest_files()
        tag = " [SECURITY]" if c.vulnerable else ""
        log.info("-> %s %s -> %s (%s)%s", c.name, c.current, c.target, c.bump, tag)

        ok, out = m.upgrade(c)
        if not ok:
            self.git.restore(files)
            m.rollback(c)
            return Result(c, "failed", "install failed", test_output_tail=out[-1500:])

        passed, test_out = self.run_tests(m)
        if passed:
            msg = f"deps({c.ecosystem}): bump {c.name} {c.current} -> {c.target}"
            if c.vulnerable:
                msg += f"\n\nFixes: {', '.join(c.vuln_ids)}"
            sha = self.git.commit(files, msg) if self.git.changed(files) else None
            log.info("   tests pass, committed %s", sha)
            return Result(c, "upgraded", commit=sha)

        # Step 8c: before giving up, let the AI try to adapt the code to the new version.
        fix_note, ai_log = "", []
        if self.fixer and not self.fixer.disabled_reason:
            log.warning("   tests FAIL, asking AI for a code fix")
            fix = self.fixer.try_fix(c, test_out, lambda: self.run_tests(m), m.changed_packages())
            if fix.fixed:
                msg = (f"deps({c.ecosystem}): bump {c.name} {c.current} -> {c.target} (with AI code fix)"
                       f"\n\n{fix.explanation}\n\nFiles changed: {', '.join(fix.files)}")
                if c.vulnerable:
                    msg += f"\nFixes: {', '.join(c.vuln_ids)}"
                sha = self.git.commit(files + fix.files, msg)
                log.info("   AI fix worked (%s), committed %s", ", ".join(fix.files), sha)
                return Result(c, "upgraded_ai_fix", fix.explanation, commit=sha, ai_log=fix.log)
            self.git.restore(fix.files)                 # undo every AI edit
            if fix.last_output:
                test_out = fix.last_output
            fix_note, ai_log = f"; AI fix failed: {fix.explanation}", fix.log

        log.warning("   tests FAIL, rolling back %s", c.name)
        self.git.restore(files)
        rb_ok, rb_out = m.rollback(c)
        # Step 9: prove the rollback worked - the baseline must be green again.
        verified, _ = self.run_tests(m)
        if not (rb_ok and verified):
            raise RollbackError(f"Rollback of {c.name} did not restore a passing state:\n{rb_out[-500:]}")
        log.info("   rollback verified, tests green again")
        return Result(c, "rolled_back", "tests failed" + fix_note, test_output_tail=test_out[-1500:],
                      ai_log=ai_log)

    def run(self) -> List[Result]:
        if not self.managers:
            raise SystemExit("No requirements.txt or package.json found.")
        self.git.ensure_repo()
        if not self.dry_run:
            self.git.ensure_clean()

        # Step 1b: the installed env must match the manifest (it may not after a git checkout).
        for m in self.managers:
            d = m.drift()
            if not d:
                continue
            for name, (want, have) in d.items():
                log.warning("[%s] %s: manifest says %s, installed is %s", m.ecosystem, name, want, have)
            if self.dry_run:
                log.warning("[%s] environment is out of sync; a real run will resync it first.", m.ecosystem)
                continue
            log.info("[%s] resyncing environment to the manifest...", m.ecosystem)
            ok, out = m.sync()
            if not ok:
                raise SystemExit(f"Could not sync the {m.ecosystem} environment:\n{out[-1500:]}")

        plan = self.discover()
        log.info("Plan: %d candidate(s)", len(plan))
        for c in plan:
            log.info("   %-25s %s -> %s  %s%s", c.name, c.current, c.target, c.bump,
                     "  VULN " + ",".join(c.vuln_ids) if c.vulnerable else "")
        if self.dry_run or not plan:
            return [Result(c, "skipped", "dry run") for c in plan]

        if not self.baseline_ok():
            raise SystemExit(2)
        if self.use_branch:
            self.branch = self.git.create_branch()
            log.info("Working on branch %s", self.branch)

        results: List[Result] = []
        for c in plan:
            try:
                results.append(self.apply(c))
            except RollbackError as e:
                log.error("STOPPING: %s", e)
                results.append(Result(c, "failed", "rollback could not be verified; run stopped"))
                break
        return results
