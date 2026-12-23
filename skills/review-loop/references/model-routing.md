# Model Routing & Cost Control

Load this reference once in **Step 0**. Principle: **cheap models gather, balanced models review, a high-tier model only gives the final verdict** — and only when the risk justifies it.

## 1. Tiers

| Tier | Use | Selection rule (check the live model list) |
|---|---|---|
| **`TIER-FAST`** | Lookups, doc digests, mechanical probes, comment/typo/formatting deltas | Cheapest small model, low effort |
| **`TIER-BALANCED`** | **Default for every review**, coordination, and fixes | Mid-size general coding model, medium effort |
| **`TIER-HIGH`** | Final verdict gate; stall root-cause analysis | Flagship model, **medium** effort (`high` effort only for `HIGH-RISK` repos) |

- Within a tier, pick the **cheapest model that fits the rule**, not the strongest.
- **Never use `xhigh`/`max` effort**, or a flagship model for a `FAST`/`BALANCED` role, unless the user asks for it.
- Example only (Cursor, Dec 2026; verify against the live list): `FAST` = `claude-haiku-5-5-thinking-low`, `BALANCED` = `claude-sonnet-5-6-medium`, `HIGH` = `claude-opus-5-6-medium`. Newer or other-vendor equivalents are fine.

## 2. Risk Class & `TIER-HIGH` Budget

The Main Caller classifies each repo in Step 0 from the snapshot, using what the change **does**, not how large it is. Re-check after every fix round: the class may rise, never drop. If unsure between two classes, use `STANDARD`.

| Risk class | Applies when | Final verdict gate | `TIER-HIGH` budget per repo per run |
|---|---|---|---|
| **`LOW`** | No runtime or agent behavior changes: docs, comments, formatting, renames without callers, tests only | `TIER-BALANCED` | **0** |
| **`STANDARD`** | Everything else, including prompts, skills, and agent instructions | `TIER-HIGH`, once | **1** |
| **`HIGH-RISK`** | Auth, crypto, secrets, payments, PII, concurrency, data migration or deletion, deploy/infra, breaking public API | `TIER-HIGH` | **2** |

Budget rules:
1. **The final gate runs only after a `TIER-BALANCED` review is clean**, so the expensive model never spends a pass on defects a cheaper one can find.
2. If the `TIER-HIGH` gate finds `ACTIONABLE` defects: fix → `TIER-BALANCED` delta → full confirmation again. That repeat uses `TIER-HIGH` only if budget remains; otherwise `TIER-BALANCED`. The gate is then satisfied, because `TIER-HIGH` already reviewed the full scope once.
3. The max-loop final pass uses `TIER-HIGH` only if budget remains **and** no `Critical`/`Required` finding is still open; otherwise `TIER-BALANCED`. With a known open defect the repo cannot end clean, so a high-tier verdict adds nothing.
4. A stalled finding (Step 2) allows **one** extra `TIER-HIGH` root-cause analysis per repo, for any class.
5. If a `TIER-HIGH` gate turns out to be a `CONTRACT_MISREAD`, it does not satisfy the gate. Allow **one** replacement `TIER-HIGH` call per repo with the clarified `CONTRACT`.
6. Anything beyond this needs the user's approval. Only an explicit request about models, tiers, or budget overrides this section (e.g., "use only cheap models" or a named model). General wording such as "be thorough" does not.

## 3. Role-to-Tier Matrix

| Role | Subagent (fallback: generic) | Tier |
|---|---|---|
| Scope parsing, snapshots, reconciliation, single-repo fixes | Main Caller, no subagent | *(session model)* |
| Related-docs digest (only when there are many docs), API/spec lookup | `research` | `TIER-FAST` |
| Baseline review (Round 1), any risk class | `code-reviewer` | `TIER-BALANCED` |
| Delta review | `code-reviewer` | `TIER-BALANCED`; `TIER-FAST` if the delta only touches comments, typos, or formatting and no probe is folded in. Wording changes in prompts, skills, or agent instructions change behavior, so they are `TIER-BALANCED` |
| Bug-class probe | Folded into the delta review by default; separate only for a pure caller/grep search | Folded: `TIER-BALANCED`; separate: `TIER-FAST` |
| Per-repo coordinator (2+ repos) | Nested-capable agent | `TIER-BALANCED` |
| `security-auditor`, `test-engineer`, `web-performance-auditor` (only when escalated) | Same name | `TIER-BALANCED` |
| Simplification lens | `code-reviewer` | `TIER-FAST` |
| Fix Subagent (2+ repos or 2+ independent target dirs) | Editing agent | `TIER-BALANCED` |
| **Final verdict gate** (full confirmation or max-loop final) | `code-reviewer` | **Per risk class and budget (section 2)** |
| **Stall root-cause analysis** (read-only) | `debugging-and-error-recovery` | **`TIER-HIGH`**, once per repo |

## 4. Dispatch Rules

1. **Always pass an explicit model on every subagent call.** Omitting it inherits the session model, which is often a flagship. This also applies to pre-registered agents such as `code-reviewer`. If a tool says to set a model only when the user asks, invoking `/review-loop` is that request.
2. **Before each spawn, state one line**: `Dispatch: <role> | <risk class> | <tier> | <model> | HIGH used <n>/<budget>` (use `risk pending` for Step 0 lookups). If the tier does not match section 3, fix it before spawning.
3. **Model unavailable** (quota, plan, not found): try another model in the same tier first, then:
   - `TIER-HIGH` → `TIER-BALANCED`
   - `TIER-FAST` → `TIER-BALANCED`
   - `TIER-BALANCED` → for reviews, ask the user (if you cannot ask, use `TIER-FAST` and report it); for other roles, `TIER-FAST`
   - **Never fall back to `TIER-HIGH`** without the user's approval.
4. **`inherit` is a last resort**, only when the runtime has no per-subagent model selection.
5. **If the live list has no obvious match for a tier**, check the vendor's model docs once and note the mapping in the report.
6. **Report every fallback**, plus the count of calls per tier. Never silently downgrade the final gate or upgrade any other role.

## 5. Orchestration Capability Fallback (Runtime Portability)

Different agentic tools expose different delegation capabilities. Pick the first option your runtime supports:

1. **Nested subagents available (preferred for 2+ repos)**: Main Caller → Per-Repo Coordinator → Fresh Leaf Specialists.
2. **Flat subagents only (no nested delegation)**: Main Caller directly spawns fresh, isolated Per-Repo Leaf Specialists (passing each repo's isolated snapshot dir — never mixing repos in one subagent context) and notes `"flat orchestration"` in the final report.
3. **Single-repo runs (any subagent-capable tool)**: Main Caller directly spawns fresh Leaf Specialists — **skip the extra Coordinator hop** to save an entire context window without losing fresh-context isolation.
4. **No subagent tool available in runtime**: Fall back to strict sequential role separation in the active session, re-reading live snapshot files cold and explicitly warning in the final report that **runtime lacks fresh-context subagents**.

> [!CAUTION]
> **Fresh Context Is Non-Negotiable**: Whenever your runtime supports subagents, **ALWAYS** spawn a fresh subagent for every review pass. Never reuse an author or prior-round reviewer to save tokens.
