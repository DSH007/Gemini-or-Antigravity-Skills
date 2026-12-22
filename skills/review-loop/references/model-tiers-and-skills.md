# Model Tiers, Companion Skills & Edge-Case Checklists

## 1. Model-Tier Routing Matrix

Use the `Model` argument on `invoke_subagent` intentionally so high-cost reasoning is reserved for adversarial/subtle tasks while fast tiers handle mechanical work.

| Role / Task | Subagent Type | Recommended Model | Rationale |
|---|---|---|---|
| Repo discovery & snapshot script execution | Main caller / `self` | `flash_lite` or `flash` | Mechanical git/filesystem inventory |
| Simple factual/docs lookup | `research` | `flash` | Fast read-only scanning |
| Test coverage check (simple CRUD/scripts) | `test-engineer` | `flash` or `inherit` | Structured checklist & test gap spotting |
| Code cleanup / simplification lens | `code-reviewer` | `flash` or `inherit` | Readability & dead-code scan after correctness stabilizes |
| Per-Repo Review Coordinator (multi-repo tree) | `self` (needs `EnableSubagentTools: true`) | `inherit` | Orchestrates child specialists & deduplicates findings |
| **Adversarial Skeptic Reviewer** | `code-reviewer` | **`pro`** | Highest priority for finding subtle logic, race, and edge-case flaws |
| **Linked-Code & Bug-Class Probe** | `code-reviewer` / `research` | **`pro`** | Cross-file invariant reasoning & spotting non-obvious bug siblings |
| **Security & Hardening Audit** | `security-auditor` | **`pro`** | Threat modeling, injection, auth/CORS, secrets, K8s/Docker escapes |
| **Full Confirmation Gate (final pass)** | `code-reviewer` | **`pro`** | Independent final gate after delta passes clean |
| Per-Repo Fix Subagent (routine edits) | `self` | `inherit` | Accurate scoped edits + offline test execution |
| Per-Repo Fix Subagent (concurrency/security/root-cause) | `self` | `pro` | Avoids oscillating/band-aid patches |

> [!NOTE]
> In Antigravity `invoke_subagent`, stick to `inherit`, `flash_lite`, `flash`, or `pro` unless the user explicitly asks for a specific named model. Also verify whether a chosen subagent type supports nested subagents (`EnableSubagentTools`) and shell access — built-in read-only personas (e.g., `code-reviewer`, `security-auditor`) typically have **no shell tool**, so always pass pre-generated snapshot paths.

## 2. Companion Skills (Install Before Starting)

Rather than duplicating full third-party plugins, install these companion skills from their canonical sources:

| Skill | Status | Install Location | Fallback if Missing |
|---|---|---|---|
| `devils-advocate-spec-implementation` | Recommended | `Gemini-or-Antigravity-Skills/skills/` (same repo) | Use Template 2 & 3 in `reviewer-prompts.md` |
| `code-review-and-quality` | Recommended | Marketplace plugin: `agent-skills` | Use Template 2 severity labels (`Critical`/`Required`/`Consider`/`Nit`) |
| `doubt-driven-development` | Recommended | Marketplace plugin: `agent-skills` | Enforce no-`CLAIM` separation & manual reconciliation manually |
| `code-simplification` | Optional | Marketplace plugin: `agent-skills` | Use Template 4 in `reviewer-prompts.md` |
| `security-and-hardening` | Recommended (when touching auth/APIs/infra) | Marketplace plugin: `agent-skills` | Use `security-auditor` subagent + checklist §3C below |
| `debugging-and-error-recovery` | Recommended (on stall/oscillation) | Marketplace plugin: `agent-skills` | Escalate root-cause trace to a `pro` subagent |
| `test-driven-development` | Optional (for bugfix regression tests) | Marketplace plugin: `agent-skills` | Explicitly request failing-then-passing regression checks |
| `git-workflow-and-versioning` | Recommended (if committing after loop) | Marketplace plugin: `agent-skills` | Run secret scan + `git diff --staged` + atomic commits manually |

