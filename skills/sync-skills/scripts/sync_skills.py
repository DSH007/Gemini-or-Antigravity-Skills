#!/usr/bin/env python3
"""Cross-platform, stdlib-only skill sync helper for agentic AI coding tools.

Copies valid skill directories (containing SKILL.md) from a source skills/
directory into one or more explicit destination directories passed via --dest.
Contains NO hardcoded tool paths so the calling agent resolves each tool's real
global skills directory for the active OS, system, and tool version.
Python 3.8+, stdlib-only.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

IGNORE_DIR_NAMES = {".git", "__pycache__", ".pytest_cache", ".mypy_cache"}
IGNORE_FILE_NAMES = {".DS_Store"}
IGNORE_SUFFIXES = (".pyc", ".pyo", ".pyd")


def is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        proc_ver = Path("/proc/version")
        if proc_ver.is_file():
            return "microsoft" in proc_ver.read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        pass
    return False


def is_symlink_or_junction(path: Path) -> bool:
    """Detect POSIX symlinks and Windows NTFS directory junctions (Python 3.8+)."""
    try:
        if path.is_symlink():
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction) and isjunction(str(path)):
            return True
        if os.name == "nt":
            st = os.lstat(str(path))
            tag = getattr(st, "st_reparse_tag", 0)
            mount_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
            if tag == mount_tag:
                return True
    except (OSError, ValueError):
        return False
    return False


def is_path_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def norm_dest_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path.expanduser()))))


def parse_dest_arg(raw: str) -> tuple[str, Path]:
    """Accept either '<path>' or '<label>=<path>' (preserving Windows drive colons)."""
    if "=" in raw:
        label, path_str = raw.split("=", 1)
        label = label.strip()
        path_str = path_str.strip()
        if label and path_str:
            return label, Path(path_str)
    return "target", Path(raw.strip())


def copy_ignore(_directory: str, names: list[str]) -> set[str]:
    ignored: set[str] = set()
    for name in names:
        if name in IGNORE_DIR_NAMES or name in IGNORE_FILE_NAMES or name.endswith(IGNORE_SUFFIXES):
            ignored.add(name)
    return ignored


def remove_readonly_handler(func: Any, path: str, _exc_info: Any) -> None:
    """Handle read-only attributes during rmtree on Windows."""
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    func(path)


def safe_rmtree(path: Path) -> None:
    if sys.version_info >= (3, 12):
        def _onexc(func: Any, p: str, exc: BaseException) -> None:
            remove_readonly_handler(func, p, (type(exc), exc, None))
        shutil.rmtree(path, onexc=_onexc)
    else:
        shutil.rmtree(path, onerror=remove_readonly_handler)


def discover_skills(source: Path, only: set[str]) -> tuple[list[Path], list[str]]:
    skills: list[Path] = []
    missing_only = set(only)
    for child in sorted(source.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or is_symlink_or_junction(child):
            continue
        if not (child / "SKILL.md").is_file():
            continue
        if only and child.name not in only:
            continue
        skills.append(child)
        missing_only.discard(child.name)
    return skills, sorted(missing_only)


def atomic_replace_skill(skill_dir: Path, target: Path, dest: Path) -> None:
    """Stage copy beside target, verify SKILL.md, then swap with rollback on failure."""
    staging_root = Path(tempfile.mkdtemp(prefix=f".sync-{skill_dir.name}-", dir=str(dest)))
    staged_skill = staging_root / skill_dir.name
    backup_path: Path | None = None
    try:
        shutil.copytree(skill_dir, staged_skill, symlinks=False, ignore=copy_ignore)
        if not (staged_skill / "SKILL.md").is_file():
            raise RuntimeError(f"Staged copy missing SKILL.md for {skill_dir.name}")
        if target.exists():
            backup_path = staging_root / ".backup"
            os.replace(str(target), str(backup_path))
        try:
            os.replace(str(staged_skill), str(target))
        except OSError:
            if backup_path is not None and backup_path.exists():
                os.replace(str(backup_path), str(target))
            raise
    finally:
        if staging_root.exists():
            safe_rmtree(staging_root)


def sync_to_destination(
    label: str,
    dest: Path,
    source_resolved: Path,
    skills: list[Path],
    dry_run: bool,
) -> tuple[bool, str]:
    if is_symlink_or_junction(dest):
        return False, f"[ERROR] {label}: destination {dest} is a symlink/junction; refusing to modify"
    try:
        dest_resolved = dest.resolve(strict=False)
    except (OSError, ValueError, RuntimeError) as exc:
        return False, f"[ERROR] {label}: cannot resolve {dest}: {exc}"

    if is_path_within(dest_resolved, source_resolved) or is_path_within(source_resolved, dest_resolved):
        return False, f"[ERROR] {label}: destination {dest_resolved} overlaps source {source_resolved}"

    if dry_run:
        names = ", ".join(s.name for s in skills)
        return True, f"[DRY-RUN] {label} -> {dest} (would sync {len(skills)} skill(s): {names})"

    try:
        dest.mkdir(parents=True, exist_ok=True)
        synced = 0
        for skill_dir in skills:
            target = dest / skill_dir.name
            if is_symlink_or_junction(target):
                return False, f"[ERROR] {label}: target skill path {target} is a symlink/junction; refusing to replace"
            if target.exists() and not target.is_dir():
                return False, f"[ERROR] {label}: target skill path {target} exists and is not a directory"
            atomic_replace_skill(skill_dir, target, dest)
            synced += 1
        return True, f"[SYNCED] {label} -> {dest} ({synced} skill(s))"
    except (OSError, RuntimeError) as exc:
        return False, f"[ERROR] {label} -> {dest}: {exc}"


def main() -> int:
    default_source = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(
        description=(
            "Sync skills to explicit destination directories passed by the caller "
            "(no hardcoded tool paths)."
        )
    )
    parser.add_argument(
        "--source",
        default=str(default_source),
        help=f"Source skills directory (default: {default_source})",
    )
    parser.add_argument(
        "--dest",
        action="append",
        required=True,
        help="Destination skills directory as '<path>' or '<label>=<path>' (repeatable)",
    )
    parser.add_argument("--only", action="append", default=[], help="Sync only named skill(s) (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without copying or deleting files")
    parser.add_argument("--verify", action="store_true", help="Run doctor_check.py on each destination after sync")
    args = parser.parse_args()

    env_label = f"{platform.system()} {platform.release()} ({platform.machine()})"
    if is_wsl():
        env_label += " [WSL]"
    print(f"Environment: {env_label} | Python {platform.python_version()}")

    source = Path(args.source).expanduser().resolve()
    if not source.is_dir():
        print(f"[ERROR] Source skills directory does not exist: {source}", file=sys.stderr)
        return 2

    only_set = set(args.only)
    skills, missing_only = discover_skills(source, only_set)
    if missing_only:
        print(f"[ERROR] Requested skill(s) not found in {source}: {', '.join(missing_only)}", file=sys.stderr)
        return 2
    if not skills:
        print(f"[ERROR] No valid skill directories (containing SKILL.md) found in {source}", file=sys.stderr)
        return 2

    targets: list[tuple[str, Path]] = []
    seen_keys: set[str] = set()
    for raw in args.dest:
        label, path = parse_dest_arg(raw)
        if not str(path).strip():
            print(f"[ERROR] Empty --dest value: {raw!r}", file=sys.stderr)
            return 2
        expanded = path.expanduser()
        key = norm_dest_key(expanded)
        if key not in seen_keys:
            seen_keys.add(key)
            targets.append((label, expanded))

    failures = 0
    synced_dests: list[Path] = []
    for label, dest in targets:
        ok, message = sync_to_destination(label, dest, source, skills, dry_run=args.dry_run)
        print(message)
        if not ok:
            failures += 1
        elif not args.dry_run:
            synced_dests.append(dest)

    doctor = source / "scaffold-doctor" / "scripts" / "doctor_check.py"
    if args.verify and not args.dry_run and synced_dests:
        if not doctor.is_file():
            print(f"[WARN] --verify requested, but doctor_check.py not found at {doctor}", file=sys.stderr)
        else:
            for dest in synced_dests:
                proc = subprocess.run(
                    [sys.executable, str(doctor), "--skills-dir", str(dest)],
                    check=False,
                )
                if proc.returncode != 0:
                    failures += 1

    print(f"Summary: {len(targets)} target(s), {failures} failure(s), {len(skills)} skill(s) in scope")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
