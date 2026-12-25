#!/usr/bin/env python3
"""Transparent, read-only Pass 2 verifier for web frontend directories.

Zero external dependencies (Python 3.10+ stdlib only). Designed so an ephemeral
read-only Reviewer can inspect this short script once, run deterministic static
and optional npm build/test checks, and focus custom audit effort on real code
and contract anomalies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
from typing import Any


SAFE_ENV_FILENAMES = frozenset({".env.example", ".env.sample", ".env.template"})
WATCH_FILES = (
    "package.json",
    "tsconfig.json",
    "vite.config.ts",
    "vite.config.js",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
)


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_env_files(web_dir: pathlib.Path) -> list[str]:
    hits: set[str] = set()
    for pattern in (".env*", "*.env"):
        for p in web_dir.rglob(pattern):
            if not p.is_file():
                continue
            rel = p.relative_to(web_dir)
            if any(part in ("node_modules", ".git", "dist", "build") for part in rel.parts):
                continue
            if p.name in SAFE_ENV_FILENAMES:
                continue
            hits.add(rel.as_posix())
    return sorted(hits)


def _run_npm_script(web_dir: pathlib.Path, script_args: list[str]) -> dict[str, Any]:
    npm_exe = shutil.which("npm")
    if not npm_exe:
        return {"command": ["npm", *script_args], "rc": 127, "output_tail": "npm executable not found on PATH"}
    proc = subprocess.run(
        [npm_exe, *script_args],
        cwd=str(web_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return {
        "command": ["npm", *script_args],
        "rc": proc.returncode,
        "output_tail": "\n".join(proc.stdout.splitlines()[-40:]),
    }


def verify_web_frontend(
    web_dir: pathlib.Path,
    *,
    run_tests: bool = False,
    run_build: bool = False,
    run_lint: bool = False,
    fail_on_env_files: bool = True,
) -> dict[str, Any]:
    web_dir = web_dir.resolve()
    errors: list[str] = []
    warnings: list[str] = []

    if not web_dir.exists() or not web_dir.is_dir():
        return {
            "verdict": "FAIL",
            "web_dir": str(web_dir),
            "errors": [f"Frontend directory does not exist: {web_dir}"],
            "warnings": [],
            "scripts_available": {},
            "env_files_found": [],
            "watched_hashes": {},
            "checks": {},
        }

    pkg_path = web_dir / "package.json"
    pkg_name: str | None = None
    scripts: dict[str, str] = {}
    if not pkg_path.is_file():
        errors.append("Missing package.json in frontend directory")
    else:
        try:
            pkg_data = json.loads(pkg_path.read_text(encoding="utf-8"))
            if not isinstance(pkg_data, dict):
                errors.append("package.json root must be a JSON object")
            else:
                pkg_name = pkg_data.get("name") if isinstance(pkg_data.get("name"), str) else None
                raw_scripts = pkg_data.get("scripts")
                if isinstance(raw_scripts, dict):
                    scripts = {str(k): str(v) for k, v in raw_scripts.items()}
                else:
                    warnings.append("package.json has no scripts map")
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Invalid package.json: {exc}")

    env_files = _find_env_files(web_dir)
    if env_files:
        msg = f"Local env files present in frontend directory: {', '.join(env_files)}"
        if fail_on_env_files:
            errors.append(msg)
        else:
            warnings.append(msg)

    watched_hashes: dict[str, dict[str, Any]] = {}
    for rel in WATCH_FILES:
        fp = web_dir / rel
        if fp.is_file():
            watched_hashes[rel] = {"bytes": fp.stat().st_size, "sha256": _sha256_file(fp)}

    checks: dict[str, dict[str, Any]] = {}
    requested: list[tuple[str, list[str]]] = []
    if run_lint:
        requested.append(("lint", ["run", "lint"]))
    if run_tests:
        requested.append(("test", ["test"]))
    if run_build:
        requested.append(("build", ["run", "build"]))

    for name, cmd_args in requested:
        if name not in scripts:
            errors.append(f"Requested script '{name}' is not defined in package.json")
            checks[name] = {"command": ["npm", *cmd_args], "rc": 2, "output_tail": f"Missing script '{name}'"}
            continue
        res = _run_npm_script(web_dir, cmd_args)
        checks[name] = res
        if res["rc"] != 0:
            errors.append(f"Script '{name}' failed with exit code {res['rc']}")

    return {
        "verdict": "PASS" if not errors else "FAIL",
        "web_dir": str(web_dir),
        "package_name": pkg_name,
        "scripts_available": scripts,
        "env_files_found": env_files,
        "watched_hashes": watched_hashes,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only Pass 2 verifier for web frontend directories.")
    ap.add_argument("--web-dir", default=".", help="Path to the frontend directory containing package.json")
    ap.add_argument("--run-lint", action="store_true", help="Run `npm run lint` inside --web-dir")
    ap.add_argument("--run-tests", action="store_true", help="Run `npm test` inside --web-dir")
    ap.add_argument("--run-build", action="store_true", help="Run `npm run build` inside --web-dir")
    ap.add_argument(
        "--allow-env-files",
        action="store_true",
        help="Warn instead of failing when local .env* or *.env files exist on disk (still keep them untracked in Git)",
    )
    args = ap.parse_args(argv)

    result = verify_web_frontend(
        pathlib.Path(args.web_dir),
        run_tests=args.run_tests,
        run_build=args.run_build,
        run_lint=args.run_lint,
        fail_on_env_files=not args.allow_env_files,
    )
    print(json.dumps(result, indent=2))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
