#!/usr/bin/env python3
"""TRIAD-Orchestration — Model-agnostic, usage-optimized Tri-Agent CLI engine.

Roles:
  - Orchestrator : coordinates, isolates briefs, captures neutral evidence, runs zero-taste mechanical tasks
  - Builder CLI  : autonomous execution (Claude Code CLI, any model) with strict MCP/tool trimming & adaptive effort
  - Reviewer CLI : isolated adversarial QA (Codex CLI, any model) with --ignore-user-config (0 user MCPs/plugins/hooks)

Zero external dependencies beyond Python 3.10+ standard library.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import time
from typing import Any

try:
    from core import auto_profile as _auto_profile
except ImportError:
    import auto_profile as _auto_profile  # type: ignore[no-redef]


DEFAULT_HIGH_PATTERNS = [
    r"\bredesign from scratch\b",
    r"\bfull[- ]district\b",
    r"\bmasterplan redesign\b",
    r"\bcomplete rebuild\b",
    r"\brebuild entire\b",
    r"\barchitectural overhaul\b",
    r"\bmulti[- ]system conflict\b",
    r"\bp0[- ]blocker\b",
    r"\bstructural failure recovery\b",
    r"\bmigration from scratch\b",
]

DEFAULT_MEDIUM_PATTERNS = [
    r"\brefactor\b",
    r"\bdatabase migration\b",
    r"\bschema change\b",
    r"\bconcurrency\b",
    r"\bstate machine\b",
    r"\bgeometry\b",
    r"\bspline\b",
    r"\bregrade\b",
    r"\bvoxel\b",
    r"\bphysics\b",
    r"\bcollision\b",
    r"\bsecurity\b",
    r"\bauth(?:entication|orization)?\b",
]

DEFAULT_LOW_PATTERNS = [
    r"\bmicro[- ]?fix\b",
    r"\bcosmetic\b",
    r"\bpolish\b",
    r"\bcolor\b",
    r"\bcolour\b",
    r"\bspacing\b",
    r"\bcopy\b",
    r"\btypo\b",
    r"\bpadding\b",
    r"\bfoliage\b",
    r"\bdecor\b",
    r"\breseat\b",
    r"\bmarking\b",
    r"\bcurb\b",
    r"\blabel\b",
]

@dataclasses.dataclass
class EffortDecision:
    effort: str
    reason: str
    mixed_warning: bool
    signals: dict[str, int]


def strip_paths_and_code_tokens(text: str) -> str:
    """Remove file paths, URLs, and dotted instance paths so folder names
    like `Railway_1676mm` or `Workspace.01_Infrastructure.Collision_Trackbed`
    do not falsely trigger medium/high engineering signals on cosmetic briefs.
    """
    cleaned = re.sub(r"https?://\S+", " ", text)
    # Windows/POSIX file paths with at least one separator
    cleaned = re.sub(r"(?:[A-Za-z]:)?(?:[\\/][^\\/\s`\"'()]+){2,}", " ", cleaned)
    # Dotted hierarchy identifiers with >=2 dots (e.g. Workspace.A.B.C)
    cleaned = re.sub(r"\b[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+){2,}\b", " ", cleaned)
    return cleaned


def load_profile(profile_path: str | pathlib.Path | None) -> dict[str, Any]:
    if not profile_path:
        return {}
    p = pathlib.Path(profile_path)
    if not p.exists():
        raise FileNotFoundError(f"Profile not found: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def resolve_profile(
    profile_arg: str | pathlib.Path | None,
    workdir: str | pathlib.Path = ".",
) -> tuple[dict[str, Any], str, pathlib.Path | None]:
    """Resolve an explicit profile path, `--profile auto` in-memory discovery,
    a repo's `.triad/profile.json`, or core defaults.
    """
    if profile_arg is not None and str(profile_arg).strip().lower() == "auto":
        return _auto_profile.discover_profile(workdir), "auto-discovered", pathlib.Path(workdir).resolve()
    if profile_arg:
        p = pathlib.Path(profile_arg)
        return load_profile(p), "explicit", p.resolve().parent
    dot_triad = pathlib.Path(workdir).resolve() / ".triad" / "profile.json"
    if dot_triad.is_file():
        return load_profile(dot_triad), "repo-dot-triad", dot_triad.parent
    return {}, "core-defaults", None


def classify_effort(
    prompt_text: str,
    role: str = "builder",
    escalated_from: str = "",
    profile: dict[str, Any] | None = None,
) -> EffortDecision:
    """Deterministically classify task workload into low / medium / high."""
    prof = profile or {}
    signals_cfg = prof.get("effort_signals", {})

    high_patterns = DEFAULT_HIGH_PATTERNS + list(signals_cfg.get("high", []))
    med_patterns = DEFAULT_MEDIUM_PATTERNS + list(signals_cfg.get("medium", []))
    low_patterns = DEFAULT_LOW_PATTERNS + list(signals_cfg.get("low", []))

    sanitized = strip_paths_and_code_tokens(prompt_text).lower()

    high_hits = [pat for pat in high_patterns if re.search(pat, sanitized)]
    med_hits = [pat for pat in med_patterns if re.search(pat, sanitized)]
    low_hits = [pat for pat in low_patterns if re.search(pat, sanitized)]

    effort = "low"
    reason = "lightweight default workload"
    mixed_warning = False

    if role == "reviewer-visual":
        if high_hits or re.search(r"\bdisputed p0\b|\bfull masterplan\b", sanitized):
            effort = "high"
            reason = "high-stakes visual dispute or masterplan overhaul"
        elif re.search(r"\bfull visual\b|\badversarial diff\b|\breference photos?\b", sanitized) or len(med_hits) >= 3:
            effort = "medium"
            reason = "full multi-zone visual reference diff"
        else:
            effort = "low"
            reason = "targeted visual micro-fix verification"
    elif role == "reviewer-binary":
        if high_hits:
            effort = "high"
            reason = "critical P0 or architectural regression audit"
        elif re.search(r"\bfull[- ]map\b|\bmilestone\b|\ball \d+ gates\b|\bsmoothgrid\b", sanitized) or len(med_hits) >= 3:
            effort = "medium"
            reason = "full technical/invariant milestone audit"
        else:
            effort = "low"
            reason = "delta-scoped audit using repo verifier"
    else:
        if high_hits:
            effort = "high"
            reason = f"high-complexity signals ({', '.join(high_hits[:3])})"
        elif med_hits:
            effort = "medium"
            reason = f"engineering/3D/system signals ({', '.join(med_hits[:4])})"
            if len(low_hits) >= 3:
                mixed_warning = True
        else:
            effort = "low"
            if low_hits:
                reason = f"visual/cosmetic/micro-fix signals ({', '.join(low_hits[:4])})"

    # Escalation ladder: low -> medium -> high
    if escalated_from == "low" and effort == "low":
        effort = "medium"
        reason = f"escalated from low ({reason})"
    elif escalated_from == "medium" and effort != "high":
        effort = "high"
        reason = f"escalated from medium ({reason})"

    return EffortDecision(
        effort=effort,
        reason=reason,
        mixed_warning=mixed_warning,
        signals={"high": len(high_hits), "medium": len(med_hits), "low": len(low_hits)},
    )


def decode_cli_log(raw: bytes) -> str:
    """Safely decode UTF-16 LE (Windows PowerShell redirection) or UTF-8 logs."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in raw[:64]:
        return raw.decode("utf-16-le", errors="ignore").lstrip("\ufeff")
    return raw.decode("utf-8", errors="ignore").lstrip("\ufeff")


