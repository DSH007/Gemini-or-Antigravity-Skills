---
name: review-loop
description: Runs a bounded (max 10 loops), adversarial, fresh-context multi-repo review-and-fix loop scoped flexibly by uncommitted/unpushed changes, targets, requirements, chat context, ticket ID, branch, author, time window, commit range, or full codebase. Never stages, commits, or pushes. Reads related plan/spec/tracking docs first. Uses cost-controlled model routing (balanced models review, a high-tier model only gives the final verdict), delta-first rounds with linked-code and bug-class probes, and a full confirmation gate. Trigger whenever the user says "review loop" or invokes /review-loop.
---

# Review Loop (`/review-loop`)

Run an adversarial, evidence-backed, fresh-context review-and-fix loop across one or more repositories until a **clean full confirmation review** passes (`CONFIRMED_CLEAN`) or `max_loops` (hard cap: **10**) is reached.

## Hard Block: NEVER Stage, Commit, or Push

> [!CAUTION]
> **NEVER stage, commit, or push anything, for ANY reason — even if the user explicitly asks during the loop. This includes commits that were already pending (unpushed) before the loop started.**
>
> - **Only read-only git is allowed** (`status`, `diff`, `log`, `show`, `rev-parse`, `ls-files`, `blame`, `merge-base`, and similar). Anything that changes the index, commits, refs, stash, checked-out branch, or a remote is blocked. Examples: `add` (including `-N`/`-p`), `rm`, `mv`, `commit`, `push`, `stash`, `tag`, `reset`, `restore`, `checkout`, `switch`, `merge`, `rebase`, `cherry-pick`, `revert`, `apply --index`/`--cached`, `am`, `pull`, `bisect`, `update-index`, `update-ref`.
> - **No indirect routes**: the block also covers wrappers and aliases (e.g., `anvgit`), `gh`/`glab`, IDE or MCP git tools, hosting APIs, and any script, hook, test, or release command that stages, commits, or pushes (e.g., `npm version`, `lint-staged`, release scripts). If a check might do this, do not run it; list it as not run.
> - **Leave the index exactly as found**: never stage new edits, and never unstage or restage what the user already staged.
> - **Applies to every agent** (Main Caller, coordinators, reviewers, specialists, fixers) and overrides any bundled or global skill, persona, or rule. Put this block in every subagent prompt (see [references/prompts.md](./references/prompts.md)).
> - **Verified, not assumed**: `scripts/git_guard.py` records a baseline in Step 0 and must pass after every subagent batch, after every fix round, and before the final report. On any non-zero exit: stop work on that repo, mark it `ERROR`, and report the exact output. NEVER try to undo it (no `reset`, no force-push) and never re-record the baseline.
> - **If the user explicitly asks to commit (or push) code:**
>   - **If final verdict is `CONFIRMED_CLEAN`** (every condition of the Step 3 definition holds): provide **ONLY a suggested commit message** (conventional format; per-repo in multi-repo runs). Do **NOT** stage, commit, or push.
>   - **If final verdict is NOT `CONFIRMED_CLEAN`** (findings or unaccepted Critical/Required trade-offs remain, max-loops reached dirty, errored repo, or stopped early): provide the **final verdict only** — do **NOT** stage, commit, or push, and do **NOT** provide a commit message.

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
| Specific commit(s), author, time window, or last N commits | `scoped` (`--commit`, `--author`, `--since`/`--until`, `--last-commits`, `--grep`) | All selectors compose with AND (for "A **or** B", see scope-resolution section 1); add `--include-working-tree` to include local edits |
| Entire codebase (`full code`, `entire repo`) | `full-repo` | Full repository inventory + raw-byte EOL/BOM/trailing-LF report |
| Explicit `"review only"` / `"don't edit"` | Any mode above | Runs Round 1 read-only; skips fixes |

## Non-Negotiable Architecture & Token-Optimization Rules

