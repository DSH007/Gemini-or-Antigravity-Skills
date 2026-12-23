#!/usr/bin/env python3
"""Read-only multi-repo snapshot generator for the review-loop skill.

Generates per-repo status, isolated repo_manifest.json, full-repo index
(repo_file_list.txt), diff (uncommitted + unpushed, flexible scoped targets/
branches/commits/authors/time-windows/tickets, or full-repo inventory),
round-over-round delta diffs (SHA-256 + lightweight blobs + git show fallback),
and a streaming raw-byte EOL/BOM/trailing-LF report (including files inside
untracked dirs and BOM-prefixed UTF-16/UTF-32 detection; BOM-less UTF-16/32
is classified as binary). Stdlib-only, Python 3.8+, cross-platform.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "target",
    "dist",
    "build",
}

SENSITIVE_EXACT = {
    ".env",
    ".envrc",
    ".env~",
    ".htpasswd",
    "id_rsa",
    "id_dsa",
    "id_ed25519",
    "id_ecdsa",
    ".npmrc",
    ".netrc",
    ".pypirc",
    ".git-credentials",
    ".pgpass",
    ".my.cnf",
    ".dockercfg",
    ".s3cfg",
    ".boto",
    ".vault-token",
    ".terraformrc",
    "kubeconfig",
    "credentials.json",
    "application_default_credentials.json",
    "client_secret.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "service-account.json",
    "service_account.json",
}
SENSITIVE_PATH_SUFFIXES = (
    "/.aws/credentials",
    "/.docker/config.json",
    "/.kube/config",
    "/.config/gh/hosts.yml",
    "/.cargo/credentials",
    "/.cargo/credentials.toml",
    "/.gem/credentials",
)
SENSITIVE_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".tfstate",
    ".tfstate.backup",
    ".tfvars",
    ".tfvars.json",
    ".p8",
    ".kubeconfig",
    ".kdbx",
    ".ovpn",
    ".ppk",
    ".age",
    ".gpg",
)
SENSITIVE_ENV_PREFIXES = (".env.", ".env-", ".env_", ".envrc")
ENV_TEMPLATE_RE = re.compile(r"^\.env(?:rc)?[._-](?:example|sample|template)\Z")
SSH_KEY_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
KUBECONFIG_RE = re.compile(r"^(?:kubeconfig[-_][^.]+|(?:.*[-_.])?kubeconfig(?:[-_.].*)?\.(?:ya?ml|json|conf))\Z")
BACKUP_SUFFIXES = (".bak", ".backup", ".old", ".orig", ".save", "~")
DEFAULT_MAX_BLOB_BYTES = 512 * 1024
DEFAULT_MAX_DIFF_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_REPO_FILES = 5000
DEFAULT_MAX_EOL_BOM_TEXT_BYTES = 4 * 1024 * 1024
# Overrides submodule.<name>.ignore / diff.ignoreSubmodules so submodule changes are never hidden by config
SUBMODULES_VISIBLE = "--ignore-submodules=none"
DIFF_SAFE_FLAGS = ["--no-ext-diff", "--no-textconv", "--no-color", "--submodule=short", SUBMODULES_VISIBLE]
GIT_SAFE_CONFIG = [
    "-c", "core.quotepath=false",
    "-c", "core.pager=cat",
    "-c", "diff.noprefix=false",
    "-c", "diff.mnemonicPrefix=false",
    "-c", "diff.autoRefreshIndex=false",  # keep `git diff` from rewriting .git/index
]
STATUS_Z_ARGS = ["status", "--porcelain=v1", "-uall", "-z", SUBMODULES_VISIBLE]
COMMIT_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
DIFF_GIT_PREFIX = "diff --git "
COMBINED_HEADER_RE = re.compile(r"^diff --(?:cc|combined) (.+)$")
PATH_HEADER_PREFIXES = ("rename from ", "rename to ", "copy from ", "copy to ", "--- ", "+++ ")


def write_utf8_lf(path: Path, text: str) -> None:
    """Write UTF-8 LF text compatibly across Python 3.8+."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def configure_console_encoding() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except OSError:
                pass