def parse_claude_stream(raw: bytes) -> dict[str, Any]:
    txt = decode_cli_log(raw)
    init_info: dict[str, Any] = {}
    result_info: dict[str, Any] = {}
    tool_calls = 0
    save_calls = 0

    for line in txt.splitlines():
        s = line.strip().lstrip("\ufeff")
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        t = obj.get("type")
        if t == "system" and obj.get("subtype") == "init":
            init_info = {
                "model": obj.get("model"),
                "tools": len(obj.get("tools", [])),
                "slash_commands": len(obj.get("slash_commands", [])),
                "skills": len(obj.get("skills", [])),
                "mcp_servers": len(obj.get("mcp_servers", [])),
            }
        elif t == "assistant":
            for block in obj.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    tool_calls += 1
                    if "save" in str(block.get("name", "")).lower():
                        save_calls += 1
        elif t == "result":
            result_info = {
                "subtype": obj.get("subtype"),
                "is_error": bool(obj.get("is_error", False)),
                "turns": obj.get("num_turns"),
                "cost_usd": obj.get("total_cost_usd"),
                "result": obj.get("result", ""),
            }

    return {
        "init": init_info,
        "result": result_info,
        "tool_calls": tool_calls,
        "save_calls": save_calls,
    }


def parse_codex_log(raw: bytes, out_md_path: pathlib.Path | None = None) -> dict[str, Any]:
    txt = decode_cli_log(raw).replace("\r\n", "\n")
    toks = re.findall(r"tokens used\s+([\d,]+)", txt)
    tokens_int = int(toks[-1].replace(",", "")) if toks else None
    stop_hooks = len(re.findall(r"hook:\s+Stop", txt))
    mcp_calls = len(re.findall(r"(?:^|\n)mcp:\s+", txt))

    if stop_hooks == 0 and out_md_path and out_md_path.exists() and out_md_path.stat().st_size > 0:
        final_text = out_md_path.read_text(encoding="utf-8", errors="ignore").strip()
    else:
        parts = re.split(r"\ncodex\n", txt)
        blocks: list[str] = []
        for part in parts[1:]:
            chunk = re.split(r"\n(?:tokens used|exec\n|hook: |thinking\n)", part, maxsplit=1)[0].strip()
            if chunk:
                blocks.append(chunk)
        final_text = max(blocks, key=len) if blocks else ""

    return {
        "tokens": tokens_int,
        "stop_hooks": stop_hooks,
        "mcp_calls": mcp_calls,
        "final_text": final_text,
    }


