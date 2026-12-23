#!/usr/bin/env python3
"""Detect staging, commits, ref changes, or pushes made while a review loop runs.

Usage:
  git_guard.py record --state <file outside repos> --repo <path> [--repo <path> ...]
  git_guard.py verify --state <file>

`record` fingerprints HEAD, index, refs, and reflogs of each repo and its initialized
submodules; it refuses to overwrite an existing baseline. `verify` compares against it. This script only reads from git and
never repairs anything. Changes to existing staged content count as violations too.

Exit codes: 0 = unchanged, 1 = violation, 2 = could not check (never treat as clean).
Limits: exit 0 means no trace was found, not proof. These leave no local trace:
  - pushes that update no remote-tracking ref (to a URL, tags, refs/for/*, unmapped branches)
  - a new branch pushed and then deleted, or staging that was fully undone
Commits or pushes later hidden by a reset are only visible while reflogs are on (the git
default) and stored as files (not the reftable format).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REMOTE_PREFIX = "refs/remotes/"


class GuardError(Exception):
    pass


CHECK_ERRORS = (GuardError, OSError, ValueError, KeyError, TypeError, AttributeError)


def git(repo: str, *args: str, ok_codes: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[bytes]:
    res = subprocess.run(
        ["git", "--no-optional-locks", "-C", repo, *args], capture_output=True, check=False
    )
    if res.returncode not in ok_codes:
        detail = res.stderr.decode("utf-8", errors="replace").strip()
        raise GuardError(f"{repo}: git {args[0]} failed: {detail}")
    return res


def text(res: subprocess.CompletedProcess[bytes]) -> str:
    return res.stdout.decode("utf-8", errors="surrogateescape").strip()


def read_push_log(repo: str) -> dict[str, int]:
    """Count `update by push` entries per remote-tracking reflog (key exists only if a log exists)."""
    log_dir = Path(repo, text(git(repo, "rev-parse", "--git-path", "logs/refs/remotes")))
    counts = {}
    for path in log_dir.rglob("*") if log_dir.is_dir() else ():
        if path.is_file():
            name = REMOTE_PREFIX + path.relative_to(log_dir).as_posix()
            counts[name] = sum(b"\tupdate by push" in line for line in path.read_bytes().splitlines())
    return counts


def capture(repo: str) -> dict[str, Any]:
    git(repo, "rev-parse", "--git-dir")
    # Exit 1 means detached HEAD / unborn branch respectively, not an error.
    branch = text(git(repo, "symbolic-ref", "-q", "HEAD", ok_codes=(0, 1)))
    head = text(git(repo, "rev-parse", "--verify", "-q", "HEAD", ok_codes=(0, 1)))
    # The reflog exposes commits that were later hidden by a reset or branch switch.
    # Read the file directly: `git reflog` cannot show it while HEAD is unborn.
    log_file = Path(repo, text(git(repo, "rev-parse", "--git-path", "logs/HEAD")))
    raw_log = log_file.read_bytes().decode("utf-8", errors="surrogateescape") if log_file.exists() else ""
    head_log = [line for line in raw_log.split("\n") if line][::-1]
    # -v also exposes assume-unchanged / skip-worktree flags, which hide edits from reviewers.
    index = git(repo, "ls-files", "-v", "--stage", "--full-name", "-z").stdout
    refs = {}
    for line in text(git(repo, "for-each-ref", "--format=%(objectname) %(refname) %(symref)")).splitlines():
        sha, name, *symref = line.split()
        if not (symref and name.startswith(REMOTE_PREFIX)):  # e.g. origin/HEAD only mirrors another ref
            refs[name] = sha
    return {
        "branch": branch,
        "head": head,
        "head_log": head_log,
        "index_sha256": hashlib.sha256(index).hexdigest(),
        "refs": refs,
        "push_log": read_push_log(repo),
    }


def compare(before: dict[str, Any], after: dict[str, Any]) -> tuple[list[str], list[str]]:
    violations, warnings = [], []
    if before["branch"] != after["branch"]:
        violations.append(f"checked-out branch changed: {before['branch'] or 'detached'} -> {after['branch'] or 'detached'}")
    if before["head"] != after["head"]:
        violations.append(f"HEAD changed: {before['head'] or 'unborn'} -> {after['head'] or 'unborn'}")
    # Newest first, so expiry of old entries only trims the tail; anything else fails closed.
    old_log, new_log = before["head_log"], after["head_log"]
    if old_log and not new_log:
        violations.append("HEAD reflog was erased, so hidden commits cannot be ruled out")
    elif old_log[: len(new_log)] != new_log:
        latest = new_log[0].split("\t", 1)[-1]
        violations.append(f"HEAD reflog changed (commit, reset, or switch; rarely `git gc`); latest entry: {latest}")
    if before["index_sha256"] != after["index_sha256"]:
        violations.append("index changed (staged, unstaged, or index flags altered)")
    for name, count in sorted(after["push_log"].items()):
        if count > before["push_log"].get(name, 0):
            violations.append(f"push recorded in reflog of {name}")
    for name, count in sorted(before["push_log"].items()):
        if after["push_log"].get(name, 0) < count and name in after["refs"]:
            violations.append(f"push history of {name} shrank, so a push cannot be ruled out")
    for name in sorted(set(before["refs"]) | set(after["refs"])):
        old, new = before["refs"].get(name), after["refs"].get(name)
        if old == new:
            continue
        message = f"{name}: {old or 'absent'} -> {new or 'deleted'}"
        if name.startswith("refs/prefetch/"):
            warnings.append(f"background prefetch: {message}")
        elif not name.startswith(REMOTE_PREFIX):
            hint = " (could be an auto-fetched tag)" if name.startswith("refs/tags/") else ""
            violations.append(f"ref changed: {message}{hint}")
        elif not new:
            violations.append(f"remote-tracking ref deleted (remote branch deletion or fetch --prune): {message}")
        elif after["push_log"].get(name, 0) > before["push_log"].get(name, 0):
            continue  # already reported above as a push
        elif name in after["push_log"]:
            warnings.append(f"remote-tracking ref changed with no push recorded (background fetch): {message}")
        else:
            violations.append(f"remote-tracking ref changed and no reflog can rule out a push: {message}")
    return violations, warnings


def with_submodules(root: str) -> list[str]:
    found = [root]
    for entry in git(root, "ls-files", "--stage", "-z").stdout.split(b"\0"):
        if entry.startswith(b"160000 "):
            path = Path(root, os.fsdecode(entry.split(b"\t", 1)[1]))
            if (path / ".git").exists():
                found.extend(with_submodules(str(path.resolve())))
    return found


def record(state_path: Path, repos: list[str]) -> int:
    tops = {str(Path(text(git(r, "rev-parse", "--show-toplevel"))).resolve()) for r in repos}
    roots = sorted({path for top in tops for path in with_submodules(top)})
    resolved = state_path.resolve()
    for root in roots:
        if Path(root) in resolved.parents:
            raise GuardError(f"--state must be outside the repo: {root}")
    data = {root: capture(root) for root in roots}
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        with resolved.open("x", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
    except FileExistsError:
        raise GuardError(f"baseline already exists, refusing to overwrite: {resolved}")
    print(f"Recorded git baseline for {len(data)} repo(s): {resolved}")
    return 0


def verify(state_path: Path) -> int:
    data = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise GuardError(f"baseline contains no repos: {state_path}")
    violated = unchecked = False
    for repo, before in data.items():
        try:
            violations, warnings = compare(before, capture(repo))
        except CHECK_ERRORS as exc:  # keep going so one broken repo cannot hide another's violation
            unchecked = True
            print(f"[ERROR] {repo}: could not check: {exc}")
            continue
        violated = violated or bool(violations)
        print(f"[{'VIOLATION' if violations else 'OK'}] {repo}")
        for item in violations:
            print(f"  - {item}")
        for item in warnings:
            print(f"  - WARN {item}")
    return 1 if violated else 2 if unchecked else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--state", type=Path, required=True)
    rec.add_argument("--repo", action="append", required=True)
    ver = sub.add_parser("verify")
    ver.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        return record(args.state, args.repo) if args.action == "record" else verify(args.state)
    except CHECK_ERRORS as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
