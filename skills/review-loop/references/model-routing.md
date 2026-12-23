# Model Routing & Capability Tiers

Load this reference once in **Step 0** to map subagent roles onto currently available models cleanly, minimize token/quota spend on mechanical steps, and preserve `TIER-HIGH` rigor on adversarial gates.

## 1. Abstract Capability Tiers (Vendor- & Tool-Agnostic)

Never hardcode legacy aliases like `pro`, `flash`, or `flash_lite`. Route every subagent by capability tier:

| Tier ID | Purpose | Selection Rule (Verify Live in Active Tool) |
|---|---|---|
| **`TIER-HIGH`** | **Adversarial & Deep Reasoning** | Flagship / deepest reasoning model available on the active plan at highest practical thinking/effort level. |
| **`TIER-BALANCED`** | **Standard Coding & Coordination** | Strong general coding model at medium effort/cost — faster and cheaper than `TIER-HIGH`. |
| **`TIER-FAST`** | **Mechanical & Lightweight** | Lowest-latency, lowest-cost model for git/script orchestration, file discovery, and factual/doc lookups. |
| **`TIER-ORCH`** | **Orchestrator (Optional)** | Paired planner + fast-executor mode when supported by the runtime; otherwise falls back to `TIER-BALANCED` or `inherit`. |
| **`inherit`** | **Session Default** | Uses the parent session's active model when explicit model selection is unavailable, restricted, or unsupported. |

## 2. Role-to-Tier Matrix

| Role / Task | Subagent Role (Fallback: Generic Subagent) | Target Tier | Why |
|---|---|---|---|
| Repo discovery, scope parsing & snapshot script execution | Main caller / `self` | `TIER-FAST` | Deterministic CLI/JSON work (lowest token cost) |
| Official docs / API / spec verification | `research` | `TIER-FAST` | Fast read-only lookup |
| Per-Repo Review Coordinator (2+ repos only) | Full-capability coordinator (nested delegation) | `TIER-ORCH` or `TIER-BALANCED` | Spawns leaf reviewers & deduplicates findings |
| **Adversarial Skeptic Reviewer** | `code-reviewer` | **`TIER-HIGH`** | Highest leverage for subtle logic, edge-case & invariant bugs |
| **Linked-Code & Bug-Class Probe** | `code-reviewer` / `research` | **`TIER-HIGH`** | Cross-file reasoning & spotting non-obvious bug siblings |
| **Security & Hardening Audit** | `security-auditor` | **`TIER-HIGH`** | Threat boundaries, injection, auth/CORS, secrets, infra |
| **Full Confirmation Gate / Max-Loop Final Review** | `code-reviewer` | **`TIER-HIGH`** | Independent final full-scope adversarial gate |
| Test coverage gap review | `test-engineer` | `TIER-BALANCED` or `TIER-FAST` | Structured test-gap spotting |
| Web / frontend performance review | `web-performance-auditor` | `TIER-BALANCED` | Core Web Vitals, rendering, bundle & network checks |
| Code cleanup / simplification lens | `code-reviewer` | `TIER-BALANCED` or `TIER-FAST` | Readability & dead-code scan after correctness stabilizes |
| Per-Repo Fix Subagent (routine scoped edits) | Editing subagent (`self`) | `TIER-BALANCED` | Accurate scoped edits + offline verification |
| Per-Repo Fix Subagent (concurrency/security/root-cause/stall) | Editing subagent (`self`) | **`TIER-HIGH`** | Prevents oscillating or band-aid patches |

## 3. Live Selection, Auto-Refresh & Fallback Rules

1. **Inspect live availability**: Check the models actually exposed by your active runtime (CLI model list, subagent tool schema, or IDE model picker). Respect any explicit model requested by the user.
2. **Pick first eligible model per tier**: Choose the strongest eligible model in the target tier under the user's active plan/quota.
3. **Web-research refresh when models change**: If a previously expected model is missing or deprecated, check your active tool/vendor's official model docs via web search and map current models onto `TIER-HIGH`, `TIER-BALANCED`, `TIER-FAST`, and `TIER-ORCH` for the session. Note the resolved mapping in the final report (do not silently edit unrelated skill files unless explicitly updating the skill repo).
4. **Usage-limit / error fallback chain**:
   - On quota exhaustion, rate limit, plan restriction, or model-not-found error:
     1. Try the **next available model in the same tier** (e.g., another flagship model or lower effort within `TIER-HIGH`).
     2. If the entire tier is unavailable, step down one tier (`TIER-HIGH` → `TIER-BALANCED` → `TIER-FAST` → `inherit`).
     3. If the runtime does not support per-subagent model overrides, omit the override (`inherit`).
   - **Mandatory transparency**: Whenever a `TIER-HIGH` review or fix falls back to a lower tier or `inherit`, **explicitly report the fallback and reason** in the final summary. Never silently downgrade.

## 4. Orchestration Capability Fallback (Runtime Portability)

Different agentic tools expose different delegation capabilities. Pick the highest tier your runtime supports:

1. **Nested subagents available (preferred for 2+ repos)**: Main Caller → Per-Repo Coordinator → Fresh Leaf Specialists.
2. **Flat subagents only (no nested delegation)**: Main Caller directly spawns fresh, isolated Per-Repo Leaf Specialists (passing each repo's isolated snapshot dir — never mixing repos in one subagent context) and notes `"flat orchestration"` in the final report.
3. **Single-repo runs (any subagent-capable tool)**: Main Caller directly spawns fresh Leaf Specialists — **skip the extra Coordinator hop** to save an entire context window without losing fresh-context isolation.
4. **No subagent tool available in runtime**: Fall back to strict sequential role separation in the active session, re-reading live snapshot files cold and explicitly warning in the final report that **runtime lacks fresh-context subagents**.

> [!CAUTION]
> **Fresh Context Is Non-Negotiable**: Whenever your runtime supports subagents, **ALWAYS** spawn a fresh subagent for every review pass. Never reuse an author or prior-round reviewer to save tokens.