def resolve_executable(name: str, env_override: str = "") -> str:
    if env_override and os.environ.get(env_override):
        return os.environ[env_override]
    found = shutil.which(name)
    if found:
        return found
    if platform.system() == "Windows":
        if name == "claude":
            cand = pathlib.Path.home() / ".local" / "bin" / "claude.exe"
            if cand.exists():
                return str(cand)
        if name == "codex":
            cand = pathlib.Path(os.environ.get("APPDATA", "")) / "npm" / "codex.cmd"
            if cand.exists():
                return str(cand)
    return name


def build_claude_command(
    *,
    model: str,
    effort: str,
    mcp_config: str | None = None,
    allowed_tools: list[str] | None = None,
    disallowed_tools: list[str] | None = None,
    strict_mcp: bool = True,
    no_chrome: bool = True,
    disable_slash_commands: bool = True,
    claude_exe: str | None = None,
) -> list[str]:
    exe = claude_exe or resolve_executable("claude", "TRIAD_CLAUDE_EXE")
    cmd = [
        exe,
        "-p",
        "--model",
        model,
        "--effort",
        effort,
    ]
    if mcp_config:
        cmd += ["--mcp-config", mcp_config]
    if strict_mcp:
        cmd.append("--strict-mcp-config")
    if no_chrome:
        cmd.append("--no-chrome")
    if disable_slash_commands:
        cmd.append("--disable-slash-commands")
    if allowed_tools:
        cmd += ["--allowedTools", ",".join(allowed_tools)]
    if disallowed_tools:
        cmd += ["--disallowedTools", ",".join(disallowed_tools)]
    cmd += ["--output-format", "stream-json", "--verbose"]
    return cmd


def build_codex_command(
    *,
    model: str,
    effort: str,
    workdir: str,
    out_md: str,
    pass_kind: str,
    images: list[str] | None = None,
    max_images: int = 8,
    is_windows: bool | None = None,
    codex_exe: str | None = None,
) -> list[str]:
    imgs = list(images or [])
    if pass_kind == "visual":
        if not imgs:
            raise ValueError("Pass 'visual' requires at least 1 image")
        if len(imgs) > max_images:
            raise ValueError(f"Pass 'visual' enforces max {max_images} images (got {len(imgs)})")
    elif pass_kind == "binary":
        if imgs:
            raise ValueError("Pass 'binary' must not attach images (keep visual & technical passes strictly separated)")
    else:
        raise ValueError(f"Invalid pass_kind: {pass_kind}")

    exe = codex_exe or resolve_executable("codex", "TRIAD_CODEX_EXE")
    win = (platform.system() == "Windows") if is_windows is None else is_windows
    cmd = [
        exe,
        "exec",
        "--ignore-user-config",
        "-m",
        model,
        "--effort",
        effort,
        "-c",
        'approval_policy="never"',
    ]
    if win:
        cmd += ["-c", 'windows.sandbox="unelevated"']
    cmd += [
        "-s",
        "read-only",
        "--ephemeral",
        "-C",
        workdir,
        "-o",
        out_md,
    ]
    for img in imgs:
        cmd += ["-i", img]
    cmd.append("-")
    return cmd


