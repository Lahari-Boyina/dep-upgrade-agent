# Dependency Upgrade Agent

[![tests](https://github.com/Lahari-Boyina/dep-upgrade-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Lahari-Boyina/dep-upgrade-agent/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.9%2B-blue)
![ecosystems](https://img.shields.io/badge/supports-pip%20%7C%20npm-orange)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Keeps your dependencies up to date without breaking your build.** It finds outdated and vulnerable
packages, upgrades them **one at a time**, runs your tests after each one, **commits** what passes and
**rolls back** what breaks. With `--ai-fix`, it asks Claude to adapt your code when an upgrade breaks it.

![demo](docs/demo.gif)

*A real run: two upgrades pass and are committed (one fixes 4 security advisories); two break the
tests and are rolled back, with each rollback verified by re-running the tests.*

## Features

- 🔍 **Finds what to upgrade:** outdated packages plus known vulnerabilities (`pip-audit`, `npm audit`); security fixes go first
- 🧪 **Tests every upgrade on its own,** so one bad package never blocks the others
- ↩️ **Safe rollback:** restores the manifest *and* the whole environment (including transitive deps), then re-runs the tests to prove it
- 🤖 **Optional AI fixes:** Claude, or a free local model via Ollama, edits your source (never your tests) to adapt to breaking changes
- 🌿 **Clean git history:** one commit per upgrade on a separate branch, ready for a pull request
- ⏰ **Runs weekly in GitHub Actions** and opens a PR ([example](https://github.com/Lahari-Boyina/demo-project/pulls?q=is%3Apr))
- 🪟 **Works on Windows, macOS and Linux;** handles `==` pins and `>=` ranges in `requirements.txt`, plus `package.json`

## How it works

```mermaid
flowchart LR
    A[Find outdated +<br/>vulnerable packages] --> B[Plan<br/>security first]
    B --> C[Upgrade ONE package]
    C --> D{Tests pass?}
    D -- yes --> E[git commit]
    D -- no --> F{--ai-fix?}
    F -- yes --> G[Claude edits source code<br/>tests are read-only] --> H{Tests pass?}
    H -- yes --> E
    H -- no --> I[Undo AI edits]
    F -- no --> J
    I --> J[Roll back manifest + environment]
    J --> K[Re-run tests<br/>must be green]
    E --> L{More packages?}
    K --> L
    L -- yes --> C
    L -- no --> M[Report + pull request]
```

## Quick start

```bash
pip install -e .                     # installs the `dep-agent` command (needs pip-audit, packaging)
cd /path/to/your/project             # must be a git repo with a clean working tree
dep-agent . --dry-run                # show the plan only
dep-agent .                          # do it
dep-agent . --max-bump minor         # skip major bumps (security fixes are still tried)
dep-agent . --only-vulnerable        # only fix packages with known CVEs
dep-agent . --test-cmd "make test" --exclude django
```

Results: a branch `deps/upgrade-<timestamp>` with one commit per upgrade, plus
`.dep-agent/upgrade-report.md` and `upgrade-report.json`.

## How it works, step by step

| Step | What happens | Code |
|---|---|---|
| 1. Detect | Looks for `requirements.txt` (pip) and/or `package.json` (npm). Uses `.venv/bin/python` if present. | `managers/__init__.py` |
| 1b. Sync env | If the installed packages don't match the manifest (common after `git checkout`), warn, then reinstall from the manifest before doing anything else. | `drift()`, `sync()` |
| 2. Find outdated | pip: each `==` pin in requirements.txt vs. the newest version on PyPI (`pip index versions`), never the installed env / npm: `npm outdated --json` | `pip_manager.py`, `npm_manager.py` |
| 3. Find vulnerable | pip: `pip-audit --no-deps` on the exact versions in use (pins, or installed versions for `>=` lines) / `npm audit --json`. Target = lowest version that fixes *all* listed vulns. | same |
| 4. Plan | Merge both lists. Sort: vulnerable first, then patch → minor → major. Apply `--max-bump` / `--exclude`. | `agent.py: discover()` |
| 5. Safety checks | Must be a git repo with a clean tree, and the **baseline tests must pass** before anything changes. Creates a work branch. | `git_ops.py`, `agent.py: run()` |
| 6. Upgrade one | pip: snapshot `pip freeze`, install `name==target`, rewrite the pin. npm: `npm install name@target --save-exact`. | `upgrade()` |
| 7. Test | Runs the test command (default `pytest -q` / `npm test`). | `agent.py: run_tests()` |
| 8a. Pass → commit | `deps(pip): bump requests 2.25.0 -> 2.34.2`, with the CVE IDs in the body. | `agent.py: apply()` |
| 8b. Fail → roll back | `git checkout HEAD -- <manifests>`, then restore the env (pip: back to the exact frozen snapshot, including transitive deps; npm: `npm ci`). | `rollback()` |
| 9. Verify rollback | Re-runs the tests. If they're not green again, the run **stops** so the next upgrade isn't tested against a broken environment. | `apply()` |
| 8c. AI fix (optional) | With `--ai-fix`, before rolling back: ask Claude for a guarded code fix, re-test, commit if green. | `fixer.py` |
| 10. Report | Markdown table + JSON, including the failing test output for every rolled-back package. | `report.py` |

## AI code fixes (`--ai-fix`)
When an upgrade breaks the tests, the agent can ask Claude to adapt your code before giving up:

1. **Collect context** – the failing test output, the project files named in the traceback,
   and every file that imports the upgraded package.
2. **Ask the model** – it replies with JSON edits: exact search/replace, or the whole new file
   (easier for small local models).
3. **Guardrails** – edits are only allowed in git-tracked source files. Tests, `requirements.txt`,
   `package.json`, lock files and `.github/` are read-only, so the AI can't "fix" an upgrade by
   weakening a test. All edits are validated before anything is written.
4. **Re-test** – up to `--ai-attempts` rounds (2 for Claude, 5 for Ollama), feeding each new failure
   and the current files back. Every attempt is shown as a diff in the report.
5. **Commit or undo** – on success, the upgrade and the code fix are one commit
   (`... (with AI code fix)`, explanation in the body, 🤖 in the report). On failure every edited
   file is restored and the upgrade is rolled back as usual.

```bash
pip install -e ".[ai]"                 # adds the anthropic SDK
set ANTHROPIC_API_KEY=sk-ant-...       # Windows (use export on macOS/Linux)
dep-agent . --ai-fix                   # optional: --ai-model claude-opus-5-5 --ai-attempts 3
```
**Free, local alternative: Ollama.** No API key and no cost; the model runs on your own computer.
Install Ollama from [ollama.com](https://ollama.com), then:
```bash
ollama pull qwen2.5-coder:7b           # ~5 GB download; use qwen2.5-coder:3b on 8 GB RAM machines
dep-agent . --ai-fix --ai-provider ollama          # add --ai-model qwen2.5-coder:3b for the small one
```
Local models are slower and less reliable than Claude, but the same guardrails apply: tests stay
read-only, and every failed attempt is undone.

In GitHub Actions, add an `ANTHROPIC_API_KEY` repository secret and the workflow turns `--ai-fix` on automatically.
Always review AI commits (`git show <sha>`) before merging – passing tests prove only what the tests check.

## Why each upgrade gets a full environment snapshot
Upgrading one package can silently upgrade its dependencies (for example, `pytest 9` pulls in a newer `packaging`).
If rollback only reinstalled the package itself, the next upgrade would be tested against a polluted environment
and fail for the wrong reason. The pip adapter therefore restores the *entire* `pip freeze` snapshot, and the agent
re-runs the tests to prove the rollback worked.

## Running it on a schedule
`examples/github-workflow.yml` (copy it to `.github/workflows/` in the project to upgrade) runs the agent weekly and opens a PR with the upgrades that passed,
using the report as the PR body. It installs the agent from `github.com/<your-account>/dep-upgrade-agent`.

## Adding another ecosystem (Poetry, Cargo, Go…)
Subclass `managers/base.py:PackageManager` and implement `detect`, `outdated`, `audit`, `upgrade`, `rollback`,
`manifest_files`, `default_test_command`. Then add it to `ALL_MANAGERS`.

## Limitations
- pip: manages direct deps in `requirements.txt` written as `name==X` (pin is rewritten) or `name>=X` (minimum is raised to the tested version; upper bounds like `<3` are respected). Bare names, `~=`, URLs and Poetry/pip-tools lockfiles are left alone.
- npm: pins upgraded packages to exact versions (`--save-exact`); security fixes only for direct deps.
- Tests are your safety net: an upgrade with no test coverage will "pass."

## Develop
```bash
pip install -e . pytest && pytest -q tests
```