1. **Fresh context is sacred (never sacrifice it to save tokens)** — Every review pass MUST spawn a **fresh** subagent (never reuse an author or prior-round reviewer, and never merge multiple repos into one context). Pass ONLY `ARTIFACT` + objective `CONTRACT` + snapshot paths — **zero author `CLAIM` leakage**.
2. **Optimize token cost structurally (not by weakening rigor)**:
   - **One unified fresh reviewer per repo/round by default**: Do NOT spawn 3–4 separate subagents (`code-reviewer`, `security-auditor`, `test-engineer`) to re-read the exact same diff in the same iteration — that multiplies context/token cost 3–4× with heavy overlap. Use **one** fresh `TIER-BALANCED` unified reviewer (Prompt 2) covering adversarial correctness, edge cases, security/hygiene, linked-code breakage, and test gaps in one pass.
   - **Parallel subagents are for multi-repo / multi-objective isolation**: When **2+ repos or distinct objectives** are in scope, spawn one isolated parallel loop agent per repo/objective (Coordinator, Prompt 1, or flat isolated per-repo subagents if nested delegation is unavailable; see [references/model-routing.md](./references/model-routing.md)).
   - **Escalate to separate specialists ONLY when warranted**: Spawn a dedicated `security-auditor`, `test-engineer`, `web-performance-auditor`, or `code-simplification` subagent ONLY when high-stakes risk, huge diffs, or explicit user request justifies a separate deep-dive pass. The bug-class probe (Prompt 3) is not optional escalation: it is **mandatory** on Round 2+ when a Step 1 trigger fires.
   - **Progressive disclosure & deterministic snapshots**: Load `references/*.md` on demand, inject ONLY matching section(s) of [references/domain-checklists.md](./references/domain-checklists.md), and let [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) handle git discovery, filtering, redaction, delta hashing, and raw-byte EOL/BOM audits (0 LLM tokens).
   - **Delta-first Round 2+ & per-repo early exit**: Round 2+ reviews ONLY `delta.diff` + triggered linked callers/bug-class probes; repos reaching `CONFIRMED_CLEAN` immediately exit the loop.
   - **Cost-controlled model routing** (rules in [references/model-routing.md](./references/model-routing.md)): `TIER-FAST` for lookups and mechanical work, `TIER-BALANCED` for baseline and delta reviews (`TIER-FAST` for comment/typo/formatting-only deltas), `TIER-HIGH` **only** for the final verdict and stall analysis. Each repo has a `TIER-HIGH` budget by risk class: `LOW` 0, `STANDARD` 1, `HIGH-RISK` 2. **Pass an explicit model on every subagent call**; omitting it inherits the session model, which is often a flagship.
3. **Read-only reviewers; Main Caller owns fixes** — Coordinators and reviewers NEVER edit target repos. After reconciling findings on live disk, the Main Caller applies fixes **directly** for single-repo runs (reusing existing context to save tokens, even when a diff touches multiple folders), and dispatches isolated parallel Fix Subagents **only** when 2+ repositories or 2+ explicitly requested, independent target directories are in scope.
4. **Live disk truth & pre-generated snapshots** — Always run `prepare_review_snapshot.py` before reviewing and after every edit round; pass exact absolute snapshot paths (read-only personas may lack shell tools). Check exit codes and `repos_errored` (never treat errored repos as clean), and flag `sensitive_files_detected` immediately (never dump secret contents).
5. **Hard cap `max_loops = 10` + final review-only full pass** — Track `round` (`1..10`). If any repo is still not `CONFIRMED_CLEAN` at `round == 10` (and Round 10 was not already a full review, or was one with an unresolved `CONTRACT_MISREAD`), run **one final full-scope review-only pass** (fresh skeptic at the final-gate tier, **NO fixes**), report remaining findings, and recommend running `/review-loop` again.
6. **Self-contained companion skills & personas** — All companion skills, personas, and shared checklists are bundled under `./references/bundled/` (indexed in [references/bundled-skills.md](./references/bundled-skills.md)); no external plugins are required.

