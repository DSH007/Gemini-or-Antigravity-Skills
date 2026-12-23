# Model Tiers, Companion Skills & Edge-Case Checklists

## 1. Generalized Capability Tiers (Model-Agnostic Spec)

Define roles by **capability tier**, never by brittle legacy aliases (`pro`, `flash`, and `flash_lite` are deprecated/legacy names and may not exist).

| Tier ID | Purpose | Characteristics |
|---|---|---|
| **`TIER-HIGH`** | **High-Reasoning / Adversarial** | Strongest available reasoning & coding accuracy. Used for adversarial skeptics, bug-class probes, security audits, full confirmation gates, final max-loop review-only passes, and subtle concurrency/security/cross-platform root-cause fixes. |
| **`TIER-BALANCED`** | **Standard / General** | Strong coding & coordination with lower latency/quota cost than `TIER-HIGH`. Used for per-repo coordinators, routine scoped fixes, cleanup/simplification lenses, and standard test-gap reviews. |
| **`TIER-FAST`** | **Fast / Lightweight** | Highest speed & lowest token/quota cost. Used for repo discovery, snapshot script execution, simple factual/docs lookup, and mechanical scans. |
| **`TIER-ORCH`** | **Orchestrator (Optional)** | Paired planner + fast executor model when available in the runtime, suitable for multi-step per-repo coordination loops. |
| **`inherit`** | **Session Default** | Uses the parent session's active model. Final fallback when explicit selection is unavailable, restricted by plan, or unsupported by the runtime. |

### Role-to-Tier Matrix

| Role / Task | Subagent Type (with Fallback) | Target Tier | Rationale |
|---|---|---|---|
| Repo discovery & snapshot script execution | Main caller / `self` | `TIER-FAST` | Mechanical git/filesystem inventory |
| Simple factual/docs lookup | `research` (fallback: `self`) | `TIER-FAST` | Fast read-only scanning |
| Test coverage check (simple CRUD/scripts) | `test-engineer` (fallback: `self`) | `TIER-BALANCED` or `TIER-FAST` | Structured checklist & test gap spotting |
| Code cleanup / simplification lens | `code-reviewer` (fallback: `self`) | `TIER-BALANCED` or `TIER-FAST` | Readability & dead-code scan after correctness stabilizes |
| Per-Repo Review Coordinator (multi-repo tree) | `self` (`EnableSubagentTools: true`) | `TIER-ORCH` or `TIER-BALANCED` | Orchestrates child specialists & deduplicates findings |
| **Adversarial Skeptic Reviewer** | `code-reviewer` (fallback: `self`) | **`TIER-HIGH`** | Highest priority for finding subtle logic, race, and edge-case flaws |
| **Linked-Code & Bug-Class Probe** | `code-reviewer` / `research` (fallback: `self`) | **`TIER-HIGH`** | Cross-file invariant reasoning & spotting non-obvious bug siblings |
| **Security & Hardening Audit** | `security-auditor` (fallback: `self`) | **`TIER-HIGH`** | Threat modeling, injection, auth/CORS, secrets, K8s/Docker escapes |
| **Full Confirmation Gate / Max-Loop Final Review** | `code-reviewer` (fallback: `self`) | **`TIER-HIGH`** | Independent final full-diff gate |
| Per-Repo Fix Subagent (routine edits) | `self` | `TIER-BALANCED` | Accurate scoped edits + offline test execution |
| Per-Repo Fix Subagent (concurrency/security/root-cause) | `self` | **`TIER-HIGH`** | Avoids oscillating/band-aid patches |

## 2. Current Model Snapshot & Live Selection Logic

### Current Antigravity / Gemini Snapshot *(Last Verified: 2026-12-23)*

> [!NOTE]
> Verify availability against the live tool schema (`invoke_subagent` `Model` options, `swarm models`, or IDE/CLI picker) before every run — model lineups and plan eligibility change frequently.

| Tier ID | Preferred Order (Try Left → Right) | Notes |
|---|---|---|
| **`TIER-HIGH`** | `Gemini Carbon (High)` → `Gemini Neon (XHigh)` → `Gemini Neon (High)` → `Gemini Carbon (Medium)` | Carbon & Neon require paid eligible plans (not Free/Starter Quota). |
| **`TIER-BALANCED`** | `Gemini Neon (Medium)` → `Gemini Carbon (Medium)` → `Gemini Helium (High)` → `inherit` | Helium is high-efficiency; good default if Neon/Carbon quota is tight. |
| **`TIER-FAST`** | `Gemini Helium (Medium)` → `Gemini Helium (Low)` → `Gemini Hydrogen (Medium)` → `Gemini Hydrogen (Low)` | Hydrogen is available across all plans (including Free/Plus/Starter Quota). |
| **`TIER-ORCH`** | `Orchestrator (Carbon)` → `Orchestrator (Neon)` → `inherit` | Pairs a planner model with a faster executor model. |

*Legacy note:* `pro`, `flash`, and `flash_lite` are **legacy aliases** and should not be assumed present or mapped to current frontier models.

