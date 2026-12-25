#!/usr/bin/env python3
"""Universal, transparent, read-only Pass 2 verifier for any Git repository.

Designed so an ephemeral Reviewer (Codex CLI) can inspect this short script once,
execute it in seconds, and focus custom reasoning on anomalies rather than
re-implementing Git/diff/hash/guard boilerplate from scratch every pass.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import pathlib
import subprocess
import sys
from typing import Any

try:
    from core import auto_profile as _auto_profile
except ImportError:
    import auto_profile as _auto_profile  # type: ignore[no-redef]


def _git(repo: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    return proc.stdout.rstrip("\r\n")


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_diff_guard(
    repo: pathlib.Path,
    *,
    profile: dict[str, Any] | None = None,
    expected_head: str | None = None,
    base_ref: str = "HEAD",
    hash_files: list[str] | None = None,
    run_custom_verifier: bool = False,
) -> dict[str, Any]:
    prof = profile or {}
    guards = prof.get("guards", {})
    forbidden_globs: list[str] = list(guards.get("forbidden_tracked_globs", []))
    protected_globs: list[str] = list(guards.get("protected_paths", []))

    head = _git(repo, "rev-parse", "HEAD")
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    status_lines = [l for l in _git(repo, "status", "--porcelain").splitlines() if l.strip()]
    tracked_files = [l for l in _git(repo, "ls-files").splitlines() if l.strip()]

    # Files changed in working tree or since base_ref
    changed: set[str] = set()
    for l in status_lines:
        path_part = l[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1]
        changed.add(path_part.replace("\\", "/"))
    if base_ref and base_ref != "HEAD":
        diff_names = _git(repo, "diff", "--name-only", f"{base_ref}..HEAD")
        for f in diff_names.splitlines():
            if f.strip():
                changed.add(f.strip().replace("\\", "/"))

    forbidden_hits: list[str] = []
    for f in tracked_files:
        norm = f.replace("\\", "/")
        if any(fnmatch.fnmatch(norm, g) for g in forbidden_globs):
            forbidden_hits.append(norm)

    protected_hits: list[str] = []
    for f in sorted(changed):
        if any(fnmatch.fnmatch(f, g) for g in protected_globs):
            protected_hits.append(f)

    hashes: dict[str, dict[str, Any]] = {}
    for rel in (hash_files or []) + list(guards.get("watch_hashes", [])):
        fp = (repo / rel).resolve()
        if fp.exists() and fp.is_file():
            hashes[rel] = {"bytes": fp.stat().st_size, "sha256": sha256_file(fp)}
        else:
            hashes[rel] = {"missing": True}

    custom_result: dict[str, Any] | None = None
    custom_cmd = prof.get("verifier", {}).get("command")
    if run_custom_verifier and custom_cmd:
        proc = subprocess.run(
            custom_cmd,
            cwd=str(repo),
            shell=isinstance(custom_cmd, str),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        custom_result = {
            "command": custom_cmd,
            "rc": proc.returncode,
            "output_tail": "\n".join(proc.stdout.splitlines()[-40:]),
        }

    head_ok = True if not expected_head else (head.lower() == expected_head.lower())
    custom_ok = True if custom_result is None else (custom_result["rc"] == 0)
    passed = head_ok and not forbidden_hits and not protected_hits and custom_ok

    return {
        "verdict": "PASS" if passed else "FAIL",
        "branch": branch,
        "head": head,
        "head_matches_expected": head_ok,
        "working_tree_entries": len(status_lines),
        "changed_files": sorted(changed),
        "forbidden_tracked_violations": forbidden_hits,
        "protected_path_violations": protected_hits,
        "watched_hashes": hashes,
        "custom_verifier": custom_result,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Universal Pass 2 Git/protected-path/hash verifier.")
    ap.add_argument("--repo", default=".", help="Path to target Git repository")
    ap.add_argument("--profile", default=None, help="Optional profile.json path, 'auto' for on-the-fly discovery, or omit to auto-load <repo>/.triad/profile.json")
    ap.add_argument("--expected-head", default=None, help="Fail if HEAD does not match this SHA")
    ap.add_argument("--base-ref", default="HEAD", help="Optional commit/branch ref for committed diff check")
    ap.add_argument("--hash-files", nargs="*", default=[], help="Extra repo-relative files to SHA-256 hash")
    ap.add_argument("--run-verifier", action="store_true", help="Also execute profile verifier.command")
    args = ap.parse_args(argv)

    repo_path = pathlib.Path(args.repo).resolve()
    if args.profile and args.profile.strip().lower() == "auto":
        prof = _auto_profile.discover_profile(repo_path)
    elif args.profile:
        prof = json.loads(pathlib.Path(args.profile).read_text(encoding="utf-8"))
    elif (repo_path / ".triad" / "profile.json").is_file():
        prof = json.loads((repo_path / ".triad" / "profile.json").read_text(encoding="utf-8"))
    else:
        prof = {}

    res = run_diff_guard(
        repo_path,
        profile=prof,
        expected_head=args.expected_head,
        base_ref=args.base_ref,
        hash_files=args.hash_files,
        run_custom_verifier=args.run_verifier,
    )
    print(json.dumps(res, indent=2))
    return 0 if res["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
