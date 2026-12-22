---
name: review-loop
description: Runs a bounded (max 10 loops), adversarial, hierarchical multi-repo review-and-fix loop using fresh-context specialist subagents, model-tier routing, delta-first incremental checks with linked-code expansion, adjacent-code bug-class probes, and a full confirmation gate after clean delta passes. Trigger whenever the user says "review loop" or invokes /review-loop.
---

# Review Loop (`/review-loop`)

Run an adversarial, evidence-backed review-and-fix loop across one or more repositories until a **clean full confirmation review** passes or `max_loops` (default and hard cap: **10**) is reached.

## Triggers & Modes

| User Request | Scope | Mode |
|---|---|---|
| `"review loop"` or `/review-loop` (no repo named) | **All** git repos in the active workspace with uncommitted **or** unpushed changes | Change-scoped (`full-changes` R1 → `delta` R2+ → `full-changes` confirmation) |
| `/review-loop <repo-path-or-name>` | Only the named repo(s) | Change-scoped (same cadence) |
| `/review-loop ... full code` (explicitly asks for entire repo) | Named repo(s), or all repos in workspace if none named | Full-codebase (`full-repo` R1 → `delta` R2+ → `full-repo` confirmation) |

> [!IMPORTANT]
> If the user asks to commit/push after the loop, only commit/push **after** final confirmation passes (or explicit user override) and after verifying no secrets or unintended files are staged. Never force-push.

## Prerequisites & Companion Skills (Check First)

Before starting Round 1, verify which companion skills are installed on the machine. **Do not** copy third-party plugin trees into this skill or modify `~/.gemini/config/plugins/`. See [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md) for the full skill-to-role matrix and fallbacks.

| Companion Skill | Source | Purpose in Loop |
|---|---|---|
| `devils-advocate-spec-implementation` | Same repo (`Gemini-or-Antigravity-Skills`) | Spec drift & design-fork adversarial gates |
| `code-review-and-quality` | `agent-skills` plugin (Marketplace) | Five-axis review & severity taxonomy |
| `doubt-driven-development` | `agent-skills` plugin (Marketplace) | Fresh-context `ARTIFACT + CONTRACT` separation |
| `code-simplification` | `agent-skills` plugin (Marketplace) | Cleanup without behavioral drift |
| `security-and-hardening` | `agent-skills` plugin (Marketplace) | Threat boundary, injection, secret hygiene |
| `debugging-and-error-recovery` | `agent-skills` plugin (Marketplace) | Root-cause isolation for recurring/subtle bugs |
| `test-driven-development` | `agent-skills` plugin (Marketplace) | Regression tests for confirmed fixes |
| `git-workflow-and-versioning` | `agent-skills` plugin (Marketplace) | Atomic commits & pre-commit checks |

**If a companion skill is missing:** Tell the user which plugin/skill to install (Marketplace `agent-skills` or `Gemini-or-Antigravity-Skills`) before proceeding; if the user prefers to continue immediately, use the standalone adversarial prompts bundled in [references/reviewer-prompts.md](./references/reviewer-prompts.md) and note the degraded skill set in the final report.

## Non-Negotiable Architecture Rules

