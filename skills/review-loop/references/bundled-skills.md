# Bundled Companion Skills, Personas & Attribution

`skills/review-loop/` is **100% self-contained** — no external plugins or Marketplace installs are required. All companion skills, reviewer personas, and shared checklists live under [`./bundled/`](./bundled/).

Load a bundled file **on demand only** when its specialist lens is triggered (or when the active runtime lacks a built-in persona). If the active tool already provides a newer global version of a companion skill or persona, you may prefer it and note the override in the final report; never modify tool-managed plugin directories.

## 1. Bundled Companion Skills

| Companion Skill | Bundled Path | When to Load |
|---|---|---|
| `devils-advocate-spec-implementation` | [SKILL.md](./bundled/companion-skills/devils-advocate-spec-implementation/SKILL.md) (+ [prompts](./bundled/companion-skills/devils-advocate-spec-implementation/references/devils-advocate-prompts.md)) | Spec/requirement/plan compliance checks & design-fork adversarial gates |
| `code-review-and-quality` | [SKILL.md](./bundled/agent-skills/skills/code-review-and-quality/SKILL.md) | Five-axis review rubric & severity taxonomy (`Critical`/`Required`/`Consider`/`Nit`) |
| `doubt-driven-development` | [SKILL.md](./bundled/agent-skills/skills/doubt-driven-development/SKILL.md) | Fresh-context `ARTIFACT + CONTRACT` separation & reconciliation precedence |
| `code-simplification` | [SKILL.md](./bundled/agent-skills/skills/code-simplification/SKILL.md) | Readability cleanup without behavioral drift (after correctness stabilizes) |
| `security-and-hardening` | [SKILL.md](./bundled/agent-skills/skills/security-and-hardening/SKILL.md) (+ [hardening-patterns.md](./bundled/agent-skills/skills/security-and-hardening/references/hardening-patterns.md)) | Auth, input validation, threat boundaries, dependencies & secret hygiene |
| `debugging-and-error-recovery` | [SKILL.md](./bundled/agent-skills/skills/debugging-and-error-recovery/SKILL.md) | Root-cause isolation when the same `ACTIONABLE` finding oscillates/stalls across 2 rounds |
| `test-driven-development` | [SKILL.md](./bundled/agent-skills/skills/test-driven-development/SKILL.md) | Regression tests ("Prove-It" pattern) for confirmed bug fixes |
| `git-workflow-and-versioning` | [SKILL.md](./bundled/agent-skills/skills/git-workflow-and-versioning/SKILL.md) | **Read-only reference ONLY** for conventional commit-message formatting & hygiene (load only in Step 5 when a commit message was requested; Review Loop **NEVER** stages, commits, or pushes, so ignore its workflow steps) |
| `performance-optimization` | [SKILL.md](./bundled/agent-skills/skills/performance-optimization/SKILL.md) (+ [optimization-patterns.md](./bundled/agent-skills/skills/performance-optimization/references/optimization-patterns.md)) | Performance remediation & anti-pattern guidance referenced by `web-performance-auditor` and `performance-checklist.md` |

## 2. Bundled Reviewer Personas & Shared Checklists

When the active runtime lacks pre-registered specialist personas, spawn a fresh generic subagent and inject the corresponding persona file as its role instructions:

- **Personas (`bundled/agent-skills/agents/`)**:
  - [code-reviewer.md](./bundled/agent-skills/agents/code-reviewer.md) — Adversarial Skeptic, Bug-Class Probe, Full Confirmation Gate
  - [security-auditor.md](./bundled/agent-skills/agents/security-auditor.md) — Security & hardening audit
  - [test-engineer.md](./bundled/agent-skills/agents/test-engineer.md) — Missing regression & edge-case coverage
  - [web-performance-auditor.md](./bundled/agent-skills/agents/web-performance-auditor.md) — Frontend/web Core Web Vitals, rendering & network performance
- **Shared Checklists (`bundled/agent-skills/references/`)**:
  - [security-checklist.md](./bundled/agent-skills/references/security-checklist.md)
  - [performance-checklist.md](./bundled/agent-skills/references/performance-checklist.md)
  - [testing-patterns.md](./bundled/agent-skills/references/testing-patterns.md)
  - [orchestration-patterns.md](./bundled/agent-skills/references/orchestration-patterns.md)
- **Role Architecture Docs**: [agents.md](./bundled/agent-skills/docs/agents.md)

> [!IMPORTANT]
> **Hard override**: Some vendored upstream skills (such as `git-workflow-and-versioning`, `debugging-and-error-recovery`, and `performance-optimization`) tell the agent to commit, push, tag, reset, or run `git bisect`. Inside `review-loop`, every git write is **strictly blocked** by `SKILL.md`'s Hard Block: NEVER Stage, Commit, or Push.
>
> **Informational upstream mentions**: A few bundled files mention sibling upstream skills by name (`browser-testing-with-devtools`, `source-driven-development`, `constraint-driven-development`, `api-and-interface-design`, `deprecation-and-migration`, `observability-and-instrumentation`, `shipping-and-launch`). Those are optional cross-references in the upstream docs, not required runtime dependencies of `review-loop`.

## 3. Upstream License & Attribution

- **`addyosmani/agent-skills`** (v`0.6.16`, commit `39b723ceebf81474d0557c1fecd01eddab585563`, **MIT License** — Copyright (c) 2025 Addy Osmani): preserved verbatim under [`bundled/agent-skills/`](./bundled/agent-skills/) with [`LICENSE`](./bundled/agent-skills/LICENSE). Exact upstream internal layout (`skills/`, `agents/`, `references/`, `docs/`) is retained unchanged so all internal relative links resolve cleanly.
- **`devils-advocate-spec-implementation`**: mirrored from `Agentic-AI-Skills` under [`bundled/companion-skills/devils-advocate-spec-implementation/`](./bundled/companion-skills/devils-advocate-spec-implementation/) for standalone installs.