## Orchestration Flow

```text
Step 0: Map Tiers to Models → Parse Scope → Run prepare_review_snapshot.py (R1) → git_guard.py record → Read Related Plan/Spec/Tracking Docs → Build CONTRACT → Set Risk Class & HIGH Budget
  │
  ▼
Step 1: Dispatch Fresh-Context Review (Round r)
  ├─ 1 repo / objective: Main Caller → ONE fresh Unified Reviewer (TIER-BALANCED for baseline/delta, Prompt 2; final-gate tier for confirmation, Prompt 5)
  └─ 2+ repos / objectives (parallel): Per-Repo Loop Agent / Coordinator (Prompt 1) → own fresh review per round
  │
  ▼
Step 2: git_guard.py verify → Main Caller Reconciles Findings Against Live Disk (CONTRACT_MISREAD / ACTIONABLE / TRADE_OFF / NOISE)
  │
  ▼
Step 3: Transition Gate (per repo)
  ├─ ACTIONABLE & r < 10 ──────────────► Step 4: Apply Fixes (Main Caller directly by default; isolated Fix Subagent Prompt 6 ONLY for 2+ repos or 2+ independent target dirs; NEVER stages/commits/pushes) → git_guard.py verify
  │                                              └─ r += 1 → Regenerate delta snapshot → back to Step 1
  ├─ 0 ACTIONABLE on delta ────────────► Promote to PENDING_FULL_CONFIRM → Regenerate full-scope snapshot → Step 1 (Prompt 5)
  ├─ 0 ACTIONABLE but CONTRACT_MISREAD ─► Clarify CONTRACT → r += 1 → re-run the same review (never mark clean)
  ├─ 0 ACTIONABLE on TIER-BALANCED baseline & risk not LOW ─► PENDING_FULL_CONFIRM → final gate on the same snapshot (Prompt 5)
  ├─ 0 ACTIONABLE on final gate (or LOW baseline) ─► CONFIRMED_CLEAN only if the Step 3 definition holds (repo exits loop); else ask user / OPEN_FINDINGS
  └─ r == 10 & not CONFIRMED_CLEAN ────► Final review-only full pass (if R10 was delta or a misread) → CONFIRMED_CLEAN or MAX_LOOPS_FINAL_REVIEW_FINDINGS
  │
  ▼
Step 5: git_guard.py verify → Final Report (Summary of Changes & Why + Verdict; NO stage/commit/push — commit message ONLY if requested & CONFIRMED_CLEAN)
```

## Step-by-Step Procedure

### Step 0: Resolve Scope, Baseline Snapshot, Context & Models

1. **Load [references/model-routing.md](./references/model-routing.md) and map each tier to a live model** before spawning anything. Then **resolve scope** using [references/scope-resolution.md](./references/scope-resolution.md): map prompt targets/requirements/chat context/ticket/branch/author/time/commit-range into exact snapshot flags. Note review-only constraints (e.g., non-checked-out branch or explicit `"review only"`).
2. **Run snapshot script** into `<scratch_dir>/r1`, where `<scratch_dir>` is a **new directory for every run**, outside all target repos (e.g., `<os_temp>/review-loop/<timestamp>`):
   ```bash
   python3 "<skill_dir>/scripts/prepare_review_snapshot.py" \
     --workspace "<workspace_dir>" \
     --mode <full-changes|scoped|full-repo> [scope flags] \
     --out-dir "<scratch_dir>/r1"
   ```
   *(Use `--repo "<path>"` for explicit repo(s); use `py -3` or `python` on Windows; see [references/scope-resolution.md](./references/scope-resolution.md) for non-git targets.)*