def append_ledger(ledger_path: pathlib.Path, entry: dict[str, Any]) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    record = {"timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(), **entry}
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def summarize_ledger(ledger_path: pathlib.Path) -> dict[str, Any]:
    if not ledger_path.exists():
        return {"runs": 0, "total_cost_usd": 0.0, "total_codex_tokens": 0, "by_role": {}}
    runs = 0
    total_cost = 0.0
    total_tokens = 0
    by_role: dict[str, dict[str, Any]] = {}
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        runs += 1
        role = str(rec.get("role", "unknown"))
        bucket = by_role.setdefault(role, {"runs": 0, "cost_usd": 0.0, "tokens": 0, "duration_sec": 0.0})
        bucket["runs"] += 1
        c = float(rec.get("cost_usd") or 0.0)
        tok = int(rec.get("tokens") or 0)
        dur = float(rec.get("duration_sec") or 0.0)
        bucket["cost_usd"] = round(bucket["cost_usd"] + c, 6)
        bucket["tokens"] += tok
        bucket["duration_sec"] = round(bucket["duration_sec"] + dur, 2)
        total_cost += c
        total_tokens += tok
    return {
        "runs": runs,
        "total_cost_usd": round(total_cost, 6),
        "total_codex_tokens": total_tokens,
        "by_role": by_role,
    }


def _cmd_builder(args: argparse.Namespace) -> int:
    prof, prof_source, prof_base_dir = resolve_profile(args.profile, args.workdir)
    bcfg = prof.get("builder", {})
    prompt_path = pathlib.Path(args.prompt)
    prompt_text = prompt_path.read_text(encoding="utf-8")

    model = args.model or bcfg.get("default_model", "claude-opus-5-6")
    if args.effort:
        effort = args.effort
        reason = "explicit --effort override"
        mixed = False
    elif args.tier == "auto":
        dec = classify_effort(prompt_text, role="builder", escalated_from=args.escalated_from, profile=prof)
        effort, reason, mixed = dec.effort, dec.reason, dec.mixed_warning
    else:
        tier_map = {"micro": "low", "standard": "medium", "heavy": "high"}
        effort = tier_map[args.tier]
        reason = f"fixed --tier {args.tier}"
        mixed = False

    if mixed:
        print(
            "WARNING: MIXED_SCOPE_WARNING — brief mixes cosmetic (low) and heavy engineering (medium) items. "
            "Consider splitting into 2 shorter sessions to avoid quadratic O(N^2) context growth.",
            file=sys.stderr,
        )

    mcp_cfg = args.mcp_config or bcfg.get("mcp_config")
    if mcp_cfg and not pathlib.Path(mcp_cfg).is_absolute():
        search_roots = []
        if prof_base_dir:
            search_roots.append(prof_base_dir)
        matched_adapter = prof.get("discovery", {}).get("matched_adapter")
        if matched_adapter:
            search_roots.append(_auto_profile.TRIAD_ROOT / "adapters" / matched_adapter)
        for root in search_roots:
            cand = root / mcp_cfg
            if cand.exists():
                mcp_cfg = str(cand.resolve())
                break

    cmd = build_claude_command(
        model=model,
        effort=effort,
        mcp_config=mcp_cfg,
        allowed_tools=bcfg.get("allowed_tools"),
        disallowed_tools=bcfg.get("disallowed_tools"),
        strict_mcp=bool(bcfg.get("strict_mcp", True)),
        no_chrome=bool(bcfg.get("no_chrome", True)),
        disable_slash_commands=bool(bcfg.get("disable_slash_commands", True)),
    )

    plan = {
        "role": "builder",
        "profile_source": prof_source,
        "model": model,
        "tier": args.tier,
        "effort": effort,
        "effort_reason": reason,
        "mixed_warning": mixed,
        "disallowed_tools_count": len(bcfg.get("disallowed_tools", [])),
        "command": cmd,
    }
    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return 0

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stream_log = out_dir / f"{args.run_name}_stream.log"
    final_md = out_dir / f"{args.run_name}_final.md"

    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        input=prompt_text.encode("utf-8"),
        cwd=args.workdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    dur = round(time.monotonic() - t0, 1)
    stream_log.write_bytes(proc.stdout)
    parsed = parse_claude_stream(proc.stdout)
    res = parsed["result"]
    if res.get("result"):
        final_md.write_text(res["result"], encoding="utf-8")

    summary = {
        "role": "builder",
        "run_name": args.run_name,
        "model": model,
        "effort": effort,
        "rc": proc.returncode,
        "duration_sec": dur,
        "turns": res.get("turns"),
        "tool_calls": parsed["tool_calls"],
        "save_calls": parsed["save_calls"],
        "cost_usd": res.get("cost_usd"),
        "is_error": res.get("is_error"),
        "slash_commands_loaded": parsed["init"].get("slash_commands"),
        "skills_loaded": parsed["init"].get("skills"),
        "final_md": str(final_md),
    }
    if args.ledger:
        append_ledger(pathlib.Path(args.ledger), summary)
    print(json.dumps(summary, indent=2))
    return proc.returncode


def _cmd_reviewer(args: argparse.Namespace) -> int:
    prof, prof_source, _ = resolve_profile(args.profile, args.workdir)
    rcfg = prof.get("reviewer", {})
    prompt_path = pathlib.Path(args.prompt)
    prompt_text = prompt_path.read_text(encoding="utf-8")

    if args.pass_kind == "visual" and prof.get("workflow", {}).get("visual_pass_applicable") is False:
        print(
            "NOTE: Profile marks visual_pass_applicable=false (no UI surface detected). "
            "Proceeding with explicit --pass visual request.",
            file=sys.stderr,
        )

    model = args.model or rcfg.get("default_model", "gpt-6.3-astra")
    role_key = f"reviewer-{args.pass_kind}"
    if args.effort:
        effort = args.effort
        reason = "explicit --effort override"
    elif args.tier == "auto":
        dec = classify_effort(prompt_text, role=role_key, escalated_from=args.escalated_from, profile=prof)
        effort, reason = dec.effort, dec.reason
    else:
        tier_map = {"micro": "low", "standard": "medium", "heavy": "high"}
        effort = tier_map[args.tier]
        reason = f"fixed --tier {args.tier}"

    out_dir = pathlib.Path(args.out_dir)
    out_md = out_dir / f"{args.run_name}_out.md"
    raw_log = out_dir / f"{args.run_name}_raw.log"
    full_md = out_dir / f"{args.run_name}_full.md"

    cmd = build_codex_command(
        model=model,
        effort=effort,
        workdir=args.workdir,
        out_md=str(out_md),
        pass_kind=args.pass_kind,
        images=args.images,
        max_images=int(rcfg.get("max_images", 8)),
    )

    plan = {
        "role": role_key,
        "profile_source": prof_source,
        "model": model,
        "pass": args.pass_kind,
        "tier": args.tier,
        "effort": effort,
        "effort_reason": reason,
        "ignore_user_config": True,
        "zero_user_mcp": True,
        "zero_stop_hooks": True,
        "image_count": len(args.images or []),
        "command": cmd,
    }
    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    guard = (
        "SYSTEM GUARD: Read-only ephemeral audit (--ignore-user-config). "
        "Do NOT call MCP tools, external memory vaults, or hooks; write your full structured audit directly."
    )
    full_prompt = f"{guard}\n\n{prompt_text}"

    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        input=full_prompt.encode("utf-8"),
        cwd=args.workdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    dur = round(time.monotonic() - t0, 1)
    raw_log.write_bytes(proc.stdout)
    parsed = parse_codex_log(proc.stdout, out_md)
    full_md.write_text(parsed["final_text"], encoding="utf-8")

    summary = {
        "role": role_key,
        "run_name": args.run_name,
        "model": model,
        "effort": effort,
        "rc": proc.returncode,
        "duration_sec": dur,
        "tokens": parsed["tokens"],
        "stop_hooks": parsed["stop_hooks"],
        "mcp_calls": parsed["mcp_calls"],
        "full_len": len(parsed["final_text"]),
        "full_md": str(full_md),
    }
    if args.ledger:
        append_ledger(pathlib.Path(args.ledger), summary)
    print(json.dumps(summary, indent=2))
    return proc.returncode


def _cmd_classify(args: argparse.Namespace) -> int:
    prof, _, _ = resolve_profile(args.profile, args.workdir)
    text = pathlib.Path(args.prompt).read_text(encoding="utf-8")
    dec = classify_effort(text, role=args.role, escalated_from=args.escalated_from, profile=prof)
    print(json.dumps(dataclasses.asdict(dec), indent=2))
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    if args.stdout:
        prof = _auto_profile.discover_profile(args.repo)
        print(json.dumps(prof, indent=2))
        return 0
    target, prof = _auto_profile.write_discovered_profile(
        args.repo,
        out_path=args.out or None,
        force=args.force,
    )
    summary = {
        "profile_path": str(target),
        "name": prof["name"],
        "detected_stacks": prof["discovery"]["detected_stacks"],
        "matched_adapter": prof["discovery"]["matched_adapter"],
        "visual_pass_applicable": prof["workflow"]["visual_pass_applicable"],
        "recommended_passes": prof["workflow"]["recommended_passes"],
        "verifier_command": prof["verifier"]["command"],
        "watch_hashes": prof["guards"]["watch_hashes"],
        "evidence": prof["discovery"]["evidence"],
        "notes": prof["discovery"]["notes"],
    }
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_ledger(args: argparse.Namespace) -> int:
    print(json.dumps(summarize_ledger(pathlib.Path(args.ledger)), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="triad", description="TRIAD-Orchestration model-agnostic CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="Auto-detect repo stack(s) and generate .triad/profile.json ($0 tokens)")
    pi.add_argument("--repo", default=".", help="Target repository directory to inspect")
    pi.add_argument("--out", default="", help="Output profile JSON path (default: <repo>/.triad/profile.json)")
    pi.add_argument("--force", action="store_true", help="Overwrite existing profile if present")
    pi.add_argument("--stdout", action="store_true", help="Print discovered profile JSON to stdout without writing")
    pi.set_defaults(func=_cmd_init)

    pb = sub.add_parser("builder", help="Run Builder CLI with strict isolation and adaptive effort")
    pb.add_argument("--prompt", required=True)
    pb.add_argument("--out-dir", required=True)
    pb.add_argument("--workdir", default=".")
    pb.add_argument("--profile", default=None, help="Path to profile.json, 'auto' for on-the-fly discovery, or omit to use <workdir>/.triad/profile.json")
    pb.add_argument("--model", default=None)
    pb.add_argument("--tier", choices=["auto", "micro", "standard", "heavy"], default="auto")
    pb.add_argument("--effort", choices=["", "low", "medium", "high"], default="")
    pb.add_argument("--escalated-from", choices=["", "low", "medium"], default="")
    pb.add_argument("--mcp-config", default=None)
    pb.add_argument("--run-name", default="builder")
    pb.add_argument("--ledger", default=None)
    pb.add_argument("--dry-run", action="store_true")
    pb.set_defaults(func=_cmd_builder)

    pr = sub.add_parser("reviewer", help="Run Independent Reviewer CLI (Pass 1 visual or Pass 2 binary/technical)")
    pr.add_argument("--prompt", required=True)
    pr.add_argument("--out-dir", required=True)
    pr.add_argument("--pass", dest="pass_kind", choices=["visual", "binary"], required=True)
    pr.add_argument("--workdir", default=".")
    pr.add_argument("--profile", default=None, help="Path to profile.json, 'auto' for on-the-fly discovery, or omit to use <workdir>/.triad/profile.json")
    pr.add_argument("--model", default=None)
    pr.add_argument("--tier", choices=["auto", "micro", "standard", "heavy"], default="auto")
    pr.add_argument("--effort", choices=["", "low", "medium", "high"], default="")
    pr.add_argument("--escalated-from", choices=["", "low", "medium"], default="")
    pr.add_argument("--images", nargs="*", default=[])
    pr.add_argument("--run-name", default="reviewer")
    pr.add_argument("--ledger", default=None)
    pr.add_argument("--dry-run", action="store_true")
    pr.set_defaults(func=_cmd_reviewer)

    pc = sub.add_parser("classify", help="Deterministically classify a brief's adaptive effort tier")
    pc.add_argument("--prompt", required=True)
    pc.add_argument("--role", choices=["builder", "reviewer-visual", "reviewer-binary"], default="builder")
    pc.add_argument("--escalated-from", choices=["", "low", "medium"], default="")
    pc.add_argument("--workdir", default=".")
    pc.add_argument("--profile", default=None, help="Path to profile.json, 'auto', or omit to use <workdir>/.triad/profile.json")
    pc.set_defaults(func=_cmd_classify)

    pl = sub.add_parser("ledger", help="Summarize JSONL cost/token telemetry ledger")
    pl.add_argument("--ledger", required=True)
    pl.set_defaults(func=_cmd_ledger)

    parsed = ap.parse_args(argv)
    return int(parsed.func(parsed))


if __name__ == "__main__":
    raise SystemExit(main())