### Dynamic Model Selection Steps

1. **Inspect live models:** Check the models actually exposed by the current runtime/tool schema (and respect any explicit model requested by the user).
2. **Pick first eligible model per tier:** Select the highest-priority model in the target tier that exists **and** is eligible under the user's active plan/quota.
3. **Auto-refresh rule when a listed model is missing or deprecated:**
   - Run web research against official sources:
     - `https://antigravity.google/docs/models.md`
     - `https://antigravity.google/api/releases.json`
     - or `search_web` scoped to `domain: "antigravity.google"` for current Gemini / Antigravity models and thinking levels.
   - Re-map the newly available models onto `TIER-HIGH`, `TIER-BALANCED`, `TIER-FAST`, and `TIER-ORCH` by capability/latency/quota tier.
   - **Updating this file:** If you are working inside [DSH007/Gemini-or-Antigravity-Skills](https://github.com/DSH007/Gemini-or-Antigravity-Skills) (or with explicit user permission to update installed skills), update the snapshot table above and its `Last Verified` date (mirroring per your sync rules if configured). Otherwise, use the refreshed mapping for the active session and note it in the final report without silently modifying unrelated skill files.
4. **Usage-limit / unavailable-model fallback chain:**
   - On quota exhaustion, rate limit, plan restriction, or model-not-found error:
     1. Try the **next model in the same tier** (e.g., `TIER-HIGH`: `Gemini Carbon (High)` → `Gemini Neon (XHigh)` → `Gemini Neon (High)` → `Gemini Carbon (Medium)`).
     2. If the entire tier is unavailable/exhausted, step down one tier (`TIER-HIGH` → `TIER-BALANCED` → `TIER-FAST` → `inherit`).
     3. If a runtime rejects explicit `Model` overrides entirely, omit `Model` (use `inherit`).
   - **Transparency rule:** Whenever a `TIER-HIGH` review or fix falls back to a lower tier or `inherit`, **explicitly report the fallback and reason** in the final summary (never silently downgrade).

> [!TIP]
> Built-in read-only personas (e.g., `code-reviewer`, `security-auditor`) typically have **no shell or directory-listing tool**, and only coordinators with `EnableSubagentTools: true` (e.g., `self`) can spawn nested subagents. Always pre-generate snapshot files before invoking reviewers.

## 3. Companion Skills (Install Before Starting)

Rather than duplicating full third-party plugins, install these companion skills from their canonical public sources:

| Skill | Status | Canonical Source / Install Location | Fallback if Missing |
|---|---|---|---|
| `devils-advocate-spec-implementation` | Recommended | [DSH007/Gemini-or-Antigravity-Skills](https://github.com/DSH007/Gemini-or-Antigravity-Skills) (`skills/devils-advocate-spec-implementation/`) | Use Templates 2 & 3 in `reviewer-prompts.md` |
| `code-review-and-quality` | Recommended | Marketplace plugin: `agent-skills` | Use Template 2 severity labels (`Critical`/`Required`/`Consider`/`Nit`) |
| `doubt-driven-development` | Recommended | Marketplace plugin: `agent-skills` | Enforce no-`CLAIM` separation & manual reconciliation manually |
| `code-simplification` | Optional | Marketplace plugin: `agent-skills` | Use Template 4 in `reviewer-prompts.md` |
| `security-and-hardening` | Recommended (when touching auth/APIs/infra) | Marketplace plugin: `agent-skills` | Use `security-auditor` subagent + checklist §4C below |
| `debugging-and-error-recovery` | Recommended (on stall/oscillation) | Marketplace plugin: `agent-skills` | Escalate root-cause trace to a `TIER-HIGH` subagent |
| `test-driven-development` | Optional (for bugfix regression tests) | Marketplace plugin: `agent-skills` | Explicitly request failing-then-passing regression checks |
| `git-workflow-and-versioning` | Recommended (if committing after a `CONFIRMED_CLEAN` loop) | Marketplace plugin: `agent-skills` | Run secret scan + `git diff --staged` + atomic commits manually |

**Installing `devils-advocate-spec-implementation` (from the public repo):**
```bash
git clone https://github.com/DSH007/Gemini-or-Antigravity-Skills.git
cp -a Gemini-or-Antigravity-Skills/skills/devils-advocate-spec-implementation ~/.gemini/config/skills/
```

**What IS bundled inside `skills/review-loop-antigravity/`:**
- `SKILL.md` — full orchestration rules, triggers, strict commit/push policy, delta→full confirmation cadence, max 10 loops + final review-only full-diff pass, hierarchical multi-repo flow
- `references/reviewer-prompts.md` — standalone adversarial/coordinator/probe/cleanup/confirmation/fixer prompts
- `references/model-tiers-and-skills.md` — this guide, dynamic model selection/fallback rules, & edge-case checklists
- `scripts/prepare_review_snapshot.py` — stdlib-only multi-repo snapshot & raw-byte EOL/BOM/trailing-LF auditor

## 4. Domain Edge-Case Audit Checklists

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
