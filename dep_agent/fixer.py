"""AI fix step: when an upgrade breaks the tests, ask Claude for a minimal code fix.

Flow for one broken upgrade:
  1. collect context  - failing test output + the project files it points at
                        + files that use the upgraded package
  2. ask Claude       - it must answer with JSON search/replace edits
  3. guardrails       - only git-tracked source files; never tests, manifests or CI
  4. apply + re-test  - up to `attempts` rounds, feeding each new failure back
  5. on give-up       - every edited file is restored; the caller rolls back the upgrade
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, List, Optional, Tuple

from .models import Candidate
from .shell import run

log = logging.getLogger("dep_agent")

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_FILES = 15
MAX_FILE_BYTES = 40_000
MAX_TOTAL_BYTES = 120_000
SOURCE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
PROTECTED_NAMES = {"requirements.txt", "package.json", "package-lock.json", "yarn.lock",
                   "pnpm-lock.yaml", "pyproject.toml", "setup.py", "setup.cfg", "poetry.lock"}
PATH_RE = re.compile(r"((?:[A-Za-z]:)?[\w./\\\-]+\.(?:py|js|mjs|cjs|ts|tsx|jsx))")

SYSTEM_PROMPT = """You fix application code after a dependency upgrade broke its test suite.

Rules:
- Make the smallest change that makes the existing tests pass with the NEW dependency version.
- Preserve the behaviour the tests expect. You may NOT edit tests, dependency manifests or lock files.
- Only edit files marked EDITABLE. Do not create or delete files.
- Each edit is ONE of:
    a) search/replace: {"path": ..., "old": "<exact text>", "new": "<replacement>"} - "old" must appear
       exactly once in the CURRENT file, copied verbatim including indentation;
    b) whole file:     {"path": ..., "content": "<the complete new file>"} - simplest for short files;
       return the ENTIRE file, not just the changed part.
- If you cannot fix it safely, return an empty "edits" list.