def is_path_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def escape_tsv(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")


# Fail closed: this script must never stage, commit, push, or change refs.
READ_ONLY_GIT_COMMANDS = frozenset({
    "cat-file", "diff", "diff-tree", "log", "ls-files", "ls-tree",
    "merge-base", "rev-list", "rev-parse", "show", "status",
})
# These subcommands can also write, so only their exact read-only forms are allowed.
READ_ONLY_GIT_FORMS = frozenset({
    ("branch", "--show-current"),
    ("remote",),
    ("symbolic-ref", "-q", "HEAD"),
    ("symbolic-ref", "-q", "refs/remotes/origin/HEAD"),
})


def assert_read_only_git(args: list[str]) -> None:
    command = args[1] if args and args[0] == "--literal-pathspecs" else (args[0] if args else "")
    writes_file = any(arg == "--output" or arg.startswith("--output=") for arg in args)
    if writes_file or (command not in READ_ONLY_GIT_COMMANDS and tuple(args) not in READ_ONLY_GIT_FORMS):
        raise RuntimeError(f"blocked non-read-only git command: {args}")


def run_git(
    repo: Path,
    args: list[str],
    input_text: str | None = None,
    no_optional_locks: bool = False,
) -> subprocess.CompletedProcess[str]:
    assert_read_only_git(args)
    prefix = ["git", *GIT_SAFE_CONFIG]
    if no_optional_locks:
        prefix.append("--no-optional-locks")
    prefix.extend(["-C", str(repo), *args])
    input_bytes = input_text.encode("utf-8") if input_text is not None else None
    raw = subprocess.run(prefix, input=input_bytes, capture_output=True, check=False)
    return subprocess.CompletedProcess(
        args=raw.args,
        returncode=raw.returncode,
        stdout=raw.stdout.decode("utf-8", errors="replace"),
        stderr=raw.stderr.decode("utf-8", errors="replace"),
    )


def run_git_bytes(repo: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    assert_read_only_git(args)
    return subprocess.run(
        ["git", *GIT_SAFE_CONFIG, "-C", str(repo), *args],
        capture_output=True,
        check=False,
    )


def slugify(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-")
    return slug or "repo"


def make_repo_id(repo: Path) -> str:
    """Stable, collision-resistant repo ID derived from canonical absolute path."""
    canonical = str(repo.resolve())
    short_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
    return f"{slugify(repo.name)}_{short_hash}"


def is_sensitive_path(rel_path: str, tainted: set[str] | None = None) -> bool:
    norm = rel_path.replace("\\", "/")
    if tainted and (rel_path in tainted or norm in tainted):
        return True
    name = norm.rsplit("/", 1)[-1].lower()
    if name in SENSITIVE_EXACT:
        return True
    if name.startswith(SENSITIVE_ENV_PREFIXES) and not ENV_TEMPLATE_RE.match(name):
        return True
    if name.endswith(".env") and name not in {"example.env", "sample.env", "template.env"}:
        return True
    low_norm = "/" + norm.lstrip("/").lower()
    if any(low_norm.endswith(suf) for suf in SENSITIVE_PATH_SUFFIXES):
        return True
    if name.startswith(SSH_KEY_PREFIXES) and not name.endswith(".pub"):
        return True
    if KUBECONFIG_RE.match(name) or name.endswith(SENSITIVE_SUFFIXES):
        return True
    # A backup copy (server.key.bak, .kube/config.old) is as sensitive as the original
    for suf in BACKUP_SUFFIXES:
        if name.endswith(suf):
            return is_sensitive_path(norm[:-len(suf)])
    return False


def unquote_git_path(raw: str) -> str:
    """Unquote git C-quoted path strings without stripping significant trailing spaces."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        inner = raw[1:-1]
        out = bytearray()
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                esc_map = {"n": ord("\n"), "r": ord("\r"), "t": ord("\t"), "\\": ord("\\"), '"': ord('"'), "a": 7, "b": 8, "f": 12, "v": 11}
                if nxt in esc_map:
                    out.append(esc_map[nxt])
                    i += 2
                    continue
                if nxt in "01234567" and i + 3 < len(inner):
                    octal = inner[i + 1:i + 4]
                    if all(c in "01234567" for c in octal):
                        out.append(int(octal, 8))
                        i += 4
                        continue
            out.extend(ch.encode("utf-8"))
            i += 1
        return out.decode("utf-8", errors="replace")
    return raw


def compute_tainted_closure(
    edges: list[tuple[str, str]],
    seen_paths: set[str],
    seed_tainted: set[str],
) -> set[str]:
    """Transitively propagate sensitive taint across undirected rename/copy chains."""
    adj: dict[str, set[str]] = {}
    all_paths = set(seen_paths) | set(seed_tainted)
    for a, b in edges:
        if not a or not b:
            continue
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
        all_paths.add(a)
        all_paths.add(b)

    tainted = {p for p in all_paths if p in seed_tainted or is_sensitive_path(p)}
    queue = list(tainted)
    while queue:
        cur = queue.pop()
        for nxt in adj.get(cur, ()):
            if nxt not in tainted:
                tainted.add(nxt)
                queue.append(nxt)
    return tainted


def strip_ab_prefix(path: str) -> str:
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path


def is_git_repo(path: Path) -> bool:
    return (path / ".git").exists()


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


def is_safe_repo_file(repo_resolved: Path, full: Path) -> tuple[bool, str]:
    """Return (is_safe_regular_file, kind) without ever dereferencing symlinks/junctions or ancestor links."""
    try:
        # Check leaf and every intermediate ancestor between repo_resolved and full
        rel = full.relative_to(repo_resolved)
        cur = repo_resolved
        for part in rel.parts:
            cur = cur / part
            if is_symlink_or_junction(cur):
                return False, "symlink"
        resolved = full.resolve(strict=False)
        if not is_path_within(resolved, repo_resolved):
            return False, "outside-repo"
        if not full.exists():
            return False, "missing"
        if not full.is_file():
            return False, "non-file"
    except (OSError, ValueError, RuntimeError):
        return False, "invalid"
    return True, "file"


def find_enclosing_repo(path: Path) -> tuple[Path | None, str | None]:
    """Return (repo_root, warning) for the git work tree containing path, if any."""
    top = run_git(path, ["rev-parse", "--show-toplevel"])
    if top.returncode == 0 and top.stdout.strip():
        root = Path(top.stdout.rstrip("\r\n")).resolve()
        if is_git_repo(root):
            return root, None
    if any(is_git_repo(p) for p in path.parents):
        return None, f"{path} is inside a git repository that git cannot open: {top.stderr.strip() or top.stdout.strip()}"
    return None, None


def discover_repos(workspace: Path, max_depth: int) -> tuple[list[Path], list[str]]:
    """Return (repos, warnings) for a workspace that is, contains, or sits inside git repositories."""
    workspace = workspace.resolve()
    if is_git_repo(workspace):
        return [workspace], []
    repos = scan_child_repos(workspace, max_depth)
    enclosing, warning = find_enclosing_repo(workspace)
    if warning:
        return repos, [warning]
    if enclosing is None:
        return repos, []
    if not repos:
        return [enclosing], []
    return repos, [
        f"Workspace {workspace} is inside git repository {enclosing}, which is NOT part of this snapshot "
        "because nested repositories were found; add --repo for it if its changes are in scope"
    ]


def scan_child_repos(workspace: Path, max_depth: int) -> list[Path]:
    """Find git repositories strictly below workspace (does not descend into a found repo)."""
    repos: list[Path] = []
    seen_repos: set[Path] = set()
    visited_dirs: set[Path] = {workspace}

    def walk(current: Path, depth: int) -> None:
        if depth > max_depth:
            return
        entries: list[Path] = []
        try:
            children = sorted(current.iterdir())
        except OSError as exc:
            print(f"[WARN] Cannot scan directory {current}: {exc}", file=sys.stderr)
            return
        for p in children:
            if p.name in SKIP_DIRS or is_symlink_or_junction(p):
                continue
            try:
                if p.is_dir():
                    entries.append(p)
            except OSError as exc:
                print(f"[WARN] Cannot inspect directory entry {p}: {exc}", file=sys.stderr)
        for entry in entries:
            try:
                resolved = entry.resolve()
            except (OSError, RuntimeError):
                continue
            if is_git_repo(entry):
                if resolved not in seen_repos:
                    seen_repos.add(resolved)
                    repos.append(resolved)
            elif resolved not in visited_dirs:
                visited_dirs.add(resolved)
                walk(entry, depth + 1)

    walk(workspace, 1)
    return repos


def list_gitlinks(repo: Path) -> tuple[dict[str, str], str | None]:
    """Return ({submodule_path: commit recorded in the index}, error)."""
    res = run_git(repo, ["ls-files", "-s", "-z"])
    if res.returncode != 0:
        return {}, f"git ls-files -s failed: {res.stderr.strip() or res.returncode}"
    links: dict[str, str] = {}
    for rec in res.stdout.split("\0"):
        if rec.startswith("160000 "):
            meta, path = rec.split("\t", 1)
            links[path] = meta.split(" ")[1]
    return links, None


def nested_repo_state(path: Path) -> dict[str, Any]:
    """Fingerprint a submodule/nested repo: HEAD commit plus a digest of its uncommitted content."""
    head = run_git(path, ["rev-parse", "--verify", "HEAD"])
    state: dict[str, Any] = {"commit": head.stdout.strip() if head.returncode == 0 else None, "dirty_digest": None}
    st = run_git(path, STATUS_Z_ARGS, no_optional_locks=True)
    if st.returncode != 0:
        state["dirty_digest"] = "unreadable"
    elif st.stdout:
        root = path.resolve()
        content: list[Any] = [st.stdout]
        for p in parse_status_paths(st.stdout)[0]:
            try:
                content.append([p, path_state(root, p)])
            except OSError as exc:
                content.append([p, f"error:{exc.errno}"])
        state["dirty_digest"] = hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()
    return state


def read_link_target(repo_resolved: Path, full: Path) -> str | None:
    """Return the target of the first symlink/junction on the way from the repo root to full."""
    cur = repo_resolved
    for part in full.relative_to(repo_resolved).parts:
        cur = cur / part
        if is_symlink_or_junction(cur):
            return os.readlink(str(cur))
    return None


def path_state(repo_resolved: Path, rel: str) -> dict[str, Any]:
    """Return the change signature of one path. May raise OSError for unreadable files."""
    full = repo_resolved / rel
    is_safe, kind = is_safe_repo_file(repo_resolved, full)
    if kind == "symlink":
        return {"status": kind, "link_target": read_link_target(repo_resolved, full)}
    if kind == "non-file" and is_git_repo(full):
        return {"status": "git-repo", **nested_repo_state(full)}
    if not is_safe:
        return {"status": kind}
    return {
        "status": "present",
        "sha256": sha256_file(full),
        "executable": bool(full.stat().st_mode & stat.S_IXUSR),
    }


STATE_SIGNATURE_KEYS = ("sha256", "link_target", "executable", "commit", "dirty_digest", "index_commit")


def states_differ(prev: dict[str, Any] | None, curr: dict[str, Any] | None) -> bool:
    """Compare change signatures; keys absent from either side (older snapshot format) are ignored."""
    if prev is None or curr is None:
        return prev is not curr
    if prev.get("status") != curr.get("status"):
        return True
    return any(k in prev and k in curr and prev[k] != curr[k] for k in STATE_SIGNATURE_KEYS)


def nested_repo_warnings(repo: Path, git_state: dict[str, Any], max_depth: int, snapshotted: set[Path]) -> list[str]:
    """Warn about dirty submodules and nested git repos whose contents this snapshot does not include."""
    root = repo.resolve()
    gitlinks: dict[str, str] = git_state["gitlinks"]
    dirty = set(git_state["uncommitted_paths"])
    warnings: list[str] = []
    for rel in sorted(p for p in gitlinks if p in dirty and is_git_repo(root / p)):
        if (root / rel).resolve() in snapshotted:
            continue
        state = nested_repo_state(root / rel)
        warnings.append(
            f"Submodule {rel!r} has changes (recorded {gitlinks[rel][:12]}, checked out {str(state['commit'])[:12]}, "
            f"uncommitted edits: {'yes' if state['dirty_digest'] else 'no'}); "
            f"its contents are NOT in this snapshot - review it with --repo {root / rel}"
        )
    nested = {p.relative_to(root).as_posix() for p in scan_child_repos(root, max_depth)}
    nested |= {p.rstrip("/") for p in git_state["untracked_paths"] if p.endswith("/") and is_git_repo(root / p)}
    for rel in sorted(nested - set(gitlinks)):
        if (root / rel).resolve() not in snapshotted:
            warnings.append(
                f"Nested git repository {rel!r} is NOT in this snapshot - review it with --repo {root / rel}"
            )
    return warnings


def parse_status_paths(porcelain_z: str) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Parse `git status --porcelain=v1 -uall -z` into (changed, untracked, rename_edges)."""
    changed: list[str] = []
    untracked: list[str] = []
    edges: list[tuple[str, str]] = []
    tokens = porcelain_z.split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if not entry or len(entry) < 4:
            continue
        code = entry[:2]
        path = entry[3:]
        if ("R" in code or "C" in code) and i < len(tokens):
            old_path = tokens[i]
            i += 1
            if old_path:
                changed.append(old_path)
                edges.append((old_path, path))
        if code == "??":
            untracked.append(path)
        changed.append(path)
    return sorted(set(changed)), sorted(set(untracked)), edges


def parse_name_status_z(output: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Parse `git diff/diff-tree --name-status -z` preserving both paths and rename/copy edges.

    Merge records from `--cc --combined-all-paths` carry one status letter per parent (e.g. 'RM')
    followed by one path per parent and then the result path.
    """
    paths: list[str] = []
    edges: list[tuple[str, str]] = []
    tokens = output.split("\0")
    i = 0
    while i < len(tokens):
        status = tokens[i]
        i += 1
        if not status:
            continue
        if len(status) > 1 and status.isalpha():
            *parent_paths, new_path = tokens[i:i + len(status) + 1]
            i += len(status) + 1
            paths.extend([*parent_paths, new_path])
            edges.extend((p, new_path) for p in parent_paths if p != new_path)
        elif status.startswith(("R", "C")) and i + 1 < len(tokens):
            old_path = tokens[i]
            new_path = tokens[i + 1]
            i += 2
            paths.extend([old_path, new_path])
            edges.append((old_path, new_path))
        elif i < len(tokens):
            p = tokens[i]
            i += 1
            if p:
                paths.append(p)
    return sorted(set(paths)), edges


def detect_git_state(repo: Path) -> dict[str, Any]:
    errors: list[str] = []

    status_z = run_git(repo, STATUS_Z_ARGS, no_optional_locks=True)
    if status_z.returncode != 0:
        err_msg = status_z.stderr.strip() or f"git status exited {status_z.returncode}"
        errors.append(f"git status failed: {err_msg}")
        return {
            "branch": "(error)",
            "head_sha": None,
            "has_commits": False,
            "tracking_status": "error",
            "upstream_ref": None,
            "uncommitted_paths": [],
            "untracked_paths": [],
            "unpushed_commits": [],
            "unpushed_shas": [],
            "unpushed_base": None,
            "unpushed_has_merges": False,
            "unpushed_paths": [],
            "rename_edges": [],
            "gitlinks": {},
            "tainted_sensitive": set(),
            "has_changes": False,
            "errors": errors,
        }
    uncommitted_paths, untracked_paths, rename_edges = parse_status_paths(status_z.stdout)

    head_res = run_git(repo, ["rev-parse", "--verify", "HEAD"])
    has_commits = head_res.returncode == 0
    head_sha = head_res.stdout.strip() if has_commits else None
    if not has_commits:
        sym_res = run_git(repo, ["symbolic-ref", "-q", "HEAD"])
        if sym_res.returncode != 0:
            err_msg = head_res.stderr.strip() or f"git rev-parse HEAD exited {head_res.returncode}"
            errors.append(f"git rev-parse HEAD failed: {err_msg}")

    branch_res = run_git(repo, ["branch", "--show-current"])
    if branch_res.returncode != 0:
        branch = "(error)"
        errors.append(f"git branch --show-current failed: {branch_res.stderr.strip() or branch_res.returncode}")
    else:
        branch = branch_res.stdout.strip() or "(detached)"

    upstream_ref: str | None = None
    unpushed_commits: list[str] = []
    unpushed_shas: list[str] = []
    unpushed_base: str | None = None
    unpushed_has_merges = False
    unpushed_paths: list[str] = []
    tracking_status = "unknown"

    if not has_commits:
        tracking_status = "no-commits"
    else:
        # Collect unstaged rename edges vs HEAD (without -- *targets) so `mv .env config.txt` propagates taint.
        # -B lets git detect rewrites onto existing tracked files (>= ~400 bytes).
        # Smaller overwrite renames and untracked copies (e.g., `cp .env new.txt`) remain outside git rename detection.
        if uncommitted_paths:
            wt_ns_res = run_git(repo, ["diff", "-B", "-M", "--name-status", "-z", SUBMODULES_VISIBLE, "HEAD"])
            if wt_ns_res.returncode != 0:
                errors.append(f"git diff --name-status HEAD failed: {wt_ns_res.stderr.strip()}")
            else:
                _, wt_edges = parse_name_status_z(wt_ns_res.stdout)
                rename_edges.extend(wt_edges)
        up_res = run_git(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
        if up_res.returncode == 0 and up_res.stdout.strip():
            upstream_ref = up_res.stdout.strip()
            tracking_status = f"tracks:{upstream_ref}"
            log_res = run_git(repo, ["log", "--oneline", f"{upstream_ref}..HEAD"])
            if log_res.returncode != 0:
                errors.append(f"git log {upstream_ref}..HEAD failed: {log_res.stderr.strip()}")
            else:
                unpushed_commits = [ln.rstrip("\r\n") for ln in split_lines_lf_only(log_res.stdout) if ln.strip()]
            if unpushed_commits:
                sha_res = run_git(repo, ["rev-list", "--reverse", f"{upstream_ref}..HEAD"])
                if sha_res.returncode != 0:
                    errors.append(f"git rev-list {upstream_ref}..HEAD failed: {sha_res.stderr.strip()}")
                else:
                    unpushed_shas = [ln.strip() for ln in sha_res.stdout.splitlines() if ln.strip()]
                mb_res = run_git(repo, ["merge-base", upstream_ref, "HEAD"])
                if mb_res.returncode == 0 and mb_res.stdout.strip():
                    unpushed_base = mb_res.stdout.strip()
                elif mb_res.returncode == 1:
                    # Exit 1 = no common ancestor (shallow/unrelated history)
                    unpushed_base = None
                else:
                    errors.append(f"git merge-base {upstream_ref} HEAD failed: {mb_res.stderr.strip() or mb_res.returncode}")
                    unpushed_base = None
        else:
            rem_res = run_git(repo, ["remote"])
            if rem_res.returncode != 0:
                errors.append(f"git remote failed: {rem_res.stderr.strip()}")
                remotes: list[str] = []
            else:
                remotes = [ln.strip() for ln in rem_res.stdout.splitlines() if ln.strip()]
            if not remotes:
                tracking_status = "no-remote"
            else:
                tracking_status = "no-upstream"
                log_res = run_git(repo, ["log", "--oneline", "HEAD", "--not", "--remotes"])
                if log_res.returncode != 0:
                    errors.append(f"git log --not --remotes failed: {log_res.stderr.strip()}")
                else:
                    unpushed_commits = [ln.rstrip("\r\n") for ln in split_lines_lf_only(log_res.stdout) if ln.strip()]
                if unpushed_commits:
                    sha_res = run_git(repo, ["rev-list", "--reverse", "--parents", "HEAD", "--not", "--remotes"])
                    if sha_res.returncode != 0:
                        errors.append(f"git rev-list --not --remotes failed: {sha_res.stderr.strip()}")
                    else:
                        rows = [ln.split() for ln in sha_res.stdout.splitlines() if ln.strip()]
                        unpushed_shas = [r[0] for r in rows]
                        unpushed_has_merges = any(len(r) > 2 for r in rows)
                        if rows and not unpushed_has_merges and len(rows[0]) == 2:
                            first_parent = rows[0][1]
                            anc_res = run_git(repo, ["rev-list", "--max-count=1", first_parent, "--not", "--remotes"])
                            if anc_res.returncode != 0:
                                errors.append(f"git rev-list ancestry check failed: {anc_res.stderr.strip() or anc_res.returncode}")
                            elif not anc_res.stdout.strip():
                                unpushed_base = first_parent

        if unpushed_commits:
            if unpushed_base:
                ns_res = run_git(repo, ["diff", "-B", "-M", "--name-status", "-z", SUBMODULES_VISIBLE, f"{unpushed_base}..HEAD"])
                if ns_res.returncode != 0:
                    errors.append(f"git diff --name-status failed: {ns_res.stderr.strip()}")
                else:
                    unpushed_paths, ns_edges = parse_name_status_z(ns_res.stdout)
                    rename_edges.extend(ns_edges)
            elif unpushed_shas:
                dt_res = run_git(
                    repo,
                    [
                        "diff-tree", "--stdin", "--root", "--cc", "--combined-all-paths", "-B", "-M",
                        "--no-commit-id", "--name-status", "-r", "-z", SUBMODULES_VISIBLE,
                    ],
                    input_text="\n".join(unpushed_shas) + "\n",
                )
                if dt_res.returncode != 0:
                    errors.append(f"git diff-tree failed: {dt_res.stderr.strip()}")
                else:
                    unpushed_paths, dt_edges = parse_name_status_z(dt_res.stdout)
                    rename_edges.extend(dt_edges)

    gitlinks, gl_err = list_gitlinks(repo)
    if gl_err:
        errors.append(gl_err)
    tainted_sensitive = compute_tainted_closure(
        rename_edges,
        set(uncommitted_paths) | set(unpushed_paths),
        set(),
    )
    has_changes = bool(uncommitted_paths or unpushed_commits)
    return {
        "branch": branch,
        "head_sha": head_sha,
        "has_commits": has_commits,
        "tracking_status": tracking_status,
        "upstream_ref": upstream_ref,
        "uncommitted_paths": uncommitted_paths,
        "untracked_paths": untracked_paths,
        "unpushed_commits": unpushed_commits,
        "unpushed_shas": unpushed_shas,
        "unpushed_base": unpushed_base,
        "unpushed_has_merges": unpushed_has_merges,
        "unpushed_paths": unpushed_paths,
        "rename_edges": rename_edges,
        "gitlinks": gitlinks,
        "tainted_sensitive": tainted_sensitive,
        "has_changes": has_changes,
        "errors": errors,
    }


def list_all_repo_files(repo: Path, max_files: int) -> tuple[list[str], bool, str | None]:
    res = run_git(repo, ["ls-files", "-co", "--exclude-standard", "-z"])
    if res.returncode != 0:
        return [], False, res.stderr.strip() or f"git ls-files exited {res.returncode}"
    paths = sorted(set(p for p in res.stdout.split("\0") if p))
    truncated = len(paths) > max_files
    return paths[:max_files], truncated, None


def get_tracked_set(repo: Path) -> tuple[set[str], str | None]:
    res = run_git(repo, ["ls-files", "-z"])
    if res.returncode != 0:
        return set(), res.stderr.strip() or f"git ls-files exited {res.returncode}"
    return set(p for p in res.stdout.split("\0") if p), None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_bom(prefix: bytes) -> tuple[str | None, str | None]:
    """Return (bom_label, decoder_encoding) checked longest-prefix first."""
    if prefix.startswith(b"\x00\x00\xfe\xff"):
        return "UTF-32BE", "utf-32"
    if prefix.startswith(b"\xff\xfe\x00\x00"):
        return "UTF-32LE", "utf-32"
    if prefix.startswith(b"\xef\xbb\xbf"):
        return "UTF-8", "utf-8-sig"
    if prefix.startswith(b"\xfe\xff"):
        return "UTF-16BE", "utf-16"
    if prefix.startswith(b"\xff\xfe"):
        return "UTF-16LE", "utf-16"
    return None, None


def classify_eol(size: int, crlf: int, bare_lf: int, bare_cr: int) -> str:
    if size == 0:
        return "empty"
    if crlf > 0 and bare_lf == 0 and bare_cr == 0:
        return "CRLF"
    if bare_lf > 0 and crlf == 0 and bare_cr == 0:
        return "LF"
    if crlf == 0 and bare_lf == 0 and bare_cr == 0:
        return "single-line"
    return "MIXED"


def analyze_raw_bytes(path: Path, max_bom_text_bytes: int = DEFAULT_MAX_EOL_BOM_TEXT_BYTES) -> dict[str, Any]:
    size = path.stat().st_size
    if size == 0:
        return {
            "kind": "text",
            "size": 0,
            "bom": "0",
            "eol": "empty",
            "crlf": 0,
            "bare_lf": 0,
            "bare_cr": 0,
            "trailing_lf": True,
        }

    with path.open("rb") as fh:
        head = fh.read(8192)
        bom_label, bom_enc = detect_bom(head)
        if bom_label in ("UTF-16LE", "UTF-16BE", "UTF-32LE", "UTF-32BE"):
            if size > max_bom_text_bytes:
                return {"kind": "text-oversized", "size": size, "bom": bom_label}
            rest = fh.read()
            text = (head + rest).decode(bom_enc or "utf-16", errors="replace")
            crlf = text.count("\r\n")
            bare_lf = text.count("\n") - crlf
            bare_cr = text.count("\r") - crlf
            return {
                "kind": "text",
                "size": size,
                "bom": bom_label,
                "eol": classify_eol(len(text), crlf, bare_lf, bare_cr),
                "crlf": crlf,
                "bare_lf": bare_lf,
                "bare_cr": bare_cr,
                "trailing_lf": text == "" or text.endswith("\n"),
            }

        if b"\x00" in head:
            return {"kind": "binary", "size": size, "bom": "0"}

        crlf = 0
        total_lf = 0
        total_cr = 0
        prev_cr = False
        last_byte = b""

        def process_chunk(chunk: bytes) -> None:
            nonlocal crlf, total_lf, total_cr, prev_cr, last_byte
            if not chunk:
                return
            if prev_cr and chunk.startswith(b"\n"):
                crlf += 1
            crlf += chunk.count(b"\r\n")
            total_lf += chunk.count(b"\n")
            total_cr += chunk.count(b"\r")
            prev_cr = chunk.endswith(b"\r")
            last_byte = chunk[-1:]

        process_chunk(head)
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            process_chunk(chunk)

    bare_lf = total_lf - crlf
    bare_cr = total_cr - crlf
    return {
        "kind": "text",
        "size": size,
        "bom": bom_label or "0",
        "eol": classify_eol(size, crlf, bare_lf, bare_cr),
        "crlf": crlf,
        "bare_lf": bare_lf,
        "bare_cr": bare_cr,
        "trailing_lf": last_byte == b"\n",
    }


def write_eol_report(repo: Path, rel_paths: list[str], out_path: Path, tainted: set[str]) -> dict[str, int]:
    repo_resolved = repo.resolve()
    counts = {
        "checked": 0,
        "binary": 0,
        "missing": 0,
        "symlinks": 0,
        "non_files": 0,
        "oversized_bom_text": 0,
        "errors": 0,
        "mixed_eol": 0,
        "missing_trailing_lf": 0,
        "bom": 0,
    }
    lines = ["path\tkind\teol\tbom\ttrailing_lf\tcrlf\tbare_lf\tbare_cr\tsize"]
    for rel in rel_paths:
        disp = escape_tsv(rel)
        if is_sensitive_path(rel, tainted):
            lines.append(f"{disp}\tsensitive-skipped\t-\t-\t-\t-\t-\t-\t-")
            continue
        full = repo_resolved / rel
        is_safe, kind = is_safe_repo_file(repo_resolved, full)
        if not is_safe:
            if kind == "symlink":
                counts["symlinks"] += 1
            elif kind == "missing":
                counts["missing"] += 1
            elif kind == "non-file":
                counts["non_files"] += 1
            else:
                counts["errors"] += 1
            lines.append(f"{disp}\t{kind}\t-\t-\t-\t-\t-\t-\t-")
            continue
        try:
            info = analyze_raw_bytes(full)
        except OSError as exc:
            counts["errors"] += 1
            lines.append(f"{disp}\terror({exc.errno})\t-\t-\t-\t-\t-\t-\t-")
            continue
        counts["checked"] += 1
        if info["bom"] != "0":
            counts["bom"] += 1
        if info["kind"] == "binary":
            counts["binary"] += 1
            lines.append(f"{disp}\tbinary\t-\t-\t-\t-\t-\t-\t{info['size']}")
            continue
        if info["kind"] == "text-oversized":
            counts["oversized_bom_text"] += 1
            lines.append(f"{disp}\ttext-oversized\t-\t{info['bom']}\t-\t-\t-\t-\t{info['size']}")
            continue
        if info["eol"] == "MIXED":
            counts["mixed_eol"] += 1
        if not info["trailing_lf"]:
            counts["missing_trailing_lf"] += 1
        lines.append(
            f"{disp}\ttext\t{info['eol']}\t{info['bom']}\t{int(info['trailing_lf'])}\t"
            f"{info['crlf']}\t{info['bare_lf']}\t{info['bare_cr']}\t{info['size']}"
        )
    write_utf8_lf(out_path, "\n".join(lines) + "\n")
    return counts


def save_blob_and_hashes(
    repo: Path,
    rel_paths: list[str],
    blobs_dir: Path,
    max_blob_bytes: int,
    save_blobs_for: set[str],
    tainted: set[str],
    gitlinks: dict[str, str],
) -> dict[str, dict[str, Any]]:
    repo_resolved = repo.resolve()
    state: dict[str, dict[str, Any]] = {}
    blobs_dir.mkdir(parents=True, exist_ok=True)
    for rel in rel_paths:
        if is_sensitive_path(rel, tainted):
            state[rel] = {"status": "sensitive-skipped"}
            continue
        full = repo_resolved / rel
        try:
            sig = path_state(repo_resolved, rel)
            if rel in gitlinks:
                sig["index_commit"] = gitlinks[rel]
            if sig["status"] != "present":
                state[rel] = sig
                continue
            size = full.stat().st_size
            with full.open("rb") as fh:
                head = fh.read(8192)
            bom_label, _ = detect_bom(head)
            is_binary = bom_label not in ("UTF-16LE", "UTF-16BE", "UTF-32LE", "UTF-32BE") and (b"\x00" in head)
            entry: dict[str, Any] = {
                **sig,
                "size": size,
                "is_binary": is_binary,
                "bom": bom_label,
                "blob": None,
                "blob_skip_reason": None,
            }
            if rel not in save_blobs_for:
                entry["blob_skip_reason"] = "clean-tracked"
            elif is_binary:
                entry["blob_skip_reason"] = "binary"
            elif size > max_blob_bytes:
                entry["blob_skip_reason"] = "oversized"
            else:
                raw = full.read_bytes()
                blob_name = f"{hashlib.sha256(rel.encode('utf-8')).hexdigest()}.blob"
                (blobs_dir / blob_name).write_bytes(raw)
                entry["blob"] = blob_name
            state[rel] = entry
        except OSError as exc:
            state[rel] = {"status": f"error:{exc.errno}"}
    return state


def decode_text_bytes(raw: bytes) -> str:
    bom_label, bom_enc = detect_bom(raw[:8])
    if bom_label and bom_enc:
        return raw.decode(bom_enc, errors="replace")
    return raw.decode("utf-8", errors="replace")


def split_lines_lf_only(text: str) -> list[str]:
    """Split only on LF so bare CR or Unicode line separators don't fake missing EOF newlines."""
    if not text:
        return []
    parts = text.split("\n")
    last_idx = len(parts) - 1
    out = [part + "\n" for part in parts[:last_idx]]
    if parts[last_idx]:
        out.append(parts[last_idx])
    return out


def format_unified_diff(old_lines: list[str], new_lines: list[str], from_file: str, to_file: str) -> str:
    diff_lines = list(difflib.unified_diff(old_lines, new_lines, fromfile=from_file, tofile=to_file))
    out: list[str] = []
    for ln in diff_lines:
        out.append(ln)
        if not ln.endswith("\n"):
            out.append("\n\\ No newline at end of file\n")
    return "".join(out)


def load_git_show_lines(
    repo: Path,
    rev: str | None,
    rel: str,
    max_bytes: int,
    tainted: set[str],
    rev_valid: bool | None = None,
) -> tuple[list[str] | None, str]:
    if not rev or is_sensitive_path(rel, tainted):
        return None, "unavailable"
    if rev_valid is False:
        return None, "bad-rev"
    res = run_git_bytes(repo, ["show", f"{rev}:{rel}"])
    if res.returncode != 0:
        return None, "missing"
    raw = res.stdout
    if len(raw) > max_bytes:
        return None, "oversized"
    bom_label, _ = detect_bom(raw[:8])
    if bom_label not in ("UTF-16LE", "UTF-16BE", "UTF-32LE", "UTF-32BE") and (b"\x00" in raw[:8192]):
        return None, "binary"
    return split_lines_lf_only(decode_text_bytes(raw)), "ok"


def section_is_sensitive(header_lines: list[str], tainted: set[str]) -> tuple[bool, str]:
    """Inspect all header lines of a git diff section (handles spaces, renames, copies, C-quoting)."""
    candidate_paths: list[str] = []
    for raw_line in header_lines:
        line = raw_line.rstrip("\r\n")
        mc = COMBINED_HEADER_RE.match(line)
        if mc:
            candidate_paths.append(unquote_git_path(mc.group(1)))
            continue
        for pfx in PATH_HEADER_PREFIXES:
            if line.startswith(pfx):
                val = line[len(pfx):]
                if pfx in ("--- ", "+++ "):
                    # Strip optional timestamp after tab in unified diff headers
                    val = val.split("\t", 1)[0]
                p = unquote_git_path(val)
                if p != "/dev/null":
                    candidate_paths.append(strip_ab_prefix(p) if pfx in ("--- ", "+++ ") else p)
                break
        if line.startswith(DIFF_GIT_PREFIX):
            rest = line[len(DIFF_GIT_PREFIX):]
            if '"' not in rest:
                parts = rest.split(" ")
                if len(parts) == 2:
                    candidate_paths.extend([strip_ab_prefix(parts[0]), strip_ab_prefix(parts[1])])
                elif rest.startswith("a/") and " b/" in rest:
                    # Symmetric unquoted path containing spaces (e.g. "a/my .env b/my .env")
                    mid = (len(rest) - 1) // 2
                    if rest[mid:mid + 1] == " ":
                        left = rest[:mid]
                        right = rest[mid + 1:]
                        lp = strip_ab_prefix(left)
                        rp = strip_ab_prefix(right)
                        if lp == rp:
                            candidate_paths.append(lp)
            else:
                # Extract quoted tokens and remove only the single adjacent delimiter space so trailing spaces stay intact
                spans = list(re.finditer(r'"(?:\\.|[^"\\])*"', rest))
                candidate_paths.extend(strip_ab_prefix(unquote_git_path(m.group(0))) for m in spans)
                if len(spans) == 1:
                    m0 = spans[0]
                    if m0.start() == 0:
                        unq = rest[m0.end():]
                        if unq.startswith(" "):
                            unq = unq[1:]
                        if unq:
                            candidate_paths.append(strip_ab_prefix(unq))
                    else:
                        unq = rest[:m0.start()]
                        if unq.endswith(" "):
                            unq = unq[:-1]
                        if unq:
                            candidate_paths.append(strip_ab_prefix(unq))

    for cp in candidate_paths:
        if is_sensitive_path(cp, tainted):
            return True, cp
    return False, (candidate_paths[-1] if candidate_paths else "unknown")


def redact_sensitive_diff_sections(diff_text: str, tainted: set[str]) -> str:
    """Buffer each diff section header block and drop entire section if any path is sensitive."""
    if not diff_text:
        return ""
    out: list[str] = []
    header_buf: list[str] | None = None
    skipping = False

    def flush_header() -> None:
        nonlocal header_buf, skipping
        if header_buf is None:
            return
        sens, display = section_is_sensitive(header_buf, tainted)
        if sens:
            out.append(f"=== {display} (SENSITIVE FILE - DIFF OMITTED) ===\n")
            skipping = True
        else:
            out.extend(header_buf)
            skipping = False
        header_buf = None

    for line in split_lines_lf_only(diff_text):
        stripped = line.rstrip("\r\n")
        if COMMIT_SHA_RE.match(stripped):
            # Flush any open section header and reset skipping before emitting next commit SHA from diff-tree --stdin
            flush_header()
            skipping = False
            out.append(line)
            continue
        if stripped.startswith(DIFF_GIT_PREFIX) or COMBINED_HEADER_RE.match(stripped):
            flush_header()
            header_buf = [line]
            skipping = False
            continue

        if header_buf is not None:
            if stripped.startswith(("@@", "Binary files ", "GIT binary patch")):
                flush_header()
                if not skipping:
                    out.append(line)
            else:
                header_buf.append(line)
            continue

        if not skipping:
            out.append(line)

    flush_header()
    return "".join(out)


def escape_posix_ere(text: str) -> str:
    """Escape POSIX ERE metacharacters for literal matching under `git log -E`."""
    return re.sub(r"([.\\^$*+?()\[\]{}|])", r"\\\1", text)


def validate_git_ref_arg(label: str, val: str) -> str | None:
    """Reject empty, NUL-containing, whitespace-containing, or flag-like git refs."""
    if not val or not val.strip():
        return f"{label} must not be empty"
    if "\x00" in val or any(ch.isspace() for ch in val):
        return f"{label} contains invalid whitespace or NUL byte: {val!r}"
    if val.startswith("-"):
        return f"{label} must not start with '-': {val!r}"
    return None


def normalize_time_expr(val: str) -> str:
    """Normalize shorthand durations like '24h', '7d', '2w' into git approxidate strings."""
    s = val.strip()
    m = re.match(r"^(\d+)\s*([smhdwSMHDW])\Z", s)
    if not m:
        return s
    num = m.group(1)
    unit_map = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
    return f"{num} {unit_map[m.group(2).lower()]} ago"


def validate_text_filter_arg(label: str, val: str) -> str | None:
    if not val or not val.strip():
        return f"{label} must not be empty"
    if "\x00" in val:
        return f"{label} must not contain NUL bytes: {val!r}"
    return None


def strip_dot_slash(path: str) -> str:
    """Drop leading './' segments only; str.lstrip('./') would also eat the dot of '.github' or '.env'."""
    while path.startswith("./"):
        path = path[2:]
    return path


def target_matches_path(rel_path: str, targets: list[str]) -> bool:
    """Check whether a repo-relative POSIX path matches any normalized --target entry."""
    if not targets:
        return True
    norm = strip_dot_slash(rel_path.replace("\\", "/"))
    for t in targets:
        if t == ".":
            return True
        if norm == t or norm.startswith(t + "/"):
            return True
        if any(ch in t for ch in "*?["):
            from fnmatch import fnmatch
            if fnmatch(norm, t):
                return True
    return False


def normalize_target_arg(val: str) -> tuple[str | None, str | None]:
    """Validate and normalize a relative repo target path/pathspec."""
    if not val or not val.strip():
        return None, "--target must not be empty"
    if "\x00" in val:
        return None, f"--target contains NUL byte: {val!r}"
    norm = strip_dot_slash(val.strip().replace("\\", "/")).rstrip("/")
    if not norm:
        norm = "."
    if norm.startswith(("-", ":")):
        return None, f"--target must not start with '-' or ':': {val!r}"
    if os.path.isabs(norm) or re.match(r"^[A-Za-z]:", norm):
        return None, f"--target must be relative to the repository root: {val!r}"
    parts = [p for p in norm.split("/") if p]
    if ".." in parts:
        return None, f"--target must not contain '..' traversal: {val!r}"
    return norm, None


def detect_default_base_ref(repo: Path, target_branch: str) -> str | None:
    """Auto-detect the repo's default base branch distinct from target_branch."""
    norm_target = re.sub(r"^(?:refs/heads/|refs/remotes/[^/]+/|origin/)", "", target_branch)
    sym = run_git(repo, ["symbolic-ref", "-q", "refs/remotes/origin/HEAD"])
    if sym.returncode == 0 and sym.stdout.strip():
        ref = sym.stdout.strip()
        short_ref = ref[len("refs/remotes/"):] if ref.startswith("refs/remotes/") else ref
        norm_sym = re.sub(r"^(?:refs/heads/|refs/remotes/[^/]+/|origin/)", "", short_ref)
        if norm_sym == norm_target or short_ref == target_branch:
            # Target branch IS the repository's default branch; do not fall back to develop/master
            return None
        chk = run_git(repo, ["rev-parse", "--verify", f"{short_ref}^{{commit}}"])
        if chk.returncode == 0 and chk.stdout.strip():
            return short_ref
    candidates = ["main", "master", "origin/main", "origin/master", "develop", "origin/develop"]
    seen: set[str] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        norm_cand = re.sub(r"^(?:refs/heads/|refs/remotes/[^/]+/|origin/)", "", cand)
        if norm_cand == norm_target or cand == target_branch:
            continue
        chk = run_git(repo, ["rev-parse", "--verify", f"{cand}^{{commit}}"])
        if chk.returncode == 0 and chk.stdout.strip():
            return cand
    return None


def resolve_local_branch(repo: Path, ref: str) -> str | None:
    """Return the local branch name a ref (including HEAD) stands for, or None for SHAs, tags and remotes."""
    res = run_git(repo, ["rev-parse", "--symbolic-full-name", ref])
    full = res.stdout.strip() if res.returncode == 0 else ""
    return full[len("refs/heads/"):] if full.startswith("refs/heads/") else None


def same_commit_branch_warning(repo: Path, git_state: dict[str, Any], ref: str) -> str | None:
    """Warn when ref is a different local branch that merely points at the checked-out commit."""
    local = resolve_local_branch(repo, ref)
    if local is None or local == git_state["branch"]:
        return None
    return (
        f"{ref!r} points at the checked-out commit, but the active branch is {git_state['branch']!r}; "
        "working-tree fixes would land there, not on the requested branch"
    )


def resolve_scoped_selection(
    repo: Path,
    git_state: dict[str, Any],
    scope_cfg: dict[str, Any],
    explicit_repo: bool,
) -> dict[str, Any]:
    """Resolve flexible scoped review targets, commits, branches, authors, time windows, and tickets."""
    errors: list[str] = []
    warnings: list[str] = []
    rename_edges: list[tuple[str, str]] = []

    targets: list[str] = list(scope_cfg.get("targets", []))
    branch: str | None = scope_cfg.get("branch")
    base: str | None = scope_cfg.get("base")
    commit_range: str | None = scope_cfg.get("commit_range")
    commits: list[str] = list(scope_cfg.get("commits", []))
    author: str | None = scope_cfg.get("author")
    since: str | None = scope_cfg.get("since")
    until: str | None = scope_cfg.get("until")
    last_commits: int | None = scope_cfg.get("last_commits")
    tickets: list[str] = list(scope_cfg.get("tickets", []))
    greps: list[str] = list(scope_cfg.get("greps", []))
    include_wt: bool = bool(scope_cfg.get("include_working_tree", False))

    has_commit_selectors = any([
        branch,
        commit_range,
        commits,
        author,
        since,
        until,
        last_commits is not None,
        tickets,
        greps,
    ])
    has_log_filters = any([author, since, until, last_commits is not None, tickets, greps])

    matched_shas: list[str] = []
    matched_commits: list[str] = []
    cumulative_base: str | None = None
    cumulative_tip: str | None = None
    resolved_base_ref: str | None = base
    checked_out_branch_matches: bool | None = None
    scoped_commit_paths: list[str] = []
    scoped_target_paths: list[str] = []
    scoped_wt_paths: list[str] = []
    scoped_wt_untracked: list[str] = []
    ref_missing_in_repo = False

    # 1. Resolve commit-based selection if any commit/branch/log selector is active
    if has_commit_selectors:
        if not git_state["has_commits"]:
            warnings.append("Repository has no commits yet; commit-based scope matched 0 commits")
        elif commits:
            resolved_shas: list[str] = []
            seen_shas: set[str] = set()
            for cref in commits:
                chk = run_git(repo, ["rev-parse", "--verify", f"{cref}^{{commit}}"])
                if chk.returncode != 0 or not chk.stdout.strip():
                    if explicit_repo:
                        errors.append(f"Commit ref not found in {repo}: {cref}")
                    else:
                        ref_missing_in_repo = True
                        warnings.append(f"Commit ref {cref!r} not found in auto-discovered repo {repo}; skipping")
                        break
                else:
                    sha = chk.stdout.strip()
                    if sha not in seen_shas:
                        seen_shas.add(sha)
                        resolved_shas.append(sha)
            if not errors and not ref_missing_in_repo and resolved_shas:
                if has_log_filters:
                    cmd = ["rev-list", "--no-walk=sorted", "--reverse", "-E", "-i"]
                    if author:
                        cmd.append(f"--author={author}")
                    if since:
                        cmd.append(f"--since={since}")
                    if until:
                        cmd.append(f"--until={until}")
                    grep_count = len(tickets) + len(greps)
                    if grep_count > 1:
                        cmd.append("--all-match")
                    for t in tickets:
                        cmd.append(f"--grep={escape_posix_ere(t)}")
                    for g in greps:
                        cmd.append(f"--grep={g}")
                    if last_commits is not None:
                        cmd.append(f"--max-count={last_commits}")
                    cmd.extend(resolved_shas)
                    rl = run_git(repo, cmd)
                    if rl.returncode != 0:
                        errors.append(f"git rev-list (scoped commits) failed: {rl.stderr.strip()}")
                    else:
                        matched_shas = [ln.strip() for ln in rl.stdout.splitlines() if ln.strip()]
                else:
                    matched_shas = resolved_shas
                # --no-walk ignores pathspecs in git rev-list; filter explicit commits by diff-tree when --target is set
                if not errors and matched_shas and targets:
                    filtered_shas: list[str] = []
                    for sha in matched_shas:
                        p_res = run_git(repo, ["diff-tree", "--root", "-m", "--first-parent", "--no-commit-id", "--name-only", "-r", "-z", SUBMODULES_VISIBLE, sha])
                        if p_res.returncode == 0:
                            cpaths = [p for p in p_res.stdout.split("\0") if p]
                            if any(target_matches_path(p, targets) for p in cpaths):
                                filtered_shas.append(sha)
                    matched_shas = filtered_shas
        else:
            rev_args: list[str] = []
            range_left: str | None = None
            range_right: str | None = None
            can_use_cumulative = False

            if commit_range:
                if "..." in commit_range:
                    left_raw, right_raw = commit_range.split("...", 1)
                    range_left = left_raw or "HEAD"
                    range_right = right_raw or "HEAD"
                elif ".." in commit_range:
                    left_raw, right_raw = commit_range.split("..", 1)
                    range_left = left_raw or "HEAD"
                    range_right = right_raw or "HEAD"
                else:
                    errors.append(f"--commit-range must contain '..' or '...' (use --commit for a single commit): {commit_range!r}")

                if not errors and range_left and range_right:
                    for side_label, side_ref in (("range start", range_left), ("range end", range_right)):
                        ref_err = validate_git_ref_arg(side_label, side_ref)
                        if ref_err:
                            errors.append(ref_err)
                            break
                        chk = run_git(repo, ["rev-parse", "--verify", f"{side_ref}^{{commit}}"])
                        if chk.returncode != 0 or not chk.stdout.strip():
                            if explicit_repo:
                                errors.append(f"Invalid {side_label} ref {side_ref!r} in {repo}")
                            else:
                                ref_missing_in_repo = True
                                warnings.append(f"Range ref {side_ref!r} not found in auto-discovered repo {repo}; skipping")
                                break
                    if not errors and not ref_missing_in_repo:
                        rev_args = [f"{range_left}..{range_right}"]
                        tip_chk = run_git(repo, ["rev-parse", "--verify", f"{range_right}^{{commit}}"])
                        tip_sha = tip_chk.stdout.strip() if tip_chk.returncode == 0 else ""
                        if tip_sha:
                            checked_out_branch_matches = git_state["head_sha"] == tip_sha
                            if checked_out_branch_matches:
                                twin_warning = same_commit_branch_warning(repo, git_state, range_right)
                                if twin_warning:
                                    warnings.append(twin_warning)
                            else:
                                warnings.append(
                                    f"Range tip {range_right!r} is not currently checked out (active: {git_state['branch']!r}); "
                                    "diff.txt reflects the range commits, while eol_bom_report.txt and on-disk reads reflect the checked-out tree."
                                )
                        if not has_log_filters:
                            mb = run_git(repo, ["merge-base", range_left, range_right])
                            if mb.returncode == 0 and mb.stdout.strip() and tip_sha:
                                # Always use merge-base so diverged A..B matches git rev-list A..B instead of reverting A
                                cumulative_base = mb.stdout.strip()
                                cumulative_tip = tip_sha
                                can_use_cumulative = True
            elif branch:
                b_chk = run_git(repo, ["rev-parse", "--verify", f"{branch}^{{commit}}"])
                if b_chk.returncode != 0 or not b_chk.stdout.strip():
                    if explicit_repo:
                        errors.append(f"Branch/ref not found in {repo}: {branch}")
                    else:
                        ref_missing_in_repo = True
                        warnings.append(f"Branch/ref {branch!r} not found in auto-discovered repo {repo}; skipping")
                else:
                    branch_sha = b_chk.stdout.strip()
                    checked_out_branch_matches = git_state["head_sha"] == branch_sha
                    if checked_out_branch_matches:
                        twin_warning = same_commit_branch_warning(repo, git_state, branch)
                        if twin_warning:
                            warnings.append(twin_warning)
                    else:
                        warnings.append(
                            f"Target branch {branch!r} is not currently checked out (active: {git_state['branch']!r}); "
                            "diff.txt reflects the target branch commits, while eol_bom_report.txt and on-disk reads reflect the checked-out tree."
                        )
                    if base:
                        base_chk = run_git(repo, ["rev-parse", "--verify", f"{base}^{{commit}}"])
                        if base_chk.returncode != 0 or not base_chk.stdout.strip():
                            if explicit_repo:
                                errors.append(f"Base ref not found in {repo}: {base}")
                            else:
                                ref_missing_in_repo = True
                                warnings.append(f"Base ref {base!r} not found in auto-discovered repo {repo}; skipping")
                        else:
                            resolved_base_ref = base
                    else:
                        resolved_base_ref = detect_default_base_ref(repo, resolve_local_branch(repo, branch) or branch)
                        if not resolved_base_ref and not has_log_filters:
                            warnings.append(
                                f"Could not auto-detect a distinct base branch for {branch!r}; "
                                "pass --base or a commit/time filter (falling back to upstream or tip commit)"
                            )
                            up = run_git(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{branch}@{{u}}"])
                            if up.returncode == 0 and up.stdout.strip():
                                resolved_base_ref = up.stdout.strip()
                    if not errors and not ref_missing_in_repo:
                        if resolved_base_ref:
                            rev_args = [f"{resolved_base_ref}..{branch}"]
                            if not has_log_filters:
                                mb = run_git(repo, ["merge-base", resolved_base_ref, branch])
                                if mb.returncode == 0 and mb.stdout.strip():
                                    cumulative_base = mb.stdout.strip()
                                    cumulative_tip = branch_sha
                                    can_use_cumulative = True
                        else:
                            rev_args = [branch]
                            if not has_log_filters and last_commits is None:
                                last_commits = 1
            else:
                rev_args = ["HEAD"]

            if not errors and not ref_missing_in_repo and rev_args:
                cmd = ["rev-list", "--reverse", "-E", "-i"]
                if author:
                    cmd.append(f"--author={author}")
                if since:
                    cmd.append(f"--since={since}")
                if until:
                    cmd.append(f"--until={until}")
                grep_count = len(tickets) + len(greps)
                if grep_count > 1:
                    cmd.append("--all-match")
                for t in tickets:
                    cmd.append(f"--grep={escape_posix_ere(t)}")
                for g in greps:
                    cmd.append(f"--grep={g}")
                if last_commits is not None:
                    cmd.append(f"--max-count={last_commits}")
                cmd.extend(rev_args)
                if targets:
                    cmd.extend(["--", *targets])
                rl = run_git(repo, cmd)
                if rl.returncode != 0:
                    errors.append(f"git rev-list (scoped) failed: {rl.stderr.strip()}")
                else:
                    matched_shas = [ln.strip() for ln in rl.stdout.splitlines() if ln.strip()]
                    if not matched_shas or not can_use_cumulative:
                        cumulative_base = None
                        cumulative_tip = None

        if not errors and not ref_missing_in_repo and matched_shas:
            fmt_res = run_git(
                repo,
                ["log", "--stdin", "--no-walk=unsorted", "--date=short", "--format=%h %ad %an %s"],
                input_text="\n".join(matched_shas) + "\n",
            )
            if fmt_res.returncode != 0:
                errors.append(f"git log (scoped summary) failed: {fmt_res.stderr.strip()}")
            else:
                matched_commits = [ln.rstrip("\r\n") for ln in split_lines_lf_only(fmt_res.stdout) if ln.strip()]

            # Always collect rename/copy edges WITHOUT -- *targets first so sensitive-source renames propagate taint
            if cumulative_base and cumulative_tip:
                ns_res = run_git(repo, ["diff", "-B", "-M", "--name-status", "-z", SUBMODULES_VISIBLE, f"{cumulative_base}..{cumulative_tip}"])
                if ns_res.returncode != 0:
                    errors.append(f"git diff --name-status (scoped) failed: {ns_res.stderr.strip()}")
                else:
                    all_paths, ns_edges = parse_name_status_z(ns_res.stdout)
                    rename_edges.extend(ns_edges)
                    scoped_commit_paths = [p for p in all_paths if target_matches_path(p, targets)]
            else:
                dt_res = run_git(
                    repo,
                    ["diff-tree", "--stdin", "--root", "-m", "--first-parent", "-B", "-M", "--no-commit-id", "--name-status", "-r", "-z", SUBMODULES_VISIBLE],
                    input_text="\n".join(matched_shas) + "\n",
                )
                if dt_res.returncode != 0:
                    errors.append(f"git diff-tree (scoped paths) failed: {dt_res.stderr.strip()}")
                else:
                    all_paths, dt_edges = parse_name_status_z(dt_res.stdout)
                    rename_edges.extend(dt_edges)
                    scoped_commit_paths = [p for p in all_paths if target_matches_path(p, targets)]

    # 2. Target-only file listing (when --target is given without commit selectors)
    if targets and not has_commit_selectors and not errors:
        ls_res = run_git(repo, ["ls-files", "-co", "--exclude-standard", "-z", "--", *targets])
        if ls_res.returncode != 0:
            errors.append(f"git ls-files (scoped targets) failed: {ls_res.stderr.strip()}")
        else:
            scoped_target_paths = sorted(set(p for p in ls_res.stdout.split("\0") if p))

    # 3. Working-tree changes (always included for target-only or when --include-working-tree is set)
    if (include_wt or (targets and not has_commit_selectors)) and not errors and not ref_missing_in_repo:
        st_cmd = list(STATUS_Z_ARGS)
        if targets:
            st_cmd.extend(["--", *targets])
        st_res = run_git(repo, st_cmd, no_optional_locks=True)
        if st_res.returncode != 0:
            errors.append(f"git status (scoped working tree) failed: {st_res.stderr.strip()}")
        else:
            wt_changed, wt_untracked, wt_edges = parse_status_paths(st_res.stdout)
            scoped_wt_paths = wt_changed
            scoped_wt_untracked = wt_untracked
            rename_edges.extend(wt_edges)

    in_scope_files = sorted(set(scoped_commit_paths) | set(scoped_target_paths) | set(scoped_wt_paths))
    has_matches = bool(matched_shas or in_scope_files)

    return {
        "targets": targets,
        "branch": branch,
        "base": resolved_base_ref,
        "commit_range": commit_range,
        "commits": commits,
        "author": author,
        "since": since,
        "until": until,
        "last_commits": last_commits,
        "tickets": tickets,
        "greps": greps,
        "include_working_tree": include_wt or (bool(targets) and not has_commit_selectors),
        "has_commit_selectors": has_commit_selectors,
        "checked_out_branch_matches": checked_out_branch_matches,
        "matched_shas": matched_shas,
        "matched_commits": matched_commits,
        "cumulative_base": cumulative_base,
        "cumulative_tip": cumulative_tip,
        "scoped_commit_paths": scoped_commit_paths,
        "scoped_target_paths": scoped_target_paths,
        "scoped_wt_paths": scoped_wt_paths,
        "scoped_wt_untracked": scoped_wt_untracked,
        "in_scope_files": in_scope_files,
        "rename_edges": rename_edges,
        "has_matches": has_matches,
        "ref_missing_in_repo": ref_missing_in_repo,
        "warnings": warnings,
        "errors": errors,
    }


def build_scoped_diff(
    repo: Path,
    git_state: dict[str, Any],
    scoped: dict[str, Any],
    max_diff_bytes: int,
    sensitive_paths: list[str],
    tainted: set[str],
) -> tuple[str, bool, list[str]]:
    errors: list[str] = []
    body_sections: list[str] = []
    targets: list[str] = scoped["targets"]

    body_sections.append("=== SCOPED REVIEW SPECIFICATION ===")
    for key in ("branch", "base", "commit_range", "author", "since", "until", "last_commits"):
        val = scoped.get(key)
        if val is not None:
            body_sections.append(f"{key}: {val}")
    for key in ("commits", "tickets", "greps", "targets"):
        vals = scoped.get(key)
        if vals:
            body_sections.append(f"{key}: {', '.join(vals)}")
    body_sections.append(f"include_working_tree: {scoped['include_working_tree']}")
    if scoped["checked_out_branch_matches"] is not None:
        body_sections.append(f"checked_out_branch_matches: {scoped['checked_out_branch_matches']}")
    body_sections.append("")

    if sensitive_paths:
        body_sections.append("=== SENSITIVE FILES REDACTED FROM DIFF ===")
        body_sections.extend(f"{p} (SENSITIVE FILE - DIFF OMITTED)" for p in sorted(set(sensitive_paths)))
        body_sections.append("")

    if scoped["matched_commits"]:
        body_sections.append(f"=== MATCHED COMMITS ({len(scoped['matched_commits'])}) ===")
        body_sections.extend(scoped["matched_commits"])
        body_sections.append("")
        if scoped["cumulative_base"] and scoped["cumulative_tip"]:
            stat_cmd = ["diff", "--stat", "-M", *DIFF_SAFE_FLAGS, f"{scoped['cumulative_base']}..{scoped['cumulative_tip']}"]
            diff_cmd = ["diff", "-M", *DIFF_SAFE_FLAGS, f"{scoped['cumulative_base']}..{scoped['cumulative_tip']}"]
            if targets:
                stat_cmd.extend(["--", *targets])
                diff_cmd.extend(["--", *targets])
            stat_res = run_git(repo, stat_cmd)
            if stat_res.returncode != 0:
                errors.append(f"git diff --stat (scoped) failed: {stat_res.stderr.strip()}")
            elif stat_res.stdout.strip():
                body_sections.append(stat_res.stdout.rstrip())
            diff_res = run_git(repo, diff_cmd)
            if diff_res.returncode != 0:
                errors.append(f"git diff (scoped) failed: {diff_res.stderr.strip()}")
            elif diff_res.stdout:
                body_sections.append(redact_sensitive_diff_sections(diff_res.stdout, tainted))
        elif scoped["matched_shas"]:
            dt_cmd = ["diff-tree", "--stdin", "--root", "-m", "--first-parent", "-M", "-p", *DIFF_SAFE_FLAGS]
            if targets:
                dt_cmd.extend(["--", *targets])
            dt_res = run_git(repo, dt_cmd, input_text="\n".join(scoped["matched_shas"]) + "\n")
            if dt_res.returncode != 0:
                errors.append(f"git diff-tree (scoped) failed: {dt_res.stderr.strip()}")
            elif dt_res.stdout:
                body_sections.append(redact_sensitive_diff_sections(dt_res.stdout, tainted))

    # Emit working-tree diff BEFORE large target file listings so max_diff_bytes never truncates actual diffs
    if scoped["include_working_tree"] and scoped["scoped_wt_paths"]:
        if git_state["has_commits"]:
            wt_cmd = ["diff", "-M", *DIFF_SAFE_FLAGS, "HEAD"]
            if targets:
                wt_cmd.extend(["--", *targets])
            wt_diff = run_git(repo, wt_cmd)
            if wt_diff.returncode != 0:
                errors.append(f"git diff HEAD (scoped working tree) failed: {wt_diff.stderr.strip()}")
            elif wt_diff.stdout:
                body_sections.append("=== SCOPED WORKING-TREE DIFF (vs HEAD) ===")
                body_sections.append(redact_sensitive_diff_sections(wt_diff.stdout, tainted))
        else:
            st_cmd = ["diff", "--cached", "-M", *DIFF_SAFE_FLAGS]
            us_cmd = ["diff", "-M", *DIFF_SAFE_FLAGS]
            if targets:
                st_cmd.extend(["--", *targets])
                us_cmd.extend(["--", *targets])
            staged = run_git(repo, st_cmd)
            unstaged = run_git(repo, us_cmd)
            if staged.returncode != 0:
                errors.append(f"git diff --cached (scoped) failed: {staged.stderr.strip()}")
            elif staged.stdout:
                body_sections.append("=== SCOPED STAGED DIFF (unborn HEAD) ===")
                body_sections.append(redact_sensitive_diff_sections(staged.stdout, tainted))
            if unstaged.returncode != 0:
                errors.append(f"git diff (scoped unstaged) failed: {unstaged.stderr.strip()}")
            elif unstaged.stdout:
                body_sections.append("=== SCOPED UNSTAGED DIFF (unborn HEAD) ===")
                body_sections.append(redact_sensitive_diff_sections(unstaged.stdout, tainted))

    if scoped["scoped_wt_untracked"]:
        body_sections.append("=== SCOPED UNTRACKED FILES ===")
        for rel in scoped["scoped_wt_untracked"]:
            if is_sensitive_path(rel, tainted):
                body_sections.append(f"{rel} (SENSITIVE FILE - DO NOT DUMP)")
            else:
                body_sections.append(rel)
        body_sections.append("")

    if scoped["scoped_target_paths"]:
        body_sections.append(f"=== SCOPED TARGET FILES ON DISK ({len(scoped['scoped_target_paths'])}) ===")
        body_sections.append("Inspect file_list.txt and read non-sensitive target files directly on disk.")
        for rel in scoped["scoped_target_paths"]:
            if is_sensitive_path(rel, tainted):
                body_sections.append(f"{rel} (SENSITIVE FILE - DO NOT DUMP)")
            else:
                body_sections.append(rel)
        body_sections.append("")

    text = "\n".join(body_sections) + ("\n" if body_sections else "")
    encoded = text.encode("utf-8")
    if len(encoded) > max_diff_bytes:
        text = encoded[:max_diff_bytes].decode("utf-8", errors="ignore") + f"\n... [DIFF TRUNCATED at {max_diff_bytes} bytes] ...\n"
        return text, True, errors
    return text, False, errors


def build_full_changes_diff(
    repo: Path,
    git_state: dict[str, Any],
    max_diff_bytes: int,
    sensitive_paths: list[str],
    tainted: set[str],
) -> tuple[str, bool, list[str]]:
    errors: list[str] = []
    body_sections: list[str] = []

    if sensitive_paths:
        body_sections.append("=== SENSITIVE FILES REDACTED FROM DIFF ===")
        body_sections.extend(f"{p} (SENSITIVE FILE - DIFF OMITTED)" for p in sorted(set(sensitive_paths)))
        body_sections.append("")

    if git_state["untracked_paths"]:
        body_sections.append("=== UNTRACKED FILES (expanded with -uall) ===")
        for rel in git_state["untracked_paths"]:
            if is_sensitive_path(rel, tainted):
                body_sections.append(f"{rel} (SENSITIVE FILE - DO NOT DUMP)")
            else:
                body_sections.append(rel)
        body_sections.append("")

    if git_state["unpushed_commits"]:
        body_sections.append("=== UNPUSHED COMMITS ===")
        body_sections.extend(git_state["unpushed_commits"])
        body_sections.append("")
        if git_state["unpushed_base"]:
            stat_res = run_git(repo, ["diff", "--stat", "-M", *DIFF_SAFE_FLAGS, f"{git_state['unpushed_base']}..HEAD"])
            if stat_res.returncode != 0:
                errors.append(f"git diff --stat (unpushed) failed: {stat_res.stderr.strip()}")
            elif stat_res.stdout.strip():
                body_sections.append(stat_res.stdout.rstrip())
            diff_res = run_git(repo, ["diff", "-M", *DIFF_SAFE_FLAGS, f"{git_state['unpushed_base']}..HEAD"])
            if diff_res.returncode != 0:
                errors.append(f"git diff (unpushed) failed: {diff_res.stderr.strip()}")
            elif diff_res.stdout:
                body_sections.append(redact_sensitive_diff_sections(diff_res.stdout, tainted))
        elif git_state["unpushed_shas"]:
            dt_res = run_git(
                repo,
                ["diff-tree", "--stdin", "--root", "--cc", "-M", "-p", *DIFF_SAFE_FLAGS],
                input_text="\n".join(git_state["unpushed_shas"]) + "\n",
            )
            if dt_res.returncode != 0:
                errors.append(f"git diff-tree (unpushed) failed: {dt_res.stderr.strip()}")
            elif dt_res.stdout:
                body_sections.append(redact_sensitive_diff_sections(dt_res.stdout, tainted))

    if git_state["has_commits"]:
        wt_diff = run_git(repo, ["diff", "-M", *DIFF_SAFE_FLAGS, "HEAD"])
        if wt_diff.returncode != 0:
            errors.append(f"git diff HEAD failed: {wt_diff.stderr.strip()}")
        elif wt_diff.stdout:
            body_sections.append("=== UNCOMMITTED DIFF (vs HEAD) ===")
            body_sections.append(redact_sensitive_diff_sections(wt_diff.stdout, tainted))
    else:
        staged = run_git(repo, ["diff", "--cached", "-M", *DIFF_SAFE_FLAGS])
        unstaged = run_git(repo, ["diff", "-M", *DIFF_SAFE_FLAGS])
        if staged.returncode != 0:
            errors.append(f"git diff --cached failed: {staged.stderr.strip()}")
        elif staged.stdout:
            body_sections.append("=== STAGED DIFF (unborn HEAD) ===")
            body_sections.append(redact_sensitive_diff_sections(staged.stdout, tainted))
        if unstaged.returncode != 0:
            errors.append(f"git diff (unstaged) failed: {unstaged.stderr.strip()}")
        elif unstaged.stdout:
            body_sections.append("=== UNSTAGED DIFF (unborn HEAD) ===")
            body_sections.append(redact_sensitive_diff_sections(unstaged.stdout, tainted))

    text = "\n".join(body_sections) + ("\n" if body_sections else "")
    encoded = text.encode("utf-8")
    if len(encoded) > max_diff_bytes:
        text = encoded[:max_diff_bytes].decode("utf-8", errors="ignore") + f"\n... [DIFF TRUNCATED at {max_diff_bytes} bytes] ...\n"
        return text, True, errors
    return text, False, errors


def git_mode_executable(repo: Path, rev: str | None, rel: str) -> bool | None:
    """Return whether rel is executable in commit rev, or None when it is not a regular file there."""
    if not rev:
        return None
    res = run_git(repo, ["--literal-pathspecs", "ls-tree", "-z", rev, "--", rel])
    mode = res.stdout.split(" ", 1)[0] if res.returncode == 0 else ""
    return {"100644": False, "100755": True}.get(mode)


def describe_link(state: dict[str, Any] | None) -> str:
    target = state.get("link_target") if state else None
    if not isinstance(target, str):
        return str(state.get("status")) if state else "None"
    # Non-UTF-8 targets hold lone surrogates that cannot be written to delta.diff as-is
    return f"symlink to '{escape_tsv(target.encode('utf-8', errors='replace').decode('utf-8'))}'"


def describe_git_repo(state: dict[str, Any] | None) -> str:
    if not state or state.get("status") != "git-repo":
        return str(state.get("status")) if state else "None"
    digest = state.get("dirty_digest")
    dirty = f"dirty:{digest[:12]}" if digest else "clean"
    index = f", recorded {str(state['index_commit'])[:12]}" if state.get("index_commit") else ""
    return f"commit {str(state.get('commit'))[:12]} {dirty}{index}"


def build_delta_diff(
    repo: Path,
    prev_state: dict[str, dict[str, Any]],
    prev_blobs_dir: Path,
    prev_head_sha: str | None,
    curr_state: dict[str, dict[str, Any]],
    max_diff_bytes: int,
    max_blob_bytes: int,
    tainted: set[str],
    list_truncated: bool,
    prev_rev_valid: bool | None = None,
    prev_snapshot_root: Path | None = None,
) -> tuple[list[str], str, bool]:
    repo_resolved = repo.resolve()
    blobs_dir_safe = False
    blobs_dir_resolved = prev_blobs_dir
    try:
        prev_parent = prev_blobs_dir.parent
        if is_symlink_or_junction(prev_blobs_dir) or is_symlink_or_junction(prev_parent):
            blobs_dir_safe = False
        elif prev_blobs_dir.is_dir() and prev_parent.is_dir():
            cand_blobs = prev_blobs_dir.resolve()
            parent_res = prev_parent.resolve()
            anchor = prev_snapshot_root.resolve() if prev_snapshot_root else parent_res
            if is_path_within(parent_res, anchor) and is_path_within(cand_blobs, parent_res):
                blobs_dir_resolved = cand_blobs
                blobs_dir_safe = True
    except (OSError, ValueError, RuntimeError):
        blobs_dir_safe = False
    if prev_rev_valid is None and isinstance(prev_head_sha, str) and prev_head_sha:
        if not COMMIT_SHA_RE.match(prev_head_sha):
            prev_rev_valid = False
        else:
            chk = run_git(repo, ["cat-file", "-e", f"{prev_head_sha}^{{commit}}"])
            prev_rev_valid = chk.returncode == 0
    all_paths = sorted(set(prev_state) | set(curr_state))
    delta_files: list[str] = []
    chunks: list[str] = []
    total_bytes = 0
    truncated = False

    def append_chunk(text: str) -> None:
        nonlocal total_bytes, truncated
        encoded_len = len(text.encode("utf-8"))
        if truncated:
            return
        if total_bytes + encoded_len > max_diff_bytes:
            truncated = True
            chunks.append(f"\n... [DELTA DIFF TRUNCATED at {max_diff_bytes} bytes; see delta_files in repo_manifest.json] ...\n")
            return
        chunks.append(text)
        total_bytes += encoded_len

    for rel in all_paths:
        prev = prev_state.get(rel)
        curr = curr_state.get(rel)

        # Avoid fake deletions when full-repo listing was truncated by max_repo_files
        if list_truncated and curr is None and prev is not None:
            safe_now, kind_now = is_safe_repo_file(repo_resolved, repo_resolved / rel)
            if safe_now or kind_now in ("symlink", "non-file", "invalid", "outside-repo"):
                continue

        if not states_differ(prev, curr):
            continue
        delta_files.append(rel)

        if is_sensitive_path(rel, tainted):
            append_chunk(f"=== {rel} (SENSITIVE FILE - CONTENT OMITTED) ===\n")
            continue

        if truncated:
            continue

        prev_status = prev.get("status") if prev else None
        curr_status = curr.get("status") if curr else None

        if prev_status == "sensitive-skipped" or curr_status == "sensitive-skipped":
            append_chunk(f"=== {rel} (SENSITIVE FILE - CONTENT OMITTED) ===\n")
            continue
        if curr_status == "symlink" or prev_status == "symlink":
            append_chunk(f"=== {rel} (symlink state changed: {describe_link(prev)} -> {describe_link(curr)}) ===\n")
            continue
        if curr_status != "present" and ("git-repo" in (curr_status, prev_status) or "index_commit" in (curr or {})):
            append_chunk(
                f"=== {rel} (submodule/nested git repo changed: {describe_git_repo(prev)} -> {describe_git_repo(curr)}; "
                "its internal diff is NOT shown, review it with --repo) ===\n"
            )
            continue
        if (
            curr_status in ("outside-repo", "non-file", "invalid")
            or prev_status in ("outside-repo", "non-file", "invalid", "git-repo")
            or (curr_status and curr_status.startswith("error:"))
            or (prev_status and prev_status.startswith("error:"))
        ):
            append_chunk(f"=== {rel} (unreadable/non-file/outside-repo: {prev_status} -> {curr_status}) ===\n")
            continue
        if curr and curr_status == "present":
            was_exec = prev.get("executable") if prev else (
                git_mode_executable(repo, prev_head_sha, rel) if prev_rev_valid else None
            )
            if was_exec is not None and was_exec != curr.get("executable"):
                modes = ("100755", "100644") if was_exec else ("100644", "100755")
                append_chunk(f"=== {rel} (mode changed: {modes[0]} -> {modes[1]}) ===\n")
            if prev and prev.get("sha256") == curr.get("sha256"):
                continue
        if (prev and prev.get("is_binary")) or (curr and curr.get("is_binary")):
            append_chunk(f"=== {rel} (binary file changed: {prev_status} -> {curr_status}) ===\n")
            continue

        # Load old_lines
        old_lines: list[str] | None = None
        from_file = "/dev/null"
        if prev_status == "present":
            from_file = f"prev/{rel}"
            if prev and prev.get("blob"):
                if not blobs_dir_safe:
                    append_chunk(f"=== {rel} (modified; previous blobs directory missing or unsafe) ===\n")
                    continue
                bp = blobs_dir_resolved / prev["blob"]
                bp_safe, _ = is_safe_repo_file(blobs_dir_resolved, bp)
                if not bp_safe:
                    append_chunk(f"=== {rel} (modified; previous blob missing or unsafe on disk) ===\n")
                    continue
                if bp.stat().st_size > max_blob_bytes:
                    append_chunk(f"=== {rel} (modified; previous blob exceeds max_blob_bytes) ===\n")
                    continue
                old_lines = split_lines_lf_only(decode_text_bytes(bp.read_bytes()))
            elif prev and prev.get("blob_skip_reason") == "clean-tracked":
                loaded, reason = load_git_show_lines(repo, prev_head_sha, rel, max_blob_bytes, tainted, prev_rev_valid)
                if reason == "ok" and loaded is not None:
                    old_lines = loaded
                else:
                    append_chunk(f"=== {rel} (modified; previous content unavailable: {reason}) ===\n")
                    continue
            else:
                reason = prev.get("blob_skip_reason") if prev else "unavailable"
                append_chunk(f"=== {rel} (modified; previous blob unavailable: {reason}) ===\n")
                continue
        elif prev is None:
            loaded, reason = load_git_show_lines(repo, prev_head_sha, rel, max_blob_bytes, tainted, prev_rev_valid)
            if reason == "ok" and loaded is not None:
                old_lines = loaded
                from_file = f"prev_head/{rel}"
            elif reason in ("oversized", "binary", "bad-rev"):
                append_chunk(f"=== {rel} (changed; previous content unavailable: {reason}) ===\n")
                continue
            else:
                old_lines = []
                from_file = "/dev/null"
        else:
            old_lines = []
            from_file = "/dev/null"

        # Load new_lines
        new_lines: list[str] = []
        to_file = "/dev/null"
        if curr_status == "present":
            fp = repo_resolved / rel
            is_safe, _ = is_safe_repo_file(repo_resolved, fp)
            if not is_safe:
                append_chunk(f"=== {rel} (current file unsafe or vanished) ===\n")
                continue
            if curr and curr.get("size", 0) <= max_diff_bytes:
                raw = fp.read_bytes()
                new_lines = split_lines_lf_only(decode_text_bytes(raw))
                to_file = f"curr/{rel}"
            else:
                append_chunk(f"=== {rel} (changed; current file oversized) ===\n")
                continue

        udiff = format_unified_diff(old_lines, new_lines, from_file, to_file)
        if not udiff:
            prev_existed = (prev_status == "present") or (from_file != "/dev/null")
            if prev_existed and curr_status == "present":
                append_chunk(f"=== {rel} (encoding/BOM-only change or unchanged vs prev_head; decoded text identical) ===\n")
            elif curr_status == "present" and not prev_existed:
                append_chunk(f"=== {rel} (empty file added) ===\n")
            elif prev_existed and curr_status != "present":
                append_chunk(f"=== {rel} (empty file deleted) ===\n")
            else:
                append_chunk(f"=== {rel} (status changed: {prev_status} -> {curr_status}) ===\n")
        else:
            append_chunk(udiff)

    return delta_files, "".join(chunks), truncated


VALID_SNAPSHOT_MODES = {"full-changes", "scoped", "full-repo", "delta"}
VALID_BASELINE_MODES = {"full-changes", "scoped", "full-repo"}


def validate_prev_snapshot_schema(loaded: Any) -> tuple[bool, str]:
    if not isinstance(loaded, dict):
        return False, "root must be a JSON object"
    if not isinstance(loaded.get("repo"), str) or not loaded["repo"] or "\x00" in loaded["repo"]:
        return False, "'repo' must be a non-empty string without NUL bytes"
    files = loaded.get("files")
    if not isinstance(files, dict):
        return False, "'files' must be a JSON object"
    out_of_scope = loaded.get("out_of_scope_dirty", {})
    if not isinstance(out_of_scope, dict):
        return False, "'out_of_scope_dirty' must be a JSON object"
    for k, v in [*files.items(), *out_of_scope.items()]:
        if not isinstance(k, str) or not k or "\x00" in k or not isinstance(v, dict):
            return False, f"invalid entry for files[{k!r}]"
        if not isinstance(v.get("status"), str) or not v["status"] or "\x00" in v["status"]:
            return False, f"files[{k!r}].status must be a non-empty string without NUL bytes"
        if v.get("blob") is not None and (not isinstance(v.get("blob"), str) or not v["blob"] or "\x00" in v["blob"]):
            return False, f"files[{k!r}].blob must be a non-empty string without NUL bytes or null"
        if v.get("sha256") is not None and (not isinstance(v.get("sha256"), str) or not v["sha256"] or "\x00" in v["sha256"]):
            return False, f"files[{k!r}].sha256 must be a non-empty string without NUL bytes or null"
        for key in ("link_target", "commit", "dirty_digest", "index_commit"):
            if v.get(key) is not None and not isinstance(v[key], str):
                return False, f"files[{k!r}].{key} must be a string or null"
        for key in ("is_binary", "executable"):
            if v.get(key) is not None and not isinstance(v[key], bool):
                return False, f"files[{k!r}].{key} must be a boolean or null"
        if v.get("blob_skip_reason") is not None and (
            not isinstance(v.get("blob_skip_reason"), str) or not v["blob_skip_reason"] or "\x00" in v["blob_skip_reason"]
        ):
            return False, f"files[{k!r}].blob_skip_reason must be a non-empty string without NUL bytes or null"
    if "tainted_sensitive" in loaded:
        ts = loaded["tainted_sensitive"]
        if not isinstance(ts, list) or not all(isinstance(p, str) and p and "\x00" not in p for p in ts):
            return False, "'tainted_sensitive' must be a list of non-empty strings without NUL bytes"
    if loaded.get("head_sha") is not None and (
        not isinstance(loaded.get("head_sha"), str) or not loaded["head_sha"] or "\x00" in loaded["head_sha"]
    ):
        return False, "'head_sha' must be a non-empty string without NUL bytes or null"
    if "mode" in loaded and (not isinstance(loaded["mode"], str) or loaded["mode"] not in VALID_SNAPSHOT_MODES):
        return False, f"'mode' must be one of {sorted(VALID_SNAPSHOT_MODES)}"
    if "baseline_mode" in loaded:
        if not isinstance(loaded["baseline_mode"], str) or loaded["baseline_mode"] not in VALID_BASELINE_MODES:
            return False, f"'baseline_mode' must be one of {sorted(VALID_BASELINE_MODES)}"
        if loaded.get("mode") in VALID_BASELINE_MODES and loaded["baseline_mode"] != loaded["mode"]:
            return False, "'baseline_mode' must match 'mode' when 'mode' is not 'delta'"
    elif loaded.get("mode") == "delta":
        return False, "'baseline_mode' is required when 'mode' is 'delta'"
    if "scope" in loaded and loaded["scope"] is not None:
        sc = loaded["scope"]
        if not isinstance(sc, dict):
            return False, "'scope' must be a JSON object or null"
        for list_key in ("targets", "commits", "tickets", "greps"):
            if list_key in sc:
                lv = sc[list_key]
                if not isinstance(lv, list) or not all(isinstance(x, str) and "\x00" not in x for x in lv):
                    return False, f"'scope.{list_key}' must be a list of strings without NUL bytes"
        for str_key in ("branch", "base", "commit_range", "author", "since", "until"):
            if str_key in sc and sc[str_key] is not None:
                sv = sc[str_key]
                if not isinstance(sv, str) or "\x00" in sv:
                    return False, f"'scope.{str_key}' must be a string without NUL bytes or null"
    if "baseline_dirty" in loaded and loaded["baseline_dirty"] is not None:
        bd = loaded["baseline_dirty"]
        if not isinstance(bd, list) or not all(isinstance(x, str) and x and "\x00" not in x for x in bd):
            return False, "'baseline_dirty' must be a list of non-empty strings without NUL bytes"
    return True, ""


def remove_stale_path(path: Path) -> str | None:
    """Remove a file, symlink, junction, or directory cleanly; return error string on OSError."""
    try:
        if is_symlink_or_junction(path):
            # Windows junctions and directory symlinks require rmdir() (RemoveDirectoryW); detect via FILE_ATTRIBUTE_DIRECTORY
            if os.name == "nt" and bool(
                getattr(os.lstat(str(path)), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_DIRECTORY", 0x10)
            ):
                path.rmdir()
            else:
                path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    except OSError as exc:
        return f"Failed removing stale artifact {path}: {exc}"
    return None


def clean_repo_out_artifacts(repo_out: Path, names: tuple[str, ...]) -> list[str]:
    errs: list[str] = []
    for name in names:
        err = remove_stale_path(repo_out / name)
        if err:
            errs.append(err)
    return errs


STALE_ALL_ARTIFACTS = (
    "snapshot_state.json",
    "delta.diff",
    "diff.txt",
    "file_list.txt",
    "repo_file_list.txt",
    "eol_bom_report.txt",
    "blobs",
    "status.txt",
    "repo_manifest.json",
)


def process_repo(
    repo: Path,
    repo_id: str,
    git_state: dict[str, Any],
    mode: str,
    out_dir: Path,
    prev_snapshot_dir: Path | None,
    allow_delta_fallback: bool,
    max_blob_bytes: int,
    max_diff_bytes: int,
    max_repo_files: int,
    scoped_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    repo_out = out_dir / repo_id
    repo_out.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = list(git_state.get("warnings", []))
    if scoped_result:
        warnings.extend(scoped_result.get("warnings", []))
    errors: list[str] = list(git_state.get("errors", [])) + (list(scoped_result.get("errors", [])) if scoped_result else [])
    # Always purge ALL prior artifacts once up front so no stale blob, diff, or symlink survives
    purge_errs = clean_repo_out_artifacts(repo_out, STALE_ALL_ARTIFACTS)
    if purge_errs:
        errors.extend(purge_errs)
        return {
            "repo": str(repo),
            "repo_id": repo_id,
            "branch": git_state["branch"],
            "head_sha": git_state["head_sha"],
            "tracking_status": git_state["tracking_status"],
            "has_changes": git_state["has_changes"],
            "mode": mode,
            "baseline_mode": "error",
            "delta_fallback_used": False,
            "in_scope_file_count": 0,
            "file_list_truncated": False,
            "repo_file_list_truncated": False,
            "uncommitted_count": len(git_state["uncommitted_paths"]),
            "untracked_count": len(git_state["untracked_paths"]),
            "unpushed_commit_count": len(git_state["unpushed_commits"]),
            "delta_files": [],
            "delta_truncated": False,
            "diff_truncated": False,
            "sensitive_files_detected": sorted(
                p for p in (set(git_state["uncommitted_paths"]) | set(git_state["unpushed_paths"]))
                if is_sensitive_path(p, set(git_state.get("tainted_sensitive", set())))
            ),
            "eol_summary": {},
            "warnings": warnings,
            "errors": errors,
            "artifacts": {
                "dir": str(repo_out),
                "repo_manifest": None,
                "status": None,
                "file_list": None,
                "repo_file_list": None,
                "eol_bom_report": None,
                "diff": None,
                "delta_diff": None,
                "snapshot_state": None,
            },
        }
    tainted: set[str] = set(git_state.get("tainted_sensitive", set()))
    delta_fallback_used = False
    baseline_mode = mode

    prev_data: dict[str, Any] | None = None
    prev_repo_dir: Path | None = None
    prev_tainted: set[str] = set()
    if mode == "delta":
        if prev_snapshot_dir is None:
            msg = "No --prev-snapshot provided for --mode delta"
            if allow_delta_fallback:
                delta_fallback_used = True
                baseline_mode = "full-changes"
                warnings.append(f"{msg}; falling back to full-changes diff")
                print(f"[WARN] {msg}; falling back to full-changes diff", file=sys.stderr)
            else:
                errors.append(msg)
        else:
            prev_repo_dir = prev_snapshot_dir / repo_id
            prev_state_path = prev_repo_dir / "snapshot_state.json"
            prev_containment_err: str | None = None
            try:
                prev_snap_res = prev_snapshot_dir.resolve()
                if is_symlink_or_junction(prev_repo_dir):
                    prev_containment_err = f"Previous repo snapshot dir {prev_repo_dir} must not be a symlink/junction"
                elif prev_repo_dir.exists():
                    if not prev_repo_dir.is_dir():
                        prev_containment_err = f"Previous repo snapshot path {prev_repo_dir} is not a directory"
                    elif not is_path_within(prev_repo_dir.resolve(), prev_snap_res):
                        prev_containment_err = f"Previous repo snapshot dir {prev_repo_dir} escapes --prev-snapshot"
                    elif is_symlink_or_junction(prev_state_path):
                        prev_containment_err = f"Previous snapshot_state.json {prev_state_path} must not be a symlink/junction"
                    elif prev_state_path.exists():
                        if not prev_state_path.is_file():
                            prev_containment_err = f"Previous snapshot_state.json {prev_state_path} is not a regular file"
                        elif not is_path_within(prev_state_path.resolve(), prev_repo_dir.resolve()):
                            prev_containment_err = f"Previous snapshot_state.json {prev_state_path} escapes {prev_repo_dir}"
            except (OSError, ValueError, RuntimeError) as exc:
                prev_containment_err = f"Cannot validate previous snapshot path {prev_repo_dir}: {exc}"

            if prev_containment_err:
                errors.append(prev_containment_err)
                baseline_mode = "error"
            elif prev_state_path.is_file():
                try:
                    loaded = json.loads(prev_state_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    errors.append(f"Corrupt or unreadable previous snapshot_state.json at {prev_state_path}: {exc}")
                    baseline_mode = "error"
                else:
                    ok_schema, schema_err = validate_prev_snapshot_schema(loaded)
                    if not ok_schema:
                        errors.append(f"Invalid schema in previous snapshot_state.json at {prev_state_path}: {schema_err}")
                        baseline_mode = "error"
                    else:
                        try:
                            loaded_repo_resolved = Path(loaded["repo"]).resolve()
                        except (OSError, ValueError, RuntimeError) as exc:
                            errors.append(f"Invalid repo path in previous snapshot_state.json at {prev_state_path}: {exc}")
                            baseline_mode = "error"
                        else:
                            if loaded_repo_resolved != repo.resolve():
                                errors.append(
                                    f"Previous snapshot repo mismatch at {prev_state_path}: "
                                    f"expected {repo.resolve()}, found {loaded.get('repo')}"
                                )
                                baseline_mode = "error"
                            else:
                                prev_data = loaded
                                baseline_mode = loaded.get("baseline_mode", loaded.get("mode", "full-changes"))
                                if isinstance(loaded.get("tainted_sensitive"), list):
                                    prev_tainted = set(loaded["tainted_sensitive"])
                                for fp, meta in [*loaded["files"].items(), *loaded.get("out_of_scope_dirty", {}).items()]:
                                    if meta.get("status") == "sensitive-skipped":
                                        prev_tainted.add(fp)
            else:
                msg = f"No prior snapshot_state.json found for {repo} at {prev_state_path}"
                if allow_delta_fallback:
                    delta_fallback_used = True
                    baseline_mode = "full-changes"
                    warnings.append(f"{msg}; falling back to full-changes diff")
                    print(f"[WARN] {msg}; falling back to full-changes diff", file=sys.stderr)
                else:
                    errors.append(msg)
                    baseline_mode = "error"

    if mode == "delta" and prev_data is None and not delta_fallback_used:
        curr_dirty = set(git_state["uncommitted_paths"]) | set(git_state["unpushed_paths"])
        detected_sens = sorted(p for p in curr_dirty if is_sensitive_path(p, tainted))
        baseline_mode = "error"
        status_lines = [
            f"repo: {repo}",
            f"repo_id: {repo_id}",
            f"mode: {mode}",
            f"baseline_mode: {baseline_mode}",
            f"branch: {git_state['branch']}",
            f"head_sha: {git_state['head_sha'] or '(none)'}",
            f"tracking_status: {git_state['tracking_status']}",
            f"sensitive_files: {len(detected_sens)}",
            f"warnings: {len(warnings)}",
            f"errors: {len(errors)}",
            "",
            "--- ERRORS ---",
            *errors,
        ]
        if detected_sens:
            status_lines.extend(["", "--- SENSITIVE FILE WARNINGS (prior-round taint unavailable) ---", *detected_sens])
        write_utf8_lf(repo_out / "status.txt", "\n".join(status_lines) + "\n")
        err_entry: dict[str, Any] = {
            "repo": str(repo),
            "repo_id": repo_id,
            "branch": git_state["branch"],
            "head_sha": git_state["head_sha"],
            "tracking_status": git_state["tracking_status"],
            "has_changes": git_state["has_changes"],
            "mode": mode,
            "baseline_mode": baseline_mode,
            "delta_fallback_used": False,
            "in_scope_file_count": 0,
            "file_list_truncated": False,
            "repo_file_list_truncated": False,
            "uncommitted_count": len(git_state["uncommitted_paths"]),
            "untracked_count": len(git_state["untracked_paths"]),
            "unpushed_commit_count": len(git_state["unpushed_commits"]),
            "delta_files": [],
            "delta_truncated": False,
            "diff_truncated": False,
            "sensitive_files_detected": detected_sens,
            "eol_summary": {},
            "warnings": warnings,
            "errors": errors,
            "artifacts": {
                "dir": str(repo_out),
                "repo_manifest": str(repo_out / "repo_manifest.json"),
                "status": str(repo_out / "status.txt"),
                "file_list": None,
                "repo_file_list": None,
                "eol_bom_report": None,
                "diff": None,
                "delta_diff": None,
                "snapshot_state": None,
            },
        }
        write_utf8_lf(repo_out / "repo_manifest.json", json.dumps(err_entry, indent=2) + "\n")
        return err_entry

    dirty_files = sorted(set(git_state["uncommitted_paths"]) | set(git_state["unpushed_paths"]))
    repo_files_all, repo_list_truncated, ls_err = list_all_repo_files(repo, max_repo_files)
    if ls_err:
        errors.append(f"git ls-files failed: {ls_err}")
    write_utf8_lf(repo_out / "repo_file_list.txt", "\n".join(repo_files_all) + ("\n" if repo_files_all else ""))

    list_truncated = False
    baseline_dirty: list[str] | None = None
    # Dirty files outside a scoped review: tracked so a later edit to one of them still reaches the delta
    out_of_scope_paths: set[str] = set()
    prev_out_of_scope: dict[str, dict[str, Any]] = {}
    if mode == "full-repo" or (mode == "delta" and baseline_mode == "full-repo"):
        list_truncated = repo_list_truncated
        in_scope_files = sorted(set(repo_files_all) | set(dirty_files))
    elif mode == "scoped" and scoped_result is not None:
        baseline_dirty = list(dirty_files)
        in_scope_files = list(scoped_result["in_scope_files"])
        out_of_scope_paths = set(dirty_files) - set(in_scope_files)
    elif mode == "delta" and prev_data is not None:
        prev_keys = set(prev_data.get("files", {}).keys())
        if baseline_mode == "scoped" and isinstance(prev_data.get("baseline_dirty"), list):
            # Exclude pre-existing out-of-scope dirty/unpushed files from delta-after-scoped
            baseline_dirty = list(prev_data["baseline_dirty"])
            base_dirty_set = set(baseline_dirty)
            newly_dirty = set(dirty_files) - base_dirty_set
            in_scope_files = sorted(prev_keys | newly_dirty)
            prev_out_of_scope = prev_data.get("out_of_scope_dirty", {})
            out_of_scope_paths = set(prev_out_of_scope) - set(in_scope_files)
            if "out_of_scope_dirty" not in prev_data and base_dirty_set - prev_keys:
                warnings.append(
                    "Previous snapshot has no signatures for out-of-scope dirty files; "
                    "edits made to them since that round cannot be detected"
                )
        else:
            in_scope_files = sorted(set(dirty_files) | prev_keys)
    else:
        in_scope_files = dirty_files

    # Recompute transitive taint closure with previous round's tainted paths + current rename/copy edges
    all_rename_edges = list(git_state.get("rename_edges", []))
    if scoped_result:
        all_rename_edges.extend(scoped_result.get("rename_edges", []))
    tainted = compute_tainted_closure(
        all_rename_edges,
        set(in_scope_files) | out_of_scope_paths,
        tainted | prev_tainted,
    )
    curr_blobs_dir = repo_out / "blobs"
    gitlinks: dict[str, str] = git_state["gitlinks"]
    out_of_scope_state = save_blob_and_hashes(
        repo, sorted(out_of_scope_paths), curr_blobs_dir, max_blob_bytes, out_of_scope_paths, tainted, gitlinks
    )
    # An out-of-scope file edited since the previous round joins the reviewed scope from here on
    edited_since_prev = [p for p in prev_out_of_scope if p in out_of_scope_state and states_differ(prev_out_of_scope[p], out_of_scope_state[p])]
    for p in edited_since_prev:
        del out_of_scope_state[p]
    in_scope_files = sorted(set(in_scope_files) | set(edited_since_prev))
    sensitive_files = sorted(p for p in in_scope_files if is_sensitive_path(p, tainted))
    write_utf8_lf(repo_out / "file_list.txt", "\n".join(in_scope_files) + ("\n" if in_scope_files else ""))

    tracked_set: set[str] = set()
    if mode == "full-repo" or baseline_mode == "full-repo":
        tracked_set, tr_err = get_tracked_set(repo)
        if tr_err:
            errors.append(f"git ls-files (tracked) failed: {tr_err}")

    save_blobs_for = set(dirty_files) | set(edited_since_prev)
    if mode == "scoped":
        save_blobs_for |= set(in_scope_files)
    elif mode == "full-repo" or baseline_mode == "full-repo":
        if not errors:
            save_blobs_for |= (set(in_scope_files) - tracked_set)

    scope_meta: dict[str, Any] | None = None
    if mode == "scoped" and scoped_result is not None:
        scope_meta = {
            "targets": scoped_result["targets"],
            "branch": scoped_result["branch"],
            "base": scoped_result["base"],
            "commit_range": scoped_result["commit_range"],
            "commits": scoped_result["commits"],
            "author": scoped_result["author"],
            "since": scoped_result["since"],
            "until": scoped_result["until"],
            "last_commits": scoped_result["last_commits"],
            "tickets": scoped_result["tickets"],
            "greps": scoped_result["greps"],
            "include_working_tree": scoped_result["include_working_tree"],
            "checked_out_branch_matches": scoped_result["checked_out_branch_matches"],
            "matched_commit_count": len(scoped_result["matched_shas"]),
        }
    elif mode == "delta" and prev_data is not None and isinstance(prev_data.get("scope"), dict):
        scope_meta = prev_data["scope"]

    curr_state = save_blob_and_hashes(repo, in_scope_files, curr_blobs_dir, max_blob_bytes, save_blobs_for, tainted, gitlinks)
    write_utf8_lf(
        repo_out / "snapshot_state.json",
        json.dumps(
            {
                "repo": str(repo),
                "repo_id": repo_id,
                "mode": mode,
                "baseline_mode": baseline_mode,
                "scope": scope_meta,
                "baseline_dirty": baseline_dirty,
                "head_sha": git_state["head_sha"],
                "tainted_sensitive": sorted(tainted),
                "files": curr_state,
                "out_of_scope_dirty": out_of_scope_state,
            },
            indent=2,
        )
        + "\n",
    )

    eol_counts = write_eol_report(repo, in_scope_files, repo_out / "eol_bom_report.txt", tainted)

    diff_truncated = False
    delta_files: list[str] = []
    delta_truncated = False
    diff_path_out: str | None = None
    delta_diff_path_out: str | None = None

    if mode == "full-changes":
        diff_file = repo_out / "diff.txt"
        diff_text, diff_truncated, diff_errs = build_full_changes_diff(repo, git_state, max_diff_bytes, sensitive_files, tainted)
        errors.extend(diff_errs)
        write_utf8_lf(diff_file, diff_text)
        diff_path_out = str(diff_file)
    elif mode == "scoped" and scoped_result is not None:
        diff_file = repo_out / "diff.txt"
        diff_text, diff_truncated, diff_errs = build_scoped_diff(
            repo, git_state, scoped_result, max_diff_bytes, sensitive_files, tainted
        )
        errors.extend(diff_errs)
        write_utf8_lf(diff_file, diff_text)
        diff_path_out = str(diff_file)
    elif mode == "full-repo":
        diff_file = repo_out / "diff.txt"
        diff_text = (
            "Full-repo mode: inspect file_list.txt and eol_bom_report.txt, then read targeted files directly.\n"
            f"Total files listed: {len(in_scope_files)} (repo_list_truncated={list_truncated})\n"
        )
        write_utf8_lf(diff_file, diff_text)
        diff_path_out = str(diff_file)
    if mode == "delta" and prev_data is not None and prev_repo_dir is not None:
        delta_diff_file = repo_out / "delta.diff"
        prev_head_sha = prev_data.get("head_sha")
        prev_rev_valid: bool | None = None
        if isinstance(prev_head_sha, str) and prev_head_sha:
            if not COMMIT_SHA_RE.match(prev_head_sha):
                prev_rev_valid = False
            else:
                chk = run_git(repo, ["cat-file", "-e", f"{prev_head_sha}^{{commit}}"])
                prev_rev_valid = chk.returncode == 0
            if not prev_rev_valid:
                msg = (
                    f"Previous snapshot head_sha {prev_head_sha!r} is not a resolvable commit SHA in {repo}; "
                    "clean-tracked and newly-appeared deltas degraded (bad-rev)"
                )
                warnings.append(msg)
                print(f"[WARN] {msg}", file=sys.stderr)
        delta_files, delta_text, delta_truncated = build_delta_diff(
            repo=repo,
            prev_state={**{p: prev_out_of_scope[p] for p in edited_since_prev}, **prev_data.get("files", {})},
            prev_blobs_dir=prev_repo_dir / "blobs",
            prev_head_sha=prev_head_sha,
            curr_state=curr_state,
            max_diff_bytes=max_diff_bytes,
            max_blob_bytes=max_blob_bytes,
            tainted=tainted,
            list_truncated=list_truncated,
            prev_rev_valid=prev_rev_valid,
            prev_snapshot_root=prev_snapshot_dir,
        )
        write_utf8_lf(delta_diff_file, delta_text)
        delta_diff_path_out = str(delta_diff_file)
    elif mode == "delta" and delta_fallback_used:
        delta_diff_file = repo_out / "delta.diff"
        delta_files = in_scope_files
        delta_text, delta_truncated, diff_errs = build_full_changes_diff(repo, git_state, max_diff_bytes, sensitive_files, tainted)
        errors.extend(diff_errs)
        write_utf8_lf(delta_diff_file, delta_text)
        delta_diff_path_out = str(delta_diff_file)

    st_short = run_git(repo, ["status", "--short", "-uall", SUBMODULES_VISIBLE], no_optional_locks=True)
    if st_short.returncode != 0:
        st_err = f"git status --short failed: {st_short.stderr.strip() or st_short.returncode}"
        errors.append(st_err)
        st_short_text = f"[ERROR] {st_err}"
    else:
        st_short_text = st_short.stdout.rstrip()

    status_lines = [
        f"repo: {repo}",
        f"repo_id: {repo_id}",
        f"mode: {mode}",
        f"baseline_mode: {baseline_mode}",
        f"branch: {git_state['branch']}",
        f"head_sha: {git_state['head_sha'] or '(none)'}",
        f"tracking_status: {git_state['tracking_status']}",
        f"uncommitted_count (includes untracked): {len(git_state['uncommitted_paths'])}",
        f"untracked_count: {len(git_state['untracked_paths'])}",
        f"unpushed_commit_count: {len(git_state['unpushed_commits'])}",
        f"sensitive_files: {len(sensitive_files)}",
        f"warnings: {len(warnings)}",
        f"errors: {len(errors)}",
        "",
        "--- git status --short -uall ---",
        st_short_text,
    ]
    if scope_meta:
        status_lines.extend(["", "--- SCOPE ---", json.dumps(scope_meta, indent=2)])
    if sensitive_files:
        status_lines.extend(["", "--- SENSITIVE FILE WARNINGS ---", *sensitive_files])
    if warnings:
        status_lines.extend(["", "--- WARNINGS ---", *warnings])
    if errors:
        status_lines.extend(["", "--- ERRORS ---", *errors])
    write_utf8_lf(repo_out / "status.txt", "\n".join(status_lines) + "\n")

    entry: dict[str, Any] = {
        "repo": str(repo),
        "repo_id": repo_id,
        "branch": git_state["branch"],
        "head_sha": git_state["head_sha"],
        "tracking_status": git_state["tracking_status"],
        "has_changes": git_state["has_changes"],
        "mode": mode,
        "baseline_mode": baseline_mode,
        "scope": scope_meta,
        "delta_fallback_used": delta_fallback_used,
        "in_scope_file_count": len(in_scope_files),
        "file_list_truncated": list_truncated,
        "repo_file_list_truncated": repo_list_truncated,
        "uncommitted_count": len(git_state["uncommitted_paths"]),
        "untracked_count": len(git_state["untracked_paths"]),
        "unpushed_commit_count": len(git_state["unpushed_commits"]),
        "delta_files": delta_files,
        "delta_truncated": delta_truncated,
        "diff_truncated": diff_truncated,
        "sensitive_files_detected": sensitive_files,
        "eol_summary": eol_counts,
        "warnings": warnings,
        "errors": errors,
        "artifacts": {
            "dir": str(repo_out),
            "repo_manifest": str(repo_out / "repo_manifest.json"),
            "status": str(repo_out / "status.txt"),
            "file_list": str(repo_out / "file_list.txt"),
            "repo_file_list": str(repo_out / "repo_file_list.txt"),
            "eol_bom_report": str(repo_out / "eol_bom_report.txt"),
            "diff": diff_path_out,
            "delta_diff": delta_diff_path_out,
            "snapshot_state": str(repo_out / "snapshot_state.json"),
        },
    }
    write_utf8_lf(repo_out / "repo_manifest.json", json.dumps(entry, indent=2) + "\n")
    return entry


def main() -> int:
    configure_console_encoding()
    parser = argparse.ArgumentParser(description="Prepare read-only snapshots for review-loop.")
    parser.add_argument("--workspace", help="Workspace directory to auto-discover git repositories")
    parser.add_argument("--repo", action="append", default=[], help="Explicit repo path (repeatable; combines with --workspace)")
    parser.add_argument(
        "--mode",
        choices=("full-changes", "scoped", "delta", "full-repo"),
        default=None,
        help="Snapshot mode (auto-selects 'scoped' when scope flags are provided, otherwise 'full-changes')",
    )
    parser.add_argument("--out-dir", required=True, help="Output directory (must be outside target repos)")
    parser.add_argument("--prev-snapshot", help="Previous round snapshot root directory (required for --mode delta)")
    parser.add_argument(
        "--allow-delta-fallback",
        action="store_true",
        help="Allow --mode delta to fall back to full-changes when prior repo snapshot state is absent",
    )
    # Flexible scope selectors (--mode scoped)
    parser.add_argument("--target", action="append", default=[], help="Relative file, directory, or pathspec to review (repeatable)")
    parser.add_argument("--branch", help="Target branch or ref to review")
    parser.add_argument("--base", help="Base ref for --branch comparison (auto-detected if omitted)")
    parser.add_argument("--commit-range", help="Explicit git revision range (e.g., main...feature or HEAD~3..HEAD)")
    parser.add_argument("--commit", action="append", default=[], help="Explicit commit SHA/ref to review (repeatable)")
    parser.add_argument("--author", help="Filter commits by author name or email")
    parser.add_argument("--since", help="Filter commits since time/date expression (e.g., '24 hours ago', '7 days ago', '2026-12-01')")
    parser.add_argument("--until", help="Filter commits until time/date expression")
    parser.add_argument("--last-commits", type=int, help="Limit to the last N matching commits")
    parser.add_argument("--ticket", action="append", default=[], help="Match ticket/issue/PR ID literally in commit messages (repeatable)")
    parser.add_argument("--grep", action="append", default=[], help="Match regex pattern in commit messages (repeatable)")
    parser.add_argument(
        "--include-working-tree",
        action="store_true",
        help="In scoped mode, also include uncommitted/untracked working-tree changes (filtered by --target if set)",
    )
    parser.add_argument("--max-depth", type=int, default=2, help="Subdirectory scan depth for --workspace")
    parser.add_argument("--max-blob-bytes", type=int, default=DEFAULT_MAX_BLOB_BYTES)
    parser.add_argument("--max-diff-bytes", type=int, default=DEFAULT_MAX_DIFF_BYTES)
    parser.add_argument("--max-repo-files", type=int, default=DEFAULT_MAX_REPO_FILES)
    parser.add_argument("--include-clean", action="store_true", help="Include clean/unmatched repos when auto-discovering")
    args = parser.parse_args()

    if not args.workspace and not args.repo:
        parser.error("Provide --workspace and/or at least one --repo")

    has_scope_flags = any([
        bool(args.target),
        args.branch is not None,
        args.base is not None,
        args.commit_range is not None,
        bool(args.commit),
        args.author is not None,
        args.since is not None,
        args.until is not None,
        args.last_commits is not None,
        bool(args.ticket),
        bool(args.grep),
        args.include_working_tree,
    ])
    if args.mode is None:
        args.mode = "scoped" if has_scope_flags else "full-changes"
    elif args.mode != "scoped" and has_scope_flags:
        parser.error(f"Scope filter flags cannot be combined with --mode {args.mode}; use --mode scoped")
    elif args.mode == "scoped" and not has_scope_flags:
        parser.error(
            "--mode scoped requires at least one selector "
            "(--target, --branch, --commit-range, --commit, --author, --since, --until, --last-commits, --ticket, --grep, or --include-working-tree)"
        )

    if args.max_depth < 1:
        parser.error("--max-depth must be >= 1")
    if args.max_blob_bytes < 0:
        parser.error("--max-blob-bytes must be >= 0")
    if args.max_diff_bytes < 0:
        parser.error("--max-diff-bytes must be >= 0")
    if args.max_repo_files < 1:
        parser.error("--max-repo-files must be >= 1")

    scope_cfg: dict[str, Any] | None = None
    if args.mode == "scoped":
        if args.base and not args.branch:
            parser.error("--base requires --branch")
        if args.commit_range and (args.branch or args.commit):
            parser.error("--commit-range cannot be combined with --branch or --commit")
        if args.branch and args.commit:
            parser.error("--branch cannot be combined with --commit")
        if args.last_commits is not None and args.last_commits < 1:
            parser.error("--last-commits must be >= 1")
        for label, val in (("--branch", args.branch), ("--base", args.base), ("--commit-range", args.commit_range)):
            if val is not None:
                err = validate_git_ref_arg(label, val)
                if err:
                    parser.error(err)
        for cref in args.commit:
            err = validate_git_ref_arg("--commit", cref)
            if err:
                parser.error(err)
        for label, val in (("--author", args.author), ("--since", args.since), ("--until", args.until)):
            if val is not None:
                err = validate_text_filter_arg(label, val)
                if err:
                    parser.error(err)
        for tval in args.ticket:
            err = validate_text_filter_arg("--ticket", tval)
            if err:
                parser.error(err)
        for gval in args.grep:
            err = validate_text_filter_arg("--grep", gval)
            if err:
                parser.error(err)
        norm_targets: list[str] = []
        for raw_t in args.target:
            nt, terr = normalize_target_arg(raw_t)
            if terr or nt is None:
                parser.error(terr or f"Invalid --target: {raw_t!r}")
            norm_targets.append(nt)
        scope_cfg = {
            "targets": norm_targets,
            "branch": args.branch,
            "base": args.base,
            "commit_range": args.commit_range,
            "commits": list(args.commit),
            "author": args.author,
            "since": normalize_time_expr(args.since) if args.since else None,
            "until": normalize_time_expr(args.until) if args.until else None,
            "last_commits": args.last_commits,
            "tickets": list(args.ticket),
            "greps": list(args.grep),
            "include_working_tree": bool(args.include_working_tree),
        }

    prev_dir: Path | None = None
    if args.mode == "delta":
        if not args.prev_snapshot:
            if not args.allow_delta_fallback:
                parser.error("--mode delta requires --prev-snapshot (or pass --allow-delta-fallback)")
        else:
            prev_dir = Path(args.prev_snapshot).expanduser().resolve()
            if not prev_dir.is_dir():
                print(f"[ERROR] --prev-snapshot directory does not exist: {prev_dir}", file=sys.stderr)
                return 2

    candidates: list[Path] = []
    seen_candidates: set[Path] = set()

    def add_candidate(p: Path) -> None:
        resolved = p.resolve()
        if resolved not in seen_candidates:
            seen_candidates.add(resolved)
            candidates.append(resolved)

    if args.repo:
        for r in args.repo:
            p = Path(r).expanduser().resolve()
            if not is_git_repo(p):
                print(f"[ERROR] Not a git repository: {p}", file=sys.stderr)
                return 2
            add_candidate(p)

    workspace_warnings: list[str] = []
    if args.workspace:
        ws = Path(args.workspace).expanduser().resolve()
        if not ws.is_dir():
            print(f"[ERROR] --workspace directory does not exist: {ws}", file=sys.stderr)
            return 2
        found_repos, workspace_warnings = discover_repos(ws, max_depth=args.max_depth)
        for found in found_repos:
            add_candidate(found)

    prev_repo_paths: set[Path] = set()
    if args.mode == "delta" and prev_dir and args.workspace:
        prev_manifest = prev_dir / "manifest.json"
        try:
            if is_symlink_or_junction(prev_manifest):
                print(f"[WARN] Previous manifest {prev_manifest} must not be a symlink/junction; skipping", file=sys.stderr)
            elif prev_manifest.is_file() and is_path_within(prev_manifest.resolve(), prev_dir):
                pm = json.loads(prev_manifest.read_text(encoding="utf-8"))
                if not isinstance(pm, dict) or not isinstance(pm.get("repos_included"), list):
                    print(f"[WARN] Invalid schema in previous manifest {prev_manifest}: expected object with list 'repos_included'", file=sys.stderr)
                else:
                    for rec in pm["repos_included"]:
                        if not isinstance(rec, dict):
                            print(f"[WARN] Skipping non-object entry in previous manifest {prev_manifest}", file=sys.stderr)
                            continue
                        rp = rec.get("repo")
                        if not isinstance(rp, str) or not rp or "\x00" in rp:
                            print(f"[WARN] Skipping invalid repo path in previous manifest {prev_manifest}", file=sys.stderr)
                            continue
                        try:
                            p = Path(rp).resolve()
                            if is_git_repo(p):
                                prev_repo_paths.add(p)
                                add_candidate(p)
                        except (OSError, ValueError, RuntimeError) as exc:
                            print(f"[WARN] Skipping unresolvable repo {rp!r} in previous manifest {prev_manifest}: {exc}", file=sys.stderr)
            elif prev_manifest.exists():
                print(f"[WARN] Previous manifest {prev_manifest} is not a regular file inside --prev-snapshot; skipping", file=sys.stderr)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"[WARN] Failed reading previous manifest {prev_manifest}: {exc}", file=sys.stderr)

    out_dir = Path(args.out_dir).expanduser().resolve()
    if prev_dir and (is_path_within(out_dir, prev_dir) or is_path_within(prev_dir, out_dir)):
        print(f"[ERROR] --out-dir ({out_dir}) must not equal or overlap --prev-snapshot ({prev_dir})", file=sys.stderr)
        return 2
    for repo in candidates:
        if is_path_within(out_dir, repo) or is_path_within(repo, out_dir):
            print(f"[ERROR] --out-dir ({out_dir}) must not overlap target repo ({repo})", file=sys.stderr)
            return 2
    # Pre-validate all per-repo output subdirs before touching disk
    for repo in candidates:
        repo_id = make_repo_id(repo)
        repo_out = out_dir / repo_id
        try:
            if is_symlink_or_junction(repo_out):
                print(f"[ERROR] Output subdir {repo_out} must not be a symlink/junction", file=sys.stderr)
                return 2
            if repo_out.exists():
                if not repo_out.is_dir():
                    print(f"[ERROR] Output subdir {repo_out} exists and is not a directory", file=sys.stderr)
                    return 2
                ro_res = repo_out.resolve()
                if prev_dir and (is_path_within(ro_res, prev_dir) or is_path_within(prev_dir, ro_res)):
                    print(f"[ERROR] Output subdir {repo_out} overlaps --prev-snapshot {prev_dir}", file=sys.stderr)
                    return 2
                for other_repo in candidates:
                    if is_path_within(ro_res, other_repo) or is_path_within(other_repo, ro_res):
                        print(f"[ERROR] Output subdir {repo_out} overlaps target repo {other_repo}", file=sys.stderr)
                        return 2
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"[ERROR] Cannot validate output subdir {repo_out}: {exc}", file=sys.stderr)
            return 2
    out_dir.mkdir(parents=True, exist_ok=True)

    explicit_repos = {Path(r).expanduser().resolve() for r in args.repo}
    included: list[dict[str, Any]] = []
    skipped_clean: list[str] = []
    errored_repos: list[dict[str, Any]] = []

    for repo in candidates:
        repo_id = make_repo_id(repo)
        repo_out = out_dir / repo_id
        git_state = detect_git_state(repo)
        if git_state["errors"]:
            if not is_symlink_or_junction(repo_out) and repo_out.is_dir():
                clean_errs = clean_repo_out_artifacts(repo_out, STALE_ALL_ARTIFACTS)
                git_state["errors"].extend(clean_errs)
            err_entry = {"repo": str(repo), "repo_id": repo_id, "errors": git_state["errors"]}
            errored_repos.append(err_entry)
            print(f"[ERROR] Git inspection failed for {repo}: {'; '.join(git_state['errors'])}", file=sys.stderr)
            continue

        git_state["warnings"] = nested_repo_warnings(repo, git_state, args.max_depth, seen_candidates)

        scoped_result: dict[str, Any] | None = None
        if args.mode == "scoped" and scope_cfg is not None:
            scoped_result = resolve_scoped_selection(
                repo=repo,
                git_state=git_state,
                scope_cfg=scope_cfg,
                explicit_repo=(repo in explicit_repos),
            )
            if scoped_result["errors"]:
                if not is_symlink_or_junction(repo_out) and repo_out.is_dir():
                    clean_errs = clean_repo_out_artifacts(repo_out, STALE_ALL_ARTIFACTS)
                    scoped_result["errors"].extend(clean_errs)
                errored_repos.append({"repo": str(repo), "repo_id": repo_id, "errors": scoped_result["errors"]})
                print(f"[ERROR] Scoped selection failed for {repo}: {'; '.join(scoped_result['errors'])}", file=sys.stderr)
                continue

        must_include = (
            args.mode == "full-repo"
            or repo in explicit_repos
            or repo in prev_repo_paths
            or args.include_clean
        )
        has_repo_work = scoped_result["has_matches"] if scoped_result is not None else git_state["has_changes"]
        if not must_include and not has_repo_work:
            if not is_symlink_or_junction(repo_out) and repo_out.is_dir():
                clean_errs = clean_repo_out_artifacts(repo_out, STALE_ALL_ARTIFACTS)
                if clean_errs:
                    errored_repos.append({"repo": str(repo), "repo_id": repo_id, "errors": clean_errs})
                    print(f"[ERROR] Cleanup failed for clean repo {repo}: {'; '.join(clean_errs)}", file=sys.stderr)
                    continue
            skipped_clean.append(str(repo))
            # No repo_manifest.json is written for a skipped repo, so surface its warnings at the top level
            workspace_warnings.extend(f"{repo}: {w}" for w in git_state["warnings"])
            continue

        entry = process_repo(
            repo=repo,
            repo_id=repo_id,
            git_state=git_state,
            mode=args.mode,
            out_dir=out_dir,
            prev_snapshot_dir=prev_dir,
            allow_delta_fallback=args.allow_delta_fallback,
            max_blob_bytes=args.max_blob_bytes,
            max_diff_bytes=args.max_diff_bytes,
            max_repo_files=args.max_repo_files,
            scoped_result=scoped_result,
        )
        included.append(entry)
        if entry["errors"]:
            errored_repos.append({"repo": str(repo), "repo_id": repo_id, "errors": entry["errors"]})

    manifest = {
        "mode": args.mode,
        "scope": scope_cfg,
        "out_dir": str(out_dir),
        "prev_snapshot": str(prev_dir) if prev_dir else None,
        "repos_included": included,
        "repos_skipped_clean": skipped_clean,
        "repos_errored": errored_repos,
        "warnings": workspace_warnings,
    }
    manifest_path = out_dir / "manifest.json"
    rm_err = remove_stale_path(manifest_path)
    if rm_err:
        print(f"[ERROR] {rm_err}", file=sys.stderr)
        return 1
    write_utf8_lf(manifest_path, json.dumps(manifest, indent=2) + "\n")
    for w in workspace_warnings:
        print(f"[WARN] {w}", file=sys.stderr)
    print(
        f"Snapshot ready: {manifest_path} "
        f"({len(included)} included, {len(skipped_clean)} clean skipped, {len(errored_repos)} errored)"
    )
    return 1 if errored_repos else 0


if __name__ == "__main__":
    sys.exit(main())