3. **Inspect `manifest.json` & exit code**: report `repos_errored` immediately (never treat as clean), flag `sensitive_files_detected`, relay every `warnings` entry (top-level and per repo; e.g., dirty submodules or nested git repos whose contents are NOT in the snapshot — add `--repo` for them if in scope), and exit cleanly if no repos matched and none errored.
4. **Record the git baseline** for every included git repo, before any subagent or edit (skip only for non-git targets). Use one state file per repo, including repos that join later, and verify every one at each checkpoint:
   ```bash
   python3 "<skill_dir>/scripts/git_guard.py" record --state "<scratch_dir>/git_guard_<repo_id>.json" --repo "<repo_path>"
   # Later checks: exit 0 = unchanged, 1 = violation, 2 = could not check (treat as ERROR, never as clean)
   python3 "<skill_dir>/scripts/git_guard.py" verify --state "<scratch_dir>/git_guard_<repo_id>.json"
   ```
5. **Read related implementation and tracking docs, then build the `CONTRACT`** (mandatory before Round 1). Find the plans, specs, ADRs, ticket notes, and tracking `.md` files related to the change, even if they are unchanged or git-ignored, and extract requirements, constraints, and out-of-scope items per [references/scope-resolution.md](./references/scope-resolution.md) section 2. Combine them with the user's request and chat context, and strip author rationale (`CLAIM`). If none exist, record `"no related docs found"`.
6. **Set each repo's risk class** and `TIER-HIGH` budget from the snapshot and `CONTRACT`, and state them in one line before the first review.

### Step 1: Dispatch Fresh-Context Review (Round `r`)

Use the templates in [references/prompts.md](./references/prompts.md) and inject only relevant section(s) from [references/domain-checklists.md](./references/domain-checklists.md):

- **Baseline (`r == 1`) / Full Confirmation / Max-Loop Final Review-Only**:
  - Pass isolated repo snapshot files (`repo_manifest.json`, `status.txt`, `diff.txt` or `file_list.txt`, `eol_bom_report.txt`).
  - Mandatory **Adversarial Skeptic**: `TIER-BALANCED` with Prompt 2 for the baseline; the final-gate tier (risk class, remaining budget, and open findings; see [references/model-routing.md](./references/model-routing.md) section 2) with Prompt 5 for full confirmation / max-loop final.
  - Spawn conditional specialists (tier per the role matrix in [references/model-routing.md](./references/model-routing.md)) ONLY under the escalation rule in Architecture rule 2 (`security-auditor`, `test-engineer`, `web-performance-auditor`, `code-simplification`, `research`, or `devils-advocate-spec-implementation` criteria in `CONTRACT`).
- **Delta (`r >= 2`, after fixes)**:
  - One fresh `TIER-BALANCED` reviewer (Prompt 2); `TIER-FAST` if the delta only touches comments, typos, or formatting and no probe is folded in. **Never `TIER-HIGH`.**
  - Pass `repo_manifest.json` (`delta_files`), `delta.diff`, and updated `eol_bom_report.txt`.
  - **Mandatory expansion & bug-class probe (Prompt 3; folded into this round's `TIER-BALANCED` reviewer by appending Prompt 3's body to Prompt 2, or spawned separately at `TIER-FAST` for a pure caller/grep probe)** whenever Round `r-1` had `Critical`/`Required` findings OR any delta file alters a public signature, shared helper, config/env key, schema, build/CI/deploy script, or ignore rule — hunt linked callers AND adjacent existing code for the same bug class(es).

### Step 2: Reconcile Findings on Live Disk (Main Caller)

Run `git_guard.py verify` once the review subagents return; stop work on any repo that exits non-zero.

