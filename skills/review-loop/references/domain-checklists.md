# Modular Domain Edge-Case Checklists

**Token-efficiency rule**: Read and inject **ONLY** the section(s) matching technologies actually present in the current repo's in-scope files. Never paste unrelated checklists into reviewer prompts.

---

## A. Security, Auth & Secrets Hygiene
*Load when touching: auth/session/RBAC, API endpoints, parsers, file/path ops, subprocess/shell calls, dependencies, `.env*`, CI/CD.*
- No tracked/untracked secrets (`.env`, `.pem`, `.key`, private keys, tokens, credentials, kubeconfig, tfstate).
- Strict authn/authz checks on every protected route/action (no missing server-side ownership/role checks, no privilege escalation).
- No command, SQL, template, LDAP, or path-traversal injection (use parameterized queries, argv lists, `--`, resolved-path containment checks, symlink/junction guards).
- Strict CORS & headers (never wildcard `*` with credentials; preserve list parsing on env/JSON quoting).
- Untrusted input validated/bounded at boundaries (size limits, timeouts, safe deserialization, no prototype pollution / XXE / SSRF).

## B. API, Backend, Data & Concurrency
*Load when touching: services, DB schemas/migrations, queues, caches, async/threaded code, public interfaces.*
- Schema/API backwards compatibility and expand/contract safety for migrations (nullability, defaults, locks, rollback path).
- Removed or replaced settings (env var, flag, config key): what happens on upgrade to installs that set a **non-default** value, and do the UI/clients that edit the new setting ship with it?
- Transactions, partial-failure atomicity, idempotency on retries, and deterministic error propagation (no swallowed exceptions).
- Concurrency/race hazards: TOCTOU, shared mutable state, deadlocks, missing timeouts/cancellation, unbounded memory/queue growth.
- Resource cleanup (file handles, DB connections, sockets, temp dirs) on both success and exception paths.
- N+1 queries, missing pagination/limits, unbounded batch sizes, and stale cache invalidation.

## C. Web, Frontend & UI
*Load when touching: React/Vue/Svelte/Angular/HTML/CSS/JS/TS UI, browser state, assets.*
- State synchronization bugs (stale closures, race conditions on async fetch/effect cleanup, missing abort controllers).
- XSS/DOM injection (`dangerouslySetInnerHTML`, `innerHTML`, unvalidated `href`/`src` URLs).
- Accessibility basics (keyboard navigation, focus management, semantic controls, ARIA correctness, form labels).
- Performance regressions (unnecessary re-renders, layout thrashing, unoptimized large assets, render-blocking scripts, memory leaks in listeners/timers).
- Responsive/edge states (loading, empty, error, offline, long text/overflow, RTL/i18n).

## D. Cross-Platform & Shell / Scripting
*Load when touching: `.sh`, `.bash`, `.ps1`, `.bat`, `.cmd`, Makefiles, CLI tools, path/encoding handling.*
- Line endings match `.gitattributes` / repo convention (e.g., LF no BOM for `.sh`/`.py`/`.md`/`.yaml`/`.json`; CRLF + UTF-8 BOM only where Windows PowerShell 5.1 requires it for non-ASCII).
- Trailing LF on text files; no stray bare CR (`\r`) bytes.
- POSIX `/bin/sh` scripts avoid bashisms (`[[`, `pipefail`, arrays); bash scripts use `set -euo pipefail`.
- PowerShell `$ErrorActionPreference = "Stop"` does not abort unexpectedly on native CLI stderr warnings; UTF-8 output avoids UTF-16/ASCII corruption.
- Paths with spaces, Unicode, Windows drive letters, or WSL/native path differences are properly quoted and normalized (`pathlib`, argv arrays).
- Runtime invocations handle platform variants (`python3` vs `py -3` / `python`, line-ending insensitive tests).

## E. Containers, Orchestration & Infrastructure-as-Code
*Load when touching: `Dockerfile`, Compose, Kubernetes/Helm, Terraform/Pulumi, CI pipelines.*
- Health/startup/readiness/liveness probes hit real active ports/paths with safe timeouts (won't kill slow-starting services).
- Init/dependency wait loops are bounded with timeouts and target the right service/endpoint.
- Deployment strategy matches storage mode (`Recreate` vs `RollingUpdate` for RWO volumes / single-writer mounts).
- Least-privilege container user/permissions; host mounts don't create root-owned debris breaking cleanup.
- Resource labels, selectors, service targets, `.dockerignore`, and `.gitignore` negation rules (`dir/*` + `!dir/.gitkeep`) stay consistent across renames.
- CI workflows pin untrusted actions/inputs safely (no script injection from PR titles/branch names).

## F. Code, Diff & Verification Hygiene (Always Lightweight Baseline)
- Verify **live files on disk** — never trust remembered edits or stale diffs.
- Inspect files inside untracked directories (`-uall`), not just directory names.
- Watch for double-escaped sequences in generated strings/reports (`\\n` vs `\n`), stale relative links, and untracked cache/temp artifacts (`__pycache__`, `*.pyc`, `.DS_Store`).
- Report verification honestly: list exact commands that ran and passed separately from checks that could not run (missing SDK/tool/daemon).
