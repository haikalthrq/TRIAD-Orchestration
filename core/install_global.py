#!/usr/bin/env python3
"""Cross-platform global installer and diagnostics for TRIAD-Orchestration.

Installs physical (non-symlink) copies of the `triad-orchestrator` skill into standard
agent harness directories, creates a `triad` CLI shim (`triad` / `triad.cmd`), and
optionally initializes `~/.config/triad/default.profile.json` without overwriting any
existing user profile.

Zero external dependencies (Python 3.10+ standard library only).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import stat
import subprocess
import sys
from typing import Any

try:
    from core import capabilities as _capabilities
except ImportError:
    import capabilities as _capabilities  # type: ignore[no-redef]

TRIAD_ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL_SOURCE_DIR = TRIAD_ROOT / "skills" / "triad-orchestrator"

SKILL_TARGETS: dict[str, str] = {
    "agents": ".agents/skills/triad-orchestrator",
    "gemini": ".gemini/config/skills/triad-orchestrator",
    "claude": ".claude/skills/triad-orchestrator",
    "codex": ".codex/skills/triad-orchestrator",
}

RULE_TARGETS: dict[str, tuple[str, str]] = {
    "agents": (".agents/AGENTS.md", "#"),
    "gemini": (".gemini/GEMINI.md", "#"),
    "claude": (".claude/CLAUDE.md", "##"),
    "codex": (".codex/AGENTS.md", "#"),
}

RULE_HEADING = "TRIAD orchestration"
RULE_BODY = (
    "For multi-file, architectural, or non-trivial engineering work (or when explicitly requested), "
    "use the `triad-orchestrator` skill (`~/.agents/skills/triad-orchestrator/SKILL.md`) and the "
    "global `triad` CLI to coordinate a single-writer Builder CLI (`triad builder`), an isolated "
    "read-only cross-family Reviewer CLI (`triad reviewer`), and an optional read-only Investigator "
    "CLI (`triad investigator`) for deep (>2-step) discovery, log triage, or codebase investigation. "
    "Skip TRIAD for pure Q&A or when already running inside a TRIAD Builder/Reviewer/Investigator "
    "session; inside any TRIAD workflow, keep the Orchestrator non-mutating and route even "
    "zero-taste/mechanical project edits through Builder at mandatory `--effort low` "
    "(any model/engine). Prefer a repo-local profile (`.runtime/triad*.profile.json` or "
    "`.triad/profile.json`) when present; otherwise fall back to "
    "`~/.config/triad/default.profile.json` or `triad init` / `--profile auto`."
)


def default_global_profile_dict() -> dict[str, Any]:
    """Return a clean, model-agnostic global default profile safe for any Git repository."""
    default_models = _capabilities.build_default_engine_models()
    reviewer_effort_ranges = _capabilities.build_default_reviewer_engine_effort_ranges()
    return {
        "name": "global-default-triad",
        "description": (
            "Generic global default TRIAD-Orchestration profile for any repository. "
            "Override per project via .runtime/triad*.profile.json or .triad/profile.json."
        ),
        "builder": {
            "engine": "claude",
            "default_model": default_models["claude"],
            "mcp_config": None,
            "strict_mcp": True,
            "no_chrome": True,
            "disable_slash_commands": True,
            "allowed_tools": ["Read", "Write", "Edit", "Glob", "Grep", "Bash"],
            "disallowed_tools": [
                "Bash(git commit*)",
                "Bash(git push*)",
                "Bash(git checkout*)",
                "Bash(git switch*)",
                "Bash(git add*)",
                "Bash(git stash*)",
                "Bash(git reset*)",
                "Bash(gh *)",
                "Bash(sudo *)",
                "WebFetch",
                "WebSearch",
                "NotebookEdit",
            ],
        },
        "reviewer": {
            "engine": "codex",
            "default_model": default_models["codex"],
            "effort_ranges": {"codex": list(reviewer_effort_ranges["codex"])},
            "max_passes": 2,
            "max_ledger_tokens": 250000,
            "max_images": 6,
        },
        "investigator": {
            "engine": "codex",
            "default_model": default_models["codex"],
            "models": {
                "codex": default_models["codex"],
                "claude": default_models["claude"],
                "agy": default_models["agy"],
                "omp": default_models["omp"],
            },
            "effort_range": ["low", "high"],
            "effort_ranges": {"codex": ["low", "high"]},
            "guidance_mode": "directed",
            "ephemeral": True,
            "no_shell": False,
            "omp_allow_bash": False,
        },
        "effort_signals": {
            "low": [
                r"\bcopy\b",
                r"\btypo\b",
                r"\bcss\b",
                r"\bdocs?\b",
                r"\btooltip\b",
                r"\bicon\b",
                r"\bbadge\b",
                r"\bwording\b",
                r"\bi18n\b",
                r"\bdelta review\b",
                r"\bmicro[- ]?fix\b",
            ],
            "medium": [
                r"\brefactor\b",
                r"\bmulti[- ]file\b",
                r"\bregression\b",
                r"\bresponsive\b",
                r"\ba11y\b",
                r"\baccessibility\b",
                r"\bapi\b",
                r"\bstate management\b",
                r"\bstreaming\b",
                r"\bvalidation\b",
                r"\btest suite\b",
            ],
            "high": [
                r"\barchitectural overhaul\b",
                r"\barchitecture overhaul\b",
                r"\bdatabase migration\b",
                r"\bschema migration\b",
                r"\bauth(?:entication|orization)? overhaul\b",
                r"\bsecurity boundary\b",
                r"\bconcurrency\b",
                r"\bfull[- ]app redesign\b",
                r"\bp0[- ]blocker\b",
            ],
        },
        "guards": {
            "forbidden_tracked_globs": [
                "*.env",
                ".env",
                "*/.env",
                ".env.local",
                "*/.env.local",
                ".env.production",
                "*/.env.production",
                ".env.production.local",
                "*/.env.production.local",
                ".env.development.local",
                "*/.env.development.local",
                ".env.staging",
                "*/.env.staging",
                "*.key",
                "*.pem",
                ".runtime/*",
                "dist/*",
                "*/dist/*",
                "build/*",
                "*/build/*",
                "node_modules/*",
                "*/node_modules/*",
            ],
            "protected_paths": [],
            "watch_hashes": ["AGENTS.md", "CLAUDE.md", "package.json", "pyproject.toml"],
        },
    }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_link_or_reparse(path: pathlib.Path) -> bool:
    """Return True if path is a symlink or Windows NTFS junction/reparse point."""
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        return bool(attrs & reparse_flag)
    except OSError:
        return False


def _assert_physical_path(path: pathlib.Path, home: pathlib.Path) -> None:
    """Reject writing through symlinks/junctions anywhere from `home` down to `path`."""
    home_res = home.resolve()
    cur = path
    checked: list[pathlib.Path] = []
    while True:
        checked.append(cur)
        if cur == home or cur.parent == cur:
            break
        try:
            if cur.exists() and cur.resolve() == home_res:
                break
        except OSError:
            pass
        cur = cur.parent
    for candidate in reversed(checked):
        if _is_link_or_reparse(candidate):
            raise ValueError(f"Refusing to write through symlink/junction: {candidate}")


def _copy_skill_physical(
    src_dir: pathlib.Path,
    dst_dir: pathlib.Path,
    *,
    home: pathlib.Path,
    dry_run: bool,
) -> dict[str, Any]:
    """Copy a skill directory physically (never symlinks/junctions) and verify hashes."""
    if not (src_dir / "SKILL.md").is_file():
        raise FileNotFoundError(f"Missing skill source: {src_dir / 'SKILL.md'}")
    _assert_physical_path(dst_dir, home)

    files = sorted(p for p in src_dir.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    copied: list[dict[str, Any]] = []
    for src_file in files:
        rel = src_file.relative_to(src_dir)
        dst_file = dst_dir / rel
        _assert_physical_path(dst_file, home)
        src_bytes = src_file.read_bytes()
        src_hash = _sha256_bytes(src_bytes)
        unchanged = dst_file.is_file() and _sha256_bytes(dst_file.read_bytes()) == src_hash
        if not dry_run and not unchanged:
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            dst_file.write_bytes(src_bytes)
        copied.append(
            {
                "file": rel.as_posix(),
                "sha256": src_hash,
                "status": "unchanged" if unchanged else ("would-copy" if dry_run else "copied"),
            }
        )
    return {
        "destination": str(dst_dir),
        "physical": True,
        "files": copied,
    }


def merge_triad_rule(existing_text: str, *, level: str = "#") -> tuple[str, bool]:
    """Idempotently append the concise TRIAD orchestration rule preserving line endings."""
    if re.search(rf"(?im)^#{{1,6}}\s+{re.escape(RULE_HEADING)}\s*$", existing_text):
        return existing_text, False
    eol = "\r\n" if "\r\n" in existing_text else "\n"
    section = f"{level} {RULE_HEADING}{eol}{eol}{RULE_BODY}{eol}"
    if not existing_text:
        return section, True
    sep = "" if existing_text.endswith(eol + eol) else (eol if existing_text.endswith(eol) else eol + eol)
    return existing_text + sep + section, True


def _posix_shim_source(triad_root: pathlib.Path, python_exe: str) -> str:
    root_str = str(triad_root.resolve())
    return (
        "#!/usr/bin/env python3\n"
        '"""Global TRIAD-Orchestration CLI shim generated by core/install_global.py."""\n'
        "import os\n"
        "import pathlib\n"
        "import subprocess\n"
        "import sys\n\n"
        f'DEFAULT_ROOT = pathlib.Path({root_str!r})\n'
        'TRIAD_ROOT = pathlib.Path(os.environ.get("TRIAD_HOME") or DEFAULT_ROOT)\n'
        'ORCHESTRATOR = TRIAD_ROOT / "core" / "orchestrator.py"\n'
        f'PYTHON_EXE = os.environ.get("TRIAD_PYTHON") or {python_exe!r} or sys.executable\n'
        "raise SystemExit(subprocess.call([PYTHON_EXE, str(ORCHESTRATOR), *sys.argv[1:]]))\n"
    )


def _windows_cmd_shim_source(triad_root: pathlib.Path, python_exe: str) -> str:
    root_str = str(triad_root.resolve())
    return (
        "@echo off\r\n"
        "setlocal\r\n"
        f'if "%TRIAD_HOME%"=="" set "TRIAD_HOME={root_str}"\r\n'
        f'if "%TRIAD_PYTHON%"=="" set "TRIAD_PYTHON={python_exe}"\r\n'
        '"%TRIAD_PYTHON%" "%TRIAD_HOME%\\core\\orchestrator.py" %*\r\n'
        "exit /b %ERRORLEVEL%\r\n"
    )


def install_global(
    *,
    home: pathlib.Path | None = None,
    bin_dir: pathlib.Path | None = None,
    triad_root: pathlib.Path | None = None,
    targets: list[str] | tuple[str, ...] | None = None,
    install_cli: bool = True,
    install_profile: bool = True,
    force_profile: bool = False,
    with_rules: bool = False,
    dry_run: bool = False,
    is_windows: bool | None = None,
    python_exe: str | None = None,
) -> dict[str, Any]:
    """Install TRIAD skills (physical copies), CLI shim, default profile, and optional rules."""
    resolved_home = (home or pathlib.Path.home()).expanduser().resolve()
    resolved_root = (triad_root or TRIAD_ROOT).resolve()
    resolved_bin = (bin_dir or (resolved_home / ".local" / "bin")).expanduser()
    win = (platform.system() == "Windows") if is_windows is None else is_windows
    py_exe = python_exe or sys.executable

    selected_targets = list(targets) if targets else list(SKILL_TARGETS.keys())
    unknown = [t for t in selected_targets if t not in SKILL_TARGETS]
    if unknown:
        raise ValueError(f"Unknown target(s): {unknown} (expected subset of {sorted(SKILL_TARGETS)})")

    src_skill = resolved_root / "skills" / "triad-orchestrator"
    skills_report: dict[str, Any] = {}
    for target in selected_targets:
        dst_dir = resolved_home / SKILL_TARGETS[target]
        skills_report[target] = _copy_skill_physical(
            src_skill, dst_dir, home=resolved_home, dry_run=dry_run
        )

    cli_report: list[dict[str, Any]] = []
    if install_cli:
        _assert_physical_path(resolved_bin, resolved_home)
        if not dry_run:
            resolved_bin.mkdir(parents=True, exist_ok=True)
        posix_shim = resolved_bin / "triad"
        _assert_physical_path(posix_shim, resolved_home)
        shim_body = _posix_shim_source(resolved_root, py_exe)
        if not dry_run:
            posix_shim.write_text(shim_body, encoding="utf-8", newline="\n")
            if not win:
                posix_shim.chmod(posix_shim.stat().st_mode | 0o755)
        cli_report.append(
            {
                "path": str(posix_shim),
                "kind": "posix-python-shim",
                "status": "would-write" if dry_run else "written",
            }
        )
        if win:
            cmd_shim = resolved_bin / "triad.cmd"
            _assert_physical_path(cmd_shim, resolved_home)
            cmd_body = _windows_cmd_shim_source(resolved_root, py_exe)
            if not dry_run:
                cmd_shim.write_text(cmd_body, encoding="utf-8", newline="")
            cli_report.append(
                {
                    "path": str(cmd_shim),
                    "kind": "windows-cmd-shim",
                    "status": "would-write" if dry_run else "written",
                }
            )

    profile_path = resolved_home / ".config" / "triad" / "default.profile.json"
    profile_report: dict[str, Any] = {"path": str(profile_path), "status": "skipped"}
    if install_profile:
        _assert_physical_path(profile_path, resolved_home)
        if profile_path.exists() and not force_profile:
            profile_report["status"] = "preserved-existing"
        else:
            body = json.dumps(default_global_profile_dict(), indent=2) + "\n"
            if not dry_run:
                profile_path.parent.mkdir(parents=True, exist_ok=True)
                profile_path.write_text(body, encoding="utf-8", newline="\n")
            profile_report["status"] = "would-write" if dry_run else "written"

    rules_report: dict[str, Any] = {}
    if with_rules:
        for target in selected_targets:
            rel_rule, heading_level = RULE_TARGETS[target]
            rule_path = resolved_home / rel_rule
            _assert_physical_path(rule_path, resolved_home)
            existing = rule_path.read_text(encoding="utf-8") if rule_path.is_file() else ""
            updated, changed = merge_triad_rule(existing, level=heading_level)
            if changed and not dry_run:
                rule_path.parent.mkdir(parents=True, exist_ok=True)
                rule_path.write_text(updated, encoding="utf-8", newline="")
            rules_report[target] = {
                "path": str(rule_path),
                "status": "unchanged" if not changed else ("would-update" if dry_run else "updated"),
            }

    bin_on_path = _is_dir_on_path(resolved_bin)

    return {
        "ok": True,
        "dry_run": dry_run,
        "triad_root": str(resolved_root),
        "home": str(resolved_home),
        "bin_dir": str(resolved_bin),
        "bin_dir_on_path": bin_on_path,
        "skills": skills_report,
        "cli": cli_report,
        "default_profile": profile_report,
        "rules": rules_report,
    }


def _is_dir_on_path(target_dir: pathlib.Path) -> bool:
    """Safely check whether `target_dir` appears in PATH (handling quotes and OSError entries)."""
    try:
        target_norm = os.path.normcase(str(target_dir.expanduser().resolve()))
    except OSError:
        target_norm = os.path.normcase(str(target_dir))
    for raw in os.environ.get("PATH", "").split(os.pathsep):
        cleaned = raw.strip().strip('"').strip("'")
        if not cleaned:
            continue
        try:
            cand = pathlib.Path(cleaned).expanduser()
            if not cand.exists():
                continue
            if os.path.normcase(str(cand.resolve())) == target_norm:
                return True
        except OSError:
            continue
    return False


def _detect_engine_binary(orch_mod: Any, name: str, env_override: str) -> str | None:
    """Resolve CLI engine path via orchestrator fallbacks (e.g. ~/.gemini/bin/agy.exe), returning None if absent."""
    resolved = orch_mod.resolve_executable(name, env_override)
    if resolved != name and pathlib.Path(resolved).is_file():
        return resolved
    return shutil.which(resolved)


WSL_RECOMMENDED_TOOLS = ("codex", "python3", "git", "rg", "perl", "jq", "patch")


def check_wsl_toolchain(distro: str, *, required_tools: tuple[str, ...] = WSL_RECOMMENDED_TOOLS,
                        check_perlio: bool = True, runner: Any = None) -> dict[str, Any]:
    run = runner or subprocess.run
    lines = ['export PATH="$HOME/.gemini/bin:$HOME/.local/bin:$PATH"']
    for tool in required_tools:
        safe = str(tool).replace("'", "")
        lines.append(f"p=$(command -v '{safe}' 2>/dev/null || true); if [ -n \"$p\" ]; then printf 'TOOL:{safe}:%s\\n' \"$p\"; else printf 'TOOL:{safe}:MISSING\\n'; fi")
    if check_perlio:
        lines.append("perl -MPerlIO -e 'print \"PERLIO:OK\\n\"' 2>/dev/null || echo 'PERLIO:MISSING'")
    try:
        res = run(["wsl", "-d", str(distro), "-e", "bash", "-lc", "\n".join(lines)], timeout=15,
                  capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        output = str(getattr(res, "stdout", "") or "")
        tools: dict[str, str | None] = {}
        for line in output.splitlines():
            m = re.fullmatch(r"TOOL:([^:]+):(.*)", line.strip())
            if m:
                tools[m.group(1)] = None if m.group(2) == "MISSING" else m.group(2)
        perlio = "PERLIO:OK" in output
        missing = [name for name in required_tools if tools.get(name) is None]
        if check_perlio and not perlio:
            missing.append("PerlIO")
        available = bool(tools) and int(getattr(res, "returncode", 1)) == 0
        if not available:
            error = (str(getattr(res, "stderr", "") or "") or output or f"WSL distro '{distro}' unavailable").strip()[:300]
            return {"distro": str(distro), "tools": tools, "perlio": perlio, "missing": [],
                    "available": False, "ok": False, "install_hint": None, "error": error}
        packages = {"python3": "python3", "git": "git", "rg": "ripgrep", "perl": "perl", "jq": "jq", "patch": "patch"}
        apt = list(dict.fromkeys(packages[name] for name in missing if name in packages))
        if "PerlIO" in missing and "perl" not in apt:
            apt.append("perl")
        return {"distro": str(distro), "tools": tools, "perlio": perlio, "missing": missing,
                "available": available, "ok": available and not missing,
                "install_hint": ("sudo apt-get update && sudo apt-get install -y " + " ".join(apt)) if apt else None}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"distro": str(distro), "tools": {}, "perlio": False, "missing": [],
                "available": False, "ok": False, "install_hint": None, "error": str(exc)}


def doctor_report(
    *,
    workdir: pathlib.Path | None = None,
    home: pathlib.Path | None = None,
    triad_root: pathlib.Path | None = None,
    wsl_distro: str | None = None,
) -> dict[str, Any]:
    """Read-only diagnostic report for global TRIAD CLI, profile resolution, engines, and skills."""
    try:
        from core import orchestrator as _orch
    except ImportError:
        import orchestrator as _orch  # type: ignore[no-redef]

    resolved_home = (home or pathlib.Path.home()).expanduser().resolve()
    resolved_root = (triad_root or TRIAD_ROOT).resolve()
    resolved_cwd = (workdir or pathlib.Path.cwd()).resolve()

    prof_path, source = _orch.resolve_profile_path(None, resolved_cwd, home=resolved_home)
    default_profile = resolved_home / ".config" / "triad" / "default.profile.json"

    skills_status: dict[str, dict[str, Any]] = {}
    for target, rel in SKILL_TARGETS.items():
        skill_md = resolved_home / rel / "SKILL.md"
        skills_status[target] = {
            "path": str(skill_md),
            "exists": skill_md.is_file(),
            "is_symlink": _is_link_or_reparse(skill_md) or _is_link_or_reparse(skill_md.parent),
        }

    binaries: dict[str, str | None] = {
        name: shutil.which(name) for name in ("python3", "python", "triad")
    }
    for name, env_var in _capabilities.build_engine_executable_env_vars().items():
        binaries[name] = _detect_engine_binary(_orch, name, env_var)

    report = {
        "triad_root": str(resolved_root),
        "triad_root_exists": (resolved_root / "core" / "orchestrator.py").is_file(),
        "workdir": str(resolved_cwd),
        "resolved_profile_source": source,
        "resolved_profile_path": str(prof_path) if prof_path else None,
        "default_profile_path": str(default_profile),
        "default_profile_exists": default_profile.is_file(),
        "binaries": binaries,
        "skills": skills_status,
    }
    if wsl_distro and str(wsl_distro).strip():
        report["wsl"] = check_wsl_toolchain(str(wsl_distro).strip())
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="triad install-global",
        description="Install TRIAD-Orchestration globally (physical skill copies, CLI shim, default profile).",
    )
    ap.add_argument("--home", default=None, help="Target home directory (default: current user home)")
    ap.add_argument("--bin-dir", default=None, help="Directory for `triad` CLI shim (default: <home>/.local/bin)")
    ap.add_argument(
        "--targets",
        default=",".join(SKILL_TARGETS.keys()),
        help="Comma-separated harness targets to install skill into (agents,gemini,claude,codex)",
    )
    ap.add_argument("--no-cli", action="store_true", help="Skip installing the `triad` CLI shim")
    ap.add_argument("--no-default-profile", action="store_true", help="Skip creating ~/.config/triad/default.profile.json")
    ap.add_argument("--force-profile", action="store_true", help="Overwrite existing ~/.config/triad/default.profile.json")
    ap.add_argument(
        "--with-rules",
        action="store_true",
        help="Opt-in: append concise `# TRIAD orchestration` section to selected global instruction files",
    )
    ap.add_argument("--dry-run", action="store_true", help="Preview actions without writing any files")
    args = ap.parse_args(argv)

    targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    res = install_global(
        home=pathlib.Path(args.home) if args.home else None,
        bin_dir=pathlib.Path(args.bin_dir) if args.bin_dir else None,
        targets=targets,
        install_cli=not args.no_cli,
        install_profile=not args.no_default_profile,
        force_profile=args.force_profile,
        with_rules=args.with_rules,
        dry_run=args.dry_run,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
