---
name: review-loop-antigravity
description: Runs a bounded (max 10 loops), adversarial, hierarchical multi-repo review-and-fix loop using fresh-context specialist subagents, capability-based model-tier routing with live fallback, delta-first incremental checks with linked-code expansion, adjacent-code bug-class probes, and a full confirmation gate. Trigger whenever the user says "review loop antigravity" or invokes /review-loop-antigravity.
---

# Review Loop Antigravity (`/review-loop-antigravity`)

Run an adversarial, evidence-backed review-and-fix loop across one or more repositories until a **clean full confirmation review** passes or `max_loops` (default and hard cap: **10**) is reached.

## Triggers & Modes

| User Request | Scope | Mode |
|---|---|---|
| `"review loop antigravity"` or `/review-loop-antigravity` (no repo named) | **All** git repos in the active workspace with uncommitted **or** unpushed changes | Change-scoped (`full-changes` R1 → `delta` R2+ → `full-changes` confirmation) |
| `/review-loop-antigravity <repo-path-or-name>` | Only the named repo(s) | Change-scoped (same cadence) |
| `/review-loop-antigravity ... full code` (explicitly asks for entire repo) | Named repo(s), or all repos in workspace if none named | Full-codebase (`full-repo` R1 → `delta` R2+ → `full-repo` confirmation) |

## Strict Commit & Push Policy

> [!CAUTION]
> **NEVER commit or push automatically by default under any condition.**
>
> - **Default behavior:** Leave all changes uncommitted in the working tree for user review.
> - **If the user explicitly asks to run review-loop-antigravity AND commit (e.g., "run review loop antigravity and commit"):**
>   - Commit **ONLY** if the **final verdict** (from the final full review) is **`CONFIRMED_CLEAN`** (0 Critical, 0 Required, and pre-commit secret scan passes).
>   - **If the final verdict is NOT `CONFIRMED_CLEAN`:** **DO NOT commit**, irrespective of what the user asked. Explicitly tell the user to commit manually if they still want to, and **provide a ready-to-use suggested commit message** (conventional format summarizing the changes and noting that unresolved findings remain).
> - **Push policy:** Only push if the user explicitly asked to push **AND** the final verdict is `CONFIRMED_CLEAN`. Never force-push.
> - In multi-repo runs, apply this gate **per repository** (a repo with `CONFIRMED_CLEAN` may commit only if requested; any repo not `CONFIRMED_CLEAN` must NOT commit and gets a manual commit message).

## Prerequisites & Companion Skills (Check First)

Before starting Round 1, verify which companion skills are installed on the machine. **Do not** copy third-party plugin trees into this skill or modify `~/.gemini/config/plugins/`. See [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md) for the full skill-to-role matrix, install links, and fallbacks.

