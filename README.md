# Dependency Upgrade Agent

Finds outdated or vulnerable packages, upgrades them **one at a time**, runs your tests after each one,
**commits** the ones that pass and **rolls back** the ones that break. Supports **pip** (`requirements.txt`)
and **npm** (`package.json`). Every successful upgrade is its own git commit on a new branch.

```
discover ──► plan ──► for each package:  upgrade ──► test ──┬─ pass ──► git commit
 (outdated     (security                                    └─ fail ──► git restore + env restore
  + audit)      first)                                                    └─► re-test (must be green, else STOP)
                                                                ──► report (.md + .json)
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
| 3. Find vulnerable | `pip-audit -r requirements.txt -f json` / `npm audit --json`. Target = lowest version that fixes *all* listed vulns. | same |
| 4. Plan | Merge both lists. Sort: vulnerable first, then patch → minor → major. Apply `--max-bump` / `--exclude`. | `agent.py: discover()` |
| 5. Safety checks | Must be a git repo with a clean tree, and the **baseline tests must pass** before anything changes. Creates a work branch. | `git_ops.py`, `agent.py: run()` |
| 6. Upgrade one | pip: snapshot `pip freeze`, install `name==target`, rewrite the pin. npm: `npm install name@target --save-exact`. | `upgrade()` |
| 7. Test | Runs the test command (default `pytest -q` / `npm test`). | `agent.py: run_tests()` |
| 8a. Pass → commit | `deps(pip): bump requests 2.25.0 -> 2.34.2`, with the CVE IDs in the body. | `agent.py: apply()` |
| 8b. Fail → roll back | `git checkout HEAD -- <manifests>`, then restore the env (pip: back to the exact frozen snapshot, including transitive deps; npm: `npm ci`). | `rollback()` |
| 9. Verify rollback | Re-runs the tests. If they're not green again, the run **stops** so the next upgrade isn't tested against a broken environment. | `apply()` |
| 10. Report | Markdown table + JSON, including the failing test output for every rolled-back package. | `report.py` |

## Why each upgrade gets a full environment snapshot
Upgrading one package can silently upgrade its dependencies (for example, `pytest 9` pulls in a newer `packaging`).
If rollback only reinstalled the package itself, the next upgrade would be tested against a polluted environment
and fail for the wrong reason. The pip adapter therefore restores the *entire* `pip freeze` snapshot, and the agent
re-runs the tests to prove the rollback worked.

## Running it on a schedule
`.github/workflows/dependency-upgrades.yml` runs the agent weekly and opens a PR with the upgrades that passed,
using the report as the PR body. Before using it, set the install line to wherever you host this repo.

## Adding another ecosystem (Poetry, Cargo, Go…)
Subclass `managers/base.py:PackageManager` and implement `detect`, `outdated`, `audit`, `upgrade`, `rollback`,
`manifest_files`, `default_test_command`. Then add it to `ALL_MANAGERS`.

## Limitations
- pip: only manages direct deps pinned with `==` in `requirements.txt` (no Poetry/pip-tools lockfiles yet).
- npm: pins upgraded packages to exact versions (`--save-exact`); security fixes only for direct deps.
- Tests are your safety net: an upgrade with no test coverage will "pass."

## Develop
```bash
pip install -e . pytest && pytest -q tests
```
