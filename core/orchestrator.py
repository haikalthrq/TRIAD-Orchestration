#!/usr/bin/env python3
"""TRIAD-Orchestration — Model-agnostic, engine-swappable, usage-optimized Tri-Agent CLI engine.

Roles (any host agent can act as Orchestrator; Builder & Reviewer support --engine claude|codex|agy|omp):
  - Orchestrator : coordinates, creates backups, builds read-only Factual Context Indexes, scopes lean briefs, captures neutral evidence (strictly non-mutating on deliverables)
  - Builder CLI  : autonomous single-writer execution (Claude Code, Codex, Antigravity CLI, or Oh-My-Pi CLI) with strict isolation, adaptive effort, mandatory low effort on mechanical edits, and bounded 1x sanity check
  - Reviewer CLI : isolated adversarial QA (Codex, Claude Code, Antigravity CLI, or Oh-My-Pi CLI) with read-only & 2-pass enforcement

Zero external dependencies beyond Python 3.10+ standard library.
"""
from __future__ import annotations

import argparse
import ctypes
import dataclasses
import datetime as dt
import fnmatch
import hashlib
import concurrent.futures
import shlex
import threading
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from typing import Any

_LEDGER_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()

try:
    from core import auto_profile as _auto_profile
except ImportError:
    import auto_profile as _auto_profile  # type: ignore[no-redef]

try:
    from core import benchmark as _benchmark
except ImportError:
    import benchmark as _benchmark  # type: ignore[no-redef]

try:
    from core import capabilities as _capabilities
except ImportError:
    import capabilities as _capabilities  # type: ignore[no-redef]

try:
    from core import eval_report as _eval_report
except ImportError:
    import eval_report as _eval_report  # type: ignore[no-redef]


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
    r"\bzero[- ]downtime\b",
    # Indonesian / mixed ID-EN high-risk patterns
    r"\brancang ulang(?:\s+(?:seluruh|total|dari awal|penuh))?\b",
    r"\bbangun ulang(?:\s+(?:seluruh|total|dari awal|penuh))?\b",
    r"\brombak(?:\s+(?:total|seluruh|arsitektur|penuh))?\b",
    r"\bmigrasikan?\s+(?:seluruh|semua)\s+data\b",
    r"\bmigrasi\s+(?:total|penuh|dari awal)\b",
    r"\btanpa downtime\b",
    r"\blintas[- ]sistem\b",
    r"\bkonflik multi[- ]sistem\b",
    r"\bpemulihan kegagalan struktural\b",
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
    r"\brace condition\b",
    # Indonesian / mixed ID-EN engineering patterns
    r"\bskema\s+(?:basis data|database|db)\b",
    r"\bubah skema\b",
    r"\bmigrasi(?:kan)?\b",
    r"\bkonkurensi\b",
    r"\bkeamanan\b",
    r"\b(?:au|o)tentikasi\b",
    r"\botorisasi\b",
    r"\bgeometri\b",
    r"\bkolisi\b",
    r"\bfisika\b",
    r"\brefaktor(?:isasi)?\b",
    r"\brestrukturisasi\b",
    r"\barsitektur\b",
    r"\binfrastruktur\b",
    r"\bjaringan\b",
    r"\bsinkronisasi\b",
    r"\btransaksi\b",
    r"\bpipeline\b",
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
    r"\bcss\b",
    r"\bcontrast\b",
    r"\bfoliage\b",
    r"\bdecor\b",
    r"\breseat\b",
    r"\bmarking\b",
    r"\bcurb\b",
    r"\blabel\b",
    # Indonesian / mixed ID-EN lightweight patterns
    r"\bmikro[- ]?fix\b",
    r"\bkosmetik\b",
    r"\bpoles(?:an)?\b",
    r"\bwarna\b",
    r"\bjarak\b",
    r"\bterjemahan\b",
    r"\bsalah ketik\b",
    r"\bperbaikan (?:kecil|minor|ringan)\b",
]

DEFAULT_MECHANICAL_PATTERNS = [
    r"\bzero[- ]taste\b",
    r"\bmechanical(?:\s+(?:edit|fix|task|cleanup|change|housekeeping))?\b",
    r"\brename\b",
    r"\bdelete duplicates?\b",
    r"\bremove duplicates?\b",
    r"\bremove unused\b",
    r"\bdelete unused\b",
    r"\bdelete orphan(?:ed)?\b",
    r"\bremove orphan(?:ed)?\b",
    r"\bmove files?\b",
    r"\breparent\b",
    r"\bbump (?:version|constant|port|timeout|limit|offset)\b",
    r"\bsingle[- ](?:value|constant|numeric|offset)\b",
    r"\bfix typos?\b",
    r"\bformat(?:ting)? only\b",
    r"\bcleanup unused\b",
    r"\bdead code removal\b",
    # Indonesian / mixed ID-EN mechanical patterns
    r"\bmekanis\b",
    r"\bganti nama\b",
    r"\bubah nama\b",
    r"\bhapus duplikat\b",
    r"\bhapus (?:kode |file |aset |impor )?tidak terpakai\b",
    r"\bhapus yatim\b",
    r"\bpindah(?:kan)? file\b",
    r"\bnaikkan (?:versi|konstanta|timeout|batas)\b",
    r"\bperbaiki typo\b",
    r"\bformat(?:ting)? saja\b",
]

SUPPORTED_ENGINES = _capabilities.SUPPORTED_ENGINES

EFFORT_ORDER = _capabilities.EFFORT_ORDER

BUILDER_GUIDANCE_MODES = ("autonomous", "directed")
DEFAULT_DIRECTED_BUILDER_TIMEOUT_SEC = 900
DEFAULT_DIRECTED_MAX_SANITY_CHECKS = 1
DEFAULT_DIRECTED_MAX_RETRIES = 1

MEASUREMENT_KINDS = ("measured", "estimated", "inferred", "unknown")
RETRY_REASONS = (
    "impl_revision",
    "user_scope_change",
    "network_error",
    "tool_error",
    "quota_limit",
    "unknown",
)

DEFAULT_ENGINE_MODELS = _capabilities.build_default_engine_models()

OMP_KNOWN_BUILTIN_TOOLS = frozenset(
    {
        "read",
        "edit",
        "write",
        "bash",
        "grep",
        "glob",
        "find",
        "eval",
        "task",
        "wait",
        "todo",
        "web_search",
        "lsp",
        "ast_edit",
        "ast_grep",
        "debug",
    }
)
OMP_BUILDER_DEFAULT_TOOLS = ("read", "edit", "write", "bash", "grep", "glob")
OMP_REVIEWER_VISUAL_TOOLS = ("read", "grep", "glob")
# OMP has no OS-level read-only filesystem sandbox (verified on omp v19.8.14: `omp bash` writes
# directly to the workspace). Default binary review omits `bash`; shell access is opt-in only.
OMP_REVIEWER_BINARY_TOOLS = ("read", "grep", "glob")
OMP_REVIEWER_BINARY_BASH_TOOLS = ("read", "grep", "glob", "bash")

REVIEWER_ISOLATION_GUARANTEES: dict[str, dict[str, str]] = (
    _capabilities.build_reviewer_isolation_guarantees()
)


def get_reviewer_isolation_info(engine: str, pass_kind: str, *, omp_allow_bash: bool = False) -> dict[str, Any]:
    """Return honest isolation guarantee metadata and optional warning for a Reviewer configuration."""
    return _capabilities.get_reviewer_isolation_info(engine, pass_kind, omp_allow_bash=omp_allow_bash)


def get_investigator_isolation_info(
    engine: str,
    *,
    no_shell: bool = False,
    omp_allow_bash: bool = False,
) -> dict[str, Any]:
    """Return honest isolation guarantee metadata and optional warning for an Investigator configuration."""
    return _capabilities.get_investigator_isolation_info(
        engine, no_shell=no_shell, omp_allow_bash=omp_allow_bash
    )

# Subscription-quota-safe default range for Codex Reviewer: `medium` handles routine/delta &
# follow-up verification cleanly (~30k-65k tok), while `high` is reserved for full milestone /
# P0 audits or explicit escalation. `xhigh` remains opt-in via `--effort xhigh` or profile override.
DEFAULT_REVIEWER_ENGINE_EFFORT_RANGES: dict[str, tuple[str, str]] = (
    _capabilities.build_default_reviewer_engine_effort_ranges()
)

DEFAULT_REVIEWER_MAX_PASSES = 2
DEFAULT_REVIEWER_MAX_LEDGER_TOKENS = 250_000
DEFAULT_BUILDER_TIMEOUT_SEC = 1800
DEFAULT_REVIEWER_TIMEOUT_SEC = 900
DEFAULT_INVESTIGATOR_TIMEOUT_SEC = 600
DEFAULT_DIRECTED_INVESTIGATOR_TIMEOUT_SEC = 300
DEFAULT_DIRECTED_INVESTIGATOR_MAX_QUERIES = 3
DEFAULT_TIMEOUT_GRACE_SEC = 10

_REAL_SUBPROCESS_RUN = subprocess.run


def resolve_builder_guidance_mode(cli_mode: str | None, bcfg: dict[str, Any] | None) -> str:
    """Resolve builder brief execution style: 'autonomous' (Rule 1 default) or 'directed' (anti-loop)."""
    raw = cli_mode if cli_mode is not None and str(cli_mode).strip() else (bcfg or {}).get("guidance_mode")
    mode = str(raw or "autonomous").strip().lower()
    if mode not in BUILDER_GUIDANCE_MODES:
        raise ValueError(
            f"Invalid builder guidance_mode {mode!r}: expected one of {BUILDER_GUIDANCE_MODES}"
        )
    return mode


def build_directed_builder_guard(
    *,
    max_sanity_checks: int = DEFAULT_DIRECTED_MAX_SANITY_CHECKS,
    max_retries: int = DEFAULT_DIRECTED_MAX_RETRIES,
) -> str:
    """Return a concise, model-agnostic anti-loop system guard for directed Builder passes."""
    sanity = max(1, int(max_sanity_checks))
    retries = max(0, int(max_retries))
    return (
        "SYSTEM GUARD: DIRECTED EXECUTION MODE (anti-loop). "
        "Follow the Orchestrator's specification, target file list, and ordered steps strictly. "
        "Do NOT free-roam, invent speculative architecture, or edit files outside the named scope "
        "unless strictly required to resolve a direct import, type, or syntax error caused by your change. "
        f"Run at most {sanity} quick sanity check(s) on the listed verification command. "
        f"If it fails, make at most {retries} focused repair attempt(s) and re-check once; "
        "if still failing or blocked, STOP immediately and report the exact failure output and changed files without looping."
    )


def resolve_investigator_guidance_mode(cli_mode: str | None, icfg: dict[str, Any] | None) -> str:
    """Resolve investigator execution style: 'autonomous' (default) or 'directed' (anti-loop read-only)."""
    raw = cli_mode if cli_mode is not None and str(cli_mode).strip() else (icfg or {}).get("guidance_mode")
    mode = str(raw or "autonomous").strip().lower()
    if mode not in BUILDER_GUIDANCE_MODES:
        raise ValueError(
            f"Invalid investigator guidance_mode {mode!r}: expected one of {BUILDER_GUIDANCE_MODES}"
        )
    return mode


def build_directed_investigator_guard(
    *,
    max_queries: int = DEFAULT_DIRECTED_INVESTIGATOR_MAX_QUERIES,
) -> str:
    """Return a concise, model-agnostic anti-loop read-only system guard for directed Investigator passes."""
    queries = max(1, int(max_queries))
    return (
        "SYSTEM GUARD: DIRECTED INVESTIGATION MODE (anti-loop, STRICTLY READ-ONLY). "
        f"Answer ONLY the named questions/targets in at most {queries} batched read-only commands/scripts. "
        "Do NOT modify, create, or delete any files, and do NOT free-roam, repeat identical queries, or overthink. "
        "If any target is missing or unverifiable, state it explicitly and STOP immediately. "
        "Return a compact evidence-backed summary with exact file:line references."
    )


def resolve_effort_range(
    role: str,
    profile: dict[str, Any] | None = None,
    engine: str | None = None,
) -> tuple[str, str] | None:
    """Resolve optional [min_effort, max_effort] range for a role/engine."""
    prof = profile or {}
    is_reviewer = role.startswith("reviewer")
    is_investigator = role == "investigator"
    if is_investigator:
        raw_inv = prof.get("investigator", {})
        section = raw_inv if isinstance(raw_inv, dict) else {}
    else:
        section = prof.get("reviewer" if is_reviewer else "builder", {})

    raw: Any = None
    if engine and isinstance(section.get("effort_ranges"), dict) and engine in section["effort_ranges"]:
        raw = section["effort_ranges"][engine]
    elif "effort_range" in section and section["effort_range"] is not None:
        raw = section["effort_range"]
    elif is_reviewer and engine in DEFAULT_REVIEWER_ENGINE_EFFORT_RANGES:
        return DEFAULT_REVIEWER_ENGINE_EFFORT_RANGES[engine]
    elif is_investigator:
        return ("low", "high")

    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError(f"Invalid effort_range {raw!r}: expected 2-item [min, max] from {EFFORT_ORDER}")
    lo, hi = str(raw[0]).strip().lower(), str(raw[1]).strip().lower()
    if lo not in EFFORT_ORDER or hi not in EFFORT_ORDER or EFFORT_ORDER.index(lo) > EFFORT_ORDER.index(hi):
        raise ValueError(f"Invalid effort_range [{lo}, {hi}]: must follow order {EFFORT_ORDER}")
    return (lo, hi)


def _apply_effort_range(
    base_effort: str,
    escalated_from: str,
    effort_range: tuple[str, str] | None,
) -> tuple[str, str]:
    """Map canonical low/medium/high workload and optional escalation onto an effort range."""
    base_rank = {"low": 0, "medium": 1, "high": 2}[base_effort]
    if effort_range is None:
        idx = base_rank
        note = ""
        if escalated_from in EFFORT_ORDER:
            esc_idx = min(len(EFFORT_ORDER) - 1, EFFORT_ORDER.index(escalated_from) + 1)
            if esc_idx > idx:
                idx = esc_idx
                note = f"escalated from {escalated_from}"
        return EFFORT_ORDER[idx], note

    lo_i = EFFORT_ORDER.index(effort_range[0])
    hi_i = EFFORT_ORDER.index(effort_range[1])
    span = EFFORT_ORDER[lo_i : hi_i + 1]
    if len(span) == 1:
        mapped = span[0]
    elif len(span) == 2:
        mapped = span[0] if base_rank == 0 else span[1]
    else:
        mapped = span[min(base_rank, len(span) - 1)]

    idx = EFFORT_ORDER.index(mapped)
    note = f"mapped to range {effort_range[0]}..{effort_range[1]}"
    if escalated_from in EFFORT_ORDER:
        esc_idx = min(hi_i, EFFORT_ORDER.index(escalated_from) + 1)
        if esc_idx > idx:
            idx = esc_idx
            note = f"escalated from {escalated_from} within {effort_range[0]}..{effort_range[1]}"
    return EFFORT_ORDER[idx], note