**What IS bundled inside `skills/review-loop/`:**
- `SKILL.md` — full orchestration rules, triggers, delta→full confirmation cadence, max 10 loops, hierarchical multi-repo flow
- `references/reviewer-prompts.md` — standalone adversarial/coordinator/probe/cleanup/confirmation/fixer prompts
- `references/model-tiers-and-skills.md` — this guide & edge-case checklists
- `scripts/prepare_review_snapshot.py` — stdlib-only multi-repo snapshot & raw-byte EOL/BOM/trailing-LF auditor

## 3. Domain Edge-Case Audit Checklists

Hand the relevant section(s) to reviewers as part of `CONTRACT` when those file types are in scope.

### A. Cross-Platform (Windows PowerShell 5.1/7 ↔ Ubuntu bash/POSIX)
- Line endings match `.gitattributes` / repo convention (`.sh`, `.py`, `.md`, `.yaml`, `.json` → LF, no BOM; `.ps1` → CRLF + UTF-8 BOM where Windows PS 5.1 parses non-ASCII).
- Trailing newline present on text files; no stray bare CR (`\r`) bytes.
- PowerShell `$ErrorActionPreference = "Stop"` does not accidentally abort on native CLI stderr warnings (e.g., `kubectl`, `docker`, `git`).
- PowerShell piping/encoding avoids UTF-16/ASCII corruption (`$OutputEncoding` / `[System.Text.UTF8Encoding]::new($false)` where writing UTF-8 files).
- Python invocation accounts for `python` vs `python3` / `py -3`.
- Paths with spaces or Windows drive letters / `/mnt/host/` vs native Linux vs Minikube VM paths are quoted and normalized.
- Shell scripts use `set -euo pipefail` (bash) or POSIX-safe constructs (for `/bin/sh` — no bashisms like `[[`, `pipefail`, arrays).

### B. Containers, Compose & Kubernetes
- `initContainers` wait loops have bounded timeouts and match active/readiness endpoints (not dead ports or wrong service names).
- `startupProbe` vs `livenessProbe` vs `readinessProbe` paths/ports/timeouts cannot kill a slow-starting service.
- `strategy: Recreate` vs `RollingUpdate` for `ReadWriteOnce` PVCs or `hostPath` writers.
- `hostPath` permissions and root-owned files created by containers do not break local dev/cleanup.
- Incremental deploys handle orphaned/renamed resources (labels/selectors/Service targets stay aligned).
- Offline/air-gapped wheel caches, `.dockerignore`, and `.gitignore` (e.g., `!dir/.gitkeep` negated properly when parent dir uses `dir/*` vs `dir/`).

### C. Security & Secrets Hygiene
- No tracked/staged `.env`, `.pem`, `.key`, private keys, tokens, or hardcoded production credentials.
- CORS origins are strict (no wildcard `*` with credentials), JSON/env quoting preserves list parsing.
- No shell command injection from interpolated diffs, branch names, filenames, or user input (prefer argv lists, `stdin`, or `--`).
- Untrusted inputs validated at boundaries; read-only sandboxes for any cross-model CLI review.
- No permission/sandbox bypasses (e.g., do not probe or bypass restricted Docker sockets).

### D. Code, Diff & Verification Hygiene
- Check **live files on disk**, never rely solely on remembered edits or old diffs (multiple edits can silently drop lines or leave stale text).
- When inspecting untracked directories, enumerate **files inside them** (`git status -uall`), not just the directory name.
- Check both **uncommitted changes** and **unpushed commits** (including branches with no upstream tracking ref).
- Watch for double-escaped sequences in generated reports/f-strings (e.g., `\\n` instead of `\n`).
- Never report unrun commands (`mvn`, `npm`, `pwsh`, Docker daemon builds) as passing; list them separately under "Not Run".