Re-read live files on disk for every finding, check it against the related docs from Step 0 (a documented decision or known limitation may explain it), and classify in strict precedence order:
1. **`CONTRACT_MISREAD`** — Missing invariant in provided `CONTRACT`; clarify the contract and re-run the review with it (no unnecessary edits). The misread review never counts as a clean pass.
2. **`ACTIONABLE`** — Verified real `Critical` or `Required` defect requiring a fix.
3. **`TRADE_OFF`** — Real issue whose fix cost exceeds risk or is out of scope; record explicitly for the user. A `Critical`/`Required` trade-off stays **unresolved** until the user explicitly accepts it (a note in a tracking doc is not acceptance); if the user declines, reclassify it as `ACTIONABLE`.
4. **`NOISE`** — False positive contradicted by live code/specs; document exact `file:line` refutation.

**Health checks:**
- **Oscillation / stall**: Same `ACTIONABLE` finding reappears across **2 consecutive rounds** → stop retrying the same patch; escalate to a read-only `TIER-HIGH` `debugging-and-error-recovery` root-cause analysis (once per repo, outside the final-gate budget; or ask the user), then apply the verified fix.
- **Doubt theater**: 2+ rounds produce substantive findings with **0 `ACTIONABLE`** → pause and verify you are not dismissing real bugs.

### Step 3: Check Stop & Transition Gate (Per Repo)

**`CONFIRMED_CLEAN` definition (applies everywhere in this skill)** — the latest **full** (non-delta) review meets ALL of:
1. **0 unresolved `Critical`/`Required` findings from ANY round**, including pre-existing or out-of-scope defects (these are `TRADE_OFF`s that need user acceptance), unfixed `ACTIONABLE` items and any `TRADE_OFF` the user has not explicitly accepted. A later review not repeating a finding does not resolve it; only a verified fix, a documented `NOISE` refutation, or user acceptance does.
2. **No `CONTRACT_MISREAD`** in that review.
3. **Secret check clean**: `sensitive_files_detected` is empty (or the user explicitly accepted every listed path) AND the reviewer's secret/hygiene audit found no exposed secret.
4. **Git guard clean**: that repo's latest `git_guard.py verify` exited 0 (non-git targets exempt).
5. **Final-gate tier met**: `LOW` needs a clean `TIER-BALANCED` full review; `STANDARD` and `HIGH-RISK` also need at least one `TIER-HIGH` full review in this run that was not a `CONTRACT_MISREAD` (or a user override).

**Clean verdict labels** — report every `CONFIRMED_CLEAN` repo with each label that applies (all of them still count as `CONFIRMED_CLEAN` elsewhere in this skill):
- `CLEAN_WITH_ACCEPTED_TRADEOFFS`: the user explicitly accepted a `Critical`/`Required` `TRADE_OFF` or a sensitive file path.
- `CLEAN_WITH_UNCONFIRMED_RESOLUTIONS`: a fix was not confirmed by a test or build that exercised it and passed. For fixes no test or build can exercise (comments, docs, prompt/skill wording), show them and ask the user to verify first; their confirmation counts.
- `CLEAN_WITH_CONSIDERATIONS`: `Consider`/`Nit` findings remain unfixed.
- `FULLY_CLEAN`: none of the above.

- **Has `ACTIONABLE` findings**:
  - If **review-only mode** (explicit `"review only"` or non-checked-out target branch/range) → mark **`REVIEW_ONLY_FINDINGS`** (**no fixes**), report findings cleanly, and stop.
  - If `r < 10` (editable) → proceed to **Step 4**.
  - If `r == 10`:
    - Already a full review (without `CONTRACT_MISREAD`) → mark `MAX_LOOPS_FINAL_REVIEW_FINDINGS` (**no fixes**), report findings, suggest running `/review-loop` again.
    - Was a `delta` review, or a full review with an unresolved `CONTRACT_MISREAD` → run **one final review-only full pass** (Prompt 5, fresh skeptic at the final-gate tier, **NO fixes**; with clarified `CONTRACT` if needed), mark `CONFIRMED_CLEAN` if the definition above holds, else `MAX_LOOPS_FINAL_REVIEW_FINDINGS` and suggest running `/review-loop` again.
