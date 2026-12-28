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
import os
import pathlib
import subprocess
import sys
from typing import Any

try:
    from core import orchestrator as _orchestrator
except ImportError:
    import orchestrator as _orchestrator  # type: ignore[no-redef]


def _git(repo: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout.rstrip("\r\n")


def _git_bytes(repo: pathlib.Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return proc.stdout


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _detect_sandbox_env_failure(output_text: str) -> str | None:
    """Detect read-only sandbox temp-dir permission failures without masking real test failures."""
    low = (output_text or "").lower()
    has_perm = any(
        tok in low
        for tok in ("permissionerror", "permission denied", "access is denied", "read-only file system", "winerror 5")
    )
    has_tmp = any(
        tok in low
        for tok in (
            "tempfile",
            "temporarydirectory",
            "mkdtemp",
            "tempdir",
            "appdata\\local\\temp",
            "/tmp/",
            "'/tmp'",
            '"/tmp"',
        )
    )
    if has_perm and has_tmp:
        return (
            "Verifier failure appears caused by a read-only sandbox blocking temporary directory creation. "
            "Re-run diff_guard.py --run-verifier on the host (or pass --verifier-tempdir to a writable scratch path) "
            "while keeping this verdict FAIL until verified."
        )
    return None


def _norm_rel(path_str: str) -> str:
    s = path_str.replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def _parse_porcelain_z(raw: bytes) -> tuple[int, set[str], list[dict[str, str]], dict[str, str]]:
    """Parse `git status --porcelain=v1 -z` safely for spaces, quotes, Unicode, and renames/copies.

    In porcelain v1 `-z`, rename/copy records emit TWO NUL-terminated entries:
    `XY <dest>\\0<orig>\\0`. Both `<orig>` and `<dest>` are included in `changed` so renaming a
    protected path out of its protected location cannot bypass protected-path guards.
    """
    if not raw:
        return 0, set(), [], {}
    tokens = raw.split(b"\x00")
    if tokens and tokens[-1] == b"":
        tokens.pop()

    entries = 0
    changed: set[str] = set()
    renames: list[dict[str, str]] = []
    status_by_path: dict[str, str] = {}

    i = 0
    n = len(tokens)
    while i < n:
        rec = tokens[i].decode("utf-8", errors="replace")
        i += 1
        if len(rec) < 4:
            continue
        entries += 1
        xy = rec[:2]
        path1 = _norm_rel(rec[3:])
        if path1:
            changed.add(path1)
            status_by_path[path1] = xy
        if ("R" in xy or "C" in xy) and i < n:
            orig_path = _norm_rel(tokens[i].decode("utf-8", errors="replace"))
            i += 1
            if orig_path:
                changed.add(orig_path)
                status_by_path.setdefault(orig_path, f"{xy}:orig")
                renames.append({"status": xy.strip(), "from": orig_path, "to": path1})

    return entries, changed, renames, status_by_path


def _parse_ls_files_z(raw: bytes) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for tok in raw.split(b"\x00"):
        if not tok:
            continue
        out.append(_norm_rel(tok.decode("utf-8", errors="replace")))
    return out


def _parse_diff_name_status_z(raw: bytes) -> tuple[set[str], list[dict[str, str]]]:
    """Parse `git diff --name-status -M -z <base>..HEAD` capturing both source and target on renames."""
    if not raw:
        return set(), []
    tokens = raw.split(b"\x00")
    if tokens and tokens[-1] == b"":
        tokens.pop()

    changed: set[str] = set()
    renames: list[dict[str, str]] = []
    i = 0
    n = len(tokens)
    while i < n:
        code = tokens[i].decode("utf-8", errors="replace")
        i += 1
        if not code:
            continue
        if code[0] in ("R", "C"):
            if i + 1 < n:
                old_p = _norm_rel(tokens[i].decode("utf-8", errors="replace"))
                new_p = _norm_rel(tokens[i + 1].decode("utf-8", errors="replace"))
                i += 2
                if old_p:
                    changed.add(old_p)
                if new_p:
                    changed.add(new_p)
                renames.append({"status": code, "from": old_p, "to": new_p})
        else:
            if i < n:
                p = _norm_rel(tokens[i].decode("utf-8", errors="replace"))
                i += 1
                if p:
                    changed.add(p)
    return changed, renames


def _is_under_dir(path: pathlib.Path, parent: pathlib.Path | None) -> bool:
    if parent is None:
        return False
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _build_working_tree_fingerprints(
    repo: pathlib.Path,
    status_by_path: dict[str, str],
    *,
    ignore_dir: pathlib.Path | None = None,
) -> dict[str, tuple[str, int | None, str | None]]:
    """Fingerprint every dirty/untracked path so post-verifier mutations are caught even on already-dirty files."""
    fps: dict[str, tuple[str, int | None, str | None]] = {}
    for rel, xy in sorted(status_by_path.items()):
        fp = (repo / rel).resolve()
        if _is_under_dir(fp, ignore_dir):
            continue
        if fp.exists() and fp.is_file():
            fps[rel] = (xy, fp.stat().st_size, sha256_file(fp))
        else:
            fps[rel] = (xy, None, None)
    return fps


def _parse_required_hashes(
    guards: dict[str, Any],
    cli_required_hashes: list[str] | None = None,
) -> dict[str, str | None]:
    """Normalize `guards.required_hashes` (dict or list) + CLI `--require-hash` entries into `{path: expected_sha_or_None}`."""
    req: dict[str, str | None] = {}
    raw = guards.get("required_hashes")
    if isinstance(raw, dict):
        for k, v in raw.items():
            norm_k = _norm_rel(str(k))
            val = str(v).strip().lower() if v is not None and str(v).strip() else None
            req[norm_k] = val
    elif isinstance(raw, list):
        for item in raw:
            s = str(item).strip()
            if not s:
                continue
            if "=" in s:
                p, h = s.split("=", 1)
                req[_norm_rel(p.strip())] = h.strip().lower() or None
            else:
                req[_norm_rel(s)] = None

    for item in cli_required_hashes or []:
        s = str(item).strip()
        if not s:
            continue
        if "=" in s:
            p, h = s.split("=", 1)
            req[_norm_rel(p.strip())] = h.strip().lower() or None
        else:
            req[_norm_rel(s)] = None
    return req


def _collect_snapshot(
    repo: pathlib.Path,
    *,
    forbidden_globs: list[str],
    protected_globs: list[str],
    base_ref: str,
    watch_paths: list[str],
    required_hashes_map: dict[str, str | None],
    require_watched_present: bool,
    ignore_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    head = _git(repo, "rev-parse", "HEAD")
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")

    wt_entries, wt_changed, wt_renames, status_by_path = _parse_porcelain_z(
        _git_bytes(repo, "status", "--porcelain=v1", "-uall", "-z")
    )
    tracked_files = _parse_ls_files_z(_git_bytes(repo, "ls-files", "-z"))

    changed: set[str] = set()
    for p in wt_changed:
        if _is_under_dir(repo / p, ignore_dir):
            continue
        changed.add(p)
    renames = list(wt_renames)

    if base_ref and base_ref != "HEAD":
        diff_changed, diff_renames = _parse_diff_name_status_z(
            _git_bytes(repo, "diff", "--name-status", "-M", "-z", f"{base_ref}..HEAD")
        )
        changed.update(diff_changed)
        renames.extend(diff_renames)

    norm_forbidden_globs = [g.replace("\\", "/") for g in forbidden_globs]
    norm_protected_globs = [g.replace("\\", "/") for g in protected_globs]

    forbidden_hits: list[str] = []
    for f in tracked_files:
        if any(fnmatch.fnmatch(f, g) for g in norm_forbidden_globs):
            forbidden_hits.append(f)

    protected_hits: list[str] = []
    for f in sorted(changed):
        if any(fnmatch.fnmatch(f, g) for g in norm_protected_globs):
            protected_hits.append(f)

    hashes: dict[str, dict[str, Any]] = {}
    missing_watched: list[str] = []
    seen_watch: set[str] = set()
    for raw_rel in watch_paths:
        rel = _norm_rel(raw_rel)
        if not rel or rel in seen_watch:
            continue
        seen_watch.add(rel)
        fp = (repo / rel).resolve()
        if fp.exists() and fp.is_file():
            hashes[rel] = {"bytes": fp.stat().st_size, "sha256": sha256_file(fp)}
        else:
            hashes[rel] = {"missing": True}
            missing_watched.append(rel)

    required_hash_results: dict[str, dict[str, Any]] = {}
    required_hash_violations: list[dict[str, Any]] = []
    for rel, expected_sha in sorted(required_hashes_map.items()):
        fp = (repo / rel).resolve()
        if not (fp.exists() and fp.is_file()):
            rec = {"status": "missing", "expected_sha256": expected_sha, "actual_sha256": None}
            required_hash_results[rel] = rec
            required_hash_violations.append({"path": rel, **rec})
            hashes.setdefault(rel, {"missing": True})
            continue
        actual_sha = sha256_file(fp)
        sz = fp.stat().st_size
        hashes.setdefault(rel, {"bytes": sz, "sha256": actual_sha})
        if expected_sha and actual_sha.lower() != expected_sha.lower():
            rec = {"status": "mismatch", "expected_sha256": expected_sha, "actual_sha256": actual_sha}
            required_hash_results[rel] = rec
            required_hash_violations.append({"path": rel, **rec})
        else:
            required_hash_results[rel] = {
                "status": "passed",
                "expected_sha256": expected_sha,
                "actual_sha256": actual_sha,
                "bytes": sz,
            }

    if require_watched_present:
        for rel in missing_watched:
            if rel not in required_hashes_map:
                required_hash_violations.append(
                    {"path": rel, "status": "missing_watched", "expected_sha256": None, "actual_sha256": None}
                )

    fingerprints = _build_working_tree_fingerprints(repo, status_by_path, ignore_dir=ignore_dir)

    return {
        "head": head,
        "branch": branch,
        "working_tree_entries": wt_entries,
        "changed": changed,
        "renames": renames,
        "forbidden_hits": forbidden_hits,
        "protected_hits": protected_hits,
        "hashes": hashes,
        "missing_watched": missing_watched,
        "required_hash_results": required_hash_results,
        "required_hash_violations": required_hash_violations,
        "fingerprints": fingerprints,
    }


def _diff_snapshots(pre: dict[str, Any], post: dict[str, Any]) -> list[str]:
    """Return paths mutated (created, edited, renamed, or deleted) while custom verifier ran."""
    mutated: set[str] = set()
    if pre["head"] != post["head"]:
        mutated.add(f"HEAD:{pre['head']}->{post['head']}")
    pre_fp = pre["fingerprints"]
    post_fp = post["fingerprints"]
    for p in set(pre_fp.keys()) | set(post_fp.keys()):
        if pre_fp.get(p) != post_fp.get(p):
            mutated.add(p)
    for p in post["changed"] - pre["changed"]:
        mutated.add(p)
    return sorted(mutated)


def run_diff_guard(
    repo: pathlib.Path,
    *,
    profile: dict[str, Any] | None = None,
    expected_head: str | None = None,
    base_ref: str = "HEAD",
    hash_files: list[str] | None = None,
    required_hashes: list[str] | None = None,
    run_custom_verifier: bool = False,
    require_verifier: bool = False,
    verifier_tempdir: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    prof = profile or {}
    guards = prof.get("guards", {})
    forbidden_globs: list[str] = list(guards.get("forbidden_tracked_globs", []))
    protected_globs: list[str] = list(guards.get("protected_paths", []))
    watch_paths = list(hash_files or []) + list(guards.get("watch_hashes", []))
    required_hashes_map = _parse_required_hashes(guards, required_hashes)
    require_watched_present = bool(guards.get("require_watched_files_present", False))
    require_verifier_eff = bool(require_verifier or guards.get("require_verifier", False))

    tempdir_path = pathlib.Path(verifier_tempdir).resolve() if verifier_tempdir else None

    pre = _collect_snapshot(
        repo,
        forbidden_globs=forbidden_globs,
        protected_globs=protected_globs,
        base_ref=base_ref,
        watch_paths=watch_paths,
        required_hashes_map=required_hashes_map,
        require_watched_present=require_watched_present,
        ignore_dir=tempdir_path,
    )

    custom_result: dict[str, Any] | None = None
    verifier_mutated_files: list[str] = []
    custom_cmd = prof.get("verifier", {}).get("command")
    if run_custom_verifier:
        if custom_cmd:
            run_env = dict(os.environ)
            run_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
            if tempdir_path is not None:
                td = str(tempdir_path)
                run_env["TMP"] = td
                run_env["TEMP"] = td
                run_env["TMPDIR"] = td
            proc = subprocess.run(
                custom_cmd,
                cwd=str(repo),
                shell=isinstance(custom_cmd, str),
                env=run_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            tail = "\n".join(proc.stdout.splitlines()[-40:])
            post = _collect_snapshot(
                repo,
                forbidden_globs=forbidden_globs,
                protected_globs=protected_globs,
                base_ref=base_ref,
                watch_paths=watch_paths,
                required_hashes_map=required_hashes_map,
                require_watched_present=require_watched_present,
                ignore_dir=tempdir_path,
            )
            verifier_mutated_files = _diff_snapshots(pre, post)
            custom_status = "failed" if (proc.returncode != 0 or verifier_mutated_files) else "passed"
            custom_result = {
                "status": custom_status,
                "command": custom_cmd,
                "rc": proc.returncode,
                "output_tail": tail,
                "mutated_files": verifier_mutated_files,
            }
            if proc.returncode != 0:
                env_hint = _detect_sandbox_env_failure(proc.stdout)
                if env_hint:
                    custom_result["sandbox_env_hint"] = env_hint
            snap = post
        else:
            custom_status = "unconfigured"
            custom_result = {
                "status": "unconfigured",
                "command": None,
                "rc": None,
                "output_tail": "",
                "mutated_files": [],
            }
            snap = pre
    else:
        custom_status = "skipped"
        snap = pre

    head_ok = True if not expected_head else (snap["head"].lower() == expected_head.lower())
    forbidden_ok = not snap["forbidden_hits"]
    protected_ok = not snap["protected_hits"]
    required_hashes_ok = not snap["required_hash_violations"]
    verifier_readonly_ok = not verifier_mutated_files
    if custom_status == "passed":
        custom_ok = True
    elif custom_status == "failed":
        custom_ok = False
    elif custom_status == "unconfigured":
        custom_ok = not require_verifier_eff
    else:
        custom_ok = True

    checks = {
        "git_head": ("passed" if head_ok else "failed") if expected_head else "skipped",
        "forbidden_tracked": "passed" if forbidden_ok else "failed",
        "protected_paths": "passed" if protected_ok else "failed",
        "watched_hashes": (
            "skipped"
            if not watch_paths
            else ("incomplete" if snap["missing_watched"] else "passed")
        ),
        "required_hashes": (
            "skipped"
            if not (required_hashes_map or require_watched_present)
            else ("passed" if required_hashes_ok else "failed")
        ),
        "custom_verifier": custom_status,
        "verifier_readonly": (
            "skipped"
            if custom_status in ("skipped", "unconfigured")
            else ("passed" if verifier_readonly_ok else "failed")
        ),
    }

    incomplete_checks = [k for k, v in checks.items() if v in ("incomplete", "unconfigured")]
    passed = head_ok and forbidden_ok and protected_ok and required_hashes_ok and custom_ok and verifier_readonly_ok
    technical_checks_complete = bool(passed and not incomplete_checks and custom_status == "passed")
    if not passed:
        verdict_scope = "failed"
    elif technical_checks_complete:
        verdict_scope = "full"
    elif incomplete_checks:
        verdict_scope = "git_only_incomplete"
    else:
        verdict_scope = "git_only"

    return {
        "verdict": "PASS" if passed else "FAIL",
        "verdict_scope": verdict_scope,
        "technical_checks_complete": technical_checks_complete,
        "checks": checks,
        "incomplete_checks": incomplete_checks,
        "branch": snap["branch"],
        "head": snap["head"],
        "head_matches_expected": head_ok,
        "working_tree_entries": snap["working_tree_entries"],
        "changed_files": sorted(snap["changed"]),
        "renamed_files": snap["renames"],
        "forbidden_tracked_violations": snap["forbidden_hits"],
        "protected_path_violations": snap["protected_hits"],
        "watched_hashes": snap["hashes"],
        "missing_watched_files": snap["missing_watched"],
        "required_hashes": snap["required_hash_results"],
        "required_hash_violations": snap["required_hash_violations"],
        "verifier_mutated_files": verifier_mutated_files,
        "custom_verifier": custom_result,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Universal Pass 2 Git/protected-path/hash verifier.")
    ap.add_argument("--repo", default=".", help="Path to target Git repository")
    ap.add_argument(
        "--profile",
        default=None,
        help=(
            "Optional profile.json path, 'auto' for on-the-fly discovery, or omit to auto-load "
            "$TRIAD_PROFILE, <repo>/.runtime/triad*.profile.json, <repo>/.triad/profile.json, "
            "or ~/.config/triad/default.profile.json"
        ),
    )
    ap.add_argument("--expected-head", default=None, help="Fail if HEAD does not match this SHA")
    ap.add_argument("--base-ref", default="HEAD", help="Optional commit/branch ref for committed diff check")
    ap.add_argument("--hash-files", nargs="*", default=[], help="Extra repo-relative files to SHA-256 hash")
    ap.add_argument(
        "--require-hash",
        action="append",
        default=[],
        help="Required invariant file (`path` to require existence, or `path=sha256` to require exact hash); repeatable",
    )
    ap.add_argument("--run-verifier", action="store_true", help="Also execute profile verifier.command")
    ap.add_argument(
        "--require-verifier",
        action="store_true",
        help="Fail verdict if --run-verifier is requested but no verifier.command is configured",
    )
    ap.add_argument("--verifier-tempdir", default=None, help="Optional writable TMP/TEMP/TMPDIR path for verifier.command")
    args = ap.parse_args(argv)

    repo_path = pathlib.Path(args.repo).resolve()
    prof, _, _ = _orchestrator.resolve_profile(args.profile, repo_path)

    res = run_diff_guard(
        repo_path,
        profile=prof,
        expected_head=args.expected_head,
        base_ref=args.base_ref,
        hash_files=args.hash_files,
        required_hashes=args.require_hash,
        run_custom_verifier=args.run_verifier,
        require_verifier=args.require_verifier,
        verifier_tempdir=args.verifier_tempdir,
    )
    print(json.dumps(res, indent=2))
    return 0 if res["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
