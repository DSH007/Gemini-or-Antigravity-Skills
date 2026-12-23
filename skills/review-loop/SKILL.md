---
name: review-loop
description: Runs a bounded (max 10 loops), adversarial, fresh-context multi-repo review-and-fix loop scoped flexibly by uncommitted/unpushed changes, targets, requirements, chat context, ticket ID, branch, author, time window, commit range, or full codebase. Never commits or pushes. Uses capability-tier model routing, delta-first rounds with linked-code and bug-class probes, and a full confirmation gate. Trigger whenever the user says "review loop" or invokes /review-loop.
---

# Review Loop (`/review-loop`)

Run an adversarial, evidence-backed, fresh-context review-and-fix loop across one or more repositories until a **clean full confirmation review** passes (`CONFIRMED_CLEAN`) or `max_loops` (hard cap: **10**) is reached.

## Hard Block: NEVER Commit or Push

> [!CAUTION]
> **NEVER EVER run `git commit`, `git push`, `git add` (staging for commit), `git tag`, or history-rewriting commands (`rebase`, `amend`, `reset`) under ANY condition — even if the user explicitly asks to commit or push.**
>
> - Leave all edits uncommitted in the working tree for the user to inspect and commit manually.
> - **If the user explicitly asks to commit (or push) code:**
>   - **If final verdict is `CONFIRMED_CLEAN`** (0 Critical, 0 Required, secret scan clean): provide **ONLY a suggested commit message** (conventional format; per-repo in multi-repo runs). Do **NOT** execute commit or push.
>   - **If final verdict is NOT `CONFIRMED_CLEAN`** (findings remain, max-loops reached dirty, errored repo, or stopped early): provide the **final verdict only** — do **NOT** commit, do **NOT** push, and do **NOT** provide a commit message.

## Flexible Scope & Triggers

Resolve scope from whatever the user specifies in the prompt **and** current chat context before running snapshots (details & exact CLI flags in [references/scope-resolution.md](./references/scope-resolution.md)):

| Prompt Intent | Scope Mode | Notes |
|---|---|---|
| `"review loop"` / `/review-loop` (no target given) | `full-changes` | All active workspace git repos with uncommitted or unpushed changes |
| Named repo(s) (`repo-a`, `/path/to/repo`) | `--repo` + mode | Restrict strictly to named repo(s) |
| Target files, folders, modules, globs, or symbols | `scoped` (`--target`) | Inspects matching live files + their working-tree diffs |
| Requirement, spec, plan, or current chat context | `scoped` or `full-changes` | Put objective requirements only in `CONTRACT` (**strip author `CLAIM`s**) |
| Ticket / Issue / PR ID (`PROJ-123`, `#456`) | `scoped` (`--ticket`) | Matches commit messages literally (case-insensitive) + related branch/files |
| Branch name / comparison (`branch feat/x`, `main...feat/x`) | `scoped` (`--branch` / `--commit-range`) | Auto-detects default base branch; **review-only** if branch is not checked out |
| Specific commit(s), author, time window, or last N commits | `scoped` (`--commit`, `--author`, `--since`/`--until`, `--last-commits`, `--grep`) | All selectors compose with AND; add `--include-working-tree` to include local edits |
| Entire codebase (`full code`, `entire repo`) | `full-repo` | Full repository inventory + raw-byte EOL/BOM/trailing-LF report |
| Explicit `"review only"` / `"don't edit"` | Any mode above | Runs Round 1 read-only; skips Fix Subagents |

## Non-Negotiable Architecture & Token-Optimization Rules

