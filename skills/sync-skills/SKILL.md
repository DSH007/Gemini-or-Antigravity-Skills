---
name: sync-skills
description: Safely copies and synchronizes all skills from this directory (or a specified skills directory) into the global skills directory of each installed or selected agentic AI coding tool. The calling agent resolves each tool's actual OS/system-specific global path at runtime and passes explicit --dest arguments to scripts/sync_skills.py. Use when the user asks to "sync skills", invoke /sync-skills, install skills globally across tools, or update global agent skill directories.
---

# Sync Skills (`/sync-skills`)

Safely copy skills from a source `skills/` directory into the global skills directory of each installed or selected agentic AI coding tool — **without** hardcoded tool paths inside the script, and without touching `.git/`, plugin directories, or unrelated skills already installed in each destination.

## Design Rule: No Hardcoded Tool Paths

Global skill directory paths differ by **OS** (Linux, macOS, Windows, WSL), **environment variables**, **custom/portable installs**, and **tool version**. Therefore:

- **`scripts/sync_skills.py` contains zero hardcoded tool paths.** It requires explicit `--dest "<label>=<path>"` (or `--dest "<path>"`) arguments.
- **The calling agent MUST discover and verify the real path(s)** for the current machine before calling the script.

## Safety Guarantees

- **Additive per-skill sync:** Replaces **only** the skill subdirectories present in `--source`. Unrelated skills already installed in a destination directory are **never** deleted.
- **Atomic replacement:** Stages each skill beside the destination, verifies `SKILL.md` is present, and swaps with rollback on failure.
- **Excludes noise & history:** Always skips `.git/`, `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `.mypy_cache/`, and `.DS_Store`.
- **Never modifies plugins:** Never reads or writes tool-managed plugin directories or marketplace caches.
- **Symlink / junction / overlap protection:** Rejects destination paths that overlap `--source` and refuses to follow or replace symlinked/junctioned destinations or skill folders.
- **Deduplication:** Duplicate resolved `--dest` paths are synced only once.

## Workflow

### Step 1: Discover Actual Global Skill Paths on This Machine

1. **Detect OS, environment, and installed tools:**
   - Check OS/arch (`uname -a` or PowerShell `$PSVersionTable` / `[Environment]::OSVersion`), and whether running inside WSL vs native Linux/macOS/Windows.
   - Check relevant environment variables (`HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `XDG_CONFIG_HOME`, plus tool-specific overrides like `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `COPILOT_HOME`, `OPENCODE_CONFIG_DIR`, `GEMINI_CLI_HOME`).
   - Check which agentic tools are actually installed (config directories on disk, CLI binaries on `PATH`, IDE extensions). Do **not** infer one tool from another sharing a parent folder (e.g., Antigravity also lives under `~/.gemini/`).
2. **Resolve each tool's real global skills path** using:
   - Your knowledge of the active tool and OS conventions (and official tool docs / web lookup if unsure or if the tool is new).
   - Common examples to **verify, never blindly assume**:
     - Shared convention: `<home>/.agents/skills`
     - Claude Code: `${CLAUDE_CONFIG_DIR:-<home>/.claude}/skills`
     - OpenAI Codex: `${CODEX_HOME:-<home>/.codex}/skills`
     - Cursor: `<home>/.cursor/skills` (verify custom/Windows paths)
     - OpenCode: `${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-<home>/.config}/opencode}/skills` (Windows may differ, e.g., `%APPDATA%\opencode`)
     - Windsurf: `<home>/.codeium/windsurf/skills` (verify OS/version path)
     - GitHub Copilot: `${COPILOT_HOME:-<home>/.copilot}/skills`
     - Gemini CLI: `${GEMINI_CLI_HOME:-<home>/.gemini}/skills`
     - Antigravity: `<home>/.gemini/config/skills`
3. **Confirm ambiguous paths** with the user before writing if multiple candidates exist or a target directory is non-standard.

### Step 2: Dry-Run Preview

Pass every resolved destination explicitly using `--dest "<label>=<path>"`:

```bash
python3 skills/sync-skills/scripts/sync_skills.py \
  --dest "copilot=/home/user/.copilot/skills" \
  --dest "claude-code=/home/user/.claude/skills" \
  --dry-run
```

Windows example (`py -3` or `python`):

```powershell
py -3 skills\sync-skills\scripts\sync_skills.py `
  --dest "cursor=C:\Users\you\.cursor\skills" `
  --dest "codex=C:\Users\you\.codex\skills" `
  --dry-run
```

Optional filters:
- `--source "<dir>"` — sync from a different skills directory (defaults to the `skills/` parent of `sync_skills.py`).
- `--only <skill>` — repeatable; sync only specific skill(s).

### Step 3: Run Sync & Verify

Drop `--dry-run` and pass `--verify` to run `scaffold-doctor/scripts/doctor_check.py --skills-dir <dest>` on every synced destination:

```bash
python3 skills/sync-skills/scripts/sync_skills.py \
  --dest "copilot=/path/to/copilot/skills" \
  --dest "antigravity=/path/to/antigravity/skills" \
  --verify
```

### Step 4: Report Summary

Report concisely:
- Detected OS / environment
- Each destination (`label` → exact resolved path) and how it was determined
- Status (`SYNCED`, `DRY-RUN`, `ERROR`) and `--verify` result
- Tools intentionally skipped (not installed or excluded) and whether any tool requires a reload/restart to pick up updated skills.