Reply with ONLY a JSON object, no prose and no code fences:
{"explanation": "<one or two sentences: what changed in the library and how you adapted>",
 "edits": [ ...edits as above... ]}"""


@dataclass
class FixOutcome:
    fixed: bool
    files: List[str] = field(default_factory=list)
    explanation: str = ""
    attempts: int = 0
    last_output: str = ""
    log: List[str] = field(default_factory=list)      # per-attempt explanation + diff, for the report


class FixError(ValueError):
    pass


def is_test_path(rel: str) -> bool:
    p = PurePosixPath(rel.replace("\\", "/"))
    parts = {x.lower() for x in p.parts[:-1]}
    name = p.name.lower()
    return (bool(parts & {"test", "tests", "__tests__", "spec", "specs"})
            or name.startswith("test_") or name.endswith(("_test.py", "conftest.py"))
            or any(s in name for s in (".test.", ".spec.")))


class AIFixer:
    def __init__(self, project: Path, model: str = None, attempts: int = 2, client=None,
                 provider: str = "claude"):
        self.project = project
        self.provider = provider
        if client is None and provider == "ollama":
            from .ollama_client import DEFAULT_OLLAMA_MODEL, OllamaClient
            client, model = OllamaClient(), model or DEFAULT_OLLAMA_MODEL
        self.model = model or DEFAULT_MODEL
        self.attempts = attempts
        self.client = client or self._make_client()
        self.disabled_reason = ""       # set after an API failure: skip AI for the rest of the run

    # -- setup ---------------------------------------------------------------
    @staticmethod
    def _make_client():
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit("--ai-fix needs the ANTHROPIC_API_KEY environment variable.")
        try:
            import anthropic
        except ImportError:
            raise SystemExit("--ai-fix needs the Anthropic SDK:  pip install anthropic")
        return anthropic.Anthropic()

    def _tracked(self) -> List[str]:
        r = run(["git", "ls-files"], cwd=self.project)
        return [l.strip() for l in r.stdout.splitlines() if l.strip()]

    def editable(self, rel: str, tracked: set) -> bool:
        rel = rel.replace("\\", "/")
        if rel.startswith("/") or ".." in PurePosixPath(rel).parts or rel not in tracked:
            return False
        name = PurePosixPath(rel).name
        return not (name in PROTECTED_NAMES or rel.startswith(".github/") or is_test_path(rel))

    # -- step 1: context -----------------------------------------------------
    def _rel(self, raw: str) -> Optional[str]:
        p = Path(raw.replace("\\", os.sep))
        try:
            p = (p if p.is_absolute() else self.project / p).resolve()
            return p.relative_to(self.project.resolve()).as_posix()
        except (ValueError, OSError):
            return None

    def collect(self, c: Candidate, test_output: str, tracked: List[str]) -> List[str]:
        tset, picked = set(tracked), []

        def add(rel):
            if rel and rel in tset and rel not in picked and len(picked) < MAX_FILES:
                picked.append(rel)

        for raw in PATH_RE.findall(test_output):            # files named in the traceback
            add(self._rel(raw))
        pkg = re.escape(c.name.split("/")[-1].replace("-", "_"))
        uses = re.compile(rf"(import\s+{pkg}\b|from\s+{pkg}\b|require\(['\"]{re.escape(c.name)}|from\s+['\"]{re.escape(c.name)})")
        for rel in tracked:                                  # files that use the package
            if Path(rel).suffix in SOURCE_EXT:
                try:
                    if uses.search((self.project / rel).read_text(encoding="utf-8", errors="ignore")):
                        add(rel)
                except OSError:
                    pass
        return picked

    def _render(self, files: List[str], tset: set) -> str:
        out, total = [], 0
        for rel in files:
            try:
                text = (self.project / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if len(text) > MAX_FILE_BYTES or total + len(text) > MAX_TOTAL_BYTES:
                continue
            total += len(text)
            tag = "EDITABLE" if self.editable(rel, tset) else "READ-ONLY"
            out.append(f'<file path="{rel}" access="{tag}">\n{text}\n</file>')
        return "\n\n".join(out)

    # -- step 2+3: ask, parse, validate ---------------------------------------
    @staticmethod
    def _api_error_message(e: Exception) -> str:
        body = getattr(e, "body", None)
        if isinstance(body, dict):
            msg = (body.get("error") or {}).get("message")
            if msg:
                return msg
        return getattr(e, "message", None) or str(e)

    def _ask(self, messages: List[dict]) -> str:
        resp = self.client.messages.create(model=self.model, max_tokens=4000,
                                           system=SYSTEM_PROMPT, messages=messages)
        return "".join(getattr(b, "text", "") for b in resp.content)

    @staticmethod
    def parse(text: str) -> dict:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise FixError("reply contained no JSON object")
        data = json.loads(text[start:end + 1])
        if not isinstance(data.get("edits"), list):
            raise FixError("reply JSON has no 'edits' list")
        return data

    def apply_edits(self, edits: List[dict], tset: set) -> Dict[str, Tuple[str, str]]:
        """Validate ALL edits first, then write. Raises FixError without touching disk.
        Returns {path: (before, after)}."""
        staged: Dict[str, str] = {}
        original: Dict[str, str] = {}
        for e in edits:
            rel = str(e.get("path", "")).replace("\\", "/")
            while rel.startswith("./"):
                rel = rel[2:]
            if not self.editable(rel, tset):
                raise FixError(f"edit to non-editable file refused: {rel}")
            if rel not in original:
                original[rel] = (self.project / rel).read_text(encoding="utf-8")
            text = staged.get(rel, original[rel])
            if "content" in e:
                content = e["content"]
                if not isinstance(content, str) or not content.strip():
                    raise FixError(f"empty 'content' for {rel}")
                staged[rel] = content if content.endswith("\n") else content + "\n"
                continue
            old, new = e.get("old"), e.get("new")
            if not isinstance(old, str) or not isinstance(new, str) or not old:
                raise FixError(f"malformed edit for {rel}: need old+new, or content")
            if text.count(old) != 1:
                raise FixError(f"'old' text must match exactly once in {rel} (found {text.count(old)})")
            staged[rel] = text.replace(old, new, 1)
        for rel, text in staged.items():
            (self.project / rel).write_text(text, encoding="utf-8")
        return {rel: (original[rel], staged[rel]) for rel in staged}

    @staticmethod
    def _diff(changes: Dict[str, Tuple[str, str]]) -> str:
        import difflib
        out = []
        for rel, (before, after) in changes.items():
            out.extend(difflib.unified_diff(before.splitlines(), after.splitlines(),
                                            f"a/{rel}", f"b/{rel}", lineterm=""))
        return "\n".join(out) or "(no change)"

    # -- step 4: loop ----------------------------------------------------------
    def try_fix(self, c: Candidate, test_output: str,
                run_tests: Callable[[], Tuple[bool, str]]) -> FixOutcome:
        if self.disabled_reason:
            return FixOutcome(False, explanation=f"AI skipped ({self.disabled_reason})")
        tracked = self._tracked()
        tset = set(tracked)
        files = self.collect(c, test_output, tracked)
        if not any(self.editable(f, tset) for f in files):
            return FixOutcome(False, explanation="no editable source files involved in the failure")

        touched: List[str] = []
        history: List[str] = []
        messages = [{"role": "user", "content":
                     f"Ecosystem: {c.ecosystem}\nUpgraded package: {c.name} {c.current} -> {c.target}\n\n"
                     f"Failing test output:\n<test_output>\n{test_output[-6000:]}\n</test_output>\n\n"
                     f"Project files:\n{self._render(files, tset)}"}]
        output = test_output
        for attempt in range(1, self.attempts + 1):
            log.info("   AI fix attempt %d/%d (%s)...", attempt, self.attempts, self.model)
            try:
                reply = self._ask(messages)
            except Exception as e:      # network, auth, billing, rate limit, ...
                self.disabled_reason = self._api_error_message(e)
                who = "Ollama" if self.provider == "ollama" else "Claude API"
                log.warning("   %s unavailable, AI fixes turned off for this run: %s",
                            who, self.disabled_reason)
                return FixOutcome(False, touched, f"AI unavailable: {self.disabled_reason}", attempt, output, history)
            messages.append({"role": "assistant", "content": reply})
            try:
                data = self.parse(reply)
                if not data["edits"]:
                    history.append(f"Attempt {attempt}: model declined - {data.get('explanation', '')}")
                    return FixOutcome(False, touched, data.get("explanation", "model declined"), attempt, output, history)
                changes = self.apply_edits(data["edits"], tset)
                for f in changes:
                    if f not in touched:
                        touched.append(f)
            except (FixError, json.JSONDecodeError) as e:
                log.warning("   AI reply rejected: %s", e)
                history.append(f"Attempt {attempt}: reply rejected - {e}")
                messages.append({"role": "user", "content":
                                 f"Your reply was rejected: {e}.\n\nHere are the CURRENT files:\n"
                                 f"{self._render(touched or files, tset)}\n\n"
                                 "Reply again with valid JSON. Tip: for a short file, use the whole-file "
                                 '{"path": ..., "content": ...} form.'})
                continue

            ok, output = run_tests()
            history.append(f"Attempt {attempt}: {data.get('explanation', '')} -> "
                           f"tests {'PASS' if ok else 'FAIL'}\n```diff\n{self._diff(changes)}\n```")
            if ok:
                return FixOutcome(True, touched, data.get("explanation", ""), attempt, output, history)
            log.info("   tests still failing after AI edit")
            messages.append({"role": "user", "content":
                             f"Tests still fail after your edits:\n<test_output>\n{output[-6000:]}\n</test_output>\n\n"
                             f"Current files:\n{self._render(touched or files, tset)}\n\n"
                             "Reply with further edits against the CURRENT file contents."})
        return FixOutcome(False, touched, "AI could not make the tests pass", self.attempts, output, history)