1. **Fresh context is sacred (never sacrifice it to save tokens)** — Every review pass MUST spawn a **fresh** subagent (never reuse an author or prior-round reviewer, and never merge multiple repos into one context). Pass ONLY `ARTIFACT` + objective `CONTRACT` + snapshot paths — **zero author `CLAIM` leakage**.
2. **Optimize token cost structurally (not by weakening rigor)**:
   - **One unified fresh reviewer per repo/round by default**: Do NOT spawn 3–4 separate subagents (`code-reviewer`, `security-auditor`, `test-engineer`) to re-read the exact same diff in the same iteration — that multiplies context/token cost 3–4× with heavy overlap. Use **one** fresh `TIER-HIGH` unified reviewer (Prompt 2) covering adversarial correctness, edge cases, security/hygiene, linked-code breakage, and test gaps in one pass.
   - **Parallel subagents are for multi-repo / multi-objective isolation**: When **2+ repos or distinct objectives** are in scope, spawn one isolated parallel loop agent per repo/objective (Coordinator, Prompt 1, or flat isolated per-repo subagents if nested delegation is unavailable; see [references/model-routing.md](./references/model-routing.md)).
   - **Escalate to separate specialists ONLY when warranted**: Spawn a dedicated `security-auditor`, `test-engineer`, `web-performance-auditor`, `bug-class probe` (Prompt 3), or `code-simplification` subagent ONLY when high-stakes risk, huge diffs, or explicit user request justifies a separate deep-dive pass.
   - **Progressive disclosure & deterministic snapshots**: Load `references/*.md` on demand, inject ONLY matching section(s) of [references/domain-checklists.md](./references/domain-checklists.md), and let [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) handle git discovery, filtering, redaction, delta hashing, and raw-byte EOL/BOM audits (0 LLM tokens).
   - **Delta-first Round 2+ & per-repo early exit**: Round 2+ reviews ONLY `delta.diff` + triggered linked callers/bug-class probes; repos reaching `CONFIRMED_CLEAN` immediately exit the loop.
   - **Capability-tier model routing**: Use abstract tiers (`TIER-HIGH`, `TIER-BALANCED`, `TIER-FAST`, `TIER-ORCH`, `inherit`) per [references/model-routing.md](./references/model-routing.md); never silently downgrade `TIER-HIGH`.
3. **Read-only reviewers; Main Caller owns fixes** — Coordinators and reviewers NEVER edit target repos. After reconciling findings on live disk, ONLY the Main Caller dispatches isolated Per-Repo Fix Subagents.
4. **Live disk truth & pre-generated snapshots** — Always run `prepare_review_snapshot.py` before reviewing and after every edit round; pass exact absolute snapshot paths (read-only personas may lack shell tools). Check exit codes and `repos_errored` (never treat errored repos as clean), and flag `sensitive_files_detected` immediately (never dump secret contents).
5. **Hard cap `max_loops = 10` + final review-only full pass** — Track `round` (`1..10`). If any repo is still not `CONFIRMED_CLEAN` at `round == 10` (and Round 10 was not already a full review), run **one final full-scope review-only pass** (fresh `TIER-HIGH` skeptic, **NO fixes**), report remaining findings, and recommend running `/review-loop` again.
6. **Self-contained companion skills & personas** — All companion skills, personas, and shared checklists are bundled under `./references/bundled/` (indexed in [references/bundled-skills.md](./references/bundled-skills.md)); no external plugins are required.

## Orchestration Flow

```text
Step 0: Parse Scope & Objective CONTRACT → Resolve Model Tiers → Run prepare_review_snapshot.py (R1)
  │
  ▼
Step 1: Dispatch Fresh-Context Review (Round r)
  ├─ 1 repo / objective: Main Caller → ONE fresh TIER-HIGH Unified Reviewer (Prompt 2/5; separate specialist ONLY on high-stakes escalation)
  └─ 2+ repos / objectives (parallel): Per-Repo Loop Agent / Coordinator (Prompt 1) → own fresh review per round
  │
  ▼
Step 2: Main Caller Reconciles Findings Against Live Disk (CONTRACT_MISREAD / ACTIONABLE / TRADE_OFF / NOISE)
  │
  ▼
Step 3: Transition Gate (per repo)
  ├─ ACTIONABLE & r < 10 ──────────────► Step 4: Isolated Per-Repo Fix Subagent (Prompt 6, NEVER commits)
  │                                              └─ r += 1 → Regenerate delta snapshot → back to Step 1
  ├─ 0 ACTIONABLE on delta ────────────► Promote to PENDING_FULL_CONFIRM → Regenerate full-scope snapshot → Step 1 (Prompt 5)
  ├─ 0 ACTIONABLE on full review ──────► CONFIRMED_CLEAN (repo exits loop)
  └─ r == 10 & not CONFIRMED_CLEAN ────► Final review-only full pass (if R10 was delta) → MAX_LOOPS_FINAL_REVIEW_FINDINGS
  │
  ▼
Step 5: Final Report (Summary of Changes & Why + Verdict; NO commit/push — commit message ONLY if requested & CONFIRMED_CLEAN)
```

## Step-by-Step Procedure