def merge_builder_mode(
    bcfg: dict[str, Any],
    mode: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Merge an optional named sub-mode from `builder.modes` (e.g., `playtest`)
    onto the base builder configuration while staying inside TRIAD's 3-role model.
    """
    if not mode:
        return dict(bcfg), "default"
    modes = bcfg.get("modes")
    if not isinstance(modes, dict) or mode not in modes or not isinstance(modes[mode], dict):
        avail = sorted(modes.keys()) if isinstance(modes, dict) else []
        raise ValueError(f"Unknown builder mode {mode!r} (available: {avail})")
    merged = {k: v for k, v in bcfg.items() if k != "modes"}
    merged.update(modes[mode])
    return merged, str(mode)


def _apply_role_override(
    base: dict[str, Any],
    override: dict[str, Any],
    *,
    default_engine: str = "",
) -> dict[str, Any]:
    """Merge a role sub-override cleanly without leaking stale cross-engine model/range keys."""
    merged = dict(base)
    ov = {k: v for k, v in override.items() if k not in ("passes", "fallback")}
    if "model" in ov and "default_model" not in ov:
        ov["default_model"] = ov.pop("model")
    else:
        ov.pop("model", None)

    prev_engine = str(merged.get("engine") or default_engine).strip().lower()
    next_engine = str(ov.get("engine") or "").strip().lower()
    if next_engine and prev_engine and next_engine != prev_engine:
        for stale_key in ("default_model", "effort_range", "effort_ranges", "models_by_tier", "effort_models"):
            if stale_key not in ov:
                merged.pop(stale_key, None)
    if "effort_range" in ov and "effort_ranges" not in ov:
        merged.pop("effort_ranges", None)
    if "effort_ranges" in ov and "effort_range" not in ov:
        merged.pop("effort_range", None)
    merged.update(ov)
    return merged


def merge_reviewer_pass(
    rcfg: dict[str, Any] | None,
    pass_kind: str,
    *,
    use_fallback: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Merge optional `reviewer.passes.<visual|binary>` and `fallback` overrides onto base reviewer config."""
    raw = dict(rcfg or {})
    merged = {k: v for k, v in raw.items() if k not in ("passes", "fallback")}
    pass_override_applied = False
    pass_fallback: Any = None

    passes = raw.get("passes")
    if passes is not None:
        if not isinstance(passes, dict):
            raise ValueError("Invalid reviewer.passes: expected a JSON object keyed by 'visual' and/or 'binary'")
        if pass_kind in passes and passes[pass_kind] is not None:
            pov = passes[pass_kind]
            if not isinstance(pov, dict):
                raise ValueError(f"Invalid reviewer.passes.{pass_kind}: expected a JSON object")
            pass_fallback = pov.get("fallback")
            merged = _apply_role_override(merged, pov, default_engine="codex")
            pass_override_applied = True

    fallback_cfg = pass_fallback if pass_fallback is not None else raw.get("fallback")
    has_fallback = isinstance(fallback_cfg, dict) and bool(fallback_cfg)
    if fallback_cfg is not None and not isinstance(fallback_cfg, dict):
        raise ValueError(f"Invalid reviewer fallback for pass {pass_kind!r}: expected a JSON object")

    fallback_preview: dict[str, Any] | None = None
    if has_fallback:
        fb_merged = _apply_role_override(merged, fallback_cfg, default_engine="codex")
        fb_engine = str(fb_merged.get("engine") or "codex").strip().lower()
        fallback_preview = {
            "engine": fb_engine,
            "model": fb_merged.get("default_model") or (fb_merged.get("models") or {}).get(fb_engine) or DEFAULT_ENGINE_MODELS.get(fb_engine),
            "effort_range": fb_merged.get("effort_range") or (fb_merged.get("effort_ranges") or {}).get(fb_engine),
        }

    if use_fallback:
        if not has_fallback:
            raise ValueError(f"No reviewer fallback configured for pass {pass_kind!r}")
        merged = _apply_role_override(merged, fallback_cfg, default_engine="codex")

    meta = {
        "pass_override_applied": pass_override_applied,
        "fallback_configured": has_fallback,
        "using_fallback": bool(use_fallback),
        "fallback_preview": fallback_preview,
    }
    return merged, meta


def resolve_investigator_config(
    profile: dict[str, Any],
    *,
    use_fallback: bool = False,
) -> dict[str, Any]:
    """Resolve read-only investigator configuration with full backward compatibility
    for legacy profiles that omit the optional `"investigator"` section.
    """
    prof = profile if isinstance(profile, dict) else {}
    raw_inv = prof.get("investigator")
    inv_dict = dict(raw_inv) if isinstance(raw_inv, dict) else {}
    rev_dict = prof.get("reviewer") if isinstance(prof.get("reviewer"), dict) else {}
    default_engine = str(rev_dict.get("engine") or "codex").strip().lower() or "codex"

    if not inv_dict and rev_dict:
        inherited_keys = (
            "engine",
            "default_model",
            "models",
            "codex_wsl_distro",
            "agy_wsl_distro",
            "codex_skip_git_repo_check",
        )
        for ik in inherited_keys:
            if ik in rev_dict:
                val = rev_dict[ik]
                inv_dict[ik] = dict(val) if isinstance(val, dict) else val

    fallback_cfg = inv_dict.get("fallback")
    if fallback_cfg is not None and not isinstance(fallback_cfg, dict):
        raise ValueError("Invalid investigator.fallback: expected a JSON object")
    has_fallback = isinstance(fallback_cfg, dict) and bool(fallback_cfg)

    merged = {k: v for k, v in inv_dict.items() if k != "fallback"}
    if use_fallback:
        if not has_fallback:
            raise ValueError("No investigator fallback configured")
        prev_engine = str(merged.get("engine") or default_engine).strip().lower() or "codex"
        merged = _apply_role_override(merged, fallback_cfg, default_engine=default_engine)
        fb_engine = str(merged.get("engine") or default_engine).strip().lower() or "codex"
        fb_model_raw = (
            fallback_cfg.get("default_model")
            if "default_model" in fallback_cfg
            else fallback_cfg.get("model")
        )
        fb_model = (
            str(fb_model_raw).strip()
            if fb_model_raw is not None and str(fb_model_raw).strip()
            else None
        )
        fb_models = fallback_cfg.get("models")
        fb_has_explicit_engine_model = isinstance(fb_models, dict) and bool(fb_models.get(fb_engine))
        if fb_model and not fb_has_explicit_engine_model:
            models_map = dict(merged["models"]) if isinstance(merged.get("models"), dict) else {}
            models_map[fb_engine] = fb_model
            merged["models"] = models_map
        switching_engine = fb_engine != prev_engine
        overriding_model = bool(fb_model) or fb_has_explicit_engine_model
        if "effort_models" not in fallback_cfg:
            em = merged.get("effort_models")
            if isinstance(em, dict):
                if fb_engine in em:
                    em_copy = dict(em)
                    em_copy.pop(fb_engine, None)
                    if em_copy:
                        merged["effort_models"] = em_copy
                    else:
                        merged.pop("effort_models", None)
                elif switching_engine or overriding_model:
                    merged.pop("effort_models", None)
        if "models_by_tier" not in fallback_cfg and (switching_engine or overriding_model):
            mbt = merged.get("models_by_tier")
            if isinstance(mbt, dict):
                if fb_engine in mbt:
                    mbt_copy = dict(mbt)
                    mbt_copy.pop(fb_engine, None)
                    if mbt_copy:
                        merged["models_by_tier"] = mbt_copy
                    else:
                        merged.pop("models_by_tier", None)
                elif not any(k in SUPPORTED_ENGINES for k in mbt):
                    merged.pop("models_by_tier", None)

    allowed_keys = (
        "engine",
        "default_model",
        "models",
        "effort_models",
        "models_by_tier",
        "effort_range",
        "effort_ranges",
        "timeout_sec",
        "guidance_mode",
        "directed_max_queries",
        "ephemeral",
        "codex_wsl_distro",
        "agy_wsl_distro",
        "no_shell",
        "omp_allow_bash",
        "setting_sources",
        "codex_skip_git_repo_check",
    )
    cfg: dict[str, Any] = {k: merged[k] for k in allowed_keys if k in merged}
    cfg["engine"] = str(merged.get("engine") or default_engine).strip().lower() or "codex"
    timeout_sec_explicit = "timeout_sec" in merged and merged["timeout_sec"] is not None
    cfg["timeout_sec_explicit"] = timeout_sec_explicit
    cfg["timeout_sec"] = merged["timeout_sec"] if timeout_sec_explicit else DEFAULT_INVESTIGATOR_TIMEOUT_SEC
    cfg["ephemeral"] = bool(merged.get("ephemeral", True))
    cfg["no_shell"] = bool(merged.get("no_shell", False))
    cfg["omp_allow_bash"] = bool(merged.get("omp_allow_bash", False))
    return cfg


def _parse_tier_routing_entry(key: str, val: Any) -> tuple[str, str | None] | None:
    """Parse a `models_by_tier` entry: either a model string or `{\"model\": str, \"effort\"?: str}`."""
    if isinstance(val, str) and val.strip():
        return val.strip(), None
    if isinstance(val, dict):
        model_raw = val.get("model")
        if not isinstance(model_raw, str) or not model_raw.strip():
            raise ValueError(f"Invalid models_by_tier[{key!r}] object: requires non-empty string 'model'")
        eff_raw = val.get("effort")
        eff_norm: str | None = None
        if eff_raw is not None and str(eff_raw).strip():
            eff_norm = str(eff_raw).strip().lower()
            if eff_norm not in EFFORT_ORDER:
                raise ValueError(
                    f"Invalid models_by_tier[{key!r}].effort {eff_raw!r}: expected one of {EFFORT_ORDER}"
                )
        return model_raw.strip(), eff_norm
    return None


def resolve_tier_routing(
    cli_model: str | None,
    cli_effort: str | None,
    role_cfg: dict[str, Any],
    engine: str,
    default_engine: str,
    effort: str,
    tier: str | None = None,
    *,
    mechanical_low: bool = False,
) -> tuple[str, str, bool]:
    """Resolve `(model, effective_effort, effort_remapped)` for the selected engine and routing tier.

    Supports cross-engine-safe tier routing via `models_by_tier` (canonical) or `effort_models` (alias):
      - nested: `{ "<engine>": { "low": "model" | {"model": "...", "effort": "..."} } }`
      - flat:   `{ "low": "model" | {"model": "...", "effort": "..."} }` (ONLY when `engine == configured_engine`)
    Explicit CLI `--model` / `--effort` overrides always take precedence, and `mechanical_low` never escalates above `low`.
    """
    configured_engine = str(role_cfg.get("engine") or default_engine)
    if cli_model:
        return cli_model, effort, False

    alias_map = {"micro": "low", "standard": "medium", "heavy": "high"}
    candidates: list[str] = []
    if effort:
        candidates.append(str(effort).strip().lower())
    if tier and tier != "auto":
        t_norm = str(tier).strip().lower()
        candidates.append(t_norm)
        if t_norm in alias_map:
            candidates.append(alias_map[t_norm])

    matched_model: str | None = None
    matched_effort: str | None = None
    if candidates:
        for cfg_key in ("models_by_tier", "effort_models"):
            routing = role_cfg.get(cfg_key)
            if not isinstance(routing, dict):
                continue
            tier_map: dict[str, Any] | None = None
            if isinstance(routing.get(engine), dict):
                tier_map = routing[engine]
            elif engine == configured_engine and not any(k in SUPPORTED_ENGINES for k in routing):
                flat_map = {
                    k: v
                    for k, v in routing.items()
                    if (isinstance(v, str) and v.strip()) or (isinstance(v, dict) and "model" in v)
                }
                if flat_map:
                    tier_map = flat_map
            if tier_map:
                for key in candidates:
                    if key in tier_map:
                        parsed = _parse_tier_routing_entry(key, tier_map[key])
                        if parsed is not None:
                            matched_model, matched_effort = parsed
                            break
                if matched_model:
                    break

    if matched_model:
        final_model = matched_model
    else:
        models_map = role_cfg.get("models")
        if isinstance(models_map, dict) and models_map.get(engine):
            final_model = str(models_map[engine])
        elif engine == configured_engine and role_cfg.get("default_model"):
            final_model = str(role_cfg["default_model"])
        else:
            final_model = DEFAULT_ENGINE_MODELS[engine]

    if cli_effort:
        final_effort = str(cli_effort).strip().lower()
        return final_model, final_effort, False
    final_effort = effort
    if not mechanical_low and matched_effort:
        final_effort = matched_effort
    return final_model, final_effort, (final_effort != effort)


def resolve_engine_model(
    cli_model: str | None,
    role_cfg: dict[str, Any],
    engine: str,
    default_engine: str,
    effort: str | None = None,
    tier: str | None = None,
) -> str:
    """Resolve model ID for the selected engine/effort without leaking another engine's model name."""
    model, _, _ = resolve_tier_routing(
        cli_model=cli_model,
        cli_effort=None,
        role_cfg=role_cfg,
        engine=engine,
        default_engine=default_engine,
        effort=effort or "",
        tier=tier,
    )
    return model


def validate_reviewer_images(
    pass_kind: str,
    images: list[str] | None,
    max_images: int = 8,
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
    return imgs


def format_image_read_appendix(
    images: list[str],
    tool_name: str,
    *,
    wsl_translate: bool = False,
) -> str:
    """List neutral image paths explicitly for engines that inspect images via a file-read tool."""
    lines = [
        "NEUTRAL VISUAL INPUTS:",
        f"Inspect EVERY image below using `{tool_name}` before writing your Pass 1 visual audit:",
    ]
    for img in images:
        resolved = str(pathlib.Path(img).resolve())
        if wsl_translate:
            resolved = windows_to_wsl_path(resolved)
        lines.append(f"- {resolved}")
    return "\n".join(lines)


def build_agy_readonly_settings(pass_kind: str, *, no_shell: bool = False) -> dict[str, Any]:
    """Build ephemeral Antigravity CLI permission overrides denying mutations, MCPs, and web access."""
    deny = ["write_file(*)", "mcp(*)", "read_url(*)", "execute_url(*)"]
    if pass_kind == "visual" or no_shell:
        deny.append("command(*)")
        return {"permissions": {"deny": deny}}
    return {"permissions": {"allow": ["command(*)"], "deny": deny}}


def build_agy_builder_settings() -> dict[str, Any]:
    """Build ephemeral Antigravity CLI permission overrides allowing shell commands for headless Builder runs."""
    return {"permissions": {"allow": ["command(*)"]}}


@dataclasses.dataclass
class EffortDecision:
    effort: str
    reason: str
    mixed_warning: bool
    signals: dict[str, int]
    mechanical_low: bool = False
    ambiguous: bool = False


_NEGATION_STOP_LOOKAHEAD = (
    r"(?=[.;!\n]"
    r"|\b(?:tapi|tetapi|namun|melainkan|but|instead|rather)\b"
    r"|,\s*(?:cukup|hanya|cuma|just|only|rombak|rancang|bangun|perbaiki|ubah|tambahkan|implement|fix|update|tweak|polish|refactor|migrate)\b"
    r"|$)"
)

_NEGATED_CLAUSE_PATTERNS = (
    re.compile(
        r"\b(?:do\s+not|don't|never|avoid|must\s+not|mustn't|should\s+not|"
        r"not\s+(?:a|an|just|merely|only)|"
        r"without\s+(?:modifying|changing|touching|editing|altering|refactoring|rebuilding|breaking|re-?architecting))"
        r"\b.*?" + _NEGATION_STOP_LOOKAHEAD,
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:jangan|dilarang|hindari|tidak\s+perlu|tidak\s+boleh|"
        r"bukan\s+(?:sekadar|sekedar|hanya|cuma|perbaikan|untuk|tugas|masalah)|"
        r"tanpa\s+(?:mengubah|mengganti|merubah|menyentuh|merombak|memodifikasi|menghapus))"
        r"\b.*?" + _NEGATION_STOP_LOOKAHEAD,
        re.IGNORECASE,
    ),
)


def strip_negated_clauses(text: str) -> tuple[str, int]:
    """Remove prohibition/negation clauses (e.g. 'Jangan ubah auth', 'Do NOT modify schema',
    'bukan sekadar kosmetik') while preserving affirmative constraints like 'tanpa downtime'."""
    stripped = text
    count = 0
    for pat in _NEGATED_CLAUSE_PATTERNS:
        stripped, n = pat.subn(" ", stripped)
        count += n
    return stripped, count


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


def _find_git_root(start: pathlib.Path) -> pathlib.Path | None:
    """Return the enclosing Git repository root for `start`, or None if outside Git."""
    cur = pathlib.Path(start).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / ".git").exists():
            return cand
    return None


def generate_run_id() -> str:
    """Return a globally unique, filename-safe UTC run identifier."""
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _pid_is_alive(pid: int) -> bool:
    """Cross-platform check whether process `pid` is currently alive."""
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = ctypes.get_last_error()
            # ERROR_ACCESS_DENIED (5) means the process exists but belongs to another privilege level.
            return err == 5
        try:
            exit_code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class WorkspaceLockError(RuntimeError):
    """Raised when another active TRIAD process holds the lock for the same workspace."""

    def __init__(self, lock_path: pathlib.Path, holder: dict[str, Any]) -> None:
        self.lock_path = lock_path
        self.holder = holder
        super().__init__(
            f"Workspace is locked by active TRIAD process "
            f"(pid={holder.get('pid')}, role={holder.get('role')}, run_id={holder.get('run_id')}) "
            f"at {lock_path}"
        )


class WorkspaceLock:
    """Atomic, repo-clean runtime lock enforcing single-writer & snapshot-safe review per workspace.

    Lock files live outside the Git working tree (`$TRIAD_LOCK_DIR` or `<tempdir>/triad-locks`),
    keyed by canonical Git root (or resolved workdir), so `git status` is never polluted.
    Stale locks from dead PIDs are safely reclaimed on acquire.
    """

    def __init__(
        self,
        workdir: str | pathlib.Path,
        *,
        role: str,
        engine: str,
        run_id: str,
        lock_dir: str | pathlib.Path | None = None,
    ) -> None:
        wd = pathlib.Path(workdir).expanduser().resolve()
        git_root = _find_git_root(wd)
        canonical = (git_root or wd).resolve()
        key_str = str(canonical).lower() if os.name == "nt" else str(canonical)
        digest = hashlib.sha256(key_str.encode("utf-8")).hexdigest()[:16]
        base_dir = (
            pathlib.Path(lock_dir).expanduser().resolve()
            if lock_dir
            else pathlib.Path(os.environ.get("TRIAD_LOCK_DIR") or (pathlib.Path(tempfile.gettempdir()) / "triad-locks")).resolve()
        )
        self.workdir = wd
        self.canonical_root = canonical
        self.lock_path = base_dir / f"ws-{digest}.lock"
        self.role = role
        self.engine = engine
        self.run_id = run_id
        self._acquired = False

    def acquire(self) -> dict[str, Any]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": os.getpid(),
            "role": self.role,
            "engine": self.engine,
            "run_id": self.run_id,
            "workdir": str(self.workdir),
            "canonical_root": str(self.canonical_root),
            "acquired_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        for _attempt in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                holder = self._read_holder()
                holder_pid = int(holder.get("pid") or 0)
                if holder_pid > 0 and _pid_is_alive(holder_pid):
                    raise WorkspaceLockError(self.lock_path, holder)
                # Stale lock left by a terminated process — reclaim safely.
                try:
                    self.lock_path.unlink(missing_ok=True)
                except OSError:
                    raise WorkspaceLockError(self.lock_path, holder)
                continue
            try:
                os.write(fd, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
            finally:
                os.close(fd)
            self._acquired = True
            return payload
        raise WorkspaceLockError(self.lock_path, self._read_holder())

    def _read_holder(self) -> dict[str, Any]:
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8", errors="ignore"))
            return data if isinstance(data, dict) else {"raw": str(data)}
        except (OSError, json.JSONDecodeError):
            return {"pid": 0, "role": "unknown", "run_id": "unknown"}

    def release(self) -> None:
        if not self._acquired:
            return
        self._acquired = False
        try:
            holder = self._read_holder()
            if holder.get("run_id") == self.run_id and int(holder.get("pid") or 0) == os.getpid():
                self.lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def _is_under_any(path: pathlib.Path, roots: list[pathlib.Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for r in roots:
        try:
            rp.relative_to(r.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def _run_git_bytes_safe(repo: pathlib.Path, *args: str) -> bytes | None:
    """Best-effort read-only Git call via Popen (isolated from agent CLI subprocess.run calls)."""
    try:
        proc = subprocess.Popen(
            ["git", "-C", str(repo), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, _ = proc.communicate(timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return out if isinstance(out, bytes) else str(out).encode("utf-8", errors="replace")


def capture_artifact_identity(
    workdir: str | pathlib.Path,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Capture commit/artifact identity (Git HEAD/branch/dirty + watched file SHA-256) bound to a run."""
    wd = pathlib.Path(workdir).expanduser().resolve()
    git_root = _find_git_root(wd)
    git_head: str | None = None
    git_branch: str | None = None
    git_dirty: bool | None = None

    if git_root is not None:
        raw_head = _run_git_bytes_safe(git_root, "rev-parse", "HEAD")
        if raw_head is not None:
            cand_head = raw_head.decode("utf-8", errors="ignore").strip()
            if re.fullmatch(r"[0-9a-fA-F]{40}", cand_head):
                git_head = cand_head.lower()
                raw_br = _run_git_bytes_safe(git_root, "rev-parse", "--abbrev-ref", "HEAD")
                if raw_br is not None:
                    br = raw_br.decode("utf-8", errors="ignore").strip()
                    if br and "\n" not in br and len(br) <= 200:
                        git_branch = br
                raw_st = _run_git_bytes_safe(git_root, "status", "--porcelain=v1", "-z")
                if raw_st is not None:
                    git_dirty = bool(raw_st.strip(b"\x00 \r\n"))

    guards = (profile or {}).get("guards", {})
    watch_list: list[str] = []
    for p in guards.get("watch_hashes", []) or []:
        watch_list.append(str(p))
    req_raw = guards.get("required_hashes")
    if isinstance(req_raw, dict):
        watch_list.extend(str(k) for k in req_raw.keys())
    elif isinstance(req_raw, list):
        watch_list.extend(str(x).split("=", 1)[0].strip() for x in req_raw)

    watched_hashes: dict[str, dict[str, Any]] = {}
    base_dir = git_root or wd
    for rel in dict.fromkeys(watch_list):
        if not rel:
            continue
        fp = (base_dir / rel).resolve()
        if fp.exists() and fp.is_file():
            watched_hashes[rel] = {"bytes": fp.stat().st_size, "sha256": _sha256_file(fp)}
        else:
            watched_hashes[rel] = {"missing": True}

    return {
        "workdir": str(wd),
        "git_root": str(git_root) if git_root else None,
        "git_head": git_head,
        "git_branch": git_branch,
        "git_dirty": git_dirty,
        "watched_hashes": watched_hashes,
    }


DEFAULT_IGNORED_CACHE_DIRS = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".cache",
        ".vite",
        ".turbo",
        ".next",
        "target",
        "dist",
        "build",
        "coverage",
    }
)
DEFAULT_IGNORED_SHA_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_IGNORED_WALK_CAP = 1000


def _is_ignored_cache_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").strip("/")
    if not norm:
        return False
    parts = norm.split("/")
    if any(seg in DEFAULT_IGNORED_CACHE_DIRS for seg in parts):
        return True
    low = parts[-1].lower()
    return low.endswith((".pyc", ".pyo"))


def _matches_any_watch_pattern(rel_path: str, patterns: list[str] | None) -> bool:
    if not patterns:
        return False
    norm = rel_path.replace("\\", "/").strip("/")
    if not norm:
        return False
    for pat in patterns:
        try:
            if _owned_pattern_matches_file(pat, norm) or patterns_overlap(pat, norm):
                return True
        except ValueError:
            continue
    return False


def _fingerprint_ignored_file(xy: str, fp: pathlib.Path) -> tuple[str, int | None, str | int | None]:
    try:
        st = fp.stat()
        if st.st_size > DEFAULT_IGNORED_SHA_MAX_BYTES:
            return (xy, st.st_size, st.st_mtime_ns)
        return (xy, st.st_size, _sha256_file(fp))
    except OSError:
        return (xy, None, None)


def _capture_workspace_fingerprint(
    workdir: str | pathlib.Path,
    exclude_paths: list[pathlib.Path] | None = None,
    *,
    include_ignored: bool = False,
    ignored_watch_patterns: list[str] | None = None,
) -> dict[str, Any]:
    """Capture lightweight pre/post workspace state to detect unauthorized mutations."""
    wd = pathlib.Path(workdir).expanduser().resolve()
    excludes = [p.resolve() for p in (exclude_paths or []) if p is not None]
    git_root = _find_git_root(wd)

    if git_root is not None:
        raw_head = _run_git_bytes_safe(git_root, "rev-parse", "HEAD")
        head_str = raw_head.decode("utf-8", errors="ignore").strip() if raw_head else ""
        if re.fullmatch(r"[0-9a-fA-F]{40}", head_str):
            status_args = ["status", "--porcelain=v1", "-uall", "-z"]
            if include_ignored:
                status_args.append("--ignored=matching")
            raw_st = _run_git_bytes_safe(git_root, *status_args)
            entries: dict[str, tuple[Any, ...]] = {}
            if raw_st:
                tokens = raw_st.split(b"\x00")
                if tokens and tokens[-1] == b"":
                    tokens.pop()
                i = 0
                while i < len(tokens):
                    rec = tokens[i].decode("utf-8", errors="replace")
                    i += 1
                    if len(rec) < 4:
                        continue
                    xy = rec[:2]
                    if xy == "!!" and not include_ignored:
                        continue
                    rel = rec[3:].replace("\\", "/")
                    orig: str | None = None
                    if ("R" in xy or "C" in xy) and i < len(tokens):
                        orig = tokens[i].decode("utf-8", errors="replace").replace("\\", "/")
                        i += 1
                    for cand_rel in (rel, orig):
                        if not cand_rel:
                            continue
                        fp = (git_root / cand_rel).resolve()
                        if _is_under_any(fp, excludes):
                            continue
                        if xy == "!!" and include_ignored:
                            if _is_ignored_cache_path(cand_rel) and not _matches_any_watch_pattern(cand_rel, ignored_watch_patterns):
                                continue
                            if fp.is_dir():
                                walked = 0
                                capped = False
                                for root_s, dirs, files in os.walk(fp):
                                    root_p = pathlib.Path(root_s)
                                    pruned_dirs: list[str] = []
                                    for d in dirs:
                                        dp = root_p / d
                                        if _is_under_any(dp, excludes):
                                            continue
                                        d_rel = dp.relative_to(git_root).as_posix()
                                        if d in DEFAULT_IGNORED_CACHE_DIRS and not _matches_any_watch_pattern(d_rel + "/", ignored_watch_patterns):
                                            continue
                                        pruned_dirs.append(d)
                                    dirs[:] = pruned_dirs
                                    for fn in files:
                                        child = root_p / fn
                                        if _is_under_any(child, excludes):
                                            continue
                                        child_rel = child.relative_to(git_root).as_posix()
                                        if _is_ignored_cache_path(child_rel) and not _matches_any_watch_pattern(child_rel, ignored_watch_patterns):
                                            continue
                                        walked += 1
                                        if walked > DEFAULT_IGNORED_WALK_CAP:
                                            capped = True
                                            break
                                        entries[child_rel] = _fingerprint_ignored_file(xy, child)
                                    if capped:
                                        break
                                if capped:
                                    entries[cand_rel.rstrip("/")] = (xy, "walk_capped", walked)
                                continue
                            if fp.exists() and fp.is_file():
                                entries[cand_rel] = _fingerprint_ignored_file(xy, fp)
                            else:
                                entries[cand_rel] = (xy, None, None)
                            continue
                        if fp.exists() and fp.is_file():
                            entries[cand_rel] = (xy, fp.stat().st_size, _sha256_file(fp))
                        else:
                            entries[cand_rel] = (xy, None, None)
            return {"mode": "git", "head": head_str.lower(), "entries": entries}

    # Non-Git fallback (or mocked subprocess): shallow walk up to a safe cap
    entries_fs: dict[str, tuple[int, int]] = {}
    if wd.is_dir():
        max_files = 5000
        count = 0
        for root_s, dirs, files in os.walk(wd):
            root_p = pathlib.Path(root_s)
            dirs[:] = [
                d
                for d in dirs
                if d not in (".git", "__pycache__", "node_modules", ".venv", "venv")
                and not _is_under_any(root_p / d, excludes)
            ]
            for fn in files:
                fp = root_p / fn
                if _is_under_any(fp, excludes):
                    continue
                try:
                    st = fp.stat()
                    rel = fp.resolve().relative_to(wd).as_posix()
                    entries_fs[rel] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    continue
                count += 1
                if count >= max_files:
                    break
            if count >= max_files:
                break
    return {"mode": "fs", "head": None, "entries": entries_fs}


def _diff_workspace_fingerprints(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Return sorted list of files mutated between `before` and `after` workspace snapshots."""
    if before.get("mode") != after.get("mode"):
        return []
    mutated: set[str] = set()
    if before.get("head") != after.get("head"):
        mutated.add(f"HEAD:{before.get('head')}->{after.get('head')}")
    b_ent = before.get("entries") or {}
    a_ent = after.get("entries") or {}
    for k in set(b_ent.keys()) | set(a_ent.keys()):
        if b_ent.get(k) != a_ent.get(k):
            mutated.add(k)
    return sorted(mutated)


def resolve_profile_path(
    profile_arg: str | pathlib.Path | None,
    workdir: str | pathlib.Path = ".",
    *,
    home: str | pathlib.Path | None = None,
) -> tuple[pathlib.Path | None, str]:
    """Return `(profile_file_or_None, source_label)` following deterministic precedence:

    1. `--profile auto` -> on-the-fly stack discovery
    2. explicit `--profile <path>`
    3. `$TRIAD_PROFILE` environment variable
    4. repo-local `.runtime/triad*.profile.json` (when unique)
    5. repo-local `.triad/profile.json`
    6. global default (`$TRIAD_DEFAULT_PROFILE` or `~/.config/triad/default.profile.json`)
    7. core defaults (`{}`)
    """
    if profile_arg is not None and str(profile_arg).strip().lower() == "auto":
        return None, "auto-discovered"
    if profile_arg:
        return pathlib.Path(profile_arg).expanduser().resolve(), "explicit"

    env_profile = os.environ.get("TRIAD_PROFILE", "").strip()
    if env_profile:
        return pathlib.Path(env_profile).expanduser().resolve(), "env"

    wd = pathlib.Path(workdir).expanduser().resolve()
    search_roots = [wd]
    git_root = _find_git_root(wd)
    if git_root and git_root not in search_roots:
        search_roots.append(git_root)

    for root in search_roots:
        runtime_dir = root / ".runtime"
        if runtime_dir.is_dir():
            matches = sorted(p for p in runtime_dir.glob("triad*.profile.json") if p.is_file())
            if len(matches) == 1:
                return matches[0].resolve(), "repo-runtime"
        dot_triad = root / ".triad" / "profile.json"
        if dot_triad.is_file():
            return dot_triad.resolve(), "repo-dot-triad"

    env_default = os.environ.get("TRIAD_DEFAULT_PROFILE", "").strip()
    if env_default:
        cand = pathlib.Path(env_default).expanduser().resolve()
        if cand.is_file():
            return cand, "global-default"

    resolved_home = pathlib.Path(home).expanduser().resolve() if home else pathlib.Path.home().resolve()
    global_default = resolved_home / ".config" / "triad" / "default.profile.json"
    if global_default.is_file():
        return global_default.resolve(), "global-default"

    return None, "core-defaults"


def resolve_profile(
    profile_arg: str | pathlib.Path | None,
    workdir: str | pathlib.Path = ".",
    *,
    home: str | pathlib.Path | None = None,
) -> tuple[dict[str, Any], str, pathlib.Path | None]:
    """Resolve an explicit profile path, `--profile auto` in-memory discovery,
    repo-local `.runtime/triad*.profile.json` or `.triad/profile.json`,
    global `~/.config/triad/default.profile.json`, or core defaults.
    """
    prof_path, source = resolve_profile_path(profile_arg, workdir, home=home)
    if source == "auto-discovered":
        return _auto_profile.discover_profile(workdir), "auto-discovered", pathlib.Path(workdir).resolve()
    if prof_path is not None:
        return load_profile(prof_path), source, prof_path.parent
    return {}, "core-defaults", None


def classify_effort(
    prompt_text: str,
    role: str = "builder",
    escalated_from: str = "",
    profile: dict[str, Any] | None = None,
    engine: str | None = None,
) -> EffortDecision:
    """Deterministically classify task workload into low / medium / high / xhigh / max."""
    prof = profile or {}
    signals_cfg = prof.get("effort_signals", {})

    high_patterns = DEFAULT_HIGH_PATTERNS + list(signals_cfg.get("high", []))
    med_patterns = DEFAULT_MEDIUM_PATTERNS + list(signals_cfg.get("medium", []))
    low_patterns = DEFAULT_LOW_PATTERNS + list(signals_cfg.get("low", []))
    mech_patterns = DEFAULT_MECHANICAL_PATTERNS + list(signals_cfg.get("mechanical", []))

    sanitized_raw = strip_paths_and_code_tokens(prompt_text).lower()
    sanitized, negated_stripped = strip_negated_clauses(sanitized_raw)

    high_hits = [pat for pat in high_patterns if re.search(pat, sanitized)]
    med_hits = [pat for pat in med_patterns if re.search(pat, sanitized)]
    low_hits = [pat for pat in low_patterns if re.search(pat, sanitized)]
    mech_hits = [pat for pat in mech_patterns if re.search(pat, sanitized)]

    effort = "low"
    reason = "lightweight default workload"
    mixed_warning = False
    mechanical_low = False
    ambiguous = False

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
    elif role == "investigator":
        deep_re_pattern = (
            r"\b(?:disassembl(?:e|y|er)|binary\s+(?:re|reverse|analysis)|"
            r"reverse[- ]engineer(?:ing)?|decompil(?:e|er|ation)|"
            r"ghidra|ida\s*pro|radare2?|objdump|"
            r"cross[- ]system\s+(?:race|root[- ]cause|deadlock)|"
            r"kernel\s+(?:panic|crash|dump))\b"
        )
        inv_high_pattern = (
            r"\b(?:root[- ]cause|race\s+condition|deadlock|"
            r"memory\s+(?:leak|corruption)|security\s+(?:audit|vuln|exploit)|"
            r"cross[- ]system|architectural\s+trace|call\s+graph)\b"
        )
        inv_med_pattern = (
            r"\b(?:multi[- ]file|log\s+(?:triage|analysis|scan|inspect)|"
            r"stack\s*trace|archive|tarball|zip\s+inspect|"
            r"cross[- ]module|triage|investigat(?:e|ion)|correlat(?:e|ion)|"
            r"timeline|diff\s+analysis|regression\s+hunt|bisect|"
            r"dependenc(?:y|ies)|dataflow)\b"
        )
        if re.search(deep_re_pattern, sanitized):
            effort = "high"
            reason = "deep disassembly / binary RE / cross-system investigation"
        elif high_hits or re.search(inv_high_pattern, sanitized):
            effort = "high"
            reason = "deep root-cause / race / cross-system investigation"
        elif med_hits or re.search(inv_med_pattern, sanitized):
            effort = "medium"
            reason = "multi-file / log / archive / cross-module triage"
        else:
            effort = "low"
            reason = "simple lookup / grep / single-file check"
    else:
        if high_hits:
            effort = "high"
            reason = f"high-complexity signals ({', '.join(high_hits[:3])})"
        elif med_hits:
            effort = "medium"
            reason = f"engineering/3D/system signals ({', '.join(med_hits[:4])})"
            if len(low_hits) + len(mech_hits) >= 3:
                mixed_warning = True
        elif mech_hits:
            effort = "low"
            reason = f"mandatory low effort for mechanical/zero-taste edit ({', '.join(mech_hits[:4])})"
            if not escalated_from:
                mechanical_low = True
        elif low_hits:
            effort = "low"
            reason = f"visual/cosmetic/micro-fix signals ({', '.join(low_hits[:4])})"
        else:
            meaningful_words = re.findall(r"[a-z0-9]{3,}", sanitized)
            ambiguous = True
            if len(meaningful_words) >= 5:
                effort = "medium"
                reason = (
                    "ambiguous/unrecognized non-trivial brief (zero low/mechanical signals; "
                    "defaulting safely to medium — pass --effort low if genuinely trivial)"
                )
            else:
                effort = "low"
                reason = "short unrecognized brief (ambiguous; defaulting to low)"

    effort_range = resolve_effort_range(role=role, profile=prof, engine=engine)
    if mechanical_low:
        final_effort = "low"
        if effort_range and effort_range[0] != "low":
            reason = f"{reason} [enforced low across any model/engine; overrides {effort_range[0]}..{effort_range[1]} floor]"
    else:
        final_effort, range_note = _apply_effort_range(effort, escalated_from, effort_range)
        if (
            role == "investigator"
            and reason == "deep disassembly / binary RE / cross-system investigation"
            and effort_range is not None
            and EFFORT_ORDER.index(effort_range[1]) >= EFFORT_ORDER.index("xhigh")
            and EFFORT_ORDER.index(final_effort) < EFFORT_ORDER.index("xhigh")
        ):
            final_effort = "xhigh"
            range_note = f"promoted to xhigh within {effort_range[0]}..{effort_range[1]}"
        if range_note:
            reason = f"{range_note} ({reason})"

    return EffortDecision(
        effort=final_effort,
        reason=reason,
        mixed_warning=mixed_warning,
        signals={
            "high": len(high_hits),
            "medium": len(med_hits),
            "low": len(low_hits),
            "mechanical": len(mech_hits),
            "negated_clauses": negated_stripped,
        },
        mechanical_low=mechanical_low,
        ambiguous=ambiguous,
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
    usage_info: dict[str, Any] = {}
    session_id: str | None = None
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
            raw_sid = str(obj.get("session_id") or "").strip()
            if raw_sid:
                session_id = raw_sid
            init_info = {
                "model": obj.get("model"),
                "tools": len(obj.get("tools", [])),
                "slash_commands": len(obj.get("slash_commands", [])),
                "skills": len(obj.get("skills", [])),
                "mcp_servers": len(obj.get("mcp_servers", [])),
                **({"session_id": raw_sid} if raw_sid else {}),
            }
        elif t == "assistant":
            for block in obj.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    tool_calls += 1
                    if "save" in str(block.get("name", "")).lower():
                        save_calls += 1
        elif t == "result":
            raw_sid = str(obj.get("session_id") or "").strip()
            if raw_sid:
                session_id = raw_sid
            raw_usage = obj.get("usage")
            if isinstance(raw_usage, dict):
                usage_info = dict(raw_usage)
            result_info = {
                "subtype": obj.get("subtype"),
                "is_error": bool(obj.get("is_error", False)),
                "turns": obj.get("num_turns"),
                "cost_usd": obj.get("total_cost_usd"),
                "result": obj.get("result", ""),
                **({"session_id": raw_sid} if raw_sid else {}),
            }

    tokens_total: int | None = None
    if usage_info:
        if isinstance(usage_info.get("total_tokens"), (int, float)) and not isinstance(usage_info.get("total_tokens"), bool):
            tokens_total = int(usage_info["total_tokens"])
        else:
            parts = [
                int(usage_info[k])
                for k in (
                    "input_tokens",
                    "output_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                )
                if isinstance(usage_info.get(k), (int, float)) and not isinstance(usage_info.get(k), bool)
            ]
            if parts:
                tokens_total = sum(parts)

    out: dict[str, Any] = {
        "init": init_info,
        "result": result_info,
        "tool_calls": tool_calls,
        "save_calls": save_calls,
        "tokens": tokens_total,
        "usage": usage_info,
    }
    if session_id:
        out["session_id"] = session_id
    return out


QUOTA_ERROR_PATTERNS = (
    re.compile(r"(?:you['’]ve\s+hit\s+your\s+(?:usage\s+)?limit|usage\s+limit\s+(?:reached|exceeded))", re.IGNORECASE),
    re.compile(r"\b(?:resource_exhausted|insufficient_quota|quota\s+exceeded)\b", re.IGNORECASE),
    re.compile(r"\b(?:http[/ ]?1?\.?\d?\s*)?429\b[^\n]{0,80}\b(?:too\s+many\s+requests|rate[\s_-]?limit|quota|exhausted)\b", re.IGNORECASE),
    re.compile(r"\b(?:rate[\s_-]?limit\s+(?:exceeded|reached|error)|too\s+many\s+requests|credit\s+balance\s+is\s+too\s+low)\b", re.IGNORECASE),
)

CONTENT_FILTER_ERROR_PATTERNS = (
    re.compile(r"flagged\s+for\s+possible\s+cybersecurity\s+risk", re.IGNORECASE),
    re.compile(r"\b(?:content[\s_-]?filter|policy[\s_-]?violation)\b", re.IGNORECASE),
    re.compile(r"violates?\s+(?:our\s+)?(?:usage|safety|content)\s+polic", re.IGNORECASE),
)

NETWORK_ERROR_PATTERNS = (
    re.compile(r"\b(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN)\b"),
    re.compile(
        r"\b(?:connection\s+reset|connection\s+refused|"
        r"temporary\s+failure\s+in\s+name\s+resolution|"
        r"network\s+is\s+unreachable|failed\s+to\s+connect|"
        r"(?:tls|ssl)\s+handshake\s+(?:failed|error|timeout|timed\s+out)|"
        r"502\s+bad\s+gateway|503\s+service\s+unavailable|"
        r"504\s+gateway\s+timeout|upstream\s+connect\s+error)\b",
        re.IGNORECASE,
    ),
)

RETRY_HINT_PATTERN = re.compile(
    r"(?:"
    r"try\s+again\s+(?:at|in|after)\s+[^\n\r.!?;\"\\}]+"
    r"|retry\s+(?:in|after)\s+[^\n\r.!?;\"\\}]+"
    r"|resets?\s+(?:at|in)\s+[^\n\r.!?;\"\\}]+"
    r"|resets?\s+\d[^\n\r.!?;\"\\}]*"
    r")",
    re.IGNORECASE,
)


def detect_quota_error(raw: bytes | str) -> dict[str, Any]:
    """Detect CLI quota/rate-limit failures across claude/codex/agy/omp logs and extract any retry hint."""
    txt = decode_cli_log(raw) if isinstance(raw, (bytes, bytearray)) else str(raw)
    tail = txt[-12000:] if len(txt) > 12000 else txt
    for pat in QUOTA_ERROR_PATTERNS:
        m = pat.search(tail)
        if m:
            out: dict[str, Any] = {"error_kind": "quota_exceeded"}
            # Search near the match first, then tail, for a concrete retry window hint
            window = tail[max(0, m.start() - 120) : min(len(tail), m.end() + 240)]
            hm = RETRY_HINT_PATTERN.search(window) or RETRY_HINT_PATTERN.search(tail)
            if hm:
                out["retry_hint"] = hm.group(0).strip()
            return out
    return {}


def detect_content_filter_error(raw: bytes | str) -> dict[str, Any]:
    """Detect upstream safety/cybersecurity content-filter aborts so Orchestrators rephrase instead of blindly retrying."""
    txt = decode_cli_log(raw) if isinstance(raw, (bytes, bytearray)) else str(raw)
    tail = txt[-12000:] if len(txt) > 12000 else txt
    for pat in CONTENT_FILTER_ERROR_PATTERNS:
        if pat.search(tail):
            return {
                "error_kind": "content_filter",
                "retry_hint": "rephrase prompt to avoid raw exploit/ADS/attack syntax before retrying",
            }
    return {}


def detect_network_error(raw: bytes | str) -> dict[str, Any]:
    """Detect transient network/transport failures separately from quota, content-filter, and tool errors."""
    txt = decode_cli_log(raw) if isinstance(raw, (bytes, bytearray)) else str(raw)
    tail = txt[-12000:] if len(txt) > 12000 else txt
    for pat in NETWORK_ERROR_PATTERNS:
        m = pat.search(tail)
        if m:
            out: dict[str, Any] = {"error_kind": "network_error"}
            window = tail[max(0, m.start() - 120) : min(len(tail), m.end() + 240)]
            hm = RETRY_HINT_PATTERN.search(window) or RETRY_HINT_PATTERN.search(tail)
            out["retry_hint"] = (
                hm.group(0).strip()
                if hm
                else "transient network/transport failure; verify connectivity before retrying"
            )
            return out
    return {}


def parse_codex_log(
    raw: bytes,
    out_md_path: pathlib.Path | None = None,
    *,
    run_failed: bool = False,
) -> dict[str, Any]:
    txt = decode_cli_log(raw).replace("\r\n", "\n")
    toks = re.findall(r"tokens used\s+([\d,]+)", txt)
    tokens_int = int(toks[-1].replace(",", "")) if toks else None
    stop_hooks = len(re.findall(r"hook:\s+Stop", txt))
    mcp_calls = len(re.findall(r"(?:^|\n)mcp:\s+", txt))

    parts = re.split(r"(?:^|\n)codex\n", txt)
    blocks: list[str] = []
    for part in parts[1:]:
        chunk = re.split(r"\n(?:tokens used|exec\n|hook: |thinking\n)", part, maxsplit=1)[0].strip()
        if chunk:
            blocks.append(chunk)

    has_live_codex_activity = (tokens_int is not None) or bool(blocks)
    if (
        stop_hooks == 0
        and has_live_codex_activity
        and out_md_path
        and out_md_path.exists()
        and out_md_path.stat().st_size > 0
    ):
        candidate_final_text = out_md_path.read_text(encoding="utf-8", errors="ignore").strip()
    else:
        candidate_final_text = max(blocks, key=len) if blocks else ""

    err_info = detect_quota_error(txt) or detect_content_filter_error(txt)
    if not err_info and (run_failed or not candidate_final_text.strip()):
        err_info = detect_network_error(txt)
    is_error = bool(run_failed or err_info)

    if is_error:
        # Never reuse an existing/stale out_md file as a valid verdict when the run failed or hit quota/filter.
        final_text = ""
    else:
        final_text = candidate_final_text

    return {
        "tokens": tokens_int,
        "stop_hooks": stop_hooks,
        "mcp_calls": mcp_calls,
        "final_text": final_text,
        "is_error": is_error,
        "error_info": err_info,
    }


def parse_agy_stream(raw: bytes) -> dict[str, Any]:
    """Parse NDJSON output emitted by `agy --output-format stream-json`."""
    txt = decode_cli_log(raw)
    init_info: dict[str, Any] = {}
    result_info: dict[str, Any] = {}
    usage: dict[str, Any] = {}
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
        ev = obj.get("event")
        if ev == "init":
            payload = obj.get("init") or {}
            init_info = {
                "cwd": payload.get("cwd"),
                "tools": len(payload.get("tools", [])),
                "permission_mode": payload.get("permission_mode"),
                "model": payload.get("model"),
                "agent": payload.get("agent"),
            }
        elif ev == "step_update":
            su = obj.get("step_update") or {}
            if su.get("step_type") == "tool" and su.get("state") == "DONE":
                tool_calls += 1
                tname = str(su.get("tool_name") or (su.get("tool_info") or {}).get("name") or "")
                if "save" in tname.lower():
                    save_calls += 1
        elif ev == "result":
            res = obj.get("result") or {}
            status = str(res.get("status") or "")
            usage = dict(res.get("usage") or {})
            result_info = {
                "conversation_id": res.get("conversation_id"),
                "status": status,
                "is_error": status != "SUCCESS",
                "turns": res.get("num_turns"),
                "duration_seconds": res.get("duration_seconds"),
                "error": res.get("error"),
                "result": res.get("response", ""),
            }

    conv_id = str(result_info.get("conversation_id") or "").strip()
    out: dict[str, Any] = {
        "init": init_info,
        "result": result_info,
        "tool_calls": tool_calls,
        "save_calls": save_calls,
        "tokens": usage.get("total_tokens"),
        "usage": usage,
    }
    if conv_id:
        out["conversation_id"] = conv_id
    return out


def _normalize_omp_tools(
    tools: list[str] | tuple[str, ...] | None,
    fallback: tuple[str, ...] = OMP_BUILDER_DEFAULT_TOOLS,
) -> list[str]:
    """Normalize tool allow-lists (including PascalCase Claude names) to valid OMP built-in tool names."""
    if not tools:
        return list(fallback)
    out: list[str] = []
    seen: set[str] = set()
    for raw in tools:
        tok = str(raw).strip().lower()
        if tok in OMP_KNOWN_BUILTIN_TOOLS and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out or list(fallback)


def parse_omp_stream(raw: bytes) -> dict[str, Any]:
    """Parse NDJSON output emitted by `omp -p --mode json`."""
    txt = decode_cli_log(raw)
    init_info: dict[str, Any] = {}
    turns = 0
    tool_calls = 0
    save_calls = 0
    total_input = 0
    total_output = 0
    total_cache_read = 0
    total_cache_write = 0
    total_tokens = 0
    total_cost = 0.0
    saw_usage = False
    last_text = ""
    stop_reason = ""
    error_msg: str | None = None
    turn_end_seen = False

    def _consume_assistant_msg(msg: dict[str, Any]) -> None:
        nonlocal total_input, total_output, total_cache_read, total_cache_write
        nonlocal total_tokens, total_cost, saw_usage, last_text, stop_reason, error_msg
        if msg.get("model") and not init_info.get("model"):
            init_info["model"] = msg.get("model")
        if msg.get("provider") and not init_info.get("provider"):
            init_info["provider"] = msg.get("provider")
        if msg.get("api") and not init_info.get("api"):
            init_info["api"] = msg.get("api")

        usage = msg.get("usage")
        if isinstance(usage, dict):
            u_in = int(usage.get("input") or 0)
            u_out = int(usage.get("output") or 0)
            u_cr = int(usage.get("cacheRead") or 0)
            u_cw = int(usage.get("cacheWrite") or 0)
            u_tot = int(usage.get("totalTokens") or (u_in + u_out + u_cr + u_cw))
            if u_tot or u_in or u_out:
                saw_usage = True
            total_input += u_in
            total_output += u_out
            total_cache_read += u_cr
            total_cache_write += u_cw
            total_tokens += u_tot
            cost_obj = usage.get("cost")
            if isinstance(cost_obj, dict) and cost_obj.get("total") is not None:
                total_cost += float(cost_obj.get("total") or 0.0)

        text_parts: list[str] = []
        for block in msg.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                piece = str(block.get("text") or "")
                if piece:
                    text_parts.append(piece)
        if text_parts:
            last_text = "".join(text_parts).strip()

        if msg.get("stopReason"):
            stop_reason = str(msg.get("stopReason"))
        if msg.get("errorMessage"):
            error_msg = str(msg.get("errorMessage"))

    agent_end_messages: list[dict[str, Any]] = []
    for line in txt.splitlines():
        s = line.strip().lstrip("\ufeff")
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        t = obj.get("type")
        if t == "session":
            init_info["session_id"] = obj.get("id")
            init_info["cwd"] = obj.get("cwd")
        elif t == "tool_execution_end":
            tool_calls += 1
            tname = str(obj.get("toolName") or "")
            if "save" in tname.lower():
                save_calls += 1
        elif t == "turn_end":
            msg = obj.get("message")
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                turn_end_seen = True
                turns += 1
                _consume_assistant_msg(msg)
        elif t == "agent_end":
            msgs = obj.get("messages")
            if isinstance(msgs, list):
                agent_end_messages = [m for m in msgs if isinstance(m, dict)]

    # Fallback if a stream only emitted agent_end without turn_end events
    if not turn_end_seen and agent_end_messages:
        for msg in agent_end_messages:
            if msg.get("role") == "assistant":
                turns += 1
                _consume_assistant_msg(msg)

    is_error = (stop_reason == "error") or bool(error_msg)
    usage_summary = {
        "input_tokens": total_input,
        "output_tokens": total_output,
        "cache_read_tokens": total_cache_read,
        "cache_write_tokens": total_cache_write,
        "total_tokens": total_tokens,
    }
    sess_id = str(init_info.get("session_id") or "").strip()
    out: dict[str, Any] = {
        "init": init_info,
        "result": {
            "stop_reason": stop_reason,
            "is_error": is_error,
            "turns": turns,
            "cost_usd": round(total_cost, 6) if saw_usage else None,
            "error": error_msg,
            "result": last_text,
        },
        "tool_calls": tool_calls,
        "save_calls": save_calls,
        "tokens": total_tokens if saw_usage else None,
        "usage": usage_summary if saw_usage else {},
    }
    if sess_id:
        out["session_id"] = sess_id
    return out


def _resolve_windows_native_codex(npm_dir: pathlib.Path) -> pathlib.Path | None:
    """Locate the direct native Windows `codex.exe` inside an npm `@openai/codex` install.

    Invoking `codex.cmd` routes through `cmd.exe`, which splits/mangles `-c` TOML overrides
    containing spaces, quotes, or brackets (such as inline `mcp_servers.*` args).
    """
    pkg_nm = npm_dir / "node_modules" / "@openai" / "codex" / "node_modules"
    arch = platform.machine().lower()
    targets = (
        (("codex-win32-arm64", "aarch64-pc-windows-msvc"), ("codex-win32-x64", "x86_64-pc-windows-msvc"))
        if arch in ("arm64", "aarch64")
        else (("codex-win32-x64", "x86_64-pc-windows-msvc"), ("codex-win32-arm64", "aarch64-pc-windows-msvc"))
    )
    for pkg, triple in targets:
        cand = pkg_nm / "@openai" / pkg / "vendor" / triple / "bin" / "codex.exe"
        if cand.is_file():
            return cand
    return None


def resolve_executable(name: str, env_override: str = "") -> str:
    if env_override and os.environ.get(env_override):
        return os.environ[env_override]
    is_win = platform.system() == "Windows"
    found = shutil.which(name)
    if found:
        if is_win and name == "codex" and pathlib.Path(found).suffix.lower() in (".cmd", ".bat", ".ps1"):
            native = _resolve_windows_native_codex(pathlib.Path(found).parent)
            if native is not None:
                return str(native)
        return found
    if is_win:
        if name == "claude":
            cand = pathlib.Path.home() / ".local" / "bin" / "claude.exe"
            if cand.exists():
                return str(cand)
        if name == "codex":
            npm_dir = pathlib.Path(os.environ.get("APPDATA", "")) / "npm"
            native = _resolve_windows_native_codex(npm_dir)
            if native is not None:
                return str(native)
            cand = npm_dir / "codex.cmd"
            if cand.exists():
                return str(cand)
        if name == "agy":
            for cand in (
                pathlib.Path.home() / ".gemini" / "bin" / "agy.exe",
                pathlib.Path.home() / ".local" / "bin" / "agy.exe",
                pathlib.Path(os.environ.get("APPDATA", "")) / "npm" / "agy.cmd",
            ):
                if cand.exists():
                    return str(cand)
        if name == "omp":
            for cand in (
                pathlib.Path.home() / ".bun" / "bin" / "omp.exe",
                pathlib.Path.home() / ".local" / "bin" / "omp.exe",
            ):
                if cand.exists():
                    return str(cand)
    elif name == "agy":
        for cand in (
            pathlib.Path.home() / ".gemini" / "bin" / "agy",
            pathlib.Path.home() / ".local" / "bin" / "agy",
        ):
            if cand.exists():
                return str(cand)
    elif name == "omp":
        for cand in (
            pathlib.Path.home() / ".bun" / "bin" / "omp",
            pathlib.Path.home() / ".local" / "bin" / "omp",
        ):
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
    setting_sources: str | None = None,
    safe_mode: bool = False,
    permission_mode: str | None = None,
    permission_prompts: str | None = None,
    no_session_persistence: bool = False,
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
    if safe_mode:
        cmd.append("--safe-mode")
    if setting_sources:
        cmd += ["--setting-sources", setting_sources]
    if permission_mode:
        cmd += ["--permission-mode", permission_mode]
    if permission_prompts:
        cmd += ["--permission-prompts", permission_prompts]
    if no_session_persistence:
        cmd.append("--no-session-persistence")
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


def build_claude_reviewer_command(
    *,
    model: str,
    effort: str,
    pass_kind: str,
    images: list[str] | None = None,
    max_images: int = 8,
    ephemeral: bool = True,
    claude_exe: str | None = None,
) -> list[str]:
    """Build strictly read-only, safe-mode Claude CLI Reviewer command."""
    validate_reviewer_images(pass_kind, images, max_images)
    if pass_kind == "visual":
        allowed = ["Read", "Glob", "Grep"]
        disallowed = ["Edit", "Write", "NotebookEdit", "Bash", "WebFetch", "WebSearch"]
    else:
        allowed = ["Read", "Glob", "Grep", "Bash"]
        disallowed = ["Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch"]
    return build_claude_command(
        model=model,
        effort=effort,
        mcp_config=None,
        allowed_tools=allowed,
        disallowed_tools=disallowed,
        strict_mcp=True,
        no_chrome=True,
        disable_slash_commands=True,
        safe_mode=True,
        permission_mode="plan",
        permission_prompts="none",
        no_session_persistence=ephemeral,
        claude_exe=claude_exe,
    )


def build_claude_investigator_command(
    *,
    model: str,
    effort: str,
    no_shell: bool = False,
    ephemeral: bool = True,
    setting_sources: str | None = None,
    claude_exe: str | None = None,
) -> list[str]:
    """Build strictly read-only, safe-mode Claude CLI Investigator command."""
    allowed = ["Read", "Glob", "Grep"] if no_shell else ["Read", "Glob", "Grep", "Bash"]
    disallowed = ["Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch"] + (["Bash"] if no_shell else [])
    return build_claude_command(
        model=model,
        effort=effort,
        mcp_config=None,
        allowed_tools=allowed,
        disallowed_tools=disallowed,
        strict_mcp=True,
        no_chrome=True,
        disable_slash_commands=True,
        setting_sources=setting_sources,
        safe_mode=True,
        permission_mode="plan",
        permission_prompts="none",
        no_session_persistence=ephemeral,
        claude_exe=claude_exe,
    )


def build_codex_command(
    *,
    model: str,
    effort: str,
    workdir: str,
    out_md: str,
    pass_kind: str,
    images: list[str] | None = None,
    max_images: int = 8,
    ephemeral: bool = True,
    is_windows: bool | None = None,
    codex_exe: str | None = None,
    wsl_distro: str | None = None,
    wsl_cwd: str | None = None,
    skip_git_repo_check: bool = False,
    run_id: str | None = None,
) -> list[str]:
    imgs = validate_reviewer_images(pass_kind, images, max_images)
    use_wsl = bool(wsl_distro)
    exe = _resolve_wsl_codex_exe(codex_exe) if use_wsl else (codex_exe or resolve_executable("codex", "TRIAD_CODEX_EXE"))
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
    if skip_git_repo_check:
        cmd.insert(2, "--skip-git-repo-check")
    if win and not use_wsl:
        cmd += ["-c", 'windows.sandbox="unelevated"']
    cmd += [
        "-s",
        "read-only",
    ]
    if ephemeral:
        cmd.append("--ephemeral")
    cmd += [
        "-C",
        _to_wsl_abs_path(workdir) if use_wsl else workdir,
        "-o",
        _to_wsl_abs_path(out_md) if use_wsl else out_md,
    ]
    for img in imgs:
        cmd += ["-i", _to_wsl_abs_path(img) if use_wsl else img]
    cmd.append("-")
    return wrap_wsl_command(cmd, wsl_distro=str(wsl_distro), wsl_cwd=wsl_cwd or workdir, run_id=run_id) if use_wsl else cmd


def _toml_key(segment: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]+", segment):
        return segment
    return json.dumps(segment)


def build_codex_mcp_overrides(
    *,
    mcp_servers: dict[str, dict[str, Any]] | None = None,
    mcp_config: str | None = None,
    allowed_tools: list[str] | None = None,
    disallowed_tools: list[str] | None = None,
    auto_approve_tools: bool = True,
    wsl_translate: bool = False,
) -> list[str]:
    """Translate profile `codex_mcp_servers` or standard `mcp_config` JSON into Codex `-c` flags.

    Keeps `--ignore-user-config` isolation intact while injecting only the declared MCP servers,
    narrowing `enabled_tools` from explicit server specs or `mcp__<server>__<tool>` allowlists,
    and emitting per-tool `approval_mode="approve"` so `approval_policy="never"` permits
    explicitly allowlisted MCP tool calls.
    """
    servers: dict[str, dict[str, Any]] = {}
    if isinstance(mcp_servers, dict) and mcp_servers:
        for sname, spec in mcp_servers.items():
            if isinstance(spec, dict):
                servers[str(sname)] = dict(spec)
    elif mcp_config:
        cfg_path = pathlib.Path(mcp_config)
        if cfg_path.is_file():
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            raw_servers = raw.get("mcpServers") or raw.get("mcp_servers") or {}
            if isinstance(raw_servers, dict):
                for sname, spec in raw_servers.items():
                    if isinstance(spec, dict):
                        servers[str(sname)] = dict(spec)

    if not servers:
        return []

    allow_by_server: dict[str, list[str]] = {}
    for entry in (allowed_tools or []):
        m = re.fullmatch(r"mcp__([^_](?:.*[^_])?)__([A-Za-z0-9_.-]+)", str(entry).strip())
        if m:
            allow_by_server.setdefault(m.group(1), []).append(m.group(2))

    deny_by_server: dict[str, set[str]] = {}
    for entry in (disallowed_tools or []):
        m = re.fullmatch(r"mcp__([^_](?:.*[^_])?)__([A-Za-z0-9_.-]+)", str(entry).strip())
        if m:
            deny_by_server.setdefault(m.group(1), set()).add(m.group(2))

    overrides: list[str] = []
    for sname, spec in servers.items():
        prefix = f"mcp_servers.{_toml_key(sname)}"
        if spec.get("command"):
            cmd_val = os.path.expandvars(str(spec["command"]))
            overrides += ["-c", f"{prefix}.command={json.dumps(cmd_val)}"]
        if spec.get("url"):
            overrides += ["-c", f"{prefix}.url={json.dumps(str(spec['url']))}"]
        if isinstance(spec.get("args"), list):
            expand_args = bool(spec.get("expand_env", False))
            arg_list = [
                os.path.expandvars(str(a)) if expand_args else str(a)
                for a in spec["args"]
            ]
            overrides += ["-c", f"{prefix}.args={json.dumps(arg_list)}"]
        if spec.get("cwd"):
            cwd_val = os.path.expandvars(str(spec["cwd"]))
            if wsl_translate:
                cwd_val = _to_wsl_abs_path(cwd_val)
            overrides += ["-c", f"{prefix}.cwd={json.dumps(cwd_val)}"]
        env_map = spec.get("env")
        if isinstance(env_map, dict):
            for ek, ev in env_map.items():
                overrides += ["-c", f"{prefix}.env.{_toml_key(str(ek))}={json.dumps(str(ev))}"]

        denied = deny_by_server.get(sname, set())
        explicit_enabled = spec.get("enabled_tools")
        if isinstance(explicit_enabled, list):
            enabled_tools = [str(t) for t in explicit_enabled if str(t) not in denied]
        else:
            enabled_tools = [t for t in allow_by_server.get(sname, []) if t not in denied]

        if enabled_tools:
            # Preserve order while deduplicating.
            deduped = list(dict.fromkeys(enabled_tools))
            overrides += ["-c", f"{prefix}.enabled_tools={json.dumps(deduped)}"]
            approval_mode = str(spec.get("tool_approval_mode", "approve")).strip()
            explicit_approve = spec.get("approve_tools")
            if isinstance(explicit_approve, list):
                approve_list = [str(t) for t in explicit_approve if str(t) not in denied]
            elif auto_approve_tools and approval_mode:
                approve_list = deduped
            else:
                approve_list = []
            for tool_name in dict.fromkeys(approve_list):
                overrides += [
                    "-c",
                    f"{prefix}.tools.{_toml_key(tool_name)}.approval_mode={json.dumps(approval_mode)}",
                ]

    return overrides


def build_codex_builder_command(
    *,
    model: str,
    effort: str,
    workdir: str,
    out_md: str,
    ignore_user_config: bool = True,
    ephemeral: bool = True,
    is_windows: bool | None = None,
    codex_exe: str | None = None,
    mcp_servers: dict[str, dict[str, Any]] | None = None,
    mcp_config: str | None = None,
    allowed_tools: list[str] | None = None,
    disallowed_tools: list[str] | None = None,
    auto_approve_mcp_tools: bool = True,
    wsl_distro: str | None = None,
    wsl_cwd: str | None = None,
    skip_git_repo_check: bool = False,
    run_id: str | None = None,
) -> list[str]:
    """Build writable Codex CLI Builder command (`-s workspace-write`)."""
    use_wsl = bool(wsl_distro)
    exe = _resolve_wsl_codex_exe(codex_exe) if use_wsl else (codex_exe or resolve_executable("codex", "TRIAD_CODEX_EXE"))
    win = (platform.system() == "Windows") if is_windows is None else is_windows
    cmd = [exe, "exec"]
    if skip_git_repo_check:
        cmd.append("--skip-git-repo-check")
    if ignore_user_config:
        cmd.append("--ignore-user-config")
    cmd += [
        "-m",
        model,
        "--effort",
        effort,
        "-c",
        'approval_policy="never"',
    ]
    if win and not use_wsl:
        cmd += ["-c", 'windows.sandbox="unelevated"']
    cmd += build_codex_mcp_overrides(
        mcp_servers=mcp_servers,
        mcp_config=mcp_config,
        allowed_tools=allowed_tools,
        disallowed_tools=disallowed_tools,
        auto_approve_tools=auto_approve_mcp_tools,
        wsl_translate=use_wsl,
    )
    cmd += ["-s", "workspace-write"]
    if ephemeral:
        cmd.append("--ephemeral")
    cmd += ["-C", _to_wsl_abs_path(workdir) if use_wsl else workdir, "-o", _to_wsl_abs_path(out_md) if use_wsl else out_md, "-"]
    return wrap_wsl_command(cmd, wsl_distro=str(wsl_distro), wsl_cwd=wsl_cwd or workdir, run_id=run_id) if use_wsl else cmd


def _to_wsl_abs_path(path_str: str) -> str:
    value = str(path_str)
    if value.startswith("/"):
        return value
    if re.match(r"^[A-Za-z]:[\\/]", value):
        return windows_to_wsl_path(value)
    return windows_to_wsl_path(str(pathlib.Path(value).resolve()))


def _resolve_wsl_codex_exe(codex_exe: str | None) -> str:
    def safe(value: str | None) -> bool:
        s = str(value or "")
        return bool(s) and not re.match(r"^[A-Za-z]:", s) and not s.lower().endswith((".exe", ".cmd", ".bat")) and "\\" not in s
    if safe(codex_exe):
        return str(codex_exe)
    for key in ("TRIAD_WSL_CODEX_EXE", "TRIAD_CODEX_EXE"):
        candidate = os.environ.get(key)
        if safe(candidate):
            return str(candidate)
    return "codex"


def windows_to_wsl_path(path_str: str) -> str:
    """Convert a Windows drive path (e.g. `D:\\foo\\bar`) to its WSL `/mnt/<drive>/...` path."""
    s = str(path_str).strip()
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", s)
    if not m:
        return s
    drive = m.group(1).lower()
    rest = m.group(2).replace("\\", "/")
    return f"/mnt/{drive}/{rest}"


def wrap_wsl_command(inner_cmd: list[str], *, wsl_distro: str, wsl_cwd: str | None = None,
                     run_id: str | None = None, extra_path: str = "$HOME/.gemini/bin:$HOME/.local/bin") -> list[str]:
    if run_id:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", str(run_id)):
            raise ValueError("invalid run_id")
        script = f'export PATH="{extra_path}:$PATH"; export TRIAD_RUN_ID={shlex.quote(str(run_id))}; exec "$@"'
    else:
        script = f'export PATH="{extra_path}:$PATH"; exec "$@"'
    cmd = ["wsl", "-d", str(wsl_distro)]
    if wsl_cwd:
        cmd += ["--cd", _to_wsl_abs_path(wsl_cwd)]
    return cmd + ["-e", "bash", "-lc", script, "_", *inner_cmd]


def _resolve_wsl_distro(
    cli_val: Any,
    cfg: dict[str, Any],
    cfg_key: str,
    env_key: str,
) -> str | None:
    """Resolve optional WSL distro with explicit CLI/profile opt-out precedence.

    Precedence:
      1. Explicit CLI flag (`--codex-wsl-distro`): `""` or `False` disables WSL even if env is set.
      2. Explicit profile key (`cfg[cfg_key]`): `False` or `""` disables WSL even if env is set;
         `None` (or key absent) falls through to `os.environ[env_key]`.
      3. Environment variable `env_key`.
    """
    if cli_val is not None:
        if cli_val is False:
            return None
        s = str(cli_val).strip()
        return s or None
    if cfg_key in cfg:
        pval = cfg.get(cfg_key)
        if pval is False:
            return None
        if isinstance(pval, str):
            s = pval.strip()
            return s or None
        if pval is not None:
            s = str(pval).strip()
            return s or None
    env_val = str(os.environ.get(env_key, "") or "").strip()
    return env_val or None


def cleanup_wsl_run_processes(wsl_distro: str, run_id: str, *, grace_sec: int = 2) -> dict[str, Any]:
    if not str(wsl_distro).strip():
        return {"ok": False, "killed": [], "error": "invalid_distro"}
    if not re.fullmatch(r"[A-Za-z0-9._-]+", str(run_id)):
        return {"ok": False, "killed": [], "error": "invalid_run_id"}
    token = shlex.quote("TRIAD_RUN_ID=" + str(run_id))
    grace = min(2, max(1, int(grace_sec)))
    script = f'''target={token}
pids=""
for f in /proc/[0-9]*/environ; do
  [ -r "$f" ] || continue
  pid=${{f#/proc/}}; pid=${{pid%/environ}}
  [ "$pid" = "$$" ] || [ "$pid" = "$PPID" ] && continue
  if tr '\\000' '\\n' < "$f" 2>/dev/null | grep -Fqx -- "$target"; then pids="$pids $pid"; kill -TERM "$pid" 2>/dev/null || :; fi
done
[ -n "$pids" ] && sleep {grace}
for pid in $pids; do
  f="/proc/$pid/environ"
  if [ -r "$f" ] && tr '\\000' '\\n' < "$f" 2>/dev/null | grep -Fqx -- "$target"; then kill -KILL "$pid" 2>/dev/null || :; fi
  printf 'KILLED:%s\\n' "$pid"
done'''
    try:
        res = subprocess.run(["wsl", "-d", str(wsl_distro), "-e", "bash", "-lc", script], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=15, check=False)
        output = _coerce_bytes(res.stdout).decode("utf-8", errors="replace")
        pids = [int(m.group(1)) for line in output.splitlines() if (m := re.fullmatch(r"KILLED:(\d+)", line.strip()))]
        return {"ok": res.returncode == 0, "distro": str(wsl_distro), "run_id": str(run_id), "killed": pids, "rc": int(res.returncode)}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "distro": str(wsl_distro), "run_id": str(run_id), "killed": [], "error": str(exc)}


def build_agy_command(
    *,
    model: str,
    effort: str,
    mode: str = "accept-edits",
    sandbox: bool = True,
    disable_slash_commands: bool = True,
    no_server: bool = True,
    settings_path: str | None = None,
    skip_permissions: bool = False,
    wsl_distro: str | None = None,
    wsl_cwd: str | None = None,
    run_id: str | None = None,
    agy_exe: str | None = None,
) -> list[str]:
    """Build Antigravity CLI (`agy`) headless stream-json command (no `-p` when streaming stdin).

    When `wsl_distro` is set on Windows, invokes `agy` inside that WSL distro via
    `wsl -d <distro> [--cd <wsl_cwd>] -- bash -lc ...` while preserving exact argv quoting.
    """
    use_wsl = bool(wsl_distro)
    if use_wsl:
        exe = agy_exe or os.environ.get("TRIAD_AGY_EXE") or "agy"
    else:
        exe = agy_exe or resolve_executable("agy", "TRIAD_AGY_EXE")
    resolved_settings = settings_path
    if use_wsl and resolved_settings and not resolved_settings.lstrip().startswith("{"):
        resolved_settings = windows_to_wsl_path(resolved_settings)

    agy_cmd = [
        exe,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--model",
        model,
        "--effort",
        effort,
        "--mode",
        mode,
    ]
    if disable_slash_commands:
        agy_cmd.append("--disable-slash-commands")
    if no_server:
        agy_cmd.append("--no-server")
    if sandbox:
        agy_cmd.append("--sandbox")
    if resolved_settings:
        agy_cmd += ["--settings", resolved_settings]
    if skip_permissions:
        agy_cmd.append("--dangerously-skip-permissions")

    if not use_wsl:
        return agy_cmd

    return wrap_wsl_command(agy_cmd, wsl_distro=str(wsl_distro), wsl_cwd=wsl_cwd, run_id=run_id)


def build_agy_reviewer_command(
    *,
    model: str,
    effort: str,
    pass_kind: str,
    settings_path: str,
    images: list[str] | None = None,
    max_images: int = 8,
    wsl_distro: str | None = None,
    wsl_cwd: str | None = None,
    run_id: str | None = None,
    agy_exe: str | None = None,
) -> list[str]:
    """Build strictly read-only Antigravity CLI Reviewer command (`--mode plan` + deny settings)."""
    validate_reviewer_images(pass_kind, images, max_images)
    return build_agy_command(
        model=model,
        effort=effort,
        mode="plan",
        sandbox=True,
        disable_slash_commands=True,
        no_server=True,
        settings_path=settings_path,
        skip_permissions=False,
        wsl_distro=wsl_distro,
        wsl_cwd=wsl_cwd,
        run_id=run_id,
        agy_exe=agy_exe,
    )


def build_agy_investigator_command(
    *,
    model: str,
    effort: str,
    settings_path: str,
    wsl_distro: str | None = None,
    wsl_cwd: str | None = None,
    run_id: str | None = None,
    agy_exe: str | None = None,
) -> list[str]:
    """Build strictly read-only Antigravity CLI Investigator command (`--mode plan --sandbox` + deny settings)."""
    return build_agy_command(
        model=model,
        effort=effort,
        mode="plan",
        sandbox=True,
        disable_slash_commands=True,
        no_server=True,
        settings_path=settings_path,
        skip_permissions=False,
        wsl_distro=wsl_distro,
        wsl_cwd=wsl_cwd,
        run_id=run_id,
        agy_exe=agy_exe,
    )


def build_omp_command(
    *,
    model: str,
    effort: str,
    tools: list[str] | tuple[str, ...] | None = None,
    strict_tools: bool = True,
    only_mcp: list[str] | None = None,
    ephemeral: bool = True,
    no_extensions: bool = True,
    no_skills: bool = True,
    no_rules: bool = True,
    no_context_files: bool = True,
    no_lsp: bool = True,
    no_title: bool = True,
    no_judge: bool = True,
    no_spotlight: bool = True,
    omp_exe: str | None = None,
) -> list[str]:
    """Build Oh-My-Pi (`omp`) headless JSON-stream command with strict Rule 4 isolation."""
    exe = omp_exe or resolve_executable("omp", "TRIAD_OMP_EXE")
    cmd = [
        exe,
        "-p",
        "--mode",
        "json",
        "--model",
        model,
        "--thinking",
        effort,
    ]
    if ephemeral:
        cmd.append("--no-session")
    if no_extensions:
        cmd.append("--no-extensions")
    if no_skills:
        cmd.append("--no-skills")
    if no_rules:
        cmd.append("--no-rules")
    if no_context_files:
        cmd.append("--no-context-files")
    if no_lsp:
        cmd.append("--no-lsp")
    if no_title:
        cmd.append("--no-title")
    if no_judge:
        cmd.append("--no-judge")
    if no_spotlight:
        cmd.append("--no-spotlight")
    if strict_tools:
        cmd.append("--no-tools")
    elif only_mcp:
        cmd += ["--only-mcp", ",".join(only_mcp)]
    if tools:
        cmd += ["--tools", ",".join(tools)]
    return cmd


def build_omp_reviewer_command(
    *,
    model: str,
    effort: str,
    pass_kind: str,
    images: list[str] | None = None,
    max_images: int = 8,
    ephemeral: bool = True,
    allow_bash: bool = False,
    omp_exe: str | None = None,
) -> list[str]:
    """Build strictly read-only Oh-My-Pi (`omp`) CLI Reviewer command.

    By default, BOTH visual and binary passes restrict OMP to `read,grep,glob` (zero shell access)
    because OMP has no OS-level read-only filesystem sandbox. Pass `allow_bash=True` on binary
    passes only as an explicit opt-in paired with TRIAD's post-run workspace mutation guard.
    """
    validate_reviewer_images(pass_kind, images, max_images)
    if pass_kind == "visual":
        tools = OMP_REVIEWER_VISUAL_TOOLS
    else:
        tools = OMP_REVIEWER_BINARY_BASH_TOOLS if allow_bash else OMP_REVIEWER_BINARY_TOOLS
    return build_omp_command(
        model=model,
        effort=effort,
        tools=tools,
        strict_tools=True,
        only_mcp=None,
        ephemeral=ephemeral,
        no_extensions=True,
        no_skills=True,
        no_rules=True,
        no_context_files=True,
        no_lsp=True,
        no_title=True,
        no_judge=True,
        no_spotlight=True,
        omp_exe=omp_exe,
    )


def build_omp_investigator_command(
    *,
    model: str,
    effort: str,
    ephemeral: bool = True,
    allow_bash: bool = False,
    omp_exe: str | None = None,
) -> list[str]:
    """Build strictly read-only Oh-My-Pi (`omp`) CLI Investigator command."""
    tools = OMP_REVIEWER_BINARY_BASH_TOOLS if allow_bash else OMP_REVIEWER_BINARY_TOOLS
    return build_omp_command(
        model=model,
        effort=effort,
        tools=tools,
        strict_tools=True,
        only_mcp=None,
        ephemeral=ephemeral,
        no_extensions=True,
        no_skills=True,
        no_rules=True,
        no_context_files=True,
        no_lsp=True,
        no_title=True,
        no_judge=True,
        no_spotlight=True,
        omp_exe=omp_exe,
    )


def append_ledger(ledger_path: pathlib.Path, entry: dict[str, Any]) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    record = {"timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(), **entry}
    if "record_type" not in record:
        record["record_type"] = "run"
    with _LEDGER_LOCK:
        with ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _resolve_cycle_id(
    args: argparse.Namespace,
    state_file: pathlib.Path | None = None,
) -> str:
    """Resolve cycle_id with precedence: explicit --cycle-id > TRIAD_CYCLE_ID env > --state-file."""
    explicit = str(getattr(args, "cycle_id", "") or "").strip()
    if explicit:
        return explicit
    env_cid = str(os.environ.get("TRIAD_CYCLE_ID", "") or "").strip()
    if env_cid:
        return env_cid
    if state_file and state_file.exists():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                st_cid = str(loaded.get("cycle_id") or "").strip()
                if st_cid:
                    return st_cid
        except (OSError, json.JSONDecodeError):
            pass
    return ""


def _extract_cycle_telemetry_fields(
    args: argparse.Namespace,
    prof: dict[str, Any],
    *,
    default_complexity: str | None = None,
    state_file: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Build optional cross-cycle linkage and stratification fields from CLI flags + env/state + profile."""
    fields: dict[str, Any] = {"record_type": "run"}
    cycle_id = _resolve_cycle_id(args, state_file=state_file)
    task_id = str(getattr(args, "task_id", "") or "").strip()
    project_type = str(getattr(args, "project_type", "") or "").strip()
    if not project_type and (cycle_id or task_id):
        project_type = str(prof.get("name") or "").strip()
    task_type = str(getattr(args, "task_type", "") or "").strip()
    complexity = str(getattr(args, "complexity", "") or "").strip().lower()
    if not complexity and (cycle_id or task_id) and default_complexity:
        complexity = str(default_complexity).strip().lower()
    harness = str(getattr(args, "harness", "") or "").strip()
    billing_mode = str(getattr(args, "billing_mode", "") or "").strip().lower()
    escalated_from = str(getattr(args, "escalated_from", "") or "").strip().lower()

    if cycle_id:
        fields["cycle_id"] = cycle_id
    if task_id:
        fields["task_id"] = task_id
    if project_type:
        fields["project_type"] = project_type
    if task_type:
        fields["task_type"] = task_type
    if complexity:
        fields["complexity"] = complexity
    if harness and (harness != "triad" or cycle_id or task_id):
        fields["harness"] = harness
    if billing_mode and billing_mode != "unknown":
        fields["billing_mode"] = billing_mode
    if escalated_from:
        fields["escalated_from"] = escalated_from

    telemetry_source = str(getattr(args, "telemetry_source", "") or "").strip()
    measurement_kind = str(getattr(args, "measurement_kind", "") or "").strip().lower()
    external_observer_id = str(getattr(args, "external_observer_id", "") or "").strip()
    retry_reason = str(getattr(args, "retry_reason", "") or "").strip().lower()
    resume_from_cycle_id = str(getattr(args, "resume_from_cycle_id", "") or "").strip()
    paused_at = str(getattr(args, "paused_at", "") or "").strip()
    resumed_at = str(getattr(args, "resumed_at", "") or "").strip()

    if measurement_kind and measurement_kind not in MEASUREMENT_KINDS:
        raise ValueError(
            f"Invalid measurement_kind {measurement_kind!r}: expected one of {MEASUREMENT_KINDS}"
        )
    if retry_reason and retry_reason not in RETRY_REASONS:
        raise ValueError(
            f"Invalid retry_reason {retry_reason!r}: expected one of {RETRY_REASONS}"
        )

    if telemetry_source:
        fields["telemetry_source"] = telemetry_source
    if measurement_kind:
        fields["measurement_kind"] = measurement_kind
    if external_observer_id:
        fields["external_observer_id"] = external_observer_id
    if retry_reason:
        fields["retry_reason"] = retry_reason
    if resume_from_cycle_id:
        fields["resume_from_cycle_id"] = resume_from_cycle_id
    if paused_at:
        fields["paused_at"] = paused_at
    if resumed_at:
        fields["resumed_at"] = resumed_at
    return fields


def inspect_reviewer_ledger_budget(
    ledger_path: pathlib.Path | None,
    role_key: str,
    *,
    cycle_id: str | None = None,
) -> dict[str, int]:
    """Count prior reviewer passes (same role) and cumulative reviewer tokens in a JSONL ledger.

    When `cycle_id` is provided, scopes pass/token budgeting strictly to that cycle so a single
    shared multi-cycle JSONL ledger never blocks subsequent tasks. Without `cycle_id`, preserves
    whole-file counting for backward compatibility. `cycle_outcome` events never consume passes.
    """
    if not ledger_path or not ledger_path.exists():
        return {"role_passes": 0, "reviewer_tokens": 0, "total_reviewer_runs": 0}
    target_cid = str(cycle_id or "").strip()
    role_passes = 0
    reviewer_tokens = 0
    total_reviewer_runs = 0
    for line in ledger_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if str(rec.get("record_type") or "run").strip().lower() == "cycle_outcome":
            continue
        if target_cid and str(rec.get("cycle_id") or "").strip() != target_cid:
            continue
        role = str(rec.get("role", ""))
        if not role.startswith("reviewer"):
            continue
        tok = int(rec.get("tokens") or 0)
        rc = rec.get("rc")
        if rc == 0 or tok > 0:
            total_reviewer_runs += 1
            reviewer_tokens += max(0, tok)
            if role == role_key:
                role_passes += 1
    return {
        "role_passes": role_passes,
        "reviewer_tokens": reviewer_tokens,
        "total_reviewer_runs": total_reviewer_runs,
    }


def inspect_cycle_loop_signals(
    ledger_path: pathlib.Path | None,
    cycle_id: str | None = None,
    role_key: str | None = None,
    threshold: int = 2,
) -> dict[str, Any]:
    """Detect trailing consecutive failed/blocked runs sharing the same non-empty error_kind.

    Advisory-only and strictly read-only: ignores `cycle_outcome` records and never aborts valid runs.
    """
    base: dict[str, Any] = {
        "loop_detected": False,
        "consecutive_same_error": 0,
        "repeated_error_kind": None,
        "advisory": None,
    }
    if not ledger_path:
        return base
    target_cid = str(cycle_id or "").strip()
    if not target_cid:
        return base
    lp = pathlib.Path(ledger_path)
    target_role = str(role_key or "").strip()
    min_streak = max(1, int(threshold))

    try:
        if not lp.exists():
            return base
        raw_text = lp.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return {**base, "inspect_error": str(exc)}

    matching: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if str(rec.get("record_type") or "run").strip().lower() == "cycle_outcome":
            continue
        if str(rec.get("cycle_id") or "").strip() != target_cid:
            continue
        if target_role and str(rec.get("role") or "").strip() != target_role:
            continue
        matching.append(rec)

    if not matching:
        return base

    streak = 0
    repeated_kind: str | None = None
    for rec in reversed(matching):
        status = str(rec.get("status") or "").strip().lower()
        err_kind = str(rec.get("error_kind") or "").strip().lower()
        rc_nonzero = False
        rc_val = rec.get("rc")
        if rc_val is not None and not isinstance(rc_val, bool):
            try:
                rc_nonzero = int(rc_val) != 0
            except (TypeError, ValueError):
                rc_nonzero = False
        is_fail_or_blocked = (
            status == "failed"
            or status.startswith("blocked_")
            or status == "timed_out"
            or bool(rec.get("is_error", False))
            or rc_nonzero
        )
        if not is_fail_or_blocked or not err_kind:
            break
        if repeated_kind is None:
            repeated_kind = err_kind
            streak = 1
        elif err_kind == repeated_kind:
            streak += 1
        else:
            break

    if repeated_kind and streak >= min_streak:
        scope_lbl = f"cycle '{target_cid}'" if target_cid else "ledger"
        if target_role:
            scope_lbl = f"{scope_lbl} ({target_role})"
        return {
            "loop_detected": True,
            "consecutive_same_error": streak,
            "repeated_error_kind": repeated_kind,
            "advisory": (
                f"LOOP_ADVISORY: {streak} consecutive runs in {scope_lbl} failed/blocked "
                f"with error_kind='{repeated_kind}'. Pause and inspect root cause before retrying."
            ),
        }
    return {
        "loop_detected": False,
        "consecutive_same_error": streak,
        "repeated_error_kind": repeated_kind,
        "advisory": None,
    }


def evaluate_policy_shadow(
    *,
    role: str,
    pass_kind: str | None = None,
    workflow: dict[str, Any] | None = None,
    guidance_mode: str | None = None,
    effort_decision: dict[str, Any] | None = None,
    loop_signal: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate deterministic log-only shadow policy rules (0 LLM calls, 0 prompt bloat).

    Never alters executed model, effort, scope, command, or exit code. Returns a list of
    triggered recommendations (each with `applied: False`), or an empty list when none differ.
    """
    recs: list[dict[str, Any]] = []
    wf = workflow if isinstance(workflow, dict) else {}
    eff_dec = effort_decision if isinstance(effort_decision, dict) else {}
    loop_sig = loop_signal if isinstance(loop_signal, dict) else {}

    # Rule 1: reviewer --pass visual when workflow.visual_pass_applicable is False
    if (
        (role == "reviewer-visual" or (role == "reviewer" and pass_kind == "visual"))
        and wf.get("visual_pass_applicable") is False
    ):
        recs.append(
            {
                "rule": "skip_inapplicable_visual_pass",
                "recommended_action": "skip_visual_pass",
                "actual_action": "run_visual_pass",
                "reason": "workflow.visual_pass_applicable is False",
                "applied": False,
            }
        )

    # Rule 2: builder with guidance_mode == "autonomous" when mechanical_low is True
    if (
        role == "builder"
        and str(guidance_mode or "autonomous").strip().lower() == "autonomous"
        and eff_dec.get("mechanical_low") is True
    ):
        recs.append(
            {
                "rule": "directed_for_mechanical_low",
                "recommended_action": 'guidance_mode="directed"',
                "actual_action": 'guidance_mode="autonomous"',
                "reason": "mechanical_low effort decision detected in autonomous guidance_mode",
                "applied": False,
            }
        )

    # Rule 3: repeated error loop detected
    if loop_sig.get("loop_detected") is True:
        streak = loop_sig.get("consecutive_same_error")
        err_k = loop_sig.get("repeated_error_kind")
        recs.append(
            {
                "rule": "pause_on_repeated_error_loop",
                "recommended_action": "pause_and_inspect_loop",
                "actual_action": "continue_run",
                "reason": f"loop_detected=True (error_kind={err_k}, consecutive={streak})",
                "applied": False,
            }
        )

    return recs


def summarize_ledger(ledger_path: pathlib.Path) -> dict[str, Any]:
    """Single-pass JSONL ledger summary (delegates to eval_report.summarize_ledger_fast)."""
    return _eval_report.summarize_ledger_fast(ledger_path)


def _coerce_bytes(data: bytes | str | None) -> bytes:
    if data is None:
        return b""
    if isinstance(data, bytes):
        return data
    return str(data).encode("utf-8", errors="replace")


def _run_cli_subprocess(
    cmd: list[str],
    *,
    input_bytes: bytes,
    cwd: str | pathlib.Path,
    timeout_sec: int,
    grace_sec: int = DEFAULT_TIMEOUT_GRACE_SEC,
    wsl_distro: str | None = None,
    wsl_run_id: str | None = None,
) -> tuple[int, bytes, bool]:
    """Run an external agent CLI with optional graceful timeout + partial log preservation.

    Uses graceful `terminate()` -> wait `grace_sec` -> `kill()` fallback for real subprocesses
    so a Builder mid-save has a chance to flush before termination, while remaining compatible
    with unit tests that mock `orchestrator.subprocess.run`.
    Returns `(raw_rc, stdout_bytes, timed_out)`.
    """
    use_timeout = bool(timeout_sec and timeout_sec > 0)
    if use_timeout and subprocess.run is _REAL_SUBPROCESS_RUN:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            out, _ = proc.communicate(input=input_bytes, timeout=timeout_sec)
            return int(proc.returncode or 0), _coerce_bytes(out), False
        except subprocess.TimeoutExpired as exc:
            chunks = [_coerce_bytes(exc.output)]
            try:
                proc.terminate()
            except OSError:
                pass
            wait_g = max(1, min(int(grace_sec or DEFAULT_TIMEOUT_GRACE_SEC), int(timeout_sec)))
            try:
                out_tail, _ = proc.communicate(timeout=wait_g)
                chunks.append(_coerce_bytes(out_tail))
            except subprocess.TimeoutExpired as exc2:
                chunks.append(_coerce_bytes(exc2.output))
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    out_kill, _ = proc.communicate(timeout=5)
                    chunks.append(_coerce_bytes(out_kill))
                except (OSError, subprocess.SubprocessError):
                    pass
            if wsl_distro and wsl_run_id:
                cleanup_wsl_run_processes(str(wsl_distro), str(wsl_run_id))
            return 124, b"".join(chunks), True

    run_kwargs: dict[str, Any] = {
        "input": input_bytes,
        "cwd": cwd,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "check": False,
    }
    if use_timeout:
        run_kwargs["timeout"] = timeout_sec
    try:
        res = subprocess.run(cmd, **run_kwargs)
        return int(res.returncode), _coerce_bytes(res.stdout), False
    except subprocess.TimeoutExpired as exc:
        if wsl_distro and wsl_run_id:
            cleanup_wsl_run_processes(str(wsl_distro), str(wsl_run_id))
        return 124, _coerce_bytes(exc.output), True


def record_workflow_state(
    state_path: pathlib.Path,
    summary: dict[str, Any],
    *,
    non_blocking: bool = False,
) -> dict[str, Any]:
    with _STATE_LOCK:
        return _record_workflow_state_unlocked(state_path, summary, non_blocking=non_blocking)


def _record_workflow_state_unlocked(
    state_path: pathlib.Path,
    summary: dict[str, Any],
    *,
    non_blocking: bool = False,
) -> dict[str, Any]:
    """Atomically persist minimal per-stage workflow checkpoint state for crash/session recovery."""
    state_path = pathlib.Path(state_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state: dict[str, Any] = {}
    if state_path.exists():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state = loaded
        except (OSError, json.JSONDecodeError):
            state = {}

    now_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    role = str(summary.get("role") or "unknown")
    status = str(summary.get("status") or ("completed" if not summary.get("is_error") else "failed"))
    art = summary.get("artifact_identity") if isinstance(summary.get("artifact_identity"), dict) else {}

    stage_entry = {
        "run_id": summary.get("run_id"),
        "run_name": summary.get("run_name"),
        "role": role,
        "engine": summary.get("engine"),
        "model": summary.get("model"),
        "effort": summary.get("effort"),
        "status": status,
        "rc": summary.get("rc"),
        "raw_rc": summary.get("raw_rc"),
        "is_error": bool(summary.get("is_error", False)),
        "error_kind": summary.get("error_kind"),
        "retry_hint": summary.get("retry_hint"),
        "timed_out": bool(summary.get("timed_out", False)),
        "verdict_valid": summary.get("verdict_valid"),
        "review_acceptance": summary.get("review_acceptance"),
        "verdict_sha256": summary.get("verdict_sha256"),
        "full_md": summary.get("full_md"),
        "final_md": summary.get("final_md"),
        "meta_json": summary.get("meta_json"),
        "artifact_identity": art,
        "updated_at_utc": now_utc,
    }

    stages = dict(state.get("stages") or {})
    stages[role] = stage_entry

    history = list(state.get("history") or [])
    history.append(
        {
            "timestamp_utc": now_utc,
            "run_id": summary.get("run_id"),
            "role": role,
            "engine": summary.get("engine"),
            "status": status,
            "rc": summary.get("rc"),
            "error_kind": summary.get("error_kind"),
            "git_head": art.get("git_head"),
            "verdict_valid": summary.get("verdict_valid"),
        }
    )
    history = history[-50:]

    is_non_blocking = bool(
        non_blocking
        or summary.get("non_blocking") is True
        or role == "investigator"
        or str(summary.get("record_type") or "").strip().lower() == "investigator_run"
    )
    cycle_id_val = str(summary.get("cycle_id") or state.get("cycle_id") or "").strip() or None
    if is_non_blocking:
        new_state = dict(state)
        new_state["schema_version"] = state.get("schema_version", 1)
        new_state["updated_at_utc"] = now_utc
        if cycle_id_val:
            new_state["cycle_id"] = cycle_id_val
        new_state["workdir"] = state.get("workdir") or art.get("workdir")
        new_state["git_root"] = state.get("git_root") or art.get("git_root")
        new_state["stages"] = stages
        new_state["history"] = history
    else:
        blocked = (
            None
            if status == "completed"
            else {
                "role": role,
                "run_id": summary.get("run_id"),
                "status": status,
                "error_kind": summary.get("error_kind"),
                "retry_hint": summary.get("retry_hint"),
                "rc": summary.get("rc"),
                "recorded_at_utc": now_utc,
            }
        )

        new_state = {
            "schema_version": 1,
            "updated_at_utc": now_utc,
            **({"cycle_id": cycle_id_val} if cycle_id_val else {}),
            "workdir": art.get("workdir") or state.get("workdir"),
            "git_root": art.get("git_root") or state.get("git_root"),
            "last_run": stage_entry,
            "blocked": blocked,
            "stages": stages,
            "history": history,
        }

    tmp_path = state_path.with_name(f".{state_path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    tmp_path.write_text(json.dumps(new_state, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, state_path)
    return new_state


def inspect_workflow_state(
    state_path: pathlib.Path,
    *,
    workdir: str | pathlib.Path | None = None,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read persistent workflow state and check whether recorded Reviewer verdicts match current disk state."""
    sp = pathlib.Path(state_path)
    if not sp.exists():
        return {
            "exists": False,
            "state_file": str(sp),
            "blocked": None,
            "stages": {},
            "artifact_drift_detected": False,
            "verdict_matches_current_artifact": None,
            "recommended_next_action": "start_builder",
        }
    state = json.loads(sp.read_text(encoding="utf-8"))
    target_wd = workdir or state.get("workdir")
    current_art = capture_artifact_identity(target_wd, profile) if target_wd else None

    stages = state.get("stages") or {}
    reviewer_checks: dict[str, dict[str, Any]] = {}
    any_valid_reviewer = False
    any_drift = False
    for rkey in ("reviewer-visual", "reviewer-binary"):
        st = stages.get(rkey)
        if not isinstance(st, dict):
            continue
        rec_art = st.get("artifact_identity") or {}
        valid = bool(st.get("verdict_valid"))
        matches: bool | None = None
        if valid and current_art is not None:
            any_valid_reviewer = True
            head_same = rec_art.get("git_head") == current_art.get("git_head")
            dirty_same = rec_art.get("git_dirty") == current_art.get("git_dirty")
            hashes_same = (rec_art.get("watched_hashes") or {}) == (current_art.get("watched_hashes") or {})
            matches = bool(head_same and dirty_same and hashes_same)
            if not matches:
                any_drift = True
        reviewer_checks[rkey] = {
            "run_id": st.get("run_id"),
            "status": st.get("status"),
            "verdict_valid": valid,
            "matches_current_artifact": matches,
            "recorded_git_head": rec_art.get("git_head"),
        }

    blocked = state.get("blocked")
    if blocked:
        next_action = f"resolve_blocker:{blocked.get('error_kind') or blocked.get('status')}"
    elif any_drift:
        next_action = "re_review_artifact_drifted"
    elif any_valid_reviewer:
        next_action = "inspect_valid_verdict"
    elif "builder" in stages and stages["builder"].get("status") == "completed":
        next_action = "run_reviewer"
    else:
        next_action = "start_builder"

    return {
        "exists": True,
        "state_file": str(sp),
        "updated_at_utc": state.get("updated_at_utc"),
        "last_run": state.get("last_run"),
        "blocked": blocked,
        "stages": stages,
        "reviewer_freshness": reviewer_checks,
        "current_artifact_identity": current_art,
        "artifact_drift_detected": any_drift,
        "verdict_matches_current_artifact": (None if not any_valid_reviewer else (not any_drift)),
        "recommended_next_action": next_action,
    }


def normalize_owned_pattern(pattern: str) -> str:
    raw = str(pattern).strip()
    is_dir = raw.endswith(("/", "\\"))
    value = raw.replace("\\", "/")
    if not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ValueError(f"Invalid owned_files pattern: {pattern}")
    parts = [part for part in value.split("/") if part and part != "."]
    if not parts or any(part == ".." for part in parts):
        raise ValueError(f"Invalid owned_files pattern: {pattern}")
    return "/".join(parts) + ("/" if is_dir else "")


def _owned_pattern_matches_file(pattern: str, rel_file: str) -> bool:
    p = normalize_owned_pattern(pattern).casefold()
    f = normalize_owned_pattern(rel_file).rstrip("/").casefold()
    if p == "**":
        return True
    if not any(ch in p for ch in "*?["):
        if p.endswith("/"):
            return f.startswith(p.rstrip("/") + "/")
        return f == p or f.startswith(p + "/")
    # Translate glob syntax one segment at a time; '*' never crosses '/'.
    out, i = ["^"], 0
    while i < len(p):
        if p.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3; continue
        if p.startswith("/**", i) and i + 3 == len(p):
            out.append("(?:/.*)?"); i += 3; continue
        ch = p[i]
        if ch == "*": out.append("[^/]*")
        elif ch == "?": out.append("[^/]")
        elif ch == "[":
            end = p.find("]", i + 1)
            if end < 0: out.append(r"\[")
            else:
                stuff = p[i + 1:end]
                if stuff.startswith("!"): stuff = "^" + stuff[1:]
                out.append("[" + stuff.replace("\\", r"\\") + "]"); i = end
        else: out.append(re.escape(ch))
        i += 1
    out.append("$")
    return bool(re.match("".join(out), f))


def _glob_trailing_literal(seg: str) -> str:
    """Return the fixed literal suffix after the last glob wildcard or `[...]` class."""
    last_end = 0
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if ch in ("*", "?"):
            last_end = i + 1
            i += 1
        elif ch == "[":
            end = seg.find("]", i + 1)
            if end >= 0:
                last_end = end + 1
                i = end + 1
            else:
                last_end = i + 1
                i += 1
        else:
            i += 1
    return seg[last_end:]


def _single_globs_may_overlap(a: str, b: str) -> bool:
    literal = lambda s: re.sub(r"[*?\[].*$", "", s)
    la, lb = literal(a), literal(b)
    if la and lb and not (la.startswith(lb) or lb.startswith(la)):
        return False
    sa, sb = _glob_trailing_literal(a), _glob_trailing_literal(b)
    return not (sa and sb and not (sa.endswith(sb) or sb.endswith(sa)))


def _glob_segments_can_overlap(segs_a: list[str], segs_b: list[str]) -> bool:
    memo: dict[tuple[int, int], bool] = {}
    def visit(i: int, j: int) -> bool:
        key = (i, j)
        if key in memo: return memo[key]
        if i == len(segs_a) and j == len(segs_b): return True
        if i == len(segs_a): return j < len(segs_b) and segs_b[j] == "**" and visit(i, j + 1)
        if j == len(segs_b): return i < len(segs_a) and segs_a[i] == "**" and visit(i + 1, j)
        a, b = segs_a[i], segs_b[j]
        if a == "**":
            ans = visit(i + 1, j) or visit(i, j + 1)
        elif b == "**":
            ans = visit(i, j + 1) or visit(i + 1, j)
        else:
            ga, gb = any(c in a for c in "*?[") , any(c in b for c in "*?[")
            compatible = a == b or fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a) or (ga and gb and _single_globs_may_overlap(a, b))
            ans = compatible and visit(i + 1, j + 1)
        memo[key] = ans
        return ans
    return visit(0, 0)


def patterns_overlap(pat_a: str, pat_b: str) -> bool:
    a, b = normalize_owned_pattern(pat_a).casefold(), normalize_owned_pattern(pat_b).casefold()
    if a == b:
        return True
    rep_a = a.rstrip("/") + ("/__probe__" if a.endswith("/") else "")
    rep_b = b.rstrip("/") + ("/__probe__" if b.endswith("/") else "")
    if _owned_pattern_matches_file(a, rep_b) or _owned_pattern_matches_file(b, rep_a):
        return True
    seg_a = a.rstrip("/").split("/"); seg_b = b.rstrip("/").split("/")
    if a.endswith("/"): seg_a += ["**"]
    elif not any(c in a for c in "*?["): seg_a += ["**"]
    if b.endswith("/"): seg_b += ["**"]
    elif not any(c in b for c in "*?["): seg_b += ["**"]
    return _glob_segments_can_overlap(seg_a, seg_b)


def validate_parallel_shards(shards: list[dict[str, Any]], *, protected_paths: list[str] | None = None) -> list[dict[str, Any]]:
    if not isinstance(shards, list) or not shards:
        raise ValueError("workers must be a non-empty list")
    result, names = [], set()
    for shard in shards:
        if not isinstance(shard, dict):
            raise ValueError("each worker must be an object")
        name, prompt = str(shard.get("name", "")).strip(), str(shard.get("prompt", "")).strip()
        prompt_file = str(shard.get("prompt_file", "")).strip()
        if name in {".", ".."} or name.startswith(".") or name.endswith(".") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) or name.casefold() in names:
            raise ValueError(f"worker name must be unique and valid: {name}")
        if not prompt and not prompt_file:
            raise ValueError(f"Shard '{name}' requires a non-empty prompt")
        patterns = shard.get("owned_files")
        if not isinstance(patterns, list) or not patterns:
            raise ValueError(f"Shard '{name}' requires non-empty owned_files")
        normalized = [normalize_owned_pattern(str(p)) for p in patterns]
        names.add(name.casefold())
        copied = dict(shard)
        copied["owned_files"] = normalized
        result.append(copied)
    for i, sa in enumerate(result):
        for sb in result[i + 1:]:
            for pa in sa["owned_files"]:
                for pb in sb["owned_files"]:
                    if patterns_overlap(pa, pb):
                        raise ValueError(f"Overlapping owned_files between shard '{sa['name']}' ({pa}) and shard '{sb['name']}' ({pb})")
    protected = [normalize_owned_pattern(str(p)) for p in (protected_paths or [])]
    for shard in result:
        for pa in shard["owned_files"]:
            for pp in protected:
                if patterns_overlap(pa, pp):
                    raise ValueError(f"Shard '{shard['name']}' owned_files '{pa}' overlaps protected path '{pp}'")
    return result


def audit_parallel_mutations(mutated_files: list[str], allowed_patterns: list[str]) -> list[str]:
    allowed = [normalize_owned_pattern(p) for p in allowed_patterns]
    outside = []
    for raw in mutated_files:
        raw_s = str(raw).replace("\\", "/")
        if raw_s.startswith("../") or raw_s == ".." or raw_s.startswith("HEAD:"):
            outside.append(raw_s)
            continue
        f = normalize_owned_pattern(raw_s)
        if not any(_owned_pattern_matches_file(pat, f) for pat in allowed):
            outside.append(f)
    return sorted(set(outside))


def _cmd_parallel_builders(args: argparse.Namespace) -> int:
    workdir = str(args.workdir)
    prof, _, _ = resolve_profile(args.profile, workdir)
    protected_paths_cfg = list(prof.get("guards", {}).get("protected_paths", []) or [])
    batch_state_file = pathlib.Path(args.state_file) if getattr(args, "state_file", None) else None
    batch_cycle_id = _resolve_cycle_id(args, state_file=batch_state_file)
    try:
        raw = json.loads(pathlib.Path(args.manifest).read_text(encoding="utf-8"))
        workers = raw if isinstance(raw, list) else raw.get("workers") if isinstance(raw, dict) else None
        shards = validate_parallel_shards(workers, protected_paths=protected_paths_cfg)
    except (ValueError, OSError, json.JSONDecodeError, AttributeError) as exc:
        print(json.dumps({"role":"parallel-builders","status":"invalid_manifest","rc":2,"is_error":True,"error_kind":"shard_validation_failed","message":str(exc)}, indent=2))
        return 2
    pool_size = max(1, min(8, int(args.max_workers))) if int(args.max_workers) > 0 else min(len(shards), 8)
    workdir_path = pathlib.Path(workdir).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    if out_dir == workdir_path or workdir_path.is_relative_to(out_dir):
        print(json.dumps({"role":"parallel-builders","status":"invalid_manifest","rc":2,"is_error":True,"message":"--out-dir must not be the workdir or a parent of workdir"}, indent=2))
        return 2
    union_owned = sorted({p for s in shards for p in s["owned_files"]})
    namespaces = []
    temp_prompt_dir = tempfile.TemporaryDirectory(prefix="triad-parallel-prompts-")
    manifest_dir = pathlib.Path(args.manifest).resolve().parent
    def _is_existing_file(p: pathlib.Path) -> bool:
        try:
            return p.is_file()
        except OSError:
            return False
    try:
        for shard in shards:
            vals: dict[str, Any] = {}
            vals.update({k: shard.get(k) for k in ("engine","mode","model","tier","effort","escalated_from","guidance_mode","mcp_config","setting_sources","state_file","codex_wsl_distro","codex_skip_git_repo_check")})
            vals.update({"prompt": "",
                         "out_dir": str(out_dir / shard["name"]), "workdir": workdir, "profile": args.profile,
                         "ledger": args.ledger, "run_name": shard["name"], "run_id": "", "no_lock": True,
                         "dry_run": bool(args.dry_run), "effort": shard.get("effort") or "", "tier": shard.get("tier") or "auto",
                         "escalated_from": shard.get("escalated_from") or "", "no_ephemeral": bool(shard.get("no_ephemeral", False)),
                         "timeout": shard.get("timeout"), "timeout_grace": shard.get("timeout_grace", DEFAULT_TIMEOUT_GRACE_SEC),
                         "disable_user_hooks": bool(shard.get("disable_user_hooks", False)),
                         "state_file": shard.get("state_file") or getattr(args, "state_file", None),
                         "cycle_id": str(shard.get("cycle_id") or batch_cycle_id or ""),
                         "task_id": str(shard.get("task_id") or getattr(args, "task_id", "") or ""),
                         "project_type": str(shard.get("project_type") or getattr(args, "project_type", "") or ""),
                         "task_type": str(shard.get("task_type") or getattr(args, "task_type", "") or ""),
                         "complexity": str(shard.get("complexity") or getattr(args, "complexity", "") or ""),
                         "harness": str(shard.get("harness") or getattr(args, "harness", "triad") or "triad"),
                         "billing_mode": str(shard.get("billing_mode") or getattr(args, "billing_mode", "unknown") or "unknown"),
                         "telemetry_source": str(shard.get("telemetry_source") or getattr(args, "telemetry_source", "") or ""),
                         "measurement_kind": str(shard.get("measurement_kind") or getattr(args, "measurement_kind", "") or ""),
                         "external_observer_id": str(shard.get("external_observer_id") or getattr(args, "external_observer_id", "") or ""),
                         "retry_reason": str(shard.get("retry_reason") or getattr(args, "retry_reason", "") or ""),
                         "resume_from_cycle_id": str(shard.get("resume_from_cycle_id") or getattr(args, "resume_from_cycle_id", "") or ""),
                         "paused_at": str(shard.get("paused_at") or getattr(args, "paused_at", "") or ""),
                         "resumed_at": str(shard.get("resumed_at") or getattr(args, "resumed_at", "") or ""),
                         "_parallel_capture": True})
            prompt_file_value = str(shard.get("prompt_file") or "")
            if prompt_file_value:
                prompt_path = pathlib.Path(prompt_file_value)
                candidates = [prompt_path] if prompt_path.is_absolute() else [manifest_dir / prompt_path, workdir_path / prompt_path, pathlib.Path.cwd() / prompt_path]
                prompt_file = next((p.resolve() for p in candidates if _is_existing_file(p)), candidates[0].resolve())
                vals["prompt"] = str(prompt_file)
            else:
                prompt_value = str(shard.get("prompt") or "")
                prompt_file = None
                if "\n" not in prompt_value and "\r" not in prompt_value and len(prompt_value) <= 240:
                    prompt_path = pathlib.Path(prompt_value)
                    candidates = [prompt_path] if prompt_path.is_absolute() else [manifest_dir / prompt_path, workdir_path / prompt_path, pathlib.Path.cwd() / prompt_path]
                    prompt_file = next((p.resolve() for p in candidates if _is_existing_file(p)), None)
                if prompt_file is not None:
                    vals["prompt"] = str(prompt_file)
                else:
                    prompt_path = pathlib.Path(temp_prompt_dir.name) / f"{shard['name']}.txt"
                    prompt_path.write_text(prompt_value, encoding="utf-8")
                    vals["prompt"] = str(prompt_path)
            namespaces.append(argparse.Namespace(**vals))
    except BaseException:
        temp_prompt_dir.cleanup()
        raise
    if args.dry_run:
        plans = []
        try:
            for ns in namespaces:
                try:
                    _cmd_builder(ns)
                    plans.append(ns._parallel_summary)
                except Exception as exc:
                    plans.append({"role":"builder","run_name":ns.run_name,"status":"error","rc":1,"is_error":True,"error_kind":type(exc).__name__,"message":str(exc)})
            dry_out = {"role":"parallel-builders","dry_run":True,"lock_enabled":not args.no_lock,"max_workers":pool_size,"owned_files_union":union_owned,"workers":plans}
            if batch_cycle_id:
                dry_out["cycle_id"] = batch_cycle_id
            print(json.dumps(dry_out, indent=2))
            return 0 if all(p.get("rc", 0) == 0 for p in plans) else 1
        finally:
            temp_prompt_dir.cleanup()
    batch_run_id = generate_run_id()
    lock = WorkspaceLock(workdir, role="parallel-builders", engine="multi", run_id=batch_run_id)
    if not args.no_lock:
        try:
            lock.acquire()
        except WorkspaceLockError as exc:
            temp_prompt_dir.cleanup()
            print(json.dumps({"role":"parallel-builders","status":"blocked_lock","rc":3,"is_error":True,"message":str(exc)}, indent=2))
            return 3
    excluded = [out_dir] + ([pathlib.Path(args.ledger).resolve()] if args.ledger else [])
    if batch_state_file:
        excluded.append(batch_state_file.resolve())
    excluded += [pathlib.Path(s["state_file"]).resolve() for s in shards if s.get("state_file")]
    watch_ignored = list(union_owned) + protected_paths_cfg
    before = _capture_workspace_fingerprint(workdir, excluded, include_ignored=True, ignored_watch_patterns=watch_ignored)
    started = time.monotonic()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=pool_size) as pool:
            futures = [pool.submit(_cmd_builder, ns) for ns in namespaces]
            rcs = []
            for ns, future in zip(namespaces, futures):
                try:
                    rcs.append(int(future.result()))
                except Exception as exc:
                    rcs.append(1)
                    ns._parallel_summary = {"role":"builder","run_name":getattr(ns, "run_name", None),"status":"error","rc":1,"is_error":True,"error_kind":type(exc).__name__,"message":str(exc)}
        summaries = [getattr(ns, "_parallel_summary", {"rc": rc, "status":"failed"}) for ns, rc in zip(namespaces, rcs)]
        after = _capture_workspace_fingerprint(workdir, excluded, include_ignored=True, ignored_watch_patterns=watch_ignored)
    finally:
        if not args.no_lock:
            lock.release()
    mutated = _diff_workspace_fingerprints(before, after)
    if before.get("mode") == "git":
        git_root = pathlib.Path(_find_git_root(workdir) or workdir).resolve()
        rel_workdir = workdir_path.relative_to(git_root).as_posix() if workdir_path != git_root else ""
        if rel_workdir:
            mutated = [m[len(rel_workdir) + 1:] if m.startswith(rel_workdir + "/") else "../" + m for m in mutated]
    outside = audit_parallel_mutations(mutated, union_owned)
    if outside and not args.allow_unowned_writes: rc, status = 4, "scope_violation"
    elif all(x == 0 for x in rcs): rc, status = 0, "completed"
    elif any(x == 0 for x in rcs): rc, status = 1, "partial_failure"
    else: rc, status = 1, "failed"
    temp_prompt_dir.cleanup()
    batch_out: dict[str, Any] = {
        "role": "parallel-builders",
        "batch_run_id": batch_run_id,
        "status": status,
        "rc": rc,
        "workers": summaries,
        "mutated_files": mutated,
        "out_of_scope_files": outside,
        "scope_audit_mode": "shared_workdir_union",
        "duration_sec": round(time.monotonic() - started, 1),
        "ledger": args.ledger,
    }
    if batch_cycle_id:
        batch_out["cycle_id"] = batch_cycle_id
    print(json.dumps(batch_out, indent=2))
    return rc


def _cmd_builder(args: argparse.Namespace) -> int:
    prof, prof_source, prof_base_dir = resolve_profile(args.profile, args.workdir)
    bcfg, active_mode = merge_builder_mode(prof.get("builder", {}), getattr(args, "mode", None))
    effective_prof = {**prof, "builder": bcfg}
    prompt_path = pathlib.Path(args.prompt)
    prompt_text = prompt_path.read_text(encoding="utf-8")

    engine = str(args.engine or bcfg.get("engine") or "claude").strip().lower()
    if engine not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported builder engine: {engine} (expected one of {SUPPORTED_ENGINES})")
    active_range = resolve_effort_range(role="builder", profile=effective_prof, engine=engine)
    mechanical_low = False
    ambiguous_effort = False
    if args.effort:
        effort = args.effort
        reason = "explicit --effort override"
        mixed = False
    elif args.tier == "auto":
        dec = classify_effort(
            prompt_text,
            role="builder",
            escalated_from=args.escalated_from,
            profile=effective_prof,
            engine=engine,
        )
        effort, reason, mixed, mechanical_low, ambiguous_effort = (
            dec.effort,
            dec.reason,
            dec.mixed_warning,
            dec.mechanical_low,
            dec.ambiguous,
        )
    else:
        tier_map = {"micro": "low", "standard": "medium", "heavy": "high"}
        base_effort = tier_map[args.tier]
        effort, range_note = _apply_effort_range(base_effort, args.escalated_from, active_range)
        reason = f"{range_note} (fixed --tier {args.tier})" if range_note else f"fixed --tier {args.tier}"
        mixed = False

    routing_tier = effort
    model, effort, effort_remapped = resolve_tier_routing(
        args.model,
        args.effort or None,
        bcfg,
        engine,
        default_engine="claude",
        effort=routing_tier,
        tier=args.tier,
        mechanical_low=mechanical_low,
    )
    if effort_remapped:
        reason = f"{reason} [tier '{routing_tier}' remapped effort -> '{effort}' via models_by_tier]"

    if mixed:
        print(
            "WARNING: MIXED_SCOPE_WARNING — brief mixes cosmetic (low) and heavy engineering (medium) items. "
            "Consider splitting into 2 shorter sessions to avoid quadratic O(N^2) context growth.",
            file=sys.stderr,
        )
    if ambiguous_effort:
        print(
            f"WARNING: AMBIGUOUS_EFFORT_SIGNAL — no known workload signals matched; using safe fallback effort={effort}. "
            "Pass --effort low|medium|high|xhigh|max if you know the exact complexity.",
            file=sys.stderr,
        )

    guidance_mode = resolve_builder_guidance_mode(getattr(args, "guidance_mode", None), bcfg)
    default_timeout = (
        DEFAULT_DIRECTED_BUILDER_TIMEOUT_SEC
        if guidance_mode == "directed"
        else DEFAULT_BUILDER_TIMEOUT_SEC
    )
    timeout_raw = getattr(args, "timeout", None)
    timeout_sec = int(bcfg.get("timeout_sec", default_timeout)) if timeout_raw is None else int(timeout_raw)
    timeout_grace = int(getattr(args, "timeout_grace", DEFAULT_TIMEOUT_GRACE_SEC) or DEFAULT_TIMEOUT_GRACE_SEC)
    state_file = pathlib.Path(args.state_file) if getattr(args, "state_file", None) else None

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

    out_dir = pathlib.Path(args.out_dir)
    run_id = str(getattr(args, "run_id", "") or "").strip() or generate_run_id()
    run_artifacts_dir = out_dir / "runs" / f"{args.run_name}_{run_id}"
    stream_log = out_dir / f"{args.run_name}_stream.log"
    raw_log = out_dir / f"{args.run_name}_raw.log"
    out_md = out_dir / f"{args.run_name}_out.md"
    final_md = out_dir / f"{args.run_name}_final.md"
    run_stream_log = run_artifacts_dir / f"{args.run_name}_stream.log"
    run_raw_log = run_artifacts_dir / f"{args.run_name}_raw.log"
    run_out_md = run_artifacts_dir / f"{args.run_name}_out.md"
    run_final_md = run_artifacts_dir / f"{args.run_name}_final.md"
    run_meta_json = run_artifacts_dir / "run_meta.json"
    agy_builder_settings_file = run_artifacts_dir / f"{args.run_name}_agy_builder.settings.json"
    generated_agy_settings_file: pathlib.Path | None = None
    builder_agy_settings: dict[str, Any] | None = None
    ws_lock = WorkspaceLock(args.workdir, role="builder", engine=engine, run_id=run_id)
    use_lock = not bool(getattr(args, "no_lock", False))

    if guidance_mode == "directed":
        directed_guard = build_directed_builder_guard(
            max_sanity_checks=int(bcfg.get("directed_max_sanity_checks", DEFAULT_DIRECTED_MAX_SANITY_CHECKS)),
            max_retries=int(bcfg.get("directed_max_retries", DEFAULT_DIRECTED_MAX_RETRIES)),
        )
        effective_prompt_text = f"{directed_guard}\n\n{prompt_text}"
    else:
        effective_prompt_text = prompt_text

    stdin_text = effective_prompt_text
    plan_extra: dict[str, Any] = {}
    if engine == "claude":
        setting_sources = getattr(args, "setting_sources", None) or bcfg.get("setting_sources")
        if not setting_sources and (getattr(args, "disable_user_hooks", False) or bool(bcfg.get("disable_user_hooks", False))):
            setting_sources = "project,local"
        cmd = build_claude_command(
            model=model,
            effort=effort,
            mcp_config=mcp_cfg,
            allowed_tools=bcfg.get("allowed_tools"),
            disallowed_tools=bcfg.get("disallowed_tools"),
            strict_mcp=bool(bcfg.get("strict_mcp", True)),
            no_chrome=bool(bcfg.get("no_chrome", True)),
            disable_slash_commands=bool(bcfg.get("disable_slash_commands", True)),
            setting_sources=str(setting_sources).strip() if setting_sources else None,
            no_session_persistence=False,
        )
        plan_extra["disallowed_tools_count"] = len(bcfg.get("disallowed_tools", []))
        if setting_sources:
            plan_extra["setting_sources"] = str(setting_sources).strip()
    elif engine == "codex":
        ephemeral = (not args.no_ephemeral) and bool(bcfg.get("codex_ephemeral", True))
        codex_wsl = _resolve_wsl_distro(
            getattr(args, "codex_wsl_distro", None),
            bcfg,
            "codex_wsl_distro",
            "TRIAD_CODEX_WSL_DISTRO",
        )
        codex_mcp_servers = bcfg.get("codex_mcp_servers")
        auto_approve_mcp = bool(bcfg.get("codex_auto_approve_mcp_tools", True))
        mcp_overrides = build_codex_mcp_overrides(
            mcp_servers=codex_mcp_servers if isinstance(codex_mcp_servers, dict) else None,
            mcp_config=mcp_cfg,
            allowed_tools=bcfg.get("allowed_tools"),
            disallowed_tools=bcfg.get("disallowed_tools"),
            auto_approve_tools=auto_approve_mcp,
            wsl_translate=bool(codex_wsl),
        )
        ignore_cfg = bool(bcfg.get("strict_mcp", True)) and (bool(mcp_overrides) or not mcp_cfg)
        if codex_wsl and any(
            ".command=" in item and re.search(r'(?:cmd\.exe|powershell\.exe|\.bat"|\.cmd")', item, re.IGNORECASE)
            for item in mcp_overrides
        ):
            print(
                "WARNING: codex_wsl_distro is active with a Windows MCP command (cmd.exe/.bat/.cmd). "
                'Set builder.codex_wsl_distro=false in profile.json or pass --codex-wsl-distro "" '
                "to run native Windows codex.exe for Windows-only MCP servers.",
                file=sys.stderr,
            )
        cmd = build_codex_builder_command(
            model=model,
            effort=effort,
            workdir=args.workdir,
            out_md=str(run_out_md),
            ignore_user_config=ignore_cfg,
            ephemeral=ephemeral,
            mcp_servers=codex_mcp_servers if isinstance(codex_mcp_servers, dict) else None,
            mcp_config=mcp_cfg,
            allowed_tools=bcfg.get("allowed_tools"),
            disallowed_tools=bcfg.get("disallowed_tools"),
            auto_approve_mcp_tools=auto_approve_mcp,
            wsl_distro=codex_wsl,
            wsl_cwd=str(pathlib.Path(args.workdir).resolve()) if codex_wsl else None,
            skip_git_repo_check=bool(getattr(args, "codex_skip_git_repo_check", False) or bcfg.get("codex_skip_git_repo_check", False)),
            run_id=run_id if codex_wsl else None,
        )
        plan_extra["sandbox"] = "workspace-write"
        plan_extra["ignore_user_config"] = ignore_cfg
        plan_extra["codex_mcp_inline"] = bool(mcp_overrides)
        plan_extra["ephemeral"] = ephemeral
        plan_extra["disallowed_tools_count"] = 0
        if codex_wsl:
            plan_extra["wsl_distro"] = codex_wsl
            stdin_text = stdin_text.replace("\r\n", "\n")
    elif engine == "agy":
        agy_mode = str(bcfg.get("agy_mode", "accept-edits"))
        agy_settings = bcfg.get("agy_settings")
        agy_skip = bool(bcfg.get("agy_skip_permissions", False))
        agy_wsl = _resolve_wsl_distro(None, bcfg, "agy_wsl_distro", "TRIAD_AGY_WSL_DISTRO")
        resolved_agy_settings_path: str | None
        if agy_settings:
            resolved_agy_settings_path = str(agy_settings)
        else:
            builder_agy_settings = build_agy_builder_settings()
            generated_agy_settings_file = agy_builder_settings_file.resolve()
            resolved_agy_settings_path = str(generated_agy_settings_file)
        cmd = build_agy_command(
            model=model,
            effort=effort,
            mode=agy_mode,
            sandbox=True,
            disable_slash_commands=bool(bcfg.get("disable_slash_commands", True)),
            no_server=True,
            settings_path=resolved_agy_settings_path,
            skip_permissions=agy_skip,
            wsl_distro=str(agy_wsl) if agy_wsl else None,
            wsl_cwd=str(pathlib.Path(args.workdir).resolve()) if agy_wsl else None,
            run_id=run_id if agy_wsl else None,
        )
        stdin_text = json.dumps({"event": "user", "message": {"content": effective_prompt_text}}, ensure_ascii=False) + "\n"
        plan_extra["agy_mode"] = agy_mode
        plan_extra["sandbox"] = True
        if builder_agy_settings is not None:
            plan_extra["builder_settings"] = builder_agy_settings
        if agy_wsl:
            plan_extra["wsl_distro"] = str(agy_wsl)
        plan_extra["disallowed_tools_count"] = 0
    else:  # omp
        ephemeral = (not args.no_ephemeral) and bool(bcfg.get("omp_ephemeral", True))
        omp_tools = _normalize_omp_tools(
            bcfg.get("omp_tools") or bcfg.get("allowed_tools"),
            fallback=OMP_BUILDER_DEFAULT_TOOLS,
        )
        omp_only_mcp = bcfg.get("omp_only_mcp")
        strict_tools = bool(bcfg.get("strict_mcp", True)) and not omp_only_mcp
        omp_thinking = (
            "low"
            if mechanical_low
            else (
                str(bcfg.get("omp_thinking") or effort)
                if (not args.effort and bcfg.get("omp_thinking") == "auto")
                else effort
            )
        )
        cmd = build_omp_command(
            model=model,
            effort=omp_thinking,
            tools=omp_tools,
            strict_tools=strict_tools,
            only_mcp=list(omp_only_mcp) if omp_only_mcp else None,
            ephemeral=ephemeral,
            no_extensions=bool(bcfg.get("omp_no_extensions", True)),
            no_skills=bool(bcfg.get("disable_slash_commands", True)),
            no_rules=bool(bcfg.get("omp_no_rules", True)),
            no_context_files=bool(bcfg.get("omp_no_context_files", True)),
            no_lsp=bool(bcfg.get("omp_no_lsp", True)),
            no_title=True,
            no_judge=(omp_thinking != "auto") and bool(bcfg.get("omp_no_judge", True)),
            no_spotlight=bool(bcfg.get("omp_no_spotlight", True)),
        )
        plan_extra["omp_thinking"] = omp_thinking
        plan_extra["omp_tools"] = omp_tools
        plan_extra["strict_tools"] = strict_tools
        plan_extra["ephemeral"] = ephemeral
        plan_extra["disallowed_tools_count"] = 0

    telemetry_fields = _extract_cycle_telemetry_fields(
        args,
        effective_prof,
        default_complexity=routing_tier,
        state_file=state_file,
    )
    telemetry_plan_extra = {k: v for k, v in telemetry_fields.items() if k != "record_type"}

    ledger_path = pathlib.Path(args.ledger) if args.ledger else None
    loop_signal = (
        inspect_cycle_loop_signals(ledger_path, cycle_id=telemetry_fields.get("cycle_id") or None, role_key="builder")
        if ledger_path
        else {"loop_detected": False}
    )
    if loop_signal.get("loop_detected"):
        print(str(loop_signal.get("advisory") or ""), file=sys.stderr)
    policy_shadow_enabled = bool(getattr(args, "policy_shadow", False) or prof.get("policy_shadow") is True)
    shadow_recs = (
        evaluate_policy_shadow(
            role="builder",
            workflow=prof.get("workflow"),
            guidance_mode=guidance_mode,
            effort_decision={"mechanical_low": mechanical_low},
            loop_signal=loop_signal,
        )
        if policy_shadow_enabled
        else []
    )
    advisory_extra: dict[str, Any] = {}
    if loop_signal.get("loop_detected"):
        advisory_extra["loop_signal"] = loop_signal
    if policy_shadow_enabled and shadow_recs:
        advisory_extra["shadow_recommendation"] = shadow_recs

    plan = {
        "role": "builder",
        "mode": active_mode,
        "guidance_mode": guidance_mode,
        "engine": engine,
        "run_id": run_id,
        "run_artifacts_dir": str(run_artifacts_dir),
        "lock_enabled": use_lock,
        "lock_path": str(ws_lock.lock_path),
        "timeout_sec": timeout_sec,
        "state_file": str(state_file) if state_file else None,
        "profile_source": prof_source,
        "model": model,
        "tier": args.tier,
        "effort": effort,
        **({"routing_tier": routing_tier} if effort_remapped else {}),
        "effort_range": list(active_range) if active_range else None,
        "effort_reason": reason,
        "mechanical_low": mechanical_low,
        "ambiguous_effort": ambiguous_effort,
        "mixed_warning": mixed,
        **telemetry_plan_extra,
        **advisory_extra,
        **plan_extra,
        "command": cmd,
    }
    if args.dry_run:
        if getattr(args, "_parallel_capture", False):
            args._parallel_summary = plan
        else:
            print(json.dumps(plan, indent=2))
        return 0

    if use_lock:
        try:
            ws_lock.acquire()
        except WorkspaceLockError as exc:
            lock_summary = {
                "role": "builder",
                "mode": active_mode,
                "engine": engine,
                "model": model,
                "effort": effort,
                "run_id": run_id,
                "run_name": args.run_name,
                "status": "blocked_lock",
                "rc": 3,
                "raw_rc": None,
                "is_error": True,
                "error_kind": "workspace_locked",
                "lock_path": str(exc.lock_path),
                "lock_holder": exc.holder,
                "message": str(exc),
                **telemetry_fields,
            }
            print(str(exc), file=sys.stderr)
            if args.ledger:
                append_ledger(pathlib.Path(args.ledger), lock_summary)
            if state_file:
                record_workflow_state(state_file, lock_summary)
            if getattr(args, "_parallel_capture", False):
                args._parallel_summary = lock_summary
            else:
                print(json.dumps(lock_summary, indent=2))
            return 3

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        run_artifacts_dir.mkdir(parents=True, exist_ok=True)
        if engine == "agy" and builder_agy_settings is not None and generated_agy_settings_file is not None:
            generated_agy_settings_file.write_text(json.dumps(builder_agy_settings, indent=2) + "\n", encoding="utf-8")
        # Remove any stale convenience outputs from prior runs with the same --run-name.
        for stale_p in (final_md, out_md, run_out_md, run_final_md):
            try:
                stale_p.unlink(missing_ok=True)
            except OSError:
                pass

        t0 = time.monotonic()
        raw_rc, proc_stdout, timed_out = _run_cli_subprocess(
            cmd,
            input_bytes=stdin_text.encode("utf-8"),
            cwd=args.workdir,
            timeout_sec=timeout_sec,
            grace_sec=timeout_grace,
            wsl_distro=plan_extra.get("wsl_distro"),
            wsl_run_id=run_id if plan_extra.get("wsl_distro") else None,
        )
        dur = round(time.monotonic() - t0, 1)
        final_text = ""

        if engine == "claude":
            stream_log.write_bytes(proc_stdout)
            run_stream_log.write_bytes(proc_stdout)
            parsed = parse_claude_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            parsed_err = bool(res.get("is_error", False)) or (raw_rc == 0 and not res)
            summary: dict[str, Any] = {
                "role": "builder",
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "turns": res.get("turns"),
                "tool_calls": parsed["tool_calls"],
                "save_calls": parsed["save_calls"],
                "cost_usd": res.get("cost_usd"),
                **({"tokens": parsed["tokens"]} if parsed.get("tokens") is not None else {}),
                **({"usage": parsed["usage"]} if parsed.get("usage") else {}),
                "is_error": parsed_err or (raw_rc != 0) or timed_out,
                "slash_commands_loaded": parsed["init"].get("slash_commands"),
                "skills_loaded": parsed["init"].get("skills"),
                **({"session_id": parsed["session_id"]} if parsed.get("session_id") else {}),
            }
        elif engine == "codex":
            raw_log.write_bytes(proc_stdout)
            run_raw_log.write_bytes(proc_stdout)
            parsed = parse_codex_log(proc_stdout, run_out_md, run_failed=(raw_rc != 0 or timed_out))
            final_text = str(parsed.get("final_text") or "")
            summary = {
                "role": "builder",
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "tokens": parsed["tokens"],
                "stop_hooks": parsed["stop_hooks"],
                "mcp_calls": parsed["mcp_calls"],
                "ephemeral": plan_extra["ephemeral"],
                "is_error": (raw_rc != 0) or timed_out or bool(parsed.get("is_error", False)),
            }
        elif engine == "agy":
            stream_log.write_bytes(proc_stdout)
            run_stream_log.write_bytes(proc_stdout)
            parsed = parse_agy_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            parsed_err = bool(res.get("is_error", False)) or (raw_rc == 0 and not res)
            summary = {
                "role": "builder",
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "turns": res.get("turns"),
                "tool_calls": parsed["tool_calls"],
                "save_calls": parsed["save_calls"],
                "tokens": parsed["tokens"],
                "usage": parsed["usage"],
                "agy_status": res.get("status"),
                "is_error": parsed_err or (raw_rc != 0) or timed_out,
                **({"conversation_id": parsed["conversation_id"]} if parsed.get("conversation_id") else {}),
            }
        else:  # omp
            stream_log.write_bytes(proc_stdout)
            run_stream_log.write_bytes(proc_stdout)
            parsed = parse_omp_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            parsed_err = bool(res.get("is_error", False)) or (
                raw_rc == 0 and not final_text.strip() and int(res.get("turns") or 0) == 0
            )
            summary = {
                "role": "builder",
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "omp_thinking": plan_extra["omp_thinking"],
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "turns": res.get("turns"),
                "tool_calls": parsed["tool_calls"],
                "save_calls": parsed["save_calls"],
                "tokens": parsed["tokens"],
                "cost_usd": res.get("cost_usd"),
                "usage": parsed["usage"],
                "ephemeral": plan_extra["ephemeral"],
                "stop_reason": res.get("stop_reason"),
                "error": res.get("error"),
                "is_error": parsed_err or (raw_rc != 0) or timed_out,
                **({"session_id": parsed["session_id"]} if parsed.get("session_id") else {}),
            }

        summary["mode"] = active_mode
        summary["guidance_mode"] = guidance_mode
        if effort_remapped:
            summary["routing_tier"] = routing_tier
        if summary.get("cost_usd") is not None:
            summary["api_equivalent_cost_usd"] = summary["cost_usd"]
        summary.update(telemetry_fields)
        if advisory_extra:
            summary.update(advisory_extra)
        summary["timed_out"] = timed_out
        summary["timeout_sec"] = timeout_sec
        if timed_out:
            summary["is_error"] = True
            summary["error_kind"] = "timeout"
        elif raw_rc != 0 or summary.get("is_error") or not final_text.strip():
            err_info = (
                detect_quota_error(proc_stdout)
                or detect_content_filter_error(proc_stdout)
                or detect_network_error(proc_stdout)
            )
            if err_info:
                summary.update(err_info)
                summary["is_error"] = True

        is_error = bool(summary.get("is_error", False))
        effective_rc = 124 if timed_out else ((raw_rc if raw_rc != 0 else 1) if is_error else 0)
        error_kind = summary.get("error_kind")
        if is_error:
            if timed_out:
                status = "timed_out"
            elif error_kind == "quota_exceeded":
                status = "blocked_quota"
            elif error_kind == "content_filter":
                status = "blocked_content_filter"
            elif error_kind == "network_error":
                status = "blocked_network"
            else:
                status = "failed"
            # Never leave a stale final_md on failed runs.
            final_md.unlink(missing_ok=True)
            final_md_out: str | None = None
            run_final_md_out: str | None = None
        else:
            status = "completed"
            if final_text:
                final_md.write_text(final_text, encoding="utf-8")
                run_final_md.write_text(final_text, encoding="utf-8")
                final_md_out = str(final_md)
                run_final_md_out = str(run_final_md)
            else:
                final_md_out = str(final_md)
                run_final_md_out = None

        artifact_identity = capture_artifact_identity(args.workdir, effective_prof)
        summary.update(
            {
                "rc": effective_rc,
                "status": status,
                "is_error": is_error,
                "final_md": final_md_out,
                "run_final_md": run_final_md_out,
                "run_artifacts_dir": str(run_artifacts_dir),
                "meta_json": str(run_meta_json),
                "artifact_identity": artifact_identity,
            }
        )
        run_meta_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    finally:
        if generated_agy_settings_file is not None:
            try:
                generated_agy_settings_file.unlink(missing_ok=True)
            except OSError:
                pass
        if use_lock:
            ws_lock.release()

    if args.ledger:
        append_ledger(pathlib.Path(args.ledger), summary)
    if state_file:
        record_workflow_state(state_file, summary)
    if getattr(args, "_parallel_capture", False):
        args._parallel_summary = summary
    else:
        print(json.dumps(summary, indent=2))
    return effective_rc


def _cmd_reviewer(args: argparse.Namespace) -> int:
    prof, prof_source, _ = resolve_profile(args.profile, args.workdir)
    rcfg, pass_meta = merge_reviewer_pass(
        prof.get("reviewer", {}),
        args.pass_kind,
        use_fallback=bool(getattr(args, "use_fallback", False)),
    )
    effective_prof = {**prof, "reviewer": rcfg}
    prompt_path = pathlib.Path(args.prompt)
    prompt_text = prompt_path.read_text(encoding="utf-8")

    if args.pass_kind == "visual" and prof.get("workflow", {}).get("visual_pass_applicable") is False:
        print(
            "NOTE: Profile marks visual_pass_applicable=false (no UI surface detected). "
            "Proceeding with explicit --pass visual request.",
            file=sys.stderr,
        )

    engine = str(args.engine or rcfg.get("engine") or "codex").strip().lower()
    if engine not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported reviewer engine: {engine} (expected one of {SUPPORTED_ENGINES})")
    ephemeral = (not args.no_ephemeral) and bool(rcfg.get("ephemeral", True))
    max_images = int(rcfg.get("max_images", 8))

    role_key = f"reviewer-{args.pass_kind}"
    state_file_early = pathlib.Path(args.state_file) if getattr(args, "state_file", None) else None
    cycle_id_val = _resolve_cycle_id(args, state_file=state_file_early)
    ledger_path = pathlib.Path(args.ledger) if args.ledger else None
    ledger_stats = inspect_reviewer_ledger_budget(ledger_path, role_key, cycle_id=cycle_id_val or None)

    max_passes_raw = getattr(args, "max_passes", None)
    max_passes = int(rcfg.get("max_passes", DEFAULT_REVIEWER_MAX_PASSES)) if max_passes_raw is None else int(max_passes_raw)
    max_tokens_raw = getattr(args, "max_reviewer_tokens", None)
    max_ledger_tokens = (
        int(rcfg.get("max_ledger_tokens", DEFAULT_REVIEWER_MAX_LEDGER_TOKENS))
        if max_tokens_raw is None
        else int(max_tokens_raw)
    )
    allow_extra_pass = bool(getattr(args, "allow_extra_pass", False))

    req_scope = str(getattr(args, "scope", "auto") or "auto").strip().lower()
    effective_scope = ("delta" if ledger_stats["role_passes"] >= 1 else "full") if req_scope == "auto" else req_scope

    pass_cap_hit = bool(ledger_path and max_passes > 0 and ledger_stats["role_passes"] >= max_passes)
    token_budget_hit = bool(ledger_path and max_ledger_tokens > 0 and ledger_stats["reviewer_tokens"] >= max_ledger_tokens)
    budget_block_kind = ""
    if not allow_extra_pass:
        if pass_cap_hit:
            budget_block_kind = "reviewer_pass_cap_exceeded"
        elif token_budget_hit:
            budget_block_kind = "reviewer_token_budget_exceeded"

    active_range = resolve_effort_range(role=role_key, profile=effective_prof, engine=engine)
    if args.effort:
        effort = args.effort
        reason = "explicit --effort override"
    elif args.tier == "auto":
        if effective_scope == "delta" and not args.escalated_from:
            effort = active_range[0] if active_range else "low"
            reason = (
                f"delta follow-up verification (pass {ledger_stats['role_passes'] + 1}); "
                f"clamped to range floor ({effort})"
            )
        else:
            dec = classify_effort(
                prompt_text,
                role=role_key,
                escalated_from=args.escalated_from,
                profile=effective_prof,
                engine=engine,
            )
            effort, reason = dec.effort, dec.reason
    else:
        tier_map = {"micro": "low", "standard": "medium", "heavy": "high"}
        effort = tier_map[args.tier]
        reason = f"fixed --tier {args.tier}"
    routing_tier = effort
    model, effort, effort_remapped = resolve_tier_routing(
        args.model,
        args.effort or None,
        rcfg,
        engine,
        default_engine="codex",
        effort=routing_tier,
        tier=args.tier,
    )
    if effort_remapped:
        reason = f"{reason} [tier '{routing_tier}' remapped effort -> '{effort}' via models_by_tier]"

    out_dir = pathlib.Path(args.out_dir)
    run_id = str(getattr(args, "run_id", "") or "").strip() or generate_run_id()
    run_artifacts_dir = out_dir / "runs" / f"{args.run_name}_{run_id}"
    out_md = out_dir / f"{args.run_name}_out.md"
    raw_log = out_dir / f"{args.run_name}_raw.log"
    stream_log = out_dir / f"{args.run_name}_stream.log"
    full_md = out_dir / f"{args.run_name}_full.md"
    run_out_md = run_artifacts_dir / f"{args.run_name}_out.md"
    run_raw_log = run_artifacts_dir / f"{args.run_name}_raw.log"
    run_stream_log = run_artifacts_dir / f"{args.run_name}_stream.log"
    run_full_md = run_artifacts_dir / f"{args.run_name}_full.md"
    run_meta_json = run_artifacts_dir / "run_meta.json"
    agy_settings_file = run_artifacts_dir / f"{args.run_name}_agy_readonly.settings.json"
    ws_lock = WorkspaceLock(args.workdir, role=role_key, engine=engine, run_id=run_id)
    use_lock = not bool(getattr(args, "no_lock", False))
    timeout_raw = getattr(args, "timeout", None)
    timeout_sec = int(rcfg.get("timeout_sec", DEFAULT_REVIEWER_TIMEOUT_SEC)) if timeout_raw is None else int(timeout_raw)
    timeout_grace = int(getattr(args, "timeout_grace", DEFAULT_TIMEOUT_GRACE_SEC) or DEFAULT_TIMEOUT_GRACE_SEC)
    state_file = pathlib.Path(args.state_file) if getattr(args, "state_file", None) else None
    omp_allow_bash = bool(getattr(args, "omp_allow_reviewer_bash", False) or rcfg.get("omp_allow_bash", False))
    isolation_info = get_reviewer_isolation_info(engine, args.pass_kind, omp_allow_bash=omp_allow_bash)

    readonly_settings: dict[str, Any] | None = None
    plan_extra: dict[str, Any] = {}
    if engine == "codex":
        codex_wsl = _resolve_wsl_distro(
            getattr(args, "codex_wsl_distro", None),
            rcfg,
            "codex_wsl_distro",
            "TRIAD_CODEX_WSL_DISTRO",
        )
        codex_skip_git = bool(getattr(args, "codex_skip_git_repo_check", False) or rcfg.get("codex_skip_git_repo_check", False))
        cmd = build_codex_command(
            model=model,
            effort=effort,
            workdir=args.workdir,
            out_md=str(run_out_md),
            pass_kind=args.pass_kind,
            images=args.images,
            max_images=max_images,
            ephemeral=ephemeral,
            wsl_distro=str(codex_wsl) if codex_wsl else None,
            wsl_cwd=str(pathlib.Path(args.workdir).resolve()) if codex_wsl else None,
            skip_git_repo_check=codex_skip_git,
            run_id=run_id if codex_wsl else None,
        )
        if codex_wsl:
            stdin_text = prompt_text.replace("\r\n", "\n")
        plan_extra = {
            "ignore_user_config": True,
            "zero_user_mcp": True,
            "zero_stop_hooks": True,
            "ephemeral": ephemeral,
        }
        if codex_wsl:
            plan_extra["wsl_distro"] = codex_wsl
    elif engine == "claude":
        cmd = build_claude_reviewer_command(
            model=model,
            effort=effort,
            pass_kind=args.pass_kind,
            images=args.images,
            max_images=max_images,
            ephemeral=ephemeral,
        )
        plan_extra = {
            "safe_mode": True,
            "zero_user_mcp": True,
            "zero_stop_hooks": True,
            "ephemeral": ephemeral,
        }
        if args.pass_kind == "visual":
            plan_extra["image_delivery"] = "prompt_read_tool"
    elif engine == "agy":
        readonly_settings = build_agy_readonly_settings(args.pass_kind)
        agy_wsl = _resolve_wsl_distro(None, rcfg, "agy_wsl_distro", "TRIAD_AGY_WSL_DISTRO")
        cmd = build_agy_reviewer_command(
            model=model,
            effort=effort,
            pass_kind=args.pass_kind,
            settings_path=str(agy_settings_file.resolve()) if agy_wsl else str(agy_settings_file),
            images=args.images,
            max_images=max_images,
            wsl_distro=str(agy_wsl) if agy_wsl else None,
            wsl_cwd=str(pathlib.Path(args.workdir).resolve()) if agy_wsl else None,
            run_id=run_id if agy_wsl else None,
        )
        plan_extra = {
            "readonly_settings": readonly_settings,
            "zero_user_mcp": True,
        }
        if agy_wsl:
            plan_extra["wsl_distro"] = str(agy_wsl)
        if args.pass_kind == "visual":
            plan_extra["image_delivery"] = "prompt_read_tool"
    else:  # omp
        cmd = build_omp_reviewer_command(
            model=model,
            effort=effort,
            pass_kind=args.pass_kind,
            images=args.images,
            max_images=max_images,
            ephemeral=ephemeral,
            allow_bash=omp_allow_bash,
        )
        omp_rev_tools = (
            OMP_REVIEWER_VISUAL_TOOLS
            if args.pass_kind == "visual"
            else (OMP_REVIEWER_BINARY_BASH_TOOLS if omp_allow_bash else OMP_REVIEWER_BINARY_TOOLS)
        )
        plan_extra = {
            "strict_tools": True,
            "omp_tools": list(omp_rev_tools),
            "omp_allow_bash": bool(args.pass_kind == "binary" and omp_allow_bash),
            "zero_user_mcp": True,
            "zero_stop_hooks": True,
            "ephemeral": ephemeral,
        }
        if args.pass_kind == "visual":
            plan_extra["image_delivery"] = "prompt_read_tool"

    telemetry_fields = _extract_cycle_telemetry_fields(
        args,
        effective_prof,
        default_complexity=routing_tier,
        state_file=state_file,
    )
    telemetry_plan_extra = {k: v for k, v in telemetry_fields.items() if k != "record_type"}

    loop_signal = (
        inspect_cycle_loop_signals(ledger_path, cycle_id=cycle_id_val or None, role_key=role_key)
        if ledger_path
        else {"loop_detected": False}
    )
    if loop_signal.get("loop_detected"):
        print(str(loop_signal.get("advisory") or ""), file=sys.stderr)
    policy_shadow_enabled = bool(getattr(args, "policy_shadow", False) or prof.get("policy_shadow") is True)
    shadow_recs = (
        evaluate_policy_shadow(
            role=role_key,
            pass_kind=args.pass_kind,
            workflow=prof.get("workflow"),
            loop_signal=loop_signal,
        )
        if policy_shadow_enabled
        else []
    )
    advisory_extra: dict[str, Any] = {}
    if loop_signal.get("loop_detected"):
        advisory_extra["loop_signal"] = loop_signal
    if policy_shadow_enabled and shadow_recs:
        advisory_extra["shadow_recommendation"] = shadow_recs

    plan = {
        "role": role_key,
        "engine": engine,
        "run_id": run_id,
        "run_artifacts_dir": str(run_artifacts_dir),
        "lock_enabled": use_lock,
        "lock_path": str(ws_lock.lock_path),
        "timeout_sec": timeout_sec,
        "state_file": str(state_file) if state_file else None,
        "isolation_guarantee": isolation_info,
        "profile_source": prof_source,
        "model": model,
        "pass": args.pass_kind,
        "pass_override_applied": pass_meta["pass_override_applied"],
        "using_fallback": pass_meta["using_fallback"],
        "fallback_configured": pass_meta["fallback_configured"],
        "scope": effective_scope,
        "tier": args.tier,
        "effort": effort,
        **({"routing_tier": routing_tier} if effort_remapped else {}),
        "effort_range": list(active_range) if active_range else None,
        "effort_reason": reason,
        "budget_guard": {
            "prior_role_passes": ledger_stats["role_passes"],
            "max_passes": max_passes,
            "prior_reviewer_tokens": ledger_stats["reviewer_tokens"],
            "max_ledger_tokens": max_ledger_tokens,
            "allow_extra_pass": allow_extra_pass,
            "would_block": bool(budget_block_kind),
            "block_kind": budget_block_kind or None,
        },
        **telemetry_plan_extra,
        **advisory_extra,
        **plan_extra,
        "image_count": len(args.images or []),
        "command": cmd,
    }
    if isolation_info.get("warning"):
        print(f"WARNING: {isolation_info['warning']}", file=sys.stderr)
    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return 0

    if budget_block_kind:
        block_msg = (
            f"STOP: {budget_block_kind} for {role_key} "
            f"(prior_passes={ledger_stats['role_passes']}/{max_passes}, "
            f"prior_reviewer_tokens={ledger_stats['reviewer_tokens']}/{max_ledger_tokens}). "
            "Surface remaining P1/P2 trade-offs to the user instead of looping; "
            "pass --allow-extra-pass ONLY after explicit user approval."
        )
        print(block_msg, file=sys.stderr)
        budget_summary = {
            "role": role_key,
            "engine": engine,
            "model": model,
            "effort": effort,
            "run_id": run_id,
            "run_name": args.run_name,
            "scope": effective_scope,
            "status": "blocked_budget",
            "rc": 2,
            "raw_rc": None,
            "is_error": True,
            "verdict_valid": False,
            "review_acceptance": "invalid_run",
            "error_kind": budget_block_kind,
            "prior_role_passes": ledger_stats["role_passes"],
            "max_passes": max_passes,
            "prior_reviewer_tokens": ledger_stats["reviewer_tokens"],
            "max_ledger_tokens": max_ledger_tokens,
            "ledger": str(ledger_path) if ledger_path else None,
            "message": block_msg,
            **telemetry_fields,
        }
        if state_file:
            record_workflow_state(state_file, budget_summary)
        print(json.dumps(budget_summary, indent=2))
        return 2

    if use_lock:
        try:
            ws_lock.acquire()
        except WorkspaceLockError as exc:
            lock_summary = {
                "role": role_key,
                "engine": engine,
                "model": model,
                "effort": effort,
                "run_id": run_id,
                "run_name": args.run_name,
                "scope": effective_scope,
                "status": "blocked_lock",
                "rc": 3,
                "raw_rc": None,
                "is_error": True,
                "verdict_valid": False,
                "review_acceptance": "invalid_run",
                "error_kind": "workspace_locked",
                "lock_path": str(exc.lock_path),
                "lock_holder": exc.holder,
                "message": str(exc),
                **telemetry_fields,
            }
            print(str(exc), file=sys.stderr)
            if args.ledger:
                append_ledger(pathlib.Path(args.ledger), lock_summary)
            if state_file:
                record_workflow_state(state_file, lock_summary)
            print(json.dumps(lock_summary, indent=2))
            return 3

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        run_artifacts_dir.mkdir(parents=True, exist_ok=True)
        # Clear any stale review outputs from prior attempts with the same --run-name.
        for stale_p in (full_md, out_md, run_out_md, run_full_md):
            try:
                stale_p.unlink(missing_ok=True)
            except OSError:
                pass

        artifact_identity = capture_artifact_identity(args.workdir, prof)
        exclude_mutation_paths = [out_dir, run_artifacts_dir]
        if ledger_path is not None:
            exclude_mutation_paths.append(ledger_path)
        if state_file is not None:
            exclude_mutation_paths.append(state_file)
        ws_before = _capture_workspace_fingerprint(args.workdir, exclude_mutation_paths)

        if effective_scope == "delta":
            scope_guard = (
                f"DELTA VERIFICATION MODE (Pass {ledger_stats['role_passes'] + 1}): "
                "Verify ONLY the listed prior findings and current git diff / changed files. "
                "Do NOT re-audit untouched modules or expand scope into unrelated edge cases. "
                "Keep shell commands tightly bounded (target <= 12 commands) and conclude once every checklist item is verified."
            )
        else:
            scope_guard = (
                "Keep shell commands focused and non-redundant (target <= 20 commands); "
                "run the repo verifier once rather than re-reading unchanged files."
            )

        if engine == "codex":
            guard = (
                "SYSTEM GUARD: Read-only audit (--ignore-user-config). "
                "Do NOT call MCP tools, external memory vaults, or hooks; write your full structured audit directly. "
                f"{scope_guard}"
            )
            full_prompt = f"{guard}\n\n{prompt_text}"
            stdin_text = full_prompt
        elif engine == "claude":
            guard = (
                "SYSTEM GUARD: Read-only Reviewer audit (--safe-mode --permission-mode plan). "
                "Do NOT edit files, call MCP tools, or touch memory vaults; write your full structured audit directly. "
                f"{scope_guard}"
            )
            parts = [guard]
            if args.pass_kind == "visual":
                parts.append(format_image_read_appendix(args.images, "Read"))
            parts.append(prompt_text)
            stdin_text = "\n\n".join(parts)
        elif engine == "agy":
            agy_settings_file.write_text(json.dumps(readonly_settings, indent=2) + "\n", encoding="utf-8")
            guard = (
                "SYSTEM GUARD: Read-only Reviewer audit (--mode plan with deny write/mcp/web settings). "
                "Do NOT edit files, call MCP tools, or touch memory vaults; write your full structured audit directly. "
                f"{scope_guard}"
            )
            parts = [guard]
            if args.pass_kind == "visual":
                parts.append(format_image_read_appendix(args.images, "read_file", wsl_translate=bool(agy_wsl)))
            parts.append(prompt_text)
            full_prompt = "\n\n".join(parts)
            stdin_text = json.dumps({"event": "user", "message": {"content": full_prompt}}, ensure_ascii=False) + "\n"
        else:  # omp
            guard = (
                "SYSTEM GUARD: Read-only Reviewer audit (--no-tools allow-list, --no-extensions, --no-skills). "
                "Do NOT edit files, call MCP tools, or touch memory vaults; write your full structured audit directly. "
                f"{scope_guard}"
            )
            parts = [guard]
            if args.pass_kind == "visual":
                parts.append(format_image_read_appendix(args.images, "read"))
            parts.append(prompt_text)
            stdin_text = "\n\n".join(parts)

        t0 = time.monotonic()
        active_wsl_distro = codex_wsl if engine == "codex" else (agy_wsl if engine == "agy" else None)
        if active_wsl_distro:
            stdin_text = stdin_text.replace("\r\n", "\n")
        raw_rc, proc_stdout, timed_out = _run_cli_subprocess(
            cmd,
            input_bytes=stdin_text.encode("utf-8"),
            cwd=args.workdir,
            timeout_sec=timeout_sec,
            grace_sec=timeout_grace,
            wsl_distro=active_wsl_distro,
            wsl_run_id=run_id if active_wsl_distro else None,
        )
        dur = round(time.monotonic() - t0, 1)
        ws_after = _capture_workspace_fingerprint(args.workdir, exclude_mutation_paths)
        reviewer_mutated_files = _diff_workspace_fingerprints(ws_before, ws_after)

        final_text = ""
        if engine == "codex":
            raw_log.write_bytes(proc_stdout)
            run_raw_log.write_bytes(proc_stdout)
            parsed = parse_codex_log(proc_stdout, run_out_md, run_failed=(raw_rc != 0 or timed_out))
            final_text = str(parsed.get("final_text") or "")
            summary = {
                "role": role_key,
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "tokens": parsed["tokens"],
                "stop_hooks": parsed["stop_hooks"],
                "mcp_calls": parsed["mcp_calls"],
                "ephemeral": ephemeral,
                "is_error": (raw_rc != 0) or timed_out or bool(parsed.get("is_error", False)),
            }
        elif engine == "claude":
            stream_log.write_bytes(proc_stdout)
            run_stream_log.write_bytes(proc_stdout)
            parsed = parse_claude_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            parsed_err = bool(res.get("is_error", False)) or (raw_rc == 0 and not res)
            summary = {
                "role": role_key,
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "turns": res.get("turns"),
                "tool_calls": parsed["tool_calls"],
                "cost_usd": res.get("cost_usd"),
                **({"tokens": parsed["tokens"]} if parsed.get("tokens") is not None else {}),
                **({"usage": parsed["usage"]} if parsed.get("usage") else {}),
                "is_error": parsed_err or (raw_rc != 0) or timed_out,
                "ephemeral": ephemeral,
                "slash_commands_loaded": parsed["init"].get("slash_commands"),
                "skills_loaded": parsed["init"].get("skills"),
                **({"session_id": parsed["session_id"]} if parsed.get("session_id") else {}),
            }
        elif engine == "agy":
            stream_log.write_bytes(proc_stdout)
            run_stream_log.write_bytes(proc_stdout)
            parsed = parse_agy_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            parsed_err = bool(res.get("is_error", False)) or (raw_rc == 0 and not res)
            summary = {
                "role": role_key,
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "turns": res.get("turns"),
                "tool_calls": parsed["tool_calls"],
                "tokens": parsed["tokens"],
                "usage": parsed["usage"],
                "agy_status": res.get("status"),
                "is_error": parsed_err or (raw_rc != 0) or timed_out,
                **({"conversation_id": parsed["conversation_id"]} if parsed.get("conversation_id") else {}),
            }
        else:  # omp
            stream_log.write_bytes(proc_stdout)
            run_stream_log.write_bytes(proc_stdout)
            parsed = parse_omp_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            parsed_err = bool(res.get("is_error", False)) or (
                raw_rc == 0 and not final_text.strip() and int(res.get("turns") or 0) == 0
            )
            summary = {
                "role": role_key,
                "engine": engine,
                "run_id": run_id,
                "run_name": args.run_name,
                "model": model,
                "effort": effort,
                "raw_rc": raw_rc,
                "duration_sec": dur,
                "turns": res.get("turns"),
                "tool_calls": parsed["tool_calls"],
                "tokens": parsed["tokens"],
                "cost_usd": res.get("cost_usd"),
                "usage": parsed["usage"],
                "ephemeral": ephemeral,
                "stop_reason": res.get("stop_reason"),
                "error": res.get("error"),
                "is_error": parsed_err or (raw_rc != 0) or timed_out,
                **({"session_id": parsed["session_id"]} if parsed.get("session_id") else {}),
            }

        summary["scope"] = effective_scope
        summary["using_fallback"] = pass_meta["using_fallback"]
        summary["fallback_configured"] = pass_meta["fallback_configured"]
        if effort_remapped:
            summary["routing_tier"] = routing_tier
        if summary.get("cost_usd") is not None:
            summary["api_equivalent_cost_usd"] = summary["cost_usd"]
        summary.update(telemetry_fields)
        if advisory_extra:
            summary.update(advisory_extra)
        summary["timed_out"] = timed_out
        summary["timeout_sec"] = timeout_sec
        if timed_out:
            summary["is_error"] = True
            summary["error_kind"] = "timeout"
        elif raw_rc != 0 or summary.get("is_error") or not final_text.strip():
            err_info = (
                detect_quota_error(proc_stdout)
                or detect_content_filter_error(proc_stdout)
                or detect_network_error(proc_stdout)
            )
            if err_info:
                summary.update(err_info)
                summary["is_error"] = True

        if not timed_out:
            if not final_text.strip() and not summary.get("is_error"):
                summary["is_error"] = True
                summary.setdefault("error_kind", "empty_reviewer_output")
            elif not final_text.strip() and not summary.get("error_kind"):
                summary["error_kind"] = "empty_reviewer_output"

        if reviewer_mutated_files:
            summary["reviewer_mutated_workspace"] = True
            summary["reviewer_mutated_files"] = reviewer_mutated_files
            summary["is_error"] = True
            summary["error_kind"] = "reviewer_workspace_mutation"
        else:
            summary["reviewer_mutated_workspace"] = False

        is_error = bool(summary.get("is_error", False))
        effective_rc = 124 if (timed_out and not reviewer_mutated_files) else ((raw_rc if raw_rc != 0 else 1) if is_error else 0)
        error_kind = summary.get("error_kind")
        if is_error:
            if timed_out and not reviewer_mutated_files:
                status = "timed_out"
            elif error_kind == "quota_exceeded":
                status = "blocked_quota"
                if pass_meta["fallback_configured"] and not pass_meta["using_fallback"]:
                    summary["recommended_fallback"] = pass_meta["fallback_preview"]
                    print(
                        f"HINT: Primary reviewer hit quota. Re-run with --use-fallback "
                        f"({pass_meta['fallback_preview']}).",
                        file=sys.stderr,
                    )
            elif error_kind == "content_filter":
                status = "blocked_content_filter"
            elif error_kind == "network_error":
                status = "blocked_network"
            else:
                status = "failed"
            # Never emit or preserve a stale verdict file when the review run failed.
            full_md.unlink(missing_ok=True)
            run_full_md.unlink(missing_ok=True)
            full_len = 0
            full_md_out: str | None = None
            run_full_md_out: str | None = None
            verdict_sha256: str | None = None
            verdict_valid = False
            review_acceptance = "invalid_run"
        else:
            status = "completed"
            full_md.write_text(final_text, encoding="utf-8")
            run_full_md.write_text(final_text, encoding="utf-8")
            full_len = len(final_text)
            full_md_out = str(full_md)
            run_full_md_out = str(run_full_md)
            verdict_sha256 = hashlib.sha256(final_text.encode("utf-8")).hexdigest()
            verdict_valid = True
            review_acceptance = "inspect_verdict"

        summary.update(
            {
                "rc": effective_rc,
                "status": status,
                "is_error": is_error,
                "verdict_valid": verdict_valid,
                "review_acceptance": review_acceptance,
                "full_len": full_len,
                "full_md": full_md_out,
                "run_full_md": run_full_md_out,
                "verdict_sha256": verdict_sha256,
                "run_artifacts_dir": str(run_artifacts_dir),
                "meta_json": str(run_meta_json),
                "artifact_identity": artifact_identity,
                "isolation_guarantee": isolation_info,
            }
        )
        run_meta_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    finally:
        if use_lock:
            ws_lock.release()

    if args.ledger:
        append_ledger(pathlib.Path(args.ledger), summary)
    if state_file:
        record_workflow_state(state_file, summary)
    print(json.dumps(summary, indent=2))
    return effective_rc


def _cmd_investigator(args: argparse.Namespace) -> int:
    workdir_path = pathlib.Path(args.workdir).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    if out_dir == workdir_path or workdir_path.is_relative_to(out_dir):
        print(
            json.dumps(
                {
                    "role": "investigator",
                    "status": "invalid_out_dir",
                    "rc": 2,
                    "is_error": True,
                    "error_kind": "invalid_out_dir",
                    "message": "--out-dir must not be the workdir or a parent of workdir",
                },
                indent=2,
            )
        )
        return 2

    prof, prof_source, _ = resolve_profile(args.profile, str(workdir_path))
    use_fallback = bool(getattr(args, "use_fallback", False))
    raw_inv = prof.get("investigator")
    fallback_configured = isinstance(raw_inv, dict) and isinstance(raw_inv.get("fallback"), dict) and bool(raw_inv.get("fallback"))
    icfg = resolve_investigator_config(prof, use_fallback=use_fallback)
    try:
        guidance_mode = resolve_investigator_guidance_mode(
            getattr(args, "guidance_mode", None), icfg
        )
    except ValueError as exc:
        print(
            json.dumps(
                {
                    "role": "investigator",
                    "status": "invalid_guidance_mode",
                    "rc": 2,
                    "is_error": True,
                    "error_kind": "invalid_guidance_mode",
                    "message": str(exc),
                },
                indent=2,
            )
        )
        return 2
    raw_mq = icfg.get("directed_max_queries")
    if raw_mq is None:
        directed_max_queries = DEFAULT_DIRECTED_INVESTIGATOR_MAX_QUERIES
    else:
        try:
            if isinstance(raw_mq, bool):
                raise ValueError("bool is not allowed")
            directed_max_queries = int(raw_mq)
            if directed_max_queries < 1:
                raise ValueError("must be >= 1")
        except (TypeError, ValueError) as exc:
            print(
                json.dumps(
                    {
                        "role": "investigator",
                        "status": "invalid_config",
                        "rc": 2,
                        "is_error": True,
                        "error_kind": "invalid_directed_max_queries",
                        "message": f"Invalid investigator.directed_max_queries ({raw_mq!r}): {exc}",
                    },
                    indent=2,
                )
            )
            return 2
    effective_prof = {**prof, "investigator": icfg}
    prompt_path = pathlib.Path(args.prompt)
    prompt_resolved = prompt_path.resolve()

    run_id = str(getattr(args, "run_id", "") or "").strip() or generate_run_id()
    run_artifacts_dir = out_dir / "runs" / f"{args.run_name}_{run_id}"
    out_md = out_dir / f"{args.run_name}_full.md"
    raw_log = out_dir / f"{args.run_name}.raw.log"
    meta_path = out_dir / f"{args.run_name}.meta.json"
    run_full_md = run_artifacts_dir / f"{args.run_name}_full.md"
    run_meta = run_artifacts_dir / "run_meta.json"
    agy_settings_file = run_artifacts_dir / f"{args.run_name}.agy_readonly.settings.json"

    collision_targets = {
        out_md.resolve(),
        raw_log.resolve(),
        meta_path.resolve(),
        run_full_md.resolve(),
        run_meta.resolve(),
        agy_settings_file.resolve(),
    }
    if prompt_resolved in collision_targets:
        print(
            json.dumps(
                {
                    "role": "investigator",
                    "status": "prompt_output_collision",
                    "rc": 2,
                    "is_error": True,
                    "error_kind": "prompt_output_collision",
                    "message": f"--prompt path ({prompt_resolved}) collides with an investigator output path",
                },
                indent=2,
            )
        )
        return 2

    prompt_text = prompt_path.read_text(encoding="utf-8")

    engine = str(args.engine or icfg.get("engine") or "codex").strip().lower()
    if engine not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported investigator engine: {engine} (expected one of {SUPPORTED_ENGINES})")
    ephemeral = (not bool(getattr(args, "no_ephemeral", False))) and bool(icfg.get("ephemeral", True))
    no_shell = bool(getattr(args, "no_shell", False)) or bool(icfg.get("no_shell", False))
    omp_allow_bash = (not no_shell) and bool(
        getattr(args, "omp_allow_investigator_bash", False) or icfg.get("omp_allow_bash", False)
    )
    isolation_info = get_investigator_isolation_info(
        engine,
        no_shell=no_shell,
        omp_allow_bash=omp_allow_bash,
    )

    role_key = "investigator"
    active_range = resolve_effort_range(role=role_key, profile=effective_prof, engine=engine)
    if args.effort:
        effort = args.effort
        reason = "explicit --effort override"
        effort_dec = EffortDecision(
            effort=effort,
            reason=reason,
            mixed_warning=False,
            signals={},
        )
    elif args.tier == "auto":
        effort_dec = classify_effort(
            prompt_text,
            role=role_key,
            escalated_from=args.escalated_from,
            profile=effective_prof,
            engine=engine,
        )
        effort, reason = effort_dec.effort, effort_dec.reason
    else:
        tier_map = {"micro": "low", "standard": "medium", "heavy": "high"}
        effort = tier_map[args.tier]
        reason = f"fixed --tier {args.tier}"
        effort_dec = EffortDecision(
            effort=effort,
            reason=reason,
            mixed_warning=False,
            signals={},
        )
    routing_tier = effort
    model, effort, effort_remapped = resolve_tier_routing(
        args.model,
        args.effort or None,
        icfg,
        engine,
        default_engine=str(icfg.get("engine") or "codex"),
        effort=routing_tier,
        tier=args.tier,
    )
    if effort_remapped:
        reason = f"{reason} [tier '{routing_tier}' remapped effort -> '{effort}' via models_by_tier]"

    ws_lock = WorkspaceLock(str(workdir_path), role=role_key, engine=engine, run_id=run_id)
    use_lock = not bool(getattr(args, "no_lock", False))
    default_timeout = (
        DEFAULT_DIRECTED_INVESTIGATOR_TIMEOUT_SEC
        if guidance_mode == "directed"
        else DEFAULT_INVESTIGATOR_TIMEOUT_SEC
    )
    timeout_raw = getattr(args, "timeout", None)
    if timeout_raw is not None:
        timeout_sec = float(timeout_raw)
    elif icfg.get("timeout_sec_explicit") and icfg.get("timeout_sec") is not None:
        timeout_sec = float(icfg["timeout_sec"])
    else:
        timeout_sec = float(default_timeout)
    timeout_grace = float(getattr(args, "timeout_grace", DEFAULT_TIMEOUT_GRACE_SEC))
    state_file = pathlib.Path(args.state_file) if getattr(args, "state_file", None) else None
    ledger_path = pathlib.Path(args.ledger) if args.ledger else None

    codex_wsl: str | None = None
    agy_wsl: str | None = None
    readonly_settings: dict[str, Any] | None = None
    if engine == "codex":
        codex_wsl = _resolve_wsl_distro(
            getattr(args, "codex_wsl_distro", None),
            icfg,
            "codex_wsl_distro",
            "TRIAD_CODEX_WSL_DISTRO",
        )
        codex_skip_git = bool(
            getattr(args, "codex_skip_git_repo_check", False)
            or icfg.get("codex_skip_git_repo_check", False)
        )
        cmd = build_codex_command(
            model=model,
            effort=effort,
            workdir=str(workdir_path),
            out_md=str(out_md),
            pass_kind="binary",
            images=[],
            max_images=0,
            ephemeral=ephemeral,
            wsl_distro=str(codex_wsl) if codex_wsl else None,
            wsl_cwd=str(workdir_path) if codex_wsl else None,
            skip_git_repo_check=codex_skip_git,
            run_id=run_id if codex_wsl else None,
        )
    elif engine == "claude":
        cmd = build_claude_investigator_command(
            model=model,
            effort=effort,
            no_shell=no_shell,
            ephemeral=ephemeral,
            setting_sources=icfg.get("setting_sources"),
        )
    elif engine == "agy":
        readonly_settings = build_agy_readonly_settings("binary", no_shell=no_shell)
        agy_wsl = _resolve_wsl_distro(
            getattr(args, "agy_wsl_distro", None),
            icfg,
            "agy_wsl_distro",
            "TRIAD_AGY_WSL_DISTRO",
        )
        cmd = build_agy_investigator_command(
            model=model,
            effort=effort,
            settings_path=str(agy_settings_file),
            wsl_distro=str(agy_wsl) if agy_wsl else None,
            wsl_cwd=str(workdir_path) if agy_wsl else None,
            run_id=run_id if agy_wsl else None,
        )
    else:  # omp
        cmd = build_omp_investigator_command(
            model=model,
            effort=effort,
            ephemeral=ephemeral,
            allow_bash=omp_allow_bash,
        )

    active_wsl_distro = codex_wsl if engine == "codex" else (agy_wsl if engine == "agy" else None)

    telemetry_fields = _extract_cycle_telemetry_fields(
        args,
        effective_prof,
        default_complexity=routing_tier,
        state_file=state_file,
    )
    telemetry_fields["record_type"] = "investigator_run"
    telemetry_fields["non_blocking"] = True

    loop_signal = (
        inspect_cycle_loop_signals(ledger_path, cycle_id=telemetry_fields.get("cycle_id") or None, role_key=role_key)
        if ledger_path
        else {"loop_detected": False}
    )
    if loop_signal.get("loop_detected"):
        print(str(loop_signal.get("advisory") or ""), file=sys.stderr)
    policy_shadow_enabled = bool(getattr(args, "policy_shadow", False) or prof.get("policy_shadow") is True)
    shadow_recs = (
        evaluate_policy_shadow(
            role=role_key,
            workflow=prof.get("workflow"),
            loop_signal=loop_signal,
        )
        if policy_shadow_enabled
        else []
    )
    advisory_extra: dict[str, Any] = {}
    if loop_signal.get("loop_detected"):
        advisory_extra["loop_signal"] = loop_signal
    if policy_shadow_enabled and shadow_recs:
        advisory_extra["shadow_recommendation"] = shadow_recs

    effort_decision_payload = {
        **dataclasses.asdict(effort_dec),
        "effort": effort,
        "reason": reason,
        "range": list(active_range) if active_range else None,
        **({"routing_tier": routing_tier} if effort_remapped else {}),
    }

    if isolation_info.get("warning"):
        print(f"WARNING: {isolation_info['warning']}", file=sys.stderr)

    if args.dry_run:
        plan = {
            "role": role_key,
            "dry_run": True,
            "engine": engine,
            "model": model,
            "effort": effort,
            "command": cmd,
            "isolation_info": isolation_info,
            "wsl_distro": active_wsl_distro,
            "out_md": str(out_md),
            "full_md": str(out_md),
            "run_full_md": str(run_full_md),
            "run_artifacts_dir": str(run_artifacts_dir),
            "raw_log": str(raw_log),
            "meta_path": str(meta_path),
            "meta_json": str(run_meta),
            "effort_decision": effort_decision_payload,
            "run_id": run_id,
            "run_name": args.run_name,
            "guidance_mode": guidance_mode,
            "timeout_sec": timeout_sec,
            "ephemeral": ephemeral,
            "no_shell": no_shell,
            "profile_source": prof_source,
            "using_fallback": use_fallback,
            "fallback_configured": fallback_configured,
            "lock_enabled": use_lock,
            "lock_path": str(ws_lock.lock_path),
            **{k: v for k, v in telemetry_fields.items() if k != "record_type"},
            **advisory_extra,
        }
        if engine == "agy":
            plan["readonly_settings"] = readonly_settings
        print(json.dumps(plan, indent=2))
        return 0

    if use_lock:
        try:
            ws_lock.acquire()
        except WorkspaceLockError as exc:
            lock_summary = {
                "role": role_key,
                "engine": engine,
                "model": model,
                "effort": effort,
                "run_id": run_id,
                "run_name": args.run_name,
                "guidance_mode": guidance_mode,
                "status": "blocked_lock",
                "rc": 3,
                "raw_rc": None,
                "is_error": True,
                "error_kind": "workspace_locked",
                "duration_sec": 0.0,
                "tokens": None,
                "cost_usd": None,
                "isolation_info": isolation_info,
                "mutated_files": [],
                "lock_path": str(exc.lock_path),
                "lock_holder": exc.holder,
                "message": str(exc),
                **telemetry_fields,
            }
            print(str(exc), file=sys.stderr)
            if ledger_path:
                append_ledger(ledger_path, lock_summary)
            if state_file:
                record_workflow_state(state_file, lock_summary, non_blocking=True)
            print(json.dumps(lock_summary, indent=2))
            return 3

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        run_artifacts_dir.mkdir(parents=True, exist_ok=True)
        for stale_p in (out_md, raw_log, meta_path, run_full_md, run_meta):
            try:
                stale_p.unlink(missing_ok=True)
            except OSError:
                pass

        artifact_identity = capture_artifact_identity(str(workdir_path), prof)
        exclude_mutation_paths = [out_dir, run_artifacts_dir]
        if ledger_path is not None:
            exclude_mutation_paths.append(ledger_path)
        if state_file is not None:
            exclude_mutation_paths.append(state_file)
        default_sensitive_globs = [".env", ".env.*", "*.env", "*.key", "*.pem"]
        forbidden_globs = [
            str(g).strip()
            for g in ((prof.get("guards") or {}).get("forbidden_tracked_globs") or [])
            if str(g).strip()
        ]
        ignored_watch_patterns = list(dict.fromkeys([*forbidden_globs, *default_sensitive_globs]))
        ws_before = _capture_workspace_fingerprint(
            str(workdir_path),
            exclude_mutation_paths,
            include_ignored=True,
            ignored_watch_patterns=ignored_watch_patterns,
        )

        shell_note = (
            "Shell/command execution is DISABLED; use read/search tools only."
            if no_shell
            else "Use only strictly read-only inspection commands; do NOT create, modify, or delete any file."
        )
        guard = (
            f"SYSTEM GUARD: Strictly read-only Investigator run ({engine}). "
            "Do NOT edit files, call MCP tools, touch memory vaults, or mutate workspace state. "
            f"{shell_note} Return concise, evidence-backed findings directly."
        )
        if guidance_mode == "directed":
            directed_guard = build_directed_investigator_guard(
                max_queries=directed_max_queries,
            )
            guard = f"{directed_guard}\n\n{guard}"
        if engine == "agy":
            assert readonly_settings is not None
            agy_settings_file.write_text(json.dumps(readonly_settings, indent=2) + "\n", encoding="utf-8")
            full_prompt = f"{guard}\n\n{prompt_text}"
            stdin_text = json.dumps({"event": "user", "message": {"content": full_prompt}}, ensure_ascii=False) + "\n"
        else:
            stdin_text = f"{guard}\n\n{prompt_text}"

        if active_wsl_distro:
            stdin_text = stdin_text.replace("\r\n", "\n")

        t0 = time.monotonic()
        raw_rc, proc_stdout, timed_out = _run_cli_subprocess(
            cmd,
            input_bytes=stdin_text.encode("utf-8"),
            cwd=str(workdir_path),
            timeout_sec=timeout_sec,
            grace_sec=timeout_grace,
            wsl_distro=active_wsl_distro,
            wsl_run_id=run_id if active_wsl_distro else None,
        )
        dur = round(time.monotonic() - t0, 1)
        ws_after = _capture_workspace_fingerprint(
            str(workdir_path),
            exclude_mutation_paths,
            include_ignored=True,
            ignored_watch_patterns=ignored_watch_patterns,
        )
        mutated_files = _diff_workspace_fingerprints(ws_before, ws_after)

        raw_log.write_bytes(proc_stdout)
        final_text = ""
        tokens_val: int | None = None
        cost_val: float | None = None
        parsed_err = False
        extra_summary: dict[str, Any] = {}

        if engine == "codex":
            parsed = parse_codex_log(proc_stdout, out_md, run_failed=(raw_rc != 0 or timed_out))
            final_text = str(parsed.get("final_text") or "")
            tokens_val = parsed.get("tokens")
            parsed_err = bool(parsed.get("is_error", False))
            extra_summary = {
                "stop_hooks": parsed.get("stop_hooks"),
                "mcp_calls": parsed.get("mcp_calls"),
                "ephemeral": ephemeral,
            }
        elif engine == "claude":
            parsed = parse_claude_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            tokens_val = parsed.get("tokens")
            cost_val = res.get("cost_usd")
            parsed_err = bool(res.get("is_error", False)) or (raw_rc == 0 and not res)
            extra_summary = {
                "turns": res.get("turns"),
                "tool_calls": parsed.get("tool_calls"),
                **({"usage": parsed["usage"]} if parsed.get("usage") else {}),
                "ephemeral": ephemeral,
                **({"session_id": parsed["session_id"]} if parsed.get("session_id") else {}),
            }
        elif engine == "agy":
            parsed = parse_agy_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            tokens_val = parsed.get("tokens")
            parsed_err = bool(res.get("is_error", False)) or (raw_rc == 0 and not res)
            extra_summary = {
                "turns": res.get("turns"),
                "tool_calls": parsed.get("tool_calls"),
                "usage": parsed.get("usage"),
                "agy_status": res.get("status"),
                **({"conversation_id": parsed["conversation_id"]} if parsed.get("conversation_id") else {}),
            }
        else:  # omp
            parsed = parse_omp_stream(proc_stdout)
            res = parsed["result"]
            final_text = str(res.get("result") or "")
            tokens_val = parsed.get("tokens")
            cost_val = res.get("cost_usd")
            parsed_err = bool(res.get("is_error", False)) or (
                raw_rc == 0 and not final_text.strip() and int(res.get("turns") or 0) == 0
            )
            extra_summary = {
                "turns": res.get("turns"),
                "tool_calls": parsed.get("tool_calls"),
                "usage": parsed.get("usage"),
                "ephemeral": ephemeral,
                "stop_reason": res.get("stop_reason"),
                "error": res.get("error"),
                **({"session_id": parsed["session_id"]} if parsed.get("session_id") else {}),
            }

        summary: dict[str, Any] = {
            "role": role_key,
            "engine": engine,
            "run_id": run_id,
            "run_name": args.run_name,
            "guidance_mode": guidance_mode,
            "model": model,
            "effort": effort,
            "raw_rc": raw_rc,
            "duration_sec": dur,
            "tokens": tokens_val,
            "cost_usd": cost_val,
            "is_error": parsed_err or (raw_rc != 0) or timed_out,
            "error_kind": None,
            "timed_out": timed_out,
            "timeout_sec": timeout_sec,
            "using_fallback": use_fallback,
            "fallback_configured": fallback_configured,
            "isolation_info": isolation_info,
            "mutated_files": mutated_files,
            "effort_decision": effort_decision_payload,
            "wsl_distro": active_wsl_distro,
            **extra_summary,
        }
        if effort_remapped:
            summary["routing_tier"] = routing_tier
        if cost_val is not None:
            summary["api_equivalent_cost_usd"] = cost_val
        summary.update(telemetry_fields)
        if advisory_extra:
            summary.update(advisory_extra)

        if timed_out:
            summary["is_error"] = True
            summary["error_kind"] = "timeout"
        elif raw_rc != 0 or summary["is_error"] or not final_text.strip():
            err_info = (
                detect_quota_error(proc_stdout)
                or detect_content_filter_error(proc_stdout)
                or detect_network_error(proc_stdout)
            )
            if err_info:
                summary.update(err_info)
                summary["is_error"] = True

        if not timed_out:
            if not final_text.strip() and not summary["is_error"]:
                summary["is_error"] = True
                summary["error_kind"] = "empty_investigator_output"
            elif not final_text.strip() and not summary.get("error_kind"):
                summary["error_kind"] = "empty_investigator_output"

        if mutated_files:
            summary["is_error"] = True
            summary["error_kind"] = "investigator_workspace_mutation"
            effective_rc = 2
            status = "failed"
        else:
            is_error = bool(summary["is_error"])
            effective_rc = 124 if timed_out else ((raw_rc if raw_rc != 0 else 1) if is_error else 0)
            if is_error:
                if timed_out:
                    status = "timed_out"
                elif summary.get("error_kind") == "quota_exceeded":
                    status = "blocked_quota"
                elif summary.get("error_kind") == "content_filter":
                    status = "blocked_content_filter"
                elif summary.get("error_kind") == "network_error":
                    status = "blocked_network"
                else:
                    status = "failed"
            else:
                status = "completed"

        if summary["is_error"]:
            out_md.unlink(missing_ok=True)
            run_full_md.unlink(missing_ok=True)
            out_md_out: str | None = None
            run_full_md_out: str | None = None
        else:
            out_md.write_text(final_text, encoding="utf-8")
            run_full_md.write_text(final_text, encoding="utf-8")
            out_md_out = str(out_md)
            run_full_md_out = str(run_full_md)

        summary.update(
            {
                "rc": effective_rc,
                "status": status,
                "out_md": out_md_out,
                "full_md": out_md_out,
                "run_full_md": run_full_md_out,
                "run_artifacts_dir": str(run_artifacts_dir),
                "raw_log": str(raw_log),
                "meta_path": str(meta_path),
                "meta_json": str(run_meta),
                "artifact_identity": artifact_identity,
            }
        )
        meta_json_text = json.dumps(summary, indent=2) + "\n"
        meta_path.write_text(meta_json_text, encoding="utf-8")
        run_meta.write_text(meta_json_text, encoding="utf-8")
    finally:
        if use_lock:
            ws_lock.release()

    if ledger_path:
        append_ledger(ledger_path, summary)
    if state_file:
        record_workflow_state(state_file, summary, non_blocking=True)
    print(json.dumps(summary, indent=2))
    return effective_rc


def _cmd_classify(args: argparse.Namespace) -> int:
    prof, _, _ = resolve_profile(args.profile, args.workdir)
    effective_prof = prof
    engine = args.engine
    if args.role in ("reviewer-visual", "reviewer-binary"):
        pass_kind = args.role.split("-", 1)[1]
        rcfg, _ = merge_reviewer_pass(
            prof.get("reviewer", {}),
            pass_kind,
            use_fallback=bool(getattr(args, "use_fallback", False)),
        )
        effective_prof = {**prof, "reviewer": rcfg}
        if not engine and rcfg.get("engine"):
            engine = str(rcfg["engine"]).strip().lower()
    elif args.role == "investigator":
        icfg = resolve_investigator_config(
            prof,
            use_fallback=bool(getattr(args, "use_fallback", False)),
        )
        effective_prof = {**prof, "investigator": icfg}
        if not engine and icfg.get("engine"):
            engine = str(icfg["engine"]).strip().lower()
    text = pathlib.Path(args.prompt).read_text(encoding="utf-8")
    dec = classify_effort(
        text,
        role=args.role,
        escalated_from=args.escalated_from,
        profile=effective_prof,
        engine=engine,
    )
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


def _cmd_cycle(args: argparse.Namespace) -> int:
    action = getattr(args, "cycle_action", None)
    if action == "record":
        state_path = pathlib.Path(args.state_file) if getattr(args, "state_file", None) else None
        resolved_cid = _resolve_cycle_id(args, state_file=state_path)
        if not resolved_cid:
            raise ValueError("cycle_id is required (pass --cycle-id, set TRIAD_CYCLE_ID, or pass --state-file containing cycle_id)")
        quota_deltas: list[dict[str, Any]] = []
        if getattr(args, "quota_provider", None) and getattr(args, "quota_window", None):
            unmeasured = bool(getattr(args, "quota_unmeasured", False))
            delta_val = None if unmeasured else getattr(args, "quota_delta_pct", None)
            quota_deltas.append(
                {
                    "provider": args.quota_provider,
                    "window": args.quota_window,
                    "delta_pct": delta_val,
                    "measured": (not unmeasured) and (delta_val is not None),
                    "note": getattr(args, "quota_note", None),
                }
            )
        rec = _eval_report.build_cycle_outcome_record(
            cycle_id=resolved_cid,
            task_id=args.task_id,
            project_type=args.project_type,
            task_type=args.task_type,
            complexity=args.complexity or None,
            harness=args.harness,
            pass1_verdict=args.pass1_verdict,
            pass2_verdict=args.pass2_verdict,
            acceptance=args.acceptance,
            blocker_kind=args.blocker_kind or None,
            billing_mode=args.billing_mode,
            actual_billed_usd=args.actual_billed_usd,
            subscription_quota_deltas=quota_deltas,
            telemetry_source=getattr(args, "telemetry_source", "") or None,
            measurement_kind=getattr(args, "measurement_kind", "") or None,
            external_observer_id=getattr(args, "external_observer_id", "") or None,
            retry_reason=getattr(args, "retry_reason", "") or None,
            resume_from_cycle_id=getattr(args, "resume_from_cycle_id", "") or None,
            paused_at=getattr(args, "paused_at", "") or None,
            resumed_at=getattr(args, "resumed_at", "") or None,
            notes=args.notes,
        )
        _eval_report.append_cycle_outcome(pathlib.Path(args.ledger), rec)
        print(json.dumps(rec, indent=2))
        return 0

    if action == "list":
        report = _eval_report.build_evaluation_report(
            args.ledger,
            filter_project_type=args.project_type,
            filter_task_type=args.task_type,
            filter_complexity=args.complexity or None,
            filter_harness=args.harness,
        )
        out = {
            "total_cycles": report["summary"]["total_cycles"],
            "outcome_counts": report["summary"]["outcome_counts"],
            "unlinked_runs_count": report["data_quality"]["unlinked_runs_count"],
            "cycles": report["cycles"],
        }
        print(json.dumps(out, indent=2))
        return 0

    raise ValueError(f"Unsupported cycle action: {action!r}")


def _cmd_eval(args: argparse.Namespace) -> int:
    report = _eval_report.build_evaluation_report(
        args.ledger,
        min_samples=args.min_samples,
        directional_samples=args.directional_samples,
        max_quality_drop=args.max_quality_drop,
        filter_project_type=args.project_type,
        filter_task_type=args.task_type,
        filter_complexity=args.complexity or None,
        filter_harness=args.harness,
    )
    rendered = (
        _eval_report.render_markdown_report(report)
        if args.format == "markdown"
        else (json.dumps(report, indent=2) + "\n")
    )
    if args.out:
        out_path = pathlib.Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    sys.stdout.write(rendered)
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    action = args.benchmark_action
    try:
        if action == "schedule":
            tasks_path = pathlib.Path(args.tasks)
            if not tasks_path.is_file():
                raise ValueError(f"Tasks file not found: {tasks_path}")
            tasks_raw = json.loads(tasks_path.read_text(encoding="utf-8"))
            if isinstance(tasks_raw, dict) and isinstance(tasks_raw.get("tasks"), list):
                tasks = tasks_raw["tasks"]
            elif isinstance(tasks_raw, list):
                tasks = tasks_raw
            else:
                raise ValueError("Tasks JSON must be a list of task objects or an object with a 'tasks' list")
            configs = [c.strip() for c in str(args.configs).split(",") if c.strip()]
            result = _benchmark.generate_paired_schedule(
                tasks,
                configs=configs,
                trials=args.trials,
                seed=args.seed,
            )
            rendered = json.dumps(result, indent=2) + "\n"
        elif action == "analyze":
            bundle_path = pathlib.Path(args.bundle)
            if not bundle_path.is_file():
                raise ValueError(f"Bundle file not found: {bundle_path}")
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            report = _benchmark.analyze_benchmark_bundle(
                bundle,
                baseline=args.baseline,
                candidate=args.candidate,
                n_resamples=args.resamples,
                seed=args.seed,
                min_quality_delta_pp=args.min_quality_delta,
                max_cost_ratio=args.max_cost_ratio,
            )
            rendered = (
                _benchmark.render_benchmark_markdown(report)
                if args.format == "markdown"
                else (json.dumps(report, indent=2) + "\n")
            )
        else:
            raise ValueError(f"Unsupported benchmark action: {action!r}")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        sys.stderr.write(f"benchmark {action} error: {exc}\n")
        return 2

    if args.out:
        out_path = pathlib.Path(args.out)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(rendered, encoding="utf-8")
        except OSError as exc:
            sys.stderr.write(f"benchmark {action} output error: {exc}\n")
            return 2
    sys.stdout.write(rendered)
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    prof, _, _ = resolve_profile(args.profile, args.workdir) if args.workdir else ({}, "core-defaults", None)
    rep = inspect_workflow_state(
        pathlib.Path(args.state_file),
        workdir=args.workdir or None,
        profile=prof,
    )
    print(json.dumps(rep, indent=2))
    if not rep["exists"]:
        return 1
    if rep.get("blocked") or rep.get("artifact_drift_detected"):
        return 2
    return 0


def _strip_leading_dashdash(args: list[str]) -> list[str]:
    return args[1:] if args[:1] == ["--"] else list(args)


def _cmd_diff_guard(args: argparse.Namespace) -> int:
    try:
        from core import diff_guard as _diff_guard
    except ImportError:
        import diff_guard as _diff_guard  # type: ignore[no-redef]
    return int(_diff_guard.main(_strip_leading_dashdash(args.extra)))


def _cmd_contact_sheet(args: argparse.Namespace) -> int:
    try:
        from core import make_contact_sheet as _contact_sheet
    except ImportError:
        import make_contact_sheet as _contact_sheet  # type: ignore[no-redef]
    return int(_contact_sheet.main(_strip_leading_dashdash(args.extra)))


def _cmd_capabilities(args: argparse.Namespace) -> int:
    try:
        snapshot = _capabilities.list_capabilities(
            engine=args.engine,
            model=args.model,
            effort=args.effort,
        )
    except ValueError as exc:
        if args.format == "json":
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.format == "markdown":
        print(_capabilities.format_capabilities_markdown(snapshot), end="")
    else:
        print(json.dumps(snapshot, indent=2))
    if args.strict:
        validation = snapshot.get("validation")
        if isinstance(validation, dict) and not validation.get("ok"):
            return 2
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    try:
        from core import install_global as _install_global
    except ImportError:
        import install_global as _install_global  # type: ignore[no-redef]
    wsl_arg = str(getattr(args, "wsl", None) or "").strip() or None
    report = _install_global.doctor_report(
        workdir=pathlib.Path(args.workdir),
        home=pathlib.Path(args.home) if args.home else None,
        wsl_distro=wsl_arg,
    )
    print(json.dumps(report, indent=2))
    if args.strict:
        skills_ok = all(
            v["exists"] and not v["is_symlink"] for v in report["skills"].values()
        )
        ok = bool(report["triad_root_exists"] and report["default_profile_exists"] and skills_ok and (not wsl_arg or report.get("wsl", {}).get("ok")))
        return 0 if ok else 1
    return 0 if report["triad_root_exists"] else 1


def _cmd_install_global(args: argparse.Namespace) -> int:
    try:
        from core import install_global as _install_global
    except ImportError:
        import install_global as _install_global  # type: ignore[no-redef]
    return int(_install_global.main(_strip_leading_dashdash(args.extra)))


def _add_phase1_telemetry_args(parser: argparse.ArgumentParser, *, include_policy_shadow: bool = False) -> None:
    """Register optional Phase 1 additive telemetry, retry taxonomy, and resume lineage CLI flags."""
    parser.add_argument(
        "--telemetry-source",
        default="",
        help="Optional telemetry producer/source label (e.g., triad, external-observer)",
    )
    parser.add_argument(
        "--measurement-kind",
        choices=("",) + MEASUREMENT_KINDS,
        default="",
        help="Optional measurement provenance (measured, estimated, inferred, unknown)",
    )
    parser.add_argument(
        "--external-observer-id",
        default="",
        help="Optional external telemetry observer identifier for cross-system diagnostics",
    )
    parser.add_argument(
        "--retry-reason",
        choices=("",) + RETRY_REASONS,
        default="",
        help="Optional retry cause classification (impl_revision, user_scope_change, network_error, tool_error, quota_limit, unknown)",
    )
    parser.add_argument(
        "--resume-from-cycle-id",
        default="",
        help="Optional prior cycle_id when resuming after a pause or quota window",
    )
    parser.add_argument(
        "--paused-at",
        default="",
        help="Optional ISO timestamp when the prior run/cycle paused",
    )
    parser.add_argument(
        "--resumed-at",
        default="",
        help="Optional ISO timestamp when work resumed",
    )
    if include_policy_shadow:
        parser.add_argument(
            "--policy-shadow",
            action="store_true",
            help="Enable log-only deterministic policy shadow recommendations (0 LLM calls, 0 prompt bloat)",
        )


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
    pb.add_argument("--engine", choices=list(SUPPORTED_ENGINES), default=None, help="CLI engine to execute Builder (claude, codex, agy, omp)")
    pb.add_argument("--mode", default=None, help="Optional builder sub-mode from profile builder.modes (e.g., 'playtest' for read-only Play Solo QA)")
    pb.add_argument("--model", default=None)
    pb.add_argument("--tier", choices=["auto", "micro", "standard", "heavy"], default="auto")
    pb.add_argument("--effort", choices=["", "low", "medium", "high", "xhigh", "max"], default="")
    pb.add_argument("--escalated-from", choices=["", "low", "medium", "high", "xhigh"], default="")
    pb.add_argument(
        "--guidance-mode",
        choices=list(BUILDER_GUIDANCE_MODES),
        default=None,
        help="Builder execution style: 'autonomous' (default, Rule 1) or 'directed' (strict blueprint execution with anti-loop guard and 900s default timeout)",
    )
    pb.add_argument("--mcp-config", default=None)
    pb.add_argument(
        "--setting-sources",
        default=None,
        help="Comma-separated Claude setting sources to load (e.g. 'project,local' to skip user hooks that rely on stripped MCP servers)",
    )
    pb.add_argument(
        "--disable-user-hooks",
        action="store_true",
        help="Claude Builder shorthand for --setting-sources project,local (avoids user pre-tool hooks conflicting with --strict-mcp-config)",
    )
    pb.add_argument("--no-ephemeral", action="store_true", help="Persist CLI session files instead of ephemeral mode (useful for local session-based usage trackers)")
    pb.add_argument("--run-name", default="builder")
    pb.add_argument("--run-id", default="", help="Optional unique run identifier (auto-generated UTC+hex if omitted)")
    pb.add_argument("--no-lock", action="store_true", help="Disable runtime workspace lock (not recommended; single-writer lock is enabled by default)")
    pb.add_argument("--timeout", type=int, default=None, help="Wall-clock timeout in seconds (default: profile builder.timeout_sec or 1800; 0 disables)")
    pb.add_argument("--timeout-grace", type=int, default=DEFAULT_TIMEOUT_GRACE_SEC, help="Grace window in seconds between terminate() and kill() on timeout")
    pb.add_argument("--state-file", default=None, help="Optional persistent workflow state JSON path for checkpoint/recovery tracking")
    pb.add_argument("--cycle-id", default="", help="Optional shared cycle identifier linking Builder, Reviewer Pass 1/Pass 2, and final acceptance outcome")
    pb.add_argument("--task-id", default="", help="Optional logical task identifier for grouping retries or paired evaluations")
    pb.add_argument("--project-type", default="", help="Optional project domain tag for stratified evaluation (defaults to active profile name when --cycle-id is set)")
    pb.add_argument("--task-type", default="", help="Optional task category tag (e.g., bugfix, feature, refactor, visual, geometry, mechanical)")
    pb.add_argument("--complexity", choices=["", "low", "medium", "high", "xhigh", "max"], default="", help="Optional task complexity tag (defaults to resolved routing tier when --cycle-id is set)")
    pb.add_argument("--harness", default="triad", help="Optional workflow harness label for stratified comparison (default: triad)")
    pb.add_argument("--billing-mode", choices=list(_eval_report.BILLING_MODES), default="unknown", help="Optional billing model tag (unknown, subscription, api, mixed)")
    pb.add_argument("--codex-wsl-distro", default=None, help="Optional WSL distro for Codex Builder on Windows (pass '' to force native Windows even if TRIAD_CODEX_WSL_DISTRO is set)")
    pb.add_argument("--codex-skip-git-repo-check", action="store_true", help="Pass --skip-git-repo-check to Codex CLI")
    pb.add_argument("--ledger", default=None)
    pb.add_argument("--dry-run", action="store_true")
    _add_phase1_telemetry_args(pb, include_policy_shadow=True)
    pb.set_defaults(func=_cmd_builder)

    pr = sub.add_parser("reviewer", help="Run Independent Reviewer CLI (Pass 1 visual or Pass 2 binary/technical)")
    pr.add_argument("--prompt", required=True)
    pr.add_argument("--out-dir", required=True)
    pr.add_argument("--pass", dest="pass_kind", choices=["visual", "binary"], required=True)
    pr.add_argument("--workdir", default=".")
    pr.add_argument("--profile", default=None, help="Path to profile.json, 'auto' for on-the-fly discovery, or omit to use <workdir>/.triad/profile.json")
    pr.add_argument("--engine", choices=list(SUPPORTED_ENGINES), default=None, help="CLI engine to execute Reviewer (codex, claude, agy, omp)")
    pr.add_argument(
        "--use-fallback",
        action="store_true",
        help="Apply the profile's configured reviewer fallback for this pass (reviewer.passes.<pass>.fallback or reviewer.fallback)",
    )
    pr.add_argument("--model", default=None)
    pr.add_argument("--tier", choices=["auto", "micro", "standard", "heavy"], default="auto")
    pr.add_argument("--effort", choices=["", "low", "medium", "high", "xhigh", "max"], default="")
    pr.add_argument("--escalated-from", choices=["", "low", "medium", "high", "xhigh"], default="")
    pr.add_argument("--images", nargs="*", default=[])
    pr.add_argument(
        "--scope",
        choices=["auto", "full", "delta"],
        default="auto",
        help="Review scope: 'auto' uses 'full' on pass 1 and switches follow-up passes in the same ledger to 'delta' (clamped to range floor with tight diff-only guard)",
    )
    pr.add_argument(
        "--max-passes",
        type=int,
        default=None,
        help="Hard cap on reviewer passes per role in the same --ledger (default: profile reviewer.max_passes or 2; 0 disables)",
    )
    pr.add_argument(
        "--max-reviewer-tokens",
        type=int,
        default=None,
        help="Hard cap on cumulative reviewer tokens in the same --ledger before requiring --allow-extra-pass (default: profile reviewer.max_ledger_tokens or 250000; 0 disables)",
    )
    pr.add_argument(
        "--allow-extra-pass",
        action="store_true",
        help="Explicit user-approved override to bypass --max-passes or --max-reviewer-tokens",
    )
    pr.add_argument("--no-ephemeral", action="store_true", help="Persist CLI session files instead of ephemeral mode (useful for local session-based usage trackers)")
    pr.add_argument(
        "--omp-allow-reviewer-bash",
        action="store_true",
        help="Opt-in to include `bash` in OMP binary Reviewer tools (NOT OS-sandboxed; TRIAD enforces a post-run mutation guard)",
    )
    pr.add_argument("--run-name", default="reviewer")
    pr.add_argument("--run-id", default="", help="Optional unique run identifier (auto-generated UTC+hex if omitted)")
    pr.add_argument("--no-lock", action="store_true", help="Disable runtime workspace lock (enabled by default to prevent reading mid-write artifacts)")
    pr.add_argument("--timeout", type=int, default=None, help="Wall-clock timeout in seconds (default: profile reviewer.timeout_sec or 900; 0 disables)")
    pr.add_argument("--timeout-grace", type=int, default=DEFAULT_TIMEOUT_GRACE_SEC, help="Grace window in seconds between terminate() and kill() on timeout")
    pr.add_argument("--state-file", default=None, help="Optional persistent workflow state JSON path for checkpoint/recovery tracking")
    pr.add_argument("--cycle-id", default="", help="Optional shared cycle identifier linking Builder, Reviewer Pass 1/Pass 2, and final acceptance outcome (also scopes reviewer pass/token budgets to this cycle)")
    pr.add_argument("--task-id", default="", help="Optional logical task identifier for grouping retries or paired evaluations")
    pr.add_argument("--project-type", default="", help="Optional project domain tag for stratified evaluation (defaults to active profile name when --cycle-id is set)")
    pr.add_argument("--task-type", default="", help="Optional task category tag (e.g., bugfix, feature, refactor, visual, geometry, mechanical)")
    pr.add_argument("--complexity", choices=["", "low", "medium", "high", "xhigh", "max"], default="", help="Optional task complexity tag (defaults to resolved routing tier when --cycle-id is set)")
    pr.add_argument("--harness", default="triad", help="Optional workflow harness label for stratified comparison (default: triad)")
    pr.add_argument("--billing-mode", choices=list(_eval_report.BILLING_MODES), default="unknown", help="Optional billing model tag (unknown, subscription, api, mixed)")
    pr.add_argument("--codex-wsl-distro", default=None, help="Optional WSL distro for Codex Reviewer on Windows (pass '' to force native Windows even if TRIAD_CODEX_WSL_DISTRO is set)")
    pr.add_argument("--codex-skip-git-repo-check", action="store_true", help="Pass --skip-git-repo-check to Codex CLI")
    pr.add_argument("--ledger", default=None)
    pr.add_argument("--dry-run", action="store_true")
    _add_phase1_telemetry_args(pr, include_policy_shadow=True)
    pr.set_defaults(func=_cmd_reviewer)

    pinv = sub.add_parser("investigator", help="Run strictly read-only Investigator CLI (discovery, log triage, RE)")
    pinv.add_argument("--prompt", required=True)
    pinv.add_argument("--out-dir", required=True)
    pinv.add_argument("--workdir", default=".")
    pinv.add_argument("--profile", default=None, help="Path to profile.json, 'auto' for on-the-fly discovery, or omit to use <workdir>/.triad/profile.json")
    pinv.add_argument("--engine", choices=list(SUPPORTED_ENGINES), default=None, help="CLI engine to execute Investigator (claude, codex, agy, omp)")
    pinv.add_argument("--model", default=None)
    pinv.add_argument("--tier", choices=["auto", "micro", "standard", "heavy"], default="auto")
    pinv.add_argument("--effort", choices=["", "low", "medium", "high", "xhigh", "max"], default="")
    pinv.add_argument("--escalated-from", choices=["", "low", "medium", "high", "xhigh"], default="")
    pinv.add_argument(
        "--guidance-mode",
        default=None,
        help="Investigator execution style: 'autonomous' (default) or 'directed' (strict anti-loop read-only guard with 300s default timeout)",
    )
    pinv.add_argument("--use-fallback", action="store_true", help="Apply the profile's configured investigator.fallback")
    pinv.add_argument("--timeout", type=float, default=None, help="Wall-clock timeout in seconds (default: profile investigator.timeout_sec or 600; 0 disables)")
    pinv.add_argument("--timeout-grace", type=float, default=DEFAULT_TIMEOUT_GRACE_SEC, help="Grace window in seconds between terminate() and kill() on timeout")
    pinv.add_argument("--run-name", default="investigator")
    pinv.add_argument("--run-id", default="", help="Optional unique run identifier (auto-generated UTC+hex if omitted)")
    pinv.add_argument("--no-shell", action="store_true", help="Disable shell/command execution where supported by the engine")
    pinv.add_argument(
        "--omp-allow-investigator-bash",
        action="store_true",
        help="Opt-in to include `bash` in OMP Investigator tools (NOT OS-sandboxed; TRIAD enforces a post-run mutation guard)",
    )
    pinv.add_argument("--no-ephemeral", action="store_true", help="Persist CLI session files instead of ephemeral mode")
    pinv.add_argument("--no-lock", action="store_true", help="Disable runtime workspace lock (enabled by default)")
    pinv.add_argument("--state-file", default=None, help="Optional persistent workflow state JSON path")
    pinv.add_argument("--cycle-id", default="", help="Optional shared cycle identifier")
    pinv.add_argument("--task-id", default="", help="Optional logical task identifier")
    pinv.add_argument("--project-type", default="", help="Optional project domain tag")
    pinv.add_argument("--task-type", default="", help="Optional task category tag")
    pinv.add_argument("--complexity", choices=["", "low", "medium", "high", "xhigh", "max"], default="")
    pinv.add_argument("--harness", default="triad", help="Optional workflow harness label (default: triad)")
    pinv.add_argument("--billing-mode", choices=list(_eval_report.BILLING_MODES), default="unknown", help="Optional billing model tag (unknown, subscription, api, mixed)")
    pinv.add_argument("--codex-wsl-distro", default=None, help="Optional WSL distro for Codex Investigator on Windows")
    pinv.add_argument("--agy-wsl-distro", default=None, help="Optional WSL distro for Antigravity Investigator on Windows")
    pinv.add_argument("--codex-skip-git-repo-check", action="store_true", help="Pass --skip-git-repo-check to Codex CLI")
    pinv.add_argument("--ledger", default=None)
    pinv.add_argument("--dry-run", action="store_true")
    _add_phase1_telemetry_args(pinv, include_policy_shadow=True)
    pinv.set_defaults(func=_cmd_investigator)

    ppb = sub.add_parser("parallel-builders", help="Run disjoint Builder shards concurrently")
    ppb.add_argument("--manifest", required=True)
    ppb.add_argument("--out-dir", required=True)
    ppb.add_argument("--workdir", default=".")
    ppb.add_argument("--profile", default=None)
    ppb.add_argument("--ledger", default=None)
    ppb.add_argument("--max-workers", type=int, default=0)
    ppb.add_argument("--no-lock", action="store_true")
    ppb.add_argument("--allow-unowned-writes", action="store_true", default=False)
    ppb.add_argument("--state-file", default=None, help="Optional persistent workflow state JSON path for checkpoint/cycle_id inheritance")
    ppb.add_argument("--cycle-id", default="", help="Optional shared cycle identifier forwarded to all parallel workers")
    ppb.add_argument("--task-id", default="", help="Optional logical task identifier forwarded to all parallel workers")
    ppb.add_argument("--project-type", default="", help="Optional project domain tag forwarded to all parallel workers")
    ppb.add_argument("--task-type", default="", help="Optional task category tag forwarded to all parallel workers")
    ppb.add_argument("--complexity", choices=["", "low", "medium", "high", "xhigh", "max"], default="", help="Optional complexity tag forwarded to all parallel workers")
    ppb.add_argument("--harness", default="triad", help="Optional workflow harness label forwarded to all parallel workers")
    ppb.add_argument("--billing-mode", choices=list(_eval_report.BILLING_MODES), default="unknown", help="Optional billing model tag forwarded to all parallel workers")
    _add_phase1_telemetry_args(ppb, include_policy_shadow=False)
    ppb.add_argument("--dry-run", action="store_true")
    ppb.set_defaults(func=_cmd_parallel_builders)

    pc = sub.add_parser("classify", help="Deterministically classify a brief's adaptive effort tier")
    pc.add_argument("--prompt", required=True)
    pc.add_argument("--role", choices=["builder", "reviewer-visual", "reviewer-binary", "investigator"], default="builder")
    pc.add_argument("--engine", choices=list(SUPPORTED_ENGINES), default=None, help="Optional engine to apply engine-specific effort range (e.g. codex -> medium..high)")
    pc.add_argument("--use-fallback", action="store_true", help="Classify against the configured fallback for reviewer-visual / reviewer-binary / investigator")
    pc.add_argument("--escalated-from", choices=["", "low", "medium", "high", "xhigh"], default="")
    pc.add_argument("--workdir", default=".")
    pc.add_argument("--profile", default=None, help="Path to profile.json, 'auto', or omit to use <workdir>/.triad/profile.json")
    pc.set_defaults(func=_cmd_classify)

    pl = sub.add_parser("ledger", help="Summarize JSONL cost/token telemetry ledger")
    pl.add_argument("--ledger", required=True)
    pl.set_defaults(func=_cmd_ledger)

    pcyc = sub.add_parser("cycle", help="Record explicit cycle review verdicts/acceptance outcomes or list linked cycles")
    pcyc_sub = pcyc.add_subparsers(dest="cycle_action", required=True)

    pcyc_rec = pcyc_sub.add_parser("record", help="Append an explicit cycle_outcome record linking Pass 1/Pass 2 verdicts and final acceptance")
    pcyc_rec.add_argument("--ledger", required=True, help="Path to JSONL telemetry ledger")
    pcyc_rec.add_argument("--cycle-id", default="", help="Shared cycle identifier (or inherit from TRIAD_CYCLE_ID env / --state-file)")
    pcyc_rec.add_argument("--state-file", default=None, help="Optional workflow state JSON to inherit cycle_id from when --cycle-id is omitted")
    pcyc_rec.add_argument("--task-id", default=None, help="Optional logical task identifier")
    pcyc_rec.add_argument("--project-type", default=None, help="Optional project domain tag")
    pcyc_rec.add_argument("--task-type", default=None, help="Optional task category tag")
    pcyc_rec.add_argument("--complexity", choices=["", "low", "medium", "high", "xhigh", "max"], default="")
    pcyc_rec.add_argument("--harness", default=None, help="Optional workflow harness label (e.g., triad, solo)")
    pcyc_rec.add_argument("--pass1-verdict", choices=list(_eval_report.PASS_VERDICTS), default="not_applicable")
    pcyc_rec.add_argument("--pass2-verdict", choices=list(_eval_report.PASS_VERDICTS), default="unknown")
    pcyc_rec.add_argument("--acceptance", choices=list(_eval_report.ACCEPTANCE_STATUSES), required=True)
    pcyc_rec.add_argument("--blocker-kind", default="", help="Optional blocker category (e.g., quota_exceeded, tool_error, timeout)")
    pcyc_rec.add_argument("--billing-mode", choices=list(_eval_report.BILLING_MODES), default="unknown")
    pcyc_rec.add_argument("--actual-billed-usd", type=float, default=None, help="Optional actual invoice spend in USD (kept strictly separate from API-equivalent estimates)")
    pcyc_rec.add_argument("--quota-provider", default=None, help="Optional subscription provider label (e.g., claude, codex, antigravity)")
    pcyc_rec.add_argument("--quota-window", default=None, help="Optional quota window label (e.g., 5h, weekly)")
    pcyc_rec.add_argument("--quota-delta-pct", type=float, default=None, help="Optional percentage points consumed (start_remaining - end_remaining)")
    pcyc_rec.add_argument("--quota-unmeasured", action="store_true", help="Mark quota delta as unmeasured (e.g., window reset occurred mid-cycle)")
    pcyc_rec.add_argument("--quota-note", default=None, help="Optional quota measurement note")
    pcyc_rec.add_argument("--notes", default=None, help="Optional short sanitized outcome note")
    _add_phase1_telemetry_args(pcyc_rec, include_policy_shadow=False)
    pcyc_rec.set_defaults(func=_cmd_cycle)

    pcyc_list = pcyc_sub.add_parser("list", help="List linked Builder-Reviewer cycles from one or more JSONL ledgers")
    pcyc_list.add_argument("--ledger", action="append", required=True, help="Path to JSONL telemetry ledger (repeatable)")
    pcyc_list.add_argument("--project-type", default=None)
    pcyc_list.add_argument("--task-type", default=None)
    pcyc_list.add_argument("--complexity", choices=["", "low", "medium", "high", "xhigh", "max"], default="")
    pcyc_list.add_argument("--harness", default=None)
    pcyc_list.set_defaults(func=_cmd_cycle)

    pev = sub.add_parser("eval", help="Generate a read-only local workflow telemetry evaluation & advisory report")
    pev.add_argument("--ledger", action="append", required=True, help="Path to JSONL telemetry ledger (repeatable)")
    pev.add_argument("--format", choices=["json", "markdown"], default="json")
    pev.add_argument("--min-samples", type=int, default=_eval_report.DEFAULT_MIN_SAMPLES, help="Minimum resolved non-blocked samples per config before emitting an advisory candidate (default: 5)")
    pev.add_argument("--directional-samples", type=int, default=_eval_report.DEFAULT_DIRECTIONAL_SAMPLES, help="Minimum resolved samples across >=2 peers for 'directional' confidence (default: 15)")
    pev.add_argument("--max-quality-drop", type=float, default=_eval_report.DEFAULT_MAX_QUALITY_DROP, help="Maximum acceptance-rate drop vs best peer allowed for efficiency ranking (default: 0.10)")
    pev.add_argument("--project-type", default=None)
    pev.add_argument("--task-type", default=None)
    pev.add_argument("--complexity", choices=["", "low", "medium", "high", "xhigh", "max"], default="")
    pev.add_argument("--harness", default=None)
    pev.add_argument("--out", default=None, help="Optional output file path for the rendered report (does NOT modify profile.json)")
    pev.set_defaults(func=_cmd_eval)

    pbm = sub.add_parser("benchmark", help="Paired workflow benchmark scheduling and quota-aware analysis harness")
    pbm_sub = pbm.add_subparsers(dest="benchmark_action", required=True)

    pbm_sched = pbm_sub.add_parser("schedule", help="Generate a deterministic, order-balanced paired execution schedule")
    pbm_sched.add_argument("--tasks", required=True, help="Path to JSON file containing a list of task objects")
    pbm_sched.add_argument("--configs", default="B,C", help="Comma-separated config codes (default: B,C)")
    pbm_sched.add_argument("--trials", type=int, default=3, help="Number of trials per task (default: 3)")
    pbm_sched.add_argument("--seed", type=int, default=42, help="Deterministic PRNG seed (default: 42)")
    pbm_sched.add_argument("--out", default=None, help="Optional output file path for the generated JSON schedule")
    pbm_sched.set_defaults(func=_cmd_benchmark)

    pbm_ana = pbm_sub.add_parser("analyze", help="Analyze a paired benchmark JSON bundle with bootstrap CI and quota accounting")
    pbm_ana.add_argument("--bundle", required=True, help="Path to paired benchmark JSON bundle")
    pbm_ana.add_argument("--baseline", default="B", help="Baseline config code (default: B)")
    pbm_ana.add_argument("--candidate", default="C", help="Candidate config code (default: C)")
    pbm_ana.add_argument("--resamples", type=int, default=10000, help="Paired bootstrap resamples (default: 10000)")
    pbm_ana.add_argument("--seed", type=int, default=42, help="Deterministic PRNG seed (default: 42)")
    pbm_ana.add_argument("--min-quality-delta", type=float, default=-3.0, help="Minimum quality delta CI lower bound in percentage points (default: -3.0)")
    pbm_ana.add_argument("--max-cost-ratio", type=float, default=0.90, help="Maximum API-equivalent cost ratio CI upper bound (default: 0.90)")
    pbm_ana.add_argument("--format", choices=["json", "markdown"], default="json")
    pbm_ana.add_argument("--out", default=None, help="Optional output file path for the rendered report")
    pbm_ana.set_defaults(func=_cmd_benchmark)

    pst = sub.add_parser("status", help="Inspect persistent workflow state JSON and verify reviewer artifact freshness")
    pst.add_argument("--state-file", required=True, help="Path to persistent workflow state JSON written by --state-file")
    pst.add_argument("--workdir", default="", help="Optional repository/workspace path to check current artifact drift against recorded verdicts")
    pst.add_argument("--profile", default=None, help="Optional profile.json path for watched_hashes drift checks")
    pst.set_defaults(func=_cmd_status)

    pdg = sub.add_parser(
        "diff-guard",
        add_help=False,
        help="Run universal Pass 2 Git/protected-path/hash verifier (forwards flags to core/diff_guard.py)",
    )
    pdg.add_argument("extra", nargs=argparse.REMAINDER)
    pdg.set_defaults(func=_cmd_diff_guard)

    pcs = sub.add_parser(
        "contact-sheet",
        add_help=False,
        help="Build resized neutral views & 1-turn contact sheet (forwards flags to core/make_contact_sheet.py)",
    )
    pcs.add_argument("extra", nargs=argparse.REMAINDER)
    pcs.set_defaults(func=_cmd_contact_sheet)

    pdoc = sub.add_parser("doctor", help="Inspect global TRIAD setup, profile resolution, engines, and skills")
    pdoc.add_argument("--workdir", default=".", help="Working directory for profile resolution check")
    pdoc.add_argument("--home", default=None, help="Override home directory for global setup check")
    pdoc.add_argument("--wsl", default=None, help="Optional WSL distro name (e.g. Debian) to probe for codex/python3/git/rg/perl/jq/patch toolchain readiness")
    pdoc.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero unless default profile and all physical skill copies are installed",
    )
    pdoc.set_defaults(func=_cmd_doctor)

    pcap = sub.add_parser(
        "capabilities",
        help="Inspect declarative engine/model capability matrix and validate (engine, model, effort)",
    )
    pcap.add_argument("--engine", default=None, help="Filter to a single engine (claude, codex, agy, omp)")
    pcap.add_argument("--model", default=None, help="Optional model ID to resolve and validate (requires --engine)")
    pcap.add_argument("--effort", default=None, help="Optional effort tier to validate (requires --engine)")
    pcap.add_argument("--format", choices=["json", "markdown"], default="json")
    pcap.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 2 if validation reports any error",
    )
    pcap.set_defaults(func=_cmd_capabilities)

    pig = sub.add_parser(
        "install-global",
        add_help=False,
        help="Install TRIAD globally (physical skills, CLI shim, default profile; forwards flags to core/install_global.py)",
    )
    pig.add_argument("extra", nargs=argparse.REMAINDER)
    pig.set_defaults(func=_cmd_install_global)

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv:
        forward_cmd = raw_argv[0]
        forward_rest = _strip_leading_dashdash(raw_argv[1:])
        if forward_cmd == "diff-guard":
            return _cmd_diff_guard(argparse.Namespace(extra=forward_rest))
        if forward_cmd == "contact-sheet":
            return _cmd_contact_sheet(argparse.Namespace(extra=forward_rest))
        if forward_cmd == "install-global":
            return _cmd_install_global(argparse.Namespace(extra=forward_rest))

    parsed = ap.parse_args(raw_argv)
    return int(parsed.func(parsed))


if __name__ == "__main__":
    raise SystemExit(main())