1. **Hierarchical isolation for multi-repo runs** — When **2+ repositories** are in scope, the main caller agent MUST NOT club diffs from multiple repos into one reviewer context. Spawn **one Repo Review Coordinator subagent per repository** (`TypeName: "self"` or a custom `define_subagent` with `EnableSubagentTools: true`; if nested subagents are unavailable in the current environment, fall back to launching the per-repo specialists directly from the main caller with isolated per-repo contexts and note the flat orchestration). Each coordinator spawns its own child specialist subagents (skeptic, devil's advocate, security, cleanup, research, test-engineer) and returns **consolidated, deduplicated findings** up to the main caller.
2. **Main caller owns fix dispatch** — Review coordinators and child reviewers are **read-only by policy against target repos** (never edit target repos during review). After collecting consolidated findings from all repo coordinators, the **main caller agent** spawns **separate per-repo Fix subagents** (one per repo with `Critical` or `Required` findings). Coordinators never directly edit the code they review.
3. **Fresh context & no `CLAIM` leakage** — Every review pass spawns a **fresh** subagent (do not reuse an author or prior-round reviewer for an adversarial gate). Pass only `ARTIFACT` + `CONTRACT` + objective snapshot paths — **never** pass the author's persuasive rationale or `"why this is safe"` summary.
4. **Pre-generate snapshots for read-only reviewers** — Built-in review personas (e.g., `code-reviewer`, `security-auditor`) may lack shell/directory-listing tools. Always run [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) (or equivalent read-only capture) **before** invoking reviewers and pass the exact absolute paths of the generated files.
5. **Verify live disk, not stale snapshots** — After any edit round, always regenerate a fresh snapshot before reviewing. Never re-run a reviewer against an unchanged artifact expecting a different answer.
6. **Hard cap: `max_loops = 10`** — Track `round` explicitly (1..10). If Round 10 still surfaces `Critical` or `Required` findings, **STOP** and escalate the remaining findings with full evidence to the user.

## Hierarchical Multi-Repo Flow

```text
Main Caller Agent (Orchestrator)
  ├─ Step 0: Repo Discovery & Snapshot Prep (flash / script)
  ├─ For EACH in-scope repo (parallel):
  │    └─ Repo Review Coordinator Subagent (isolated context, EnableSubagentTools=true)
  │         ├─ Adversarial Skeptic Reviewer (pro, fresh context, issues-only)
  │         ├─ Linked-Code / Bug-Class Probe (pro or flash, when triggered)
  │         ├─ Specialist Checks as needed:
  │         │    ├─ security-auditor (pro) — auth, input, secrets, headers, K8s/Docker
  │         │    ├─ code-simplification lens (flash/inherit) — complexity/dead code
  │         │    ├─ test-engineer (flash/inherit) — missing regression coverage
  │         │    └─ research (flash) — official docs / API / spec lookup
  │         └─ Returns consolidated, deduplicated JSON/Markdown findings to Main Caller
  ├─ Main Caller reconciles findings against actual files (ACTIONABLE / CONTRACT-MISREAD / TRADE-OFF / NOISE)
  ├─ For EACH repo with ACTIONABLE (Critical / Required) findings (parallel):
  │    └─ Per-Repo Fix Subagent (isolated context, edits ONLY its repo + runs local checks)
  └─ Next Round (delta-first → full confirmation gate on clean delta)
```

> [!NOTE]
> For a **single-repo** run, the main caller may run the Repo Review Coordinator logic directly (spawning child specialist subagents itself) rather than adding an extra coordinator hop.

## Delta-First vs. Full Confirmation Strategy

Avoid repeating expensive full-diff/full-repo reviews every round without sacrificing coverage:

1. **Round 1 (Baseline Full Review)**:
   - Change-scoped mode: `prepare_review_snapshot.py --mode full-changes` (covers staged + unstaged + untracked files **including files inside untracked directories** + unpushed commits vs upstream/remotes).
   - Full-code mode: `prepare_review_snapshot.py --mode full-repo`.
2. **Round 2+ (Delta-First Review, after fixes)**:
   - Run `prepare_review_snapshot.py --mode delta --prev-snapshot <prev_round_dir>`.
   - Reviewers inspect **only files modified since the previous loop** first (`delta.diff` + `delta_files`).
   - **Mandatory expansion to linked/coupled files**: If a delta file alters a public signature, shared helper, config key, env var, port/path, K8s selector/volume/probe, Dockerfile, `.gitignore`/`.gitattributes`, or deploy script, expand inspection to all linked callers/consumers/tests.
   - **Mandatory extra probe on existing code**: Whenever Round N-1 found a `Critical` or `Required` defect in changed code, run an extra targeted **bug-class probe** on adjacent/existing code in the same repo looking for the *same* class of mistake (e.g., same missing encoding flag, same unchecked null/empty path, same probe mismatch, same EOL/BOM flaw, same hardcoded secret/origin).
3. **Clean Delta → Full Confirmation Gate**:
   - When a **delta** round returns **0 Critical and 0 Required** findings (and zero unresolved linked/blast-radius issues), **do NOT stop immediately**.
   - Run **one full confirmation review** (`--mode full-changes`, or `--mode full-repo` in full-code mode) using a **fresh `pro`-tier adversarial skeptic** over the entire in-scope snapshot (including raw-byte EOL/BOM/trailing-LF report).
   - If the full confirmation review returns **CLEAN** → repo status is `CONFIRMED_CLEAN`!
   - If the full confirmation review finds any `Critical` or `Required` issue → fix it, mark repo back to `NEEDS_DELTA`, and continue the loop (still bounded by `max_loops = 10`).
4. **Per-repo exit in multi-repo runs**: Repos that reach `CONFIRMED_CLEAN` do **not** get re-reviewed in subsequent rounds unless another repo's fix touches a shared contract/cross-repo dependency.

## Step-by-Step Procedure

### Step 0: Discover Repos & Check Prerequisites

1. Verify companion skills (warn user if any recommended plugin is missing).
2. Choose a scratch directory outside the target repos (e.g., `<artifact_dir>/scratch/review-loop/r1`).
3. Run the snapshot script (model tier: `flash` / direct command):
   - Auto-discover workspace repos with uncommitted or unpushed changes:
     ```bash
     python3 "<skill_dir>/scripts/prepare_review_snapshot.py" \
       --workspace "<workspace_dir>" \
       --mode full-changes \
       --out-dir "<scratch_dir>/r1"
     ```
   - Specific repo(s): add `--repo "<path>"` (repeatable).
   - Full-codebase mode: use `--mode full-repo`.
   - Windows note: replace `python3` with `py -3` or `python` if needed.
4. Read `<scratch_dir>/r1/manifest.json` and check the script exit code. If exit code is non-zero or `repos_errored` is non-empty, report those failed repos immediately (never treat errored repos as clean). If `repos_included` is empty and `repos_errored` is empty (and not `full-repo` mode), report cleanly and exit.
5. Flag any `repos_included[].sensitive_files_detected` from `manifest.json` immediately — never copy secret contents into diffs/prompts.

### Step 1: Dispatch Review (Round `r`)

Use the exact prompt templates in [references/reviewer-prompts.md](./references/reviewer-prompts.md) and model tiers in [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md):

- **Baseline (`r == 1`)** or **Full Confirmation (`mode == full-changes`/`full-repo` after clean delta)**:
  - Use the repo's isolated snapshot directory (`repo_manifest.json`, `status.txt`, `diff.txt`, `eol_bom_report.txt`, `file_list.txt`).
  - Always include a **`pro`-tier** Adversarial Skeptic reviewer (issues-only prompt).
  - Add Domain Specialists based on touched file types (e.g., `security-auditor` for auth/CORS/secrets/K8s/Docker/CI, `test-engineer` for behavior changes, `code-simplification` lens for >100-line refactors).
- **Delta (`r >= 2`, after fixes)**:
  - Use `repo_manifest.json` (`delta_files`), `delta.diff`, and updated `eol_bom_report.txt`.
  - Pass the list of **previous-round bug classes** AND flag any delta file touching linked contracts (public signatures, shared helpers, config keys, env vars, K8s selectors/probes, Dockerfiles, `.gitignore`/`.gitattributes`, deploy scripts) so the coordinator triggers the **linked-code + adjacent existing-code probe** (do NOT pass the author's "fixed!" claims).

### Step 2: Reconcile Findings (Main Caller)

Do **not** rubber-stamp reviewer output. Re-read live files on disk for every finding and classify in precedence order:

1. **`CONTRACT_MISREAD`** — Reviewer flagged something because the provided contract/context lacked an invariant. Clarify the contract for the next round (no unnecessary code churn).
2. **`ACTIONABLE`** — Verified real defect (`Critical` or `Required`) requiring a code/config/test/doc fix.
3. **`TRADE_OFF`** — Real issue whose fix cost exceeds risk or is explicitly out of scope. Record clearly for the user; do not silently ignore.
4. **`NOISE`** — False positive contradicted by live callers/guards/specs. Document exact `file:line` refutation.

**Health checks (anti-stall & anti-theater):**
- **Oscillation / stall**: If the exact same `ACTIONABLE` finding reappears across **2 consecutive rounds** without progress, stop retrying the same patch — escalate to `debugging-and-error-recovery` (root-cause analysis at `pro` tier) or escalate to the user.
- **Doubt theater**: If 2+ rounds surface substantive findings and 0 are classified `ACTIONABLE`, pause and verify you are not dismissing real bugs.

### Step 3: Check Stop / Transition Gate

For each repo:
- **Has `ACTIONABLE` findings**:
  - If `r >= max_loops (10)` → mark `ESCALATED_MAX_LOOPS`.
  - Else → dispatch a **Per-Repo Fix Subagent** (Step 4).
- **Zero `ACTIONABLE` findings**:
  - If this round was a **`delta`** review → promote repo to `PENDING_FULL_CONFIRM` and run a **fresh full confirmation review** (`full-changes` or `full-repo`) in Round `r+1` (unless `r >= 10`, in which case report `DELTA_CLEAN_MAX_LOOPS_REACHED` and note that full confirmation could not run).
  - If this round was a **`full-changes` or `full-repo`** review → mark repo `CONFIRMED_CLEAN`!

> [!TIP]
> **Optional cross-model check (interactive sessions only)**: Before finalizing a high-stakes repo (`security`, `migrations`, `auth`, `infra`), offer the user an optional cross-model second opinion (per `doubt-driven-development`). Never invoke external CLIs without explicit user confirmation.

### Step 4: Dispatch Per-Repo Fix Subagents

For each repo with `ACTIONABLE` findings, launch one **isolated Fix subagent** (`TypeName: "self"`, `Model: "inherit"` or `"pro"` for subtle concurrency/security/cross-platform bugs) with:
- Repo absolute path (must NOT edit any other repo)
- Exact reconciled `ACTIONABLE` findings with `file:line` and contract requirements
- Instruction to preserve line endings / BOM / trailing LF, check edge cases in adjacent code, avoid unrelated refactors, and run **all available local offline checks/tests** (honestly reporting unavailable tools)
- Instruction to **leave changes uncommitted** until the loop reaches `CONFIRMED_CLEAN` (unless the user explicitly requested intermediate commits)

After all Fix subagents complete, increment `r += 1` and regenerate snapshots **per repo state** before returning to Step 1 (since `prepare_review_snapshot.py` takes one `--mode` per invocation):
- Use `--workspace <dir> --mode delta --prev-snapshot <prev_dir>` **only** when every active dirty repo in the workspace shares the exact same `<prev_dir>` and none have exited as `CONFIRMED_CLEAN` or diverged to `PENDING_FULL_CONFIRM`.
- Otherwise, run separate non-overlapping invocations (`--out-dir <fresh_dir>` — never reuse the same `--out-dir` across multiple invocations, or `manifest.json` will be overwritten):
  - For repos in `NEEDS_DELTA` → `--repo <path> --mode delta --prev-snapshot <that_repo_last_snapshot_dir> --out-dir <scratch_dir>/r<r>_<repo_id>` (using the collision-resistant `repo_id` from `manifest.json` / `repo_manifest.json`; if a repo just failed full confirmation in `r<r-1>_confirm*`, pass that dir as `--prev-snapshot`!).
  - For repos promoted to `PENDING_FULL_CONFIRM` → batch them in ONE invocation with repeatable `--repo <path>` (`--mode full-changes` or `--mode full-repo` into `<scratch_dir>/r<r>_confirm`), or give each repo its own `<scratch_dir>/r<r>_confirm_<repo_id>` dir.
- Skip repos already marked `CONFIRMED_CLEAN` unless another repo's fix touched a shared cross-repo contract.

## Final Report Format

Always report concisely with clickable `file://` links:
1. **Per-repo summary table**: Repo, Scope/Mode, Rounds run, Delta→Full confirmation status (`CONFIRMED_CLEAN` / `ESCALATED_MAX_LOOPS` / `DELTA_CLEAN_MAX_LOOPS_REACHED`), Companion skills used/missing.
2. **Resolved findings**: Key `Critical` / `Required` fixes made per round (including bug-class probes that caught issues in adjacent existing code).
3. **Accepted trade-offs / deferred items / escalated findings** (if any).
4. **Verification honesty**: Exact checks that **ran and passed** vs checks that **could not run** (e.g., missing `mvn`, `npm`, `pwsh`, Docker daemon socket).
5. **Commit/push status**: Only committed/pushed if requested and confirmed clean; otherwise state working trees remain ready for user review.

## Additional References

- [references/reviewer-prompts.md](./references/reviewer-prompts.md) — Prompt templates for coordinators, skeptics, bug-class probes, cleanup/simplification, full confirmation, and fixers.
- [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md) — Model-tier routing, companion skill install/fallback table, and edge-case audit checklists (Windows/Ubuntu, K8s/Docker, Security, Code/Tests).
- [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) — Cross-platform stdlib-only snapshot generator for multi-repo discovery, `full-changes`, `delta` (round-over-round hashes + diffs), `full-repo`, and raw-byte EOL/BOM/trailing-LF audits.