### Step 0: Resolve Scope, Models & Baseline Snapshot

1. **Resolve scope & objective `CONTRACT`** using [references/scope-resolution.md](./references/scope-resolution.md): map prompt targets/requirements/chat context/ticket/branch/author/time/commit-range into exact snapshot flags, stripping any author rationale (`CLAIM`). Note review-only constraints (e.g., non-checked-out branch or explicit `"review only"`).
2. **Resolve capability tiers** (`TIER-HIGH`, `TIER-BALANCED`, `TIER-FAST`, `TIER-ORCH`) against live available models per [references/model-routing.md](./references/model-routing.md) (running web-research refresh if expected models disappeared).
3. **Run snapshot script** into a scratch directory outside target repos (e.g., `<scratch_dir>/review-loop/r1`):
   ```bash
   python3 "<skill_dir>/scripts/prepare_review_snapshot.py" \
     --workspace "<workspace_dir>" \
     --mode <full-changes|scoped|full-repo> [scope flags] \
     --out-dir "<scratch_dir>/r1"
   ```
   *(Use `--repo "<path>"` for explicit repo(s); use `py -3` or `python` on Windows; see [references/scope-resolution.md](./references/scope-resolution.md) for non-git targets.)*
4. **Inspect `manifest.json` & exit code**: report `repos_errored` immediately (never treat as clean), flag `sensitive_files_detected`, and exit cleanly if no repos matched and none errored.

### Step 1: Dispatch Fresh-Context Review (Round `r`)

Use the templates in [references/prompts.md](./references/prompts.md) and inject only relevant section(s) from [references/domain-checklists.md](./references/domain-checklists.md):

- **Baseline (`r == 1`) / Full Confirmation / Max-Loop Final Review-Only**:
  - Pass isolated repo snapshot files (`repo_manifest.json`, `status.txt`, `diff.txt` or `file_list.txt`, `eol_bom_report.txt`).
  - Mandatory **`TIER-HIGH` Adversarial Skeptic** (Prompt 2 for baseline, Prompt 5 for full confirmation / max-loop final).
  - Spawn conditional specialists ONLY when touched files warrant them (`security-auditor`, `test-engineer`, `web-performance-auditor`, `code-simplification`, `research`, or `devils-advocate-spec-implementation` criteria in `CONTRACT`).
- **Delta (`r >= 2`, after fixes)**:
  - Pass `repo_manifest.json` (`delta_files`), `delta.diff`, and updated `eol_bom_report.txt`.
  - **Mandatory expansion & bug-class probe (Prompt 3, `TIER-HIGH`)** whenever Round `r-1` had `Critical`/`Required` findings OR any delta file alters a public signature, shared helper, config/env key, schema, build/CI/deploy script, or ignore rule — hunt linked callers AND adjacent existing code for the same bug class(es).

### Step 2: Reconcile Findings on Live Disk (Main Caller)

Re-read live files on disk for every finding and classify in strict precedence order:
1. **`CONTRACT_MISREAD`** — Missing invariant in provided `CONTRACT`; clarify contract for next round (no unnecessary edits).
2. **`ACTIONABLE`** — Verified real `Critical` or `Required` defect requiring a fix.
3. **`TRADE_OFF`** — Real issue whose fix cost exceeds risk or is out of scope; record explicitly for the user.
4. **`NOISE`** — False positive contradicted by live code/specs; document exact `file:line` refutation.

**Health checks:**
- **Oscillation / stall**: Same `ACTIONABLE` finding reappears across **2 consecutive rounds** → stop retrying the same patch; escalate to `debugging-and-error-recovery` root-cause analysis at `TIER-HIGH` (or ask the user).
- **Doubt theater**: 2+ rounds produce substantive findings with **0 `ACTIONABLE`** → pause and verify you are not dismissing real bugs.

### Step 3: Check Stop & Transition Gate (Per Repo)

- **Has `ACTIONABLE` findings**:
  - If **review-only mode** (explicit `"review only"` or non-checked-out target branch/range) → mark **`REVIEW_ONLY_FINDINGS`** (**no fixes**), report findings cleanly, and stop.
  - If `r < 10` (editable) → proceed to **Step 4**.
  - If `r == 10`:
    - Already a full review → mark `MAX_LOOPS_FINAL_REVIEW_FINDINGS` (**no fixes**), report findings, suggest running `/review-loop` again.
    - Was a `delta` review → run **one final review-only full pass** (Prompt 5, fresh `TIER-HIGH` skeptic, **NO fixes**), mark `CONFIRMED_CLEAN` if 0 Critical/Required else `MAX_LOOPS_FINAL_REVIEW_FINDINGS` and suggest running `/review-loop` again.
