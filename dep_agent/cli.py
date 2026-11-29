"""Command-line entry point:  python -m dep_agent /path/to/project"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from .agent import UpgradeAgent
from .report import write_reports


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="dep-agent", description="Upgrade dependencies one by one, test, roll back failures.")
    p.add_argument("project", nargs="?", default=".", help="project root (a git repo)")
    p.add_argument("--test-cmd", help="test command (default: pytest for pip, 'npm test' for npm)")
    p.add_argument("--max-bump", choices=["patch", "minor", "major"], default="major",
                   help="largest non-security bump to attempt (security fixes are always tried)")
    p.add_argument("--only-vulnerable", action="store_true", help="only fix packages with known CVEs")
    p.add_argument("--exclude", nargs="*", default=[], help="package names to leave alone")
    p.add_argument("--python", help="python interpreter of the project's env (default: .venv or current)")
    p.add_argument("--no-branch", action="store_true", help="commit on the current branch")
    p.add_argument("--dry-run", action="store_true", help="show the plan, change nothing")
    p.add_argument("--report-dir", default=".dep-agent", help="where to write reports (relative to project)")
    p.add_argument("--ai-fix", action="store_true",
                   help="when an upgrade breaks tests, ask Claude for a code fix before rolling back "
                        "(Claude needs ANTHROPIC_API_KEY; Ollama is free and local)")
    p.add_argument("--ai-provider", choices=["claude", "ollama"], default="claude",
                   help="who writes the fix: claude (API) or ollama (local, free). Default: claude")
    p.add_argument("--ai-model", default=None,
                   help="model for --ai-fix (default: claude-sonnet-5-5, or qwen2.5-coder:7b for ollama)")
    p.add_argument("--ai-attempts", type=int, default=None,
                   help="fix attempts per broken upgrade (default: 2 for claude, 3 for ollama)")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(message)s")
    for noisy in ("httpx", "httpcore", "anthropic"):      # hide per-request HTTP log lines
        logging.getLogger(noisy).setLevel(logging.WARNING)
    project = Path(a.project).resolve()
    fixer = None
    if a.ai_fix and not a.dry_run:
        from .fixer import AIFixer
        fixer = AIFixer(project, model=a.ai_model, provider=a.ai_provider,
                        attempts=a.ai_attempts or (3 if a.ai_provider == "ollama" else 2))
    agent = UpgradeAgent(project, test_cmd=a.test_cmd, max_bump=a.max_bump,
                         only_vulnerable=a.only_vulnerable, dry_run=a.dry_run,
                         use_branch=not a.no_branch, python=a.python, exclude=a.exclude,
                         fixer=fixer)
    results = agent.run()
    report = write_reports(results, project / a.report_dir, agent.branch)
    print(f"\nReport: {report}")
    return 1 if any(r.status == "failed" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