- **Zero `ACTIONABLE` findings, but at least one `CONTRACT_MISREAD`** → do NOT promote or mark clean. Clarify `CONTRACT`, increment `r`, and re-run the same review type with a fresh reviewer; at `r == 10`, run the one final review-only full pass with the clarified `CONTRACT` instead. If that final pass is itself a misread, mark `MAX_LOOPS_FINAL_REVIEW_FINDINGS` and stop.
- **Zero `ACTIONABLE` and zero `CONTRACT_MISREAD` findings** (before any promotion, ask the user to accept or fix each open `Critical`/`Required` `TRADE_OFF`; if one stays open, mark **`OPEN_FINDINGS`** and stop without running the final gate):
  - Was a **`delta`** review → promote to `PENDING_FULL_CONFIRM` and run a **fresh Full Confirmation Gate at the final-gate tier** (Prompt 5; for `scoped` baselines pass `--include-working-tree` and append any fix paths edited outside the original `--target` as extra `--target` flags so all fixes are included; review-only if `r >= 10`).
  - Was a **final-gate** review that is clean but condition 5 still cannot be met (budget spent or model unavailable) → **do not run the gate again**. Ask the user once whether to accept the result or approve another call; without approval, mark **`OPEN_FINDINGS`** (reason: final gate not met) and stop.
  - Was a **baseline full** review that does not yet meet condition 5 (typically a clean `TIER-BALANCED` baseline on a `STANDARD`/`HIGH-RISK` repo) → promote to `PENDING_FULL_CONFIRM` and run the Full Confirmation Gate on the **same snapshot** (nothing changed, so do not regenerate it).
  - Was any other **full** review (`full-changes`, `scoped`, or `full-repo`) → mark **`CONFIRMED_CLEAN`** if the definition above holds. Otherwise (unaccepted `Critical`/`Required` `TRADE_OFF`, or secret check not clean) ask the user to accept or fix each open item; if any stays open, mark **`OPEN_FINDINGS`** and stop.

> [!TIP]
> **Optional cross-model check (interactive sessions only)**: Before finalizing high-stakes changes (security, auth, migrations, infra), you may offer an optional cross-model second opinion. Never invoke external CLIs without explicit user confirmation.

### Step 4: Apply Fixes (`r < 10` Only)

- **Single repo (default — including single-repo diffs touching multiple subfolders, unless the user explicitly requested 2+ independent target directories)**: The **Main Caller applies reconciled `ACTIONABLE` fixes directly on disk** (no Fix Subagent). Because the Main Caller already holds the conversation and reconciliation context, editing directly avoids re-hydrating context and significantly reduces token usage.
- **2+ repositories, or 2+ explicitly requested, independent target directories** *(independent = disjoint target roots with no shared files or cross-imports among the findings)*: For each independent repo or target directory with `ACTIONABLE` findings, launch one isolated Fix Subagent (Prompt 6, `TIER-BALANCED`) scoped strictly to that single repo/directory. Any finding requiring edits to a shared file outside a fixer's assigned directory is returned to the Main Caller to apply sequentially.
- **Hard rules (apply to both Main Caller edits and Fix Subagents)**:
  - The Hard Block above applies in full: **NEVER** stage, commit, or push. Leave all edits unstaged in the working tree.
  - Fix reconciled `ACTIONABLE` findings minimally, check for sibling bugs in the same file, preserve existing EOL/BOM/trailing-LF conventions, and run all available local offline checks/tests.
  - **Edit only for `ACTIONABLE` findings.** Report `Consider`/`Nit` items instead of fixing them, unless the user asked for them or the same lines must change anyway.
  - **Question the design before patching it**: if the defect sits in a mechanism the `CONTRACT` excludes or does not require (e.g., a cache the spec puts out of scope), compare removing it with repairing it. If removal would undo something the in-scope commits added on purpose, ask the user first and state the trade-off; if you cannot ask, make the smallest repair and report the alternative.
  - **Leave no dead code behind**: if a fix makes a method, hook, wiring, or test pointless, remove it in the same fix, or list it as unfinished if removal is too broad. Do not add tests for a no-op. When replacing or deleting a test, keep coverage of every behavior that still applies.
  - Record **what changed and why** + exact verification results for the final report.