- **Zero `ACTIONABLE` findings**:
  - Was a **`delta`** review → promote to `PENDING_FULL_CONFIRM` and run a **fresh `TIER-HIGH` Full Confirmation Gate** (Prompt 5; for `scoped` baselines pass `--include-working-tree` so fixes are included; review-only if `r >= 10`).
  - Was a **full** review (`full-changes`, `scoped`, or `full-repo`) → mark **`CONFIRMED_CLEAN`**!

> [!TIP]
> **Optional cross-model check (interactive sessions only)**: Before finalizing high-stakes changes (security, auth, migrations, infra), you may offer an optional cross-model second opinion. Never invoke external CLIs without explicit user confirmation.

### Step 4: Dispatch Per-Repo Fix Subagents (`r < 10` Only)

For each repo with `ACTIONABLE` findings, launch one isolated Fix Subagent (Prompt 6, `TIER-BALANCED`, or `TIER-HIGH` for security/concurrency/root-cause fixes):
- Scoped strictly to that single repo; **HARD BLOCK against committing, pushing, staging, rewriting history, or switching branches**.
- Fixes reconciled `ACTIONABLE` findings minimally, checks for sibling bugs in the same file, runs all available local offline checks, and reports **what changed and why** + exact verification results.
- Increment `r += 1` and regenerate non-overlapping snapshots per repo state (see [references/scope-resolution.md](./references/scope-resolution.md)) before returning to Step 1.

### Step 5: Final Report & Commit-Request Gate

Always present a concise report with clickable file links (never commit or push):
1. **Per-Repo Verdict Table**: Repo, Resolved Scope/Mode, Rounds Run, Final Verdict (`CONFIRMED_CLEAN` / `MAX_LOOPS_FINAL_REVIEW_FINDINGS` / `REVIEW_ONLY_FINDINGS` / `ERROR`), Models/Tiers Used (explicitly noting any fallbacks/downgrades or orchestration fallbacks), Companion Skills/Personas Used (bundled vs global override).
2. **Summary of Changes Made & Why** *(mandatory on every run)*: Short bulleted list per repo stating **what changed** (with clickable file links) and **why it was made** (defect/bug class/requirement addressed). If no edits were made, state `"No code changes were made"` and the reason.
3. **Remaining Findings, Trade-Offs & Deferred Items**: Exact `file:line` and failure scenarios. If not `CONFIRMED_CLEAN`, recommend running `/review-loop` again.
4. **Verification Honesty**: Separate exact checks that **ran and passed** from checks that **could not run** (and why).
5. **Commit / Push Policy Output**:
   - **Always state** that nothing was committed or pushed (working tree left ready for user review).
   - **If the user explicitly asked to commit/push**:
     - Final verdict **`CONFIRMED_CLEAN`** (per repo) → provide **ONLY a ready-to-use conventional commit message** for that clean repo.
     - Final verdict **NOT `CONFIRMED_CLEAN`** → provide the **final verdict only** (do **NOT** provide a commit message).

## Reference Index (Load On Demand)

- [references/scope-resolution.md](./references/scope-resolution.md) — Prompt-to-flag mapping, branch/historical/non-git safety, and multi-repo snapshot state rules.
- [references/model-routing.md](./references/model-routing.md) — Capability tiers, role-to-tier matrix, dynamic lookup/refresh, fallback transparency, and runtime orchestration fallbacks.
- [references/prompts.md](./references/prompts.md) — Compact, stack-agnostic prompt templates (Coordinator, Skeptic, Probe, Simplifier, Confirmation/Final, Fixer).
- [references/domain-checklists.md](./references/domain-checklists.md) — Opt-in domain edge-case checklists (Security, API/Data, Web/UI, Cross-Platform/Shell, Containers/IaC, Hygiene).
- [references/bundled-skills.md](./references/bundled-skills.md) — Self-contained companion skills, personas, shared checklists, and MIT attribution under `./references/bundled/`.
- [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) — Cross-platform stdlib-only snapshot & scope generator (Python 3.8+).