| Companion Skill | Source | Purpose in Loop |
|---|---|---|
| `devils-advocate-spec-implementation` | [DSH007/Gemini-or-Antigravity-Skills](https://github.com/DSH007/Gemini-or-Antigravity-Skills) (`skills/devils-advocate-spec-implementation/`) | Spec drift & design-fork adversarial gates |
| `code-review-and-quality` | `agent-skills` plugin (Marketplace) | Five-axis review & severity taxonomy |
| `doubt-driven-development` | `agent-skills` plugin (Marketplace) | Fresh-context `ARTIFACT + CONTRACT` separation |
| `code-simplification` | `agent-skills` plugin (Marketplace) | Cleanup without behavioral drift |
| `security-and-hardening` | `agent-skills` plugin (Marketplace) | Threat boundary, injection, secret hygiene |
| `debugging-and-error-recovery` | `agent-skills` plugin (Marketplace) | Root-cause isolation for recurring/subtle bugs |
| `test-driven-development` | `agent-skills` plugin (Marketplace) | Regression tests for confirmed fixes |
| `git-workflow-and-versioning` | `agent-skills` plugin (Marketplace) | Atomic commits & pre-commit checks |

**If a companion skill is missing:** Tell the user which plugin/skill to install — Marketplace `agent-skills` or [DSH007/Gemini-or-Antigravity-Skills](https://github.com/DSH007/Gemini-or-Antigravity-Skills) (`git clone https://github.com/DSH007/Gemini-or-Antigravity-Skills.git`) — before proceeding; if the user prefers to continue immediately, use the standalone adversarial prompts bundled in [references/reviewer-prompts.md](./references/reviewer-prompts.md) and note the degraded skill set in the final report.

## Non-Negotiable Architecture Rules

1. **Hierarchical isolation for multi-repo runs** — When **2+ repositories** are in scope, the main caller agent MUST NOT club diffs from multiple repos into one reviewer context. Spawn **one Repo Review Coordinator subagent per repository** (`TypeName: "self"` or a custom `define_subagent` with `EnableSubagentTools: true`; if nested subagents are unavailable in the current environment, fall back to launching the per-repo specialists directly from the main caller with isolated per-repo contexts and note the flat orchestration). Each coordinator spawns its own child specialist subagents (skeptic, devil's advocate, security, cleanup, research, test-engineer) and returns **consolidated, deduplicated findings** up to the main caller.
2. **Main caller owns fix dispatch** — Review coordinators and child reviewers are **read-only by policy against target repos** (never edit target repos during review). After collecting consolidated findings from all repo coordinators, the **main caller agent** spawns **separate per-repo Fix subagents** (one per repo with `Critical` or `Required` findings). Coordinators never directly edit the code they review.
3. **Fresh context & no `CLAIM` leakage** — Every review pass spawns a **fresh** subagent (do not reuse an author or prior-round reviewer for an adversarial gate). Pass only `ARTIFACT` + `CONTRACT` + objective snapshot paths — **never** pass the author's persuasive rationale or `"why this is safe"` summary.
4. **Pre-generate snapshots for read-only reviewers** — Built-in review personas (e.g., `code-reviewer`, `security-auditor`) may lack shell/directory-listing tools. Always run [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) (or equivalent read-only capture) **before** invoking reviewers and pass the exact absolute paths of the generated files.
5. **Verify live disk, not stale snapshots** — After any edit round, always regenerate a fresh snapshot before reviewing. Never re-run a reviewer against an unchanged artifact expecting a different answer.
6. **Hard cap: `max_loops = 10` + final review-only full-diff pass** — Track `round` explicitly (`1..10`). If a repo is still not `CONFIRMED_CLEAN` when `round` reaches `max_loops (10)` (and Round 10 was not already a full confirmation review), run **one final full code-difference review loop** (`--mode full-changes`, or `--mode full-repo` in full-code mode) that is **REVIEW-ONLY (no fixes applied)**. Report all final remaining findings clearly and **suggest the user run `/review-loop-antigravity` again** to resolve them.
7. **Capability-based model selection with live fallback** — Assign subagents to abstract tiers (`TIER-HIGH`, `TIER-BALANCED`, `TIER-FAST`, `TIER-ORCH`) defined in [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md), **not** legacy hardcoded aliases like `pro`/`flash`. Resolve each tier dynamically against the currently available models, fall back gracefully on quota/availability limits (never silently hiding a downgrade), and refresh the model snapshot via web research if listed models disappear.

## Hierarchical Multi-Repo Flow

```text
Main Caller Agent (Orchestrator)
  ├─ Step 0: Repo Discovery, Model-Tier Resolution & Snapshot Prep (TIER-FAST / script)
  ├─ For EACH in-scope repo (parallel):
  │    └─ Repo Review Coordinator Subagent (isolated context, EnableSubagentTools=true, TIER-ORCH / TIER-BALANCED)
  │         ├─ Adversarial Skeptic Reviewer (TIER-HIGH, fresh context, issues-only)
  │         ├─ Linked-Code / Bug-Class Probe (TIER-HIGH, when triggered)
  │         ├─ Specialist Checks as needed:
  │         │    ├─ security-auditor (TIER-HIGH) — auth, input, secrets, headers, K8s/Docker
  │         │    ├─ code-simplification lens (TIER-BALANCED / TIER-FAST) — complexity/dead code
  │         │    ├─ test-engineer (TIER-BALANCED / TIER-FAST) — missing regression coverage
  │         │    └─ research (TIER-FAST) — official docs / API / spec lookup
  │         └─ Returns consolidated, deduplicated JSON/Markdown findings to Main Caller
  ├─ Main Caller reconciles findings against actual files (ACTIONABLE / CONTRACT-MISREAD / TRADE-OFF / NOISE)
  ├─ For EACH repo with ACTIONABLE (Critical / Required) findings (if round < max_loops, parallel):
  │    └─ Per-Repo Fix Subagent (isolated context, edits ONLY its repo + runs local checks)
  └─ Next Round (delta-first → full confirmation gate; or final review-only full-diff pass at max_loops)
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
   - **Mandatory extra probe on existing code**: Whenever Round N-1 found a `Critical` or `Required` defect in changed code, run an extra targeted **bug-class probe** on adjacent/existing code in the same repository looking for the *same* class of mistake (e.g., same missing encoding flag, same unchecked null/empty path, same probe mismatch, same EOL/BOM flaw, same hardcoded secret/origin).
3. **Clean Delta → Full Confirmation Gate**:
   - When a **delta** round returns **0 Critical and 0 Required** findings (and zero unresolved linked/blast-radius issues), **do NOT stop immediately**.
   - Run **one full confirmation review** (`--mode full-changes`, or `--mode full-repo` in full-code mode) using a **fresh `TIER-HIGH` adversarial skeptic** over the entire in-scope snapshot (including raw-byte EOL/BOM/trailing-LF report).
   - If the full confirmation review returns **CLEAN** → repo status is `CONFIRMED_CLEAN`!
   - If the full confirmation review finds any `Critical` or `Required` issue → if `round < max_loops`, fix it, mark repo back to `NEEDS_DELTA`, and continue; if `round >= max_loops`, do **NOT** fix — mark `MAX_LOOPS_FINAL_REVIEW_FINDINGS`, report final findings, and suggest running `/review-loop-antigravity` again.
4. **Max-Loop Reached (`round == max_loops = 10`)**:
   - If any active repo is still not `CONFIRMED_CLEAN` (whether from a dirty delta, a clean delta awaiting full confirmation, or unverified fixes after Round 9), run **one final full code-difference review-only pass** (`--mode full-changes`, or `--mode full-repo` in full-code mode) with a fresh `TIER-HIGH` skeptic — **strictly NO fixes** — and report the final findings + suggest re-running `/review-loop-antigravity`.
5. **Per-repo exit in multi-repo runs**: Repos that reach `CONFIRMED_CLEAN` do **not** get re-reviewed in subsequent rounds unless another repo's fix touches a shared contract/cross-repo dependency.

## Step-by-Step Procedure

### Step 0: Discover Repos, Resolve Models & Check Prerequisites

1. Verify companion skills (warn user if any recommended plugin is missing).
2. Resolve capability tiers (`TIER-HIGH`, `TIER-BALANCED`, `TIER-FAST`, `TIER-ORCH`) against currently available models and quota per [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md). If any mapped model is missing/deprecated, run the web-research model refresh rule before proceeding.
3. Choose a scratch directory outside the target repos (e.g., `<artifact_dir>/scratch/review-loop-antigravity/r1`).
4. Run the snapshot script (`TIER-FAST` / direct command):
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
5. Read `<scratch_dir>/r1/manifest.json` and check the script exit code. If exit code is non-zero or `repos_errored` is non-empty, report those failed repos immediately (never treat errored repos as clean). If `repos_included` is empty and `repos_errored` is empty (and not `full-repo` mode), report cleanly and exit.
6. Flag any `repos_included[].sensitive_files_detected` from `manifest.json` immediately — never copy secret contents into diffs/prompts.

### Step 1: Dispatch Review (Round `r`)

Use the exact prompt templates in [references/reviewer-prompts.md](./references/reviewer-prompts.md) and model tiers in [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md):

- **Baseline (`r == 1`)**, **Full Confirmation** (after clean delta), or **Final Max-Loop Review-Only Pass**:
  - Use the repo's isolated snapshot directory (`repo_manifest.json`, `status.txt`, `diff.txt`, `eol_bom_report.txt`, `file_list.txt`).
  - Always include a **`TIER-HIGH`** Adversarial Skeptic reviewer (issues-only prompt).
  - Add Domain Specialists based on touched file types (e.g., `security-auditor` at `TIER-HIGH` for auth/CORS/secrets/K8s/Docker/CI, `test-engineer` at `TIER-BALANCED`/`TIER-FAST` for behavior changes, `code-simplification` lens at `TIER-BALANCED`/`TIER-FAST` for >100-line refactors).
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
- **Oscillation / stall**: If the exact same `ACTIONABLE` finding reappears across **2 consecutive rounds** without progress, stop retrying the same patch — escalate to `debugging-and-error-recovery` (root-cause analysis at `TIER-HIGH`) or escalate to the user.
- **Doubt theater**: If 2+ rounds surface substantive findings and 0 are classified `ACTIONABLE`, pause and verify you are not dismissing real bugs.

### Step 3: Check Stop / Transition Gate

For each repo:
- **Has `ACTIONABLE` findings**:
  - If `r < max_loops (10)` → dispatch a **Per-Repo Fix Subagent** (Step 4).
  - If `r >= max_loops (10)`:
    - If this round was **already** a full review (`full-changes` or `full-repo`) → mark `MAX_LOOPS_FINAL_REVIEW_FINDINGS`, apply **no fixes**, report final findings, and suggest running `/review-loop-antigravity` again.
    - If this round was a **`delta`** review → run **one final review-only full code-difference review** (`--mode full-changes`, or `--mode full-repo` in full-code mode, fresh `TIER-HIGH` skeptic, **NO fixes**). Report those final findings as `MAX_LOOPS_FINAL_REVIEW_FINDINGS` (or `CONFIRMED_CLEAN` if 0 Critical/Required) and suggest running `/review-loop-antigravity` again if findings remain.
- **Zero `ACTIONABLE` findings**:
  - If this round was a **`delta`** review → promote repo to `PENDING_FULL_CONFIRM` and run a **fresh full confirmation review** (`full-changes` or `full-repo`, **review-only** if `r >= max_loops`)!
  - If this round was a **`full-changes` or `full-repo`** review → mark repo **`CONFIRMED_CLEAN`**!

> [!TIP]
> **Optional cross-model check (interactive sessions only)**: Before finalizing a high-stakes repo (`security`, `migrations`, `auth`, `infra`), offer the user an optional cross-model second opinion (per `doubt-driven-development`). Never invoke external CLIs without explicit user confirmation.

### Step 4: Dispatch Per-Repo Fix Subagents (Only When `r < max_loops`)

For each repo with `ACTIONABLE` findings, launch one **isolated Fix subagent** (`TypeName: "self"`, `TIER-BALANCED` or `TIER-HIGH` for subtle concurrency/security/cross-platform bugs) with:
- Repo absolute path (must NOT edit any other repo)
- Exact reconciled `ACTIONABLE` findings with `file:line` and contract requirements
- Instruction to preserve line endings / BOM / trailing LF, check edge cases in adjacent code, avoid unrelated refactors, and run **all available local offline checks/tests** (honestly reporting unavailable tools)
- Instruction to **NEVER commit or push**

After all Fix subagents complete, increment `r += 1` and regenerate snapshots **per repo state** before returning to Step 1 (since `prepare_review_snapshot.py` takes one `--mode` per invocation):
- Use `--workspace <dir> --mode delta --prev-snapshot <prev_dir>` **only** when every active dirty repo in the workspace shares the exact same `<prev_dir>` and none have exited as `CONFIRMED_CLEAN` or diverged to `PENDING_FULL_CONFIRM`.
- Otherwise, run separate non-overlapping invocations (`--out-dir <fresh_dir>` — never reuse the same `--out-dir` across multiple invocations, or `manifest.json` will be overwritten):
  - For repos in `NEEDS_DELTA` → `--repo <path> --mode delta --prev-snapshot <that_repo_last_snapshot_dir> --out-dir <scratch_dir>/r<r>_<repo_id>` (using the collision-resistant `repo_id` from `manifest.json` / `repo_manifest.json`; if a repo just failed full confirmation in `r<r-1>_confirm*`, pass that dir as `--prev-snapshot`!).
  - For repos promoted to `PENDING_FULL_CONFIRM` (or entering the max-loop final full-diff review-only pass) → batch them in ONE invocation with repeatable `--repo <path>` (`--mode full-changes` or `--mode full-repo` into `<scratch_dir>/r<r>_confirm`), or give each repo its own `<scratch_dir>/r<r>_confirm_<repo_id>` dir.
- Skip repos already marked `CONFIRMED_CLEAN` unless another repo's fix touched a shared cross-repo contract.

### Step 5: Post-Loop Commit / Push Gate

- **Default (user did NOT ask to commit):** Do NOT commit or push. Leave working trees clean of temp files and ready for user review.
- **User DID ask to commit:**
  - If repo status is **`CONFIRMED_CLEAN`**: stage intended non-sensitive files only (`git add -- <files>`), run pre-commit secret check (`git diff --staged --name-only` against sensitive patterns, verifying `sensitive_files_detected` is clean), commit with a concise conventional message (and push only if explicitly requested).
  - If repo status is **NOT `CONFIRMED_CLEAN`** (e.g., `MAX_LOOPS_FINAL_REVIEW_FINDINGS`, errored repo, or user-stopped early): **DO NOT commit** even though the user asked to. Inform the user that committing was skipped because the final review was not clean, tell them to commit manually if desired, and provide a **suggested commit message**.

## Final Report Format

Always report concisely with clickable `file://` links:
1. **Per-repo summary table**: Repo, Scope/Mode, Rounds run, Final status (`CONFIRMED_CLEAN` / `MAX_LOOPS_FINAL_REVIEW_FINDINGS`), Models/tiers used (note any fallbacks or downgrades), Companion skills used/missing.
2. **Resolved findings**: Key `Critical` / `Required` fixes made per round (including bug-class probes that caught issues in adjacent existing code).
3. **Final remaining findings / accepted trade-offs / deferred items** (if not `CONFIRMED_CLEAN`, explicitly recommend running `/review-loop-antigravity` again).
4. **Verification honesty**: Exact checks that **ran and passed** vs checks that **could not run** (e.g., missing `mvn`, `npm`, `pwsh`, Docker daemon socket, Windows junction tests).
5. **Commit/push status**:
   - Default: state explicitly that nothing was committed or pushed.
   - Commit requested + `CONFIRMED_CLEAN`: report commit SHA (and push result if requested).
   - Commit requested + NOT `CONFIRMED_CLEAN`: state clearly that commit was **withheld**, instruct the user to commit manually if desired, and include the **suggested commit message**.

## Additional References

- [references/reviewer-prompts.md](./references/reviewer-prompts.md) — Prompt templates for coordinators, skeptics, bug-class probes, cleanup/simplification, full confirmation / max-loop final review, and fixers.
- [references/model-tiers-and-skills.md](./references/model-tiers-and-skills.md) — Abstract capability tiers, current Antigravity model snapshot, dynamic selection & web-research refresh rule, usage-limit fallbacks, companion skill install links, and edge-case audit checklists.
- [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) — Cross-platform stdlib-only snapshot generator for multi-repo discovery, `full-changes`, `delta` (round-over-round hashes + diffs), `full-repo`, and raw-byte EOL/BOM/trailing-LF audits.