- Run `git_guard.py verify` (stop work on any repo that exits non-zero), then increment `r += 1` and regenerate non-overlapping snapshots per repo state (see [references/scope-resolution.md](./references/scope-resolution.md)) before returning to Step 1.

### Step 5: Final Report & Commit-Request Gate

Run `git_guard.py verify` one last time, then present a concise report with clickable file links (never stage, commit, or push):
1. **Per-Repo Verdict Table**: Repo, Resolved Scope/Mode, Rounds Run, Final Verdict (clean label(s) from Step 3 / `MAX_LOOPS_FINAL_REVIEW_FINDINGS` / `REVIEW_ONLY_FINDINGS` / `OPEN_FINDINGS` / `ERROR`), Risk Class, Models Used with calls per tier and `TIER-HIGH` used/budget (noting any fallbacks), Related Docs Used (or `none found`), Companion Skills/Personas Used (bundled vs global override). Directly below the table, if any repo is clean, add: _"Clean means no unresolved Critical or Required findings in the reviewed scope (accepted trade-offs aside). It does not mean defect-free or fully tested."_
2. **Summary of Changes Made & Why** *(mandatory on every run)*: Short bulleted list per repo stating **what changed** (with clickable file links) and **why it was made** (defect/bug class/requirement addressed). If no edits were made, state `"No code changes were made"` and the reason.
3. **Remaining Findings, Trade-Offs & Deferred Items**: Every unfixed finding from **every** round (not only the last), with exact `file:line` and failure scenarios. If not `CONFIRMED_CLEAN`, recommend running `/review-loop` again.
4. **Verification Honesty**: Separate exact checks that **ran and passed** from checks that **could not run** (and why).
5. **Commit / Push Policy Output**:
   - **Always state** the final `git_guard.py verify` result. If it exited 0, say that the loop ran no staging, commit, or push and the guard found no trace of any; otherwise report its exact output.
   - **If the user explicitly asked to commit/push**:
     - Final verdict **`CONFIRMED_CLEAN`** (per repo) → provide **ONLY a ready-to-use conventional commit message** for that clean repo.
     - Final verdict **NOT `CONFIRMED_CLEAN`** → provide the **final verdict only** (do **NOT** provide a commit message).

## Reference Index (Load On Demand)

- [references/scope-resolution.md](./references/scope-resolution.md) — Prompt-to-flag mapping, related-docs discovery, branch/historical/non-git safety, and multi-repo snapshot state rules.
- [references/model-routing.md](./references/model-routing.md) — Tiers, risk classes, `TIER-HIGH` budget, role-to-tier matrix, dispatch rules, and fallbacks.
- [references/prompts.md](./references/prompts.md) — Compact, stack-agnostic prompt templates (Coordinator, Skeptic, Probe, Simplifier, Confirmation/Final, Fixer).
- [references/domain-checklists.md](./references/domain-checklists.md) — Opt-in domain edge-case checklists (Security, API/Data, Web/UI, Cross-Platform/Shell, Containers/IaC, Hygiene).
- [references/bundled-skills.md](./references/bundled-skills.md) — Self-contained companion skills, personas, shared checklists, and MIT attribution under `./references/bundled/`.
- [scripts/prepare_review_snapshot.py](./scripts/prepare_review_snapshot.py) — Cross-platform stdlib-only snapshot & scope generator (Python 3.8+; read-only git allowlist).
- [scripts/git_guard.py](./scripts/git_guard.py) — Records and verifies HEAD, index, refs, and reflogs to detect any staging, commit, or push during the loop.
