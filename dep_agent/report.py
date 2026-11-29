"""Write a Markdown + JSON report of what the agent did."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .models import Result

ICON = {"upgraded": "✅", "upgraded_ai_fix": "🤖", "rolled_back": "↩️", "failed": "❌", "skipped": "⏭️"}


def write_reports(results: List[Result], out_dir: Path, branch: Optional[str]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / ".gitignore").write_text("*\n", encoding="utf-8")   # keep reports out of git status
    (out_dir / "upgrade-report.json").write_text(
        json.dumps({"branch": branch, "results": [asdict(r) for r in results]}, indent=2),
        encoding="utf-8")

    counts = {s: sum(r.status == s for r in results) for s in ICON}
    lines = [f"# Dependency upgrade report — {datetime.now():%Y-%m-%d %H:%M}", ""]
    if branch:
        lines.append(f"Branch: `{branch}`\n")
    lines.append(" · ".join(f"{ICON[s]} {s}: {n}" for s, n in counts.items() if n) or "Nothing to do.")
    lines += ["", "| | Package | From | To | Bump | Security | Result |", "|---|---|---|---|---|---|---|"]
    for r in results:
        c = r.candidate
        lines.append(f"| {ICON[r.status]} | {c.name} ({c.ecosystem}) | {c.current} | {c.target} | "
                     f"{c.bump} | {', '.join(c.vuln_ids) or '—'} | {r.status}"
                     f"{' ' + r.commit if r.commit else ''} {r.detail} |")
    for r in results:
        if r.status == "upgraded_ai_fix":
            lines += ["", f"## AI code fix for `{r.candidate.name}`", r.detail,
                      f"Review the change with `git show {r.commit}`."]
    for r in results:
        if r.ai_log:
            lines += ["", f"<details><summary>AI attempts for <code>{r.candidate.name}</code> "
                          f"({len(r.ai_log)})</summary>", ""]
            for entry in r.ai_log:
                lines += [entry, ""]
            lines.append("</details>")
    for r in results:
        if r.test_output_tail:
            lines += ["", f"## Why `{r.candidate.name}` was not upgraded", "```",
                      r.test_output_tail.strip()[-1200:], "```"]
    path = out_dir / "upgrade-report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
