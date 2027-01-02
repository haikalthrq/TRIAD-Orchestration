#!/usr/bin/env python3
"""Declarative engine/model capability matrix for TRIAD-Orchestration.

Pure stdlib module with zero imports from other ``core/*`` modules (prevents circular
imports and imposes zero LLM overhead). Centralizes static engine/model defaults,
reviewer/investigator isolation metadata, visual input mechanisms, telemetry fields,
and advisory validation helpers.

Non-equivalence invariants:
  - Effort tiers are NOT comparable across providers (``cross_provider_effort_comparable: False``).
  - Cost accounting / token pricing is NOT comparable across models
    (``cost_accounting_comparable_across_models: False``).
  - All registry constants are recursively immutable (``MappingProxyType`` / ``tuple``),
    and all public lookup helpers return fresh mutable, JSON-serializable copies.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

CAPABILITY_MATRIX_SCHEMA_VERSION = "1.0"

SUPPORTED_ENGINES: tuple[str, ...] = ("claude", "codex", "agy", "omp")

EFFORT_ORDER: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")

_AGY_SUFFIX_RE = re.compile(r"-(low|medium|high|xhigh|max)$", re.IGNORECASE)


def _freeze(obj: Any) -> Any:
    """Recursively freeze dicts to MappingProxyType and lists/tuples to tuples."""
    if isinstance(obj, MappingProxyType):
        return obj
    if isinstance(obj, dict):
        return MappingProxyType({k: _freeze(v) for k, v in obj.items()})
    if isinstance(obj, (list, tuple)):
        return tuple(_freeze(v) for v in obj)
    return obj


def _thaw(obj: Any) -> Any:
    """Recursively convert MappingProxyType/dict to fresh dicts and tuples/lists to fresh lists."""
    if isinstance(obj, (dict, MappingProxyType)):
        return {k: _thaw(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_thaw(v) for v in obj]
    return obj


ENGINE_CAPABILITIES: Mapping[str, Mapping[str, Any]] = _freeze({
    "claude": {
        "engine": "claude",
        "default_model": "claude-opus-5-6",
        "executable_env_var": "TRIAD_CLAUDE_EXE",
        "supported_roles": ["builder", "reviewer", "investigator"],
        "effort": {
            "cli_flag": "--effort",
            "supported_levels": list(EFFORT_ORDER),
            "default_reviewer_range": None,
            "cross_provider_effort_comparable": False,
            "notes": (
                "Passed via --effort; tier semantics are provider-specific and "
                "must not be equated with other engines."
            ),
        },
        "isolation": {
            "os_readonly_sandbox": False,
            "wsl_bridge_supported": False,
            "reviewer": {
                "level": "cli_plan_mode_and_tool_denylist",
                "summary": (
                    "--safe-mode --permission-mode plan --strict-mcp-config + Write/Edit "
                    "disallowed + TRIAD post-run mutation check (Pass 2 Bash is CLI-gated, "
                    "not OS-sandboxed)."
                ),
            },
            "investigator": {
                "notes_with_shell": (
                    "--safe-mode --permission-mode plan --strict-mcp-config + Write/Edit "
                    "disallowed (Bash is CLI-gated, not OS-sandboxed) + TRIAD post-run "
                    "mutation check."
                ),
                "notes_no_shell": (
                    "--safe-mode --permission-mode plan --strict-mcp-config + Write/Edit "
                    "disallowed + Bash disallowed (--no-shell) + TRIAD post-run mutation "
                    "check."
                ),
                "read_only_enforced_with_shell": True,
                "read_only_enforced_no_shell": True,
            },
        },
        "visual_input": {
            "mechanism": "prompt_path_read",
            "supports_multimodal": True,
        },
        "telemetry": {
            "output_format": "stream_json",
            "session_id_field": "session_id",
            "reports_cost_usd": True,
            "reports_token_usage": True,
            "cost_accounting_comparable_across_models": False,
        },
    },
    "codex": {
        "engine": "codex",
        "default_model": "gpt-6.3-astra",
        "executable_env_var": "TRIAD_CODEX_EXE",
        "supported_roles": ["builder", "reviewer", "investigator"],
        "effort": {
            "cli_flag": "--effort",
            "supported_levels": list(EFFORT_ORDER),
            "default_reviewer_range": ["medium", "high"],
            "cross_provider_effort_comparable": False,
            "notes": (
                "Subscription-quota-safe default reviewer range is medium..high; xhigh/max "
                "are opt-in. Tier semantics are provider-specific and must not be equated "
                "with other engines."
            ),
        },
        "isolation": {
            "os_readonly_sandbox": True,
            "wsl_bridge_supported": True,
            "reviewer": {
                "level": "os_sandbox",
                "summary": (
                    "OS-level read-only sandbox (-s read-only) + --ignore-user-config + "
                    "TRIAD post-run mutation check."
                ),
            },
            "investigator": {
                "notes_with_shell": (
                    "OS-level read-only sandbox (-s read-only) + --ignore-user-config + "
                    "TRIAD post-run mutation check."
                ),
                "notes_no_shell": (
                    "OS-level read-only sandbox (-s read-only) + --ignore-user-config + "
                    "TRIAD post-run mutation check (no CLI flag to fully disable read-only "
                    "shell; --no-shell enforced via prompt guard)."
                ),
                "read_only_enforced_with_shell": True,
                "read_only_enforced_no_shell": True,
            },
        },
        "visual_input": {
            "mechanism": "cli_flag_i",
            "supports_multimodal": True,
        },
        "telemetry": {
            "output_format": "text_log",
            "session_id_field": None,
            "reports_cost_usd": False,
            "reports_token_usage": True,
            "cost_accounting_comparable_across_models": False,
        },
    },
    "agy": {
        "engine": "agy",
        "default_model": "gemini-4-neon-high",
        "executable_env_var": "TRIAD_AGY_EXE",
        "supported_roles": ["builder", "reviewer", "investigator"],
        "effort": {
            "cli_flag": "--effort",
            "supported_levels": list(EFFORT_ORDER),
            "default_reviewer_range": None,
            "cross_provider_effort_comparable": False,
            "notes": (
                "Tier-suffixed AGY model IDs couple effort to the model suffix "
                "(-(low|medium|high|xhigh|max)). Tier semantics are provider-specific "
                "and must not be equated with other engines."
            ),
        },
        "isolation": {
            "os_readonly_sandbox": True,
            "wsl_bridge_supported": True,
            "reviewer": {
                "level": "sandbox_and_deny_rules",
                "summary": (
                    "--mode plan --sandbox + ephemeral deny settings "
                    "(write_file/mcp/web; + command on Pass 1) + TRIAD post-run mutation "
                    "check."
                ),
            },
            "investigator": {
                "notes_with_shell": (
                    "--mode plan --sandbox + ephemeral settings (allow command(*), deny "
                    "write_file/mcp/web) + TRIAD post-run mutation check."
                ),
                "notes_no_shell": (
                    "--mode plan --sandbox + ephemeral settings (deny command(*), "
                    "write_file/mcp/web) + TRIAD post-run mutation check."
                ),
                "read_only_enforced_with_shell": True,
                "read_only_enforced_no_shell": True,
            },
        },
        "visual_input": {
            "mechanism": "prompt_path_read",
            "supports_multimodal": True,
        },
        "telemetry": {
            "output_format": "stream_json",
            "session_id_field": "conversation_id",
            "reports_cost_usd": False,
            "reports_token_usage": True,
            "cost_accounting_comparable_across_models": False,
        },
    },
    "omp": {
        "engine": "omp",
        "default_model": "antigravity-cli/gemini-helium",
        "executable_env_var": "TRIAD_OMP_EXE",
        "supported_roles": ["builder", "reviewer", "investigator"],
        "effort": {
            "cli_flag": "--thinking",
            "supported_levels": list(EFFORT_ORDER),
            "default_reviewer_range": None,
            "cross_provider_effort_comparable": False,
            "notes": (
                "Passed via --thinking (auto supported on builder). Tier semantics are "
                "provider-specific and must not be equated with other engines."
            ),
        },
        "isolation": {
            "os_readonly_sandbox": False,
            "wsl_bridge_supported": False,
            "reviewer": {
                "level": "cli_tool_allowlist_no_shell",
                "summary": (
                    "--no-tools --tools read,grep,glob (zero write/edit/bash/MCP tools) "
                    "+ TRIAD post-run mutation check."
                ),
                "with_bash_variant_key": "omp_with_bash",
                "with_bash": {
                    "level": "advisory_with_mutation_guard",
                    "summary": (
                        "OMP bash has NO OS-level read-only filesystem sandbox (verified on "
                        "omp v19.8.14); run diff-guard on host or mount workspace read-only. "
                        "TRIAD post-run mutation guard FAILS the run if any workspace file "
                        "changes."
                    ),
                    "reviewer_warning": (
                        "OMP technical Reviewer has --omp-allow-reviewer-bash enabled, but "
                        "OMP has NO OS-level read-only filesystem sandbox. Prefer host-side "
                        "`triad diff-guard --run-verifier` with default read/grep/glob "
                        "tools, or mount the audited workspace read-only."
                    ),
                    "investigator_warning": (
                        "OMP Investigator has --omp-allow-investigator-bash enabled, but "
                        "OMP has NO OS-level read-only filesystem sandbox. Prefer default "
                        "read/grep/glob tools or mount the investigated workspace read-only."
                    ),
                },
            },
            "investigator": {
                "notes_with_shell": (
                    "OMP bash has NO OS-level read-only filesystem sandbox (verified on "
                    "omp v19.8.14); run diff-guard on host or mount workspace read-only. "
                    "TRIAD post-run mutation guard FAILS the run if any workspace file "
                    "changes."
                ),
                "notes_no_shell": (
                    "--no-tools --tools read,grep,glob (zero write/edit/bash/MCP tools) "
                    "+ TRIAD post-run mutation check."
                ),
                "read_only_enforced_with_shell": False,
                "read_only_enforced_no_shell": True,
            },
        },
        "visual_input": {
            "mechanism": "prompt_path_read",
            "supports_multimodal": True,
        },
        "telemetry": {
            "output_format": "json_stream",
            "session_id_field": "session_id",
            "reports_cost_usd": True,
            "reports_token_usage": True,
            "cost_accounting_comparable_across_models": False,
        },
    },
})

# Explicit display order preserving historical REVIEWER_ISOLATION_GUARANTEES layout.
_REVIEWER_ISOLATION_ORDER: tuple[str, ...] = ("codex", "claude", "agy", "omp", "omp_with_bash")


def _model_entry(
    engine: str,
    model: str,
    family: str,
    *,
    effort_coupling: str = "independent",
    coupled_effort_tier: str | None = None,
    supported_efforts: list[str] | None = None,
    recommended_guidance_mode: str | None = None,
) -> dict[str, Any]:
    return {
        "engine": engine,
        "model": model,
        "family": family,
        "known": True,
        "effort_coupling": effort_coupling,
        "coupled_effort_tier": coupled_effort_tier,
        "supported_efforts": (
            list(supported_efforts)
            if supported_efforts is not None
            else ([coupled_effort_tier] if coupled_effort_tier else list(EFFORT_ORDER))
        ),
        "recommended_guidance_mode": recommended_guidance_mode,
        "cross_provider_effort_comparable": False,
        "cost_accounting_comparable_across_models": False,
    }


MODEL_CAPABILITIES: Mapping[str, Mapping[str, Mapping[str, Any]]] = _freeze({
    "claude": {
        "claude-opus-5-6": _model_entry("claude", "claude-opus-5-6", "claude-opus"),
        "claude-sonnet-5-6": _model_entry("claude", "claude-sonnet-5-6", "claude-sonnet"),
        "claude-haiku-5-5": _model_entry("claude", "claude-haiku-5-5", "claude-haiku"),
    },
    "codex": {
        "gpt-6.3-astra": _model_entry("codex", "gpt-6.3-astra", "gpt"),
    },
    "agy": {
        "gemini-4-neon-low": _model_entry(
            "agy",
            "gemini-4-neon-low",
            "gemini-4-neon",
            effort_coupling="model_suffix",
            coupled_effort_tier="low",
        ),
        "gemini-4-neon-medium": _model_entry(
            "agy",
            "gemini-4-neon-medium",
            "gemini-4-neon",
            effort_coupling="model_suffix",
            coupled_effort_tier="medium",
        ),
        "gemini-4-neon-high": _model_entry(
            "agy",
            "gemini-4-neon-high",
            "gemini-4-neon",
            effort_coupling="model_suffix",
            coupled_effort_tier="high",
        ),
        "gemini-4-neon-xhigh": _model_entry(
            "agy",
            "gemini-4-neon-xhigh",
            "gemini-4-neon",
            effort_coupling="model_suffix",
            coupled_effort_tier="xhigh",
        ),
        "gemini-helium-low": _model_entry(
            "agy",
            "gemini-helium-low",
            "gemini-helium",
            effort_coupling="model_suffix",
            coupled_effort_tier="low",
            recommended_guidance_mode="directed",
        ),
        "gemini-helium-medium": _model_entry(
            "agy",
            "gemini-helium-medium",
            "gemini-helium",
            effort_coupling="model_suffix",
            coupled_effort_tier="medium",
            recommended_guidance_mode="directed",
        ),
        "gemini-helium-high": _model_entry(
            "agy",
            "gemini-helium-high",
            "gemini-helium",
            effort_coupling="model_suffix",
            coupled_effort_tier="high",
            recommended_guidance_mode="directed",
        ),
        "gemini-helium-xhigh": _model_entry(
            "agy",
            "gemini-helium-xhigh",
            "gemini-helium",
            effort_coupling="model_suffix",
            coupled_effort_tier="xhigh",
            recommended_guidance_mode="directed",
        ),
    },
    "omp": {
        "antigravity-cli/gemini-helium": _model_entry(
            "omp",
            "antigravity-cli/gemini-helium",
            "gemini-helium",
            recommended_guidance_mode="directed",
        ),
    },
})


def _normalize_engine(engine: str) -> str:
    return str(engine or "").strip().lower()


def build_default_engine_models() -> dict[str, str]:
    """Return a fresh mapping of ``engine -> default_model`` preserving engine order."""
    return {eng: str(ENGINE_CAPABILITIES[eng]["default_model"]) for eng in SUPPORTED_ENGINES}


def build_engine_executable_env_vars() -> dict[str, str]:
    """Return a fresh mapping of ``engine -> executable_env_var`` preserving engine order."""
    return {eng: str(ENGINE_CAPABILITIES[eng]["executable_env_var"]) for eng in SUPPORTED_ENGINES}


def build_reviewer_isolation_guarantees() -> dict[str, dict[str, str]]:
    """Return a fresh dict matching legacy ``REVIEWER_ISOLATION_GUARANTEES`` identically."""
    guarantees: dict[str, dict[str, str]] = {}
    for key in _REVIEWER_ISOLATION_ORDER:
        if key == "omp_with_bash":
            spec = ENGINE_CAPABILITIES["omp"]["isolation"]["reviewer"]["with_bash"]
        else:
            spec = ENGINE_CAPABILITIES[key]["isolation"]["reviewer"]
        guarantees[key] = {
            "level": str(spec["level"]),
            "summary": str(spec["summary"]),
        }
    return _thaw(guarantees)


def build_default_reviewer_engine_effort_ranges() -> dict[str, tuple[str, str]]:
    """Return a fresh mapping of engine -> default reviewer (floor, ceiling) effort tuple."""
    ranges: dict[str, tuple[str, str]] = {}
    for eng in SUPPORTED_ENGINES:
        raw = ENGINE_CAPABILITIES[eng]["effort"].get("default_reviewer_range")
        if raw is not None and len(raw) == 2:
            ranges[eng] = (str(raw[0]), str(raw[1]))
    return ranges


def get_engine_capability(engine: str) -> dict[str, Any]:
    """Return a fresh mutable copy of the capability entry for ``engine`` or raise ``ValueError``."""
    norm = _normalize_engine(engine)
    if norm not in ENGINE_CAPABILITIES:
        raise ValueError(
            f"Unknown engine {engine!r}: expected one of {', '.join(SUPPORTED_ENGINES)}"
        )
    return _thaw(ENGINE_CAPABILITIES[norm])


def get_model_capability(engine: str, model: str | None = None) -> dict[str, Any]:
    """Return a fresh mutable copy of the capability entry for ``(engine, model)``.

    Falls back to the engine's default model when ``model`` is None or blank. Unknown
    models return safe engine-inherited defaults with ``known=False``; unknown AGY models
    ending in ``-(low|medium|high|xhigh|max)`` infer ``effort_coupling='model_suffix'``.
    """
    norm_engine = _normalize_engine(engine)
    eng_cap = get_engine_capability(norm_engine)
    model_id = str(model).strip() if model is not None and str(model).strip() else str(eng_cap["default_model"])

    known_entry = MODEL_CAPABILITIES.get(norm_engine, {}).get(model_id)
    if known_entry is not None:
        return _thaw(known_entry)

    if norm_engine == "agy":
        m = _AGY_SUFFIX_RE.search(model_id)
        if m:
            suffix = m.group(1).lower()
            return _thaw(
                {
                    "engine": norm_engine,
                    "model": model_id,
                    "family": None,
                    "known": False,
                    "effort_coupling": "model_suffix",
                    "coupled_effort_tier": suffix,
                    "supported_efforts": [suffix],
                    "recommended_guidance_mode": None,
                    "cross_provider_effort_comparable": False,
                    "cost_accounting_comparable_across_models": False,
                }
            )

    return _thaw(
        {
            "engine": norm_engine,
            "model": model_id,
            "family": None,
            "known": False,
            "effort_coupling": "independent",
            "coupled_effort_tier": None,
            "supported_efforts": list(eng_cap["effort"]["supported_levels"]),
            "recommended_guidance_mode": None,
            "cross_provider_effort_comparable": False,
            "cost_accounting_comparable_across_models": False,
        }
    )


def validate_engine_model_effort(
    engine: str,
    model: str | None = None,
    effort: str | None = None,
) -> dict[str, Any]:
    """Validate an ``(engine, model, effort)`` triple without mutating runtime behavior."""
    norm_engine = _normalize_engine(engine)
    norm_effort = str(effort).strip().lower() if effort is not None and str(effort).strip() else None
    errors: list[str] = []
    warnings: list[str] = []

    if norm_engine not in ENGINE_CAPABILITIES:
        resolved_model = str(model).strip() if model is not None and str(model).strip() else None
        errors.append(
            f"Unknown engine {engine!r}: expected one of {', '.join(SUPPORTED_ENGINES)}."
        )
        return {
            "ok": False,
            "engine": norm_engine,
            "model": resolved_model,
            "effort": norm_effort,
            "coupled_effort_tier": None,
            "errors": errors,
            "warnings": warnings,
        }

    eng_cap = ENGINE_CAPABILITIES[norm_engine]
    model_cap = get_model_capability(norm_engine, model)
    coupled_tier = model_cap.get("coupled_effort_tier")
    resolved_model = model_cap["model"]

    if not model_cap.get("known"):
        warnings.append(
            f"Model {resolved_model!r} is not listed in the declarative capability matrix for "
            f"engine {norm_engine!r}; using engine-inherited defaults."
        )

    if norm_effort is not None:
        supported_levels = list(eng_cap["effort"]["supported_levels"])
        model_supported_efforts = model_cap.get("supported_efforts")
        if norm_effort not in supported_levels:
            errors.append(
                f"Unsupported effort {norm_effort!r} for engine {norm_engine!r}; "
                f"expected one of {', '.join(supported_levels)}."
            )
        elif coupled_tier is not None and norm_effort != coupled_tier:
            errors.append(
                f"Model {resolved_model!r} on engine {norm_engine!r} couples effort tier "
                f"to its suffix ({coupled_tier!r}), which mismatches requested effort "
                f"{norm_effort!r}."
            )
        elif model_supported_efforts and norm_effort not in model_supported_efforts:
            errors.append(
                f"Unsupported effort {norm_effort!r} for model {resolved_model!r} on "
                f"engine {norm_engine!r}; expected one of "
                f"{', '.join(model_supported_efforts)}."
            )

    return {
        "ok": len(errors) == 0,
        "engine": norm_engine,
        "model": resolved_model,
        "effort": norm_effort,
        "coupled_effort_tier": coupled_tier,
        "errors": errors,
        "warnings": warnings,
    }


def list_capabilities(
    engine: str | None = None,
    model: str | None = None,
    effort: str | None = None,
) -> dict[str, Any]:
    """Return a JSON-serializable fresh mutable snapshot of the capability matrix."""
    if engine is not None and not str(engine).strip():
        raise ValueError(
            f"Unknown engine {engine!r}: expected one of {', '.join(SUPPORTED_ENGINES)}"
        )
    has_engine = engine is not None
    has_model = model is not None and str(model).strip() != ""
    has_effort = effort is not None and str(effort).strip() != ""

    if not has_engine and (has_model or has_effort):
        raise ValueError("Specifying model or effort requires specifying engine.")

    if has_engine:
        norm_engine = _normalize_engine(str(engine))
        eng_cap = get_engine_capability(norm_engine)
        engines_out = {norm_engine: eng_cap}
        models_out = {norm_engine: _thaw(MODEL_CAPABILITIES.get(norm_engine, {}))}
    else:
        norm_engine = None
        engines_out = {eng: _thaw(ENGINE_CAPABILITIES[eng]) for eng in SUPPORTED_ENGINES}
        models_out = {
            eng: _thaw(MODEL_CAPABILITIES.get(eng, {})) for eng in SUPPORTED_ENGINES
        }

    snapshot: dict[str, Any] = {
        "schema_version": CAPABILITY_MATRIX_SCHEMA_VERSION,
        "supported_engines": list(SUPPORTED_ENGINES),
        "effort_order": list(EFFORT_ORDER),
        "cross_provider_effort_comparable": False,
        "cost_accounting_comparable_across_models": False,
        "engines": engines_out,
        "models": models_out,
    }

    if norm_engine is not None:
        snapshot["selected_model"] = get_model_capability(norm_engine, model)
        if has_model or has_effort:
            snapshot["validation"] = validate_engine_model_effort(
                norm_engine, model=model, effort=effort
            )

    return snapshot


def format_capabilities_markdown(snapshot: dict[str, Any]) -> str:
    """Render a capability matrix snapshot as human-readable Markdown."""
    lines: list[str] = [
        f"# TRIAD Engine/Model Capability Matrix (v{snapshot.get('schema_version', CAPABILITY_MATRIX_SCHEMA_VERSION)})",
        "",
        "- `cross_provider_effort_comparable`: `false` (effort tiers are NOT comparable across providers)",
        "- `cost_accounting_comparable_across_models`: `false` (token/cost figures are NOT comparable across models)",
        "",
        "| Engine | Default Model | Effort Flag | Reviewer Default Range | OS Read-Only Sandbox | WSL Bridge | Visual Input | Session ID Field | Reports Cost USD |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    engines = snapshot.get("engines", {})
    for eng, cap in engines.items():
        eff = cap.get("effort", {})
        iso = cap.get("isolation", {})
        vis = cap.get("visual_input", {})
        tel = cap.get("telemetry", {})
        rng = eff.get("default_reviewer_range")
        rng_txt = f"`{rng[0]}..{rng[1]}`" if isinstance(rng, list) and len(rng) == 2 else "none"
        sid = tel.get("session_id_field")
        sid_txt = f"`{sid}`" if sid else "none"
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{eng}`",
                    f"`{cap.get('default_model', '')}`",
                    f"`{eff.get('cli_flag', '')}`",
                    rng_txt,
                    "yes" if iso.get("os_readonly_sandbox") else "no",
                    "yes" if iso.get("wsl_bridge_supported") else "no",
                    f"`{vis.get('mechanism', '')}`",
                    sid_txt,
                    "yes" if tel.get("reports_cost_usd") else "no",
                ]
            )
            + " |"
        )

    selected = snapshot.get("selected_model")
    if isinstance(selected, dict):
        lines.extend(
            [
                "",
                "## Selected Model",
                f"- Engine: `{selected.get('engine')}`",
                f"- Model: `{selected.get('model')}` (known: `{str(bool(selected.get('known'))).lower()}`)",
                f"- Effort coupling: `{selected.get('effort_coupling')}`"
                + (
                    f" (tier: `{selected.get('coupled_effort_tier')}`)"
                    if selected.get("coupled_effort_tier")
                    else ""
                ),
                f"- Recommended guidance mode: `{selected.get('recommended_guidance_mode') or 'default'}`",
            ]
        )

    validation = snapshot.get("validation")
    if isinstance(validation, dict):
        lines.extend(
            [
                "",
                "## Validation",
                f"- OK: `{str(bool(validation.get('ok'))).lower()}`",
            ]
        )
        for err in validation.get("errors", []):
            lines.append(f"- Error: {err}")
        for warn in validation.get("warnings", []):
            lines.append(f"- Warning: {warn}")

    return "\n".join(lines) + "\n"


def get_reviewer_isolation_info(
    engine: str,
    pass_kind: str,
    *,
    omp_allow_bash: bool = False,
) -> dict[str, Any]:
    """Return honest isolation guarantee metadata and optional warning for a Reviewer configuration."""
    guarantees = build_reviewer_isolation_guarantees()
    key = "omp_with_bash" if (engine == "omp" and pass_kind == "binary" and omp_allow_bash) else engine
    base = dict(guarantees.get(key, {"level": "unknown", "summary": "Unknown engine isolation."}))
    warning = (
        ENGINE_CAPABILITIES["omp"]["isolation"]["reviewer"]["with_bash"]["reviewer_warning"]
        if key == "omp_with_bash"
        else None
    )
    os_readonly = bool(
        ENGINE_CAPABILITIES[engine]["isolation"]["os_readonly_sandbox"]
        if engine in ENGINE_CAPABILITIES
        else False
    )
    return {
        "engine": engine,
        "pass": pass_kind,
        "level": base["level"],
        "summary": base["summary"],
        "os_readonly_sandbox": os_readonly,
        "post_run_mutation_guard": True,
        "warning": warning,
    }


def get_investigator_isolation_info(
    engine: str,
    *,
    no_shell: bool = False,
    omp_allow_bash: bool = False,
) -> dict[str, Any]:
    """Return honest isolation guarantee metadata and optional warning for an Investigator configuration."""
    guarantees = build_reviewer_isolation_guarantees()
    shell_allowed = (not no_shell) and (engine != "omp" or bool(omp_allow_bash))
    key = "omp_with_bash" if (engine == "omp" and shell_allowed) else engine
    base = dict(guarantees.get(key, {"level": "unknown", "summary": "Unknown engine isolation."}))

    if engine in ENGINE_CAPABILITIES:
        inv_spec = ENGINE_CAPABILITIES[engine]["isolation"]["investigator"]
        if shell_allowed:
            notes = str(inv_spec["notes_with_shell"])
            read_only_enforced = bool(inv_spec["read_only_enforced_with_shell"])
        else:
            notes = str(inv_spec["notes_no_shell"])
            read_only_enforced = bool(inv_spec["read_only_enforced_no_shell"])
        os_readonly = bool(ENGINE_CAPABILITIES[engine]["isolation"]["os_readonly_sandbox"])
    else:
        notes = base["summary"]
        read_only_enforced = False
        os_readonly = False

    warning = (
        ENGINE_CAPABILITIES["omp"]["isolation"]["reviewer"]["with_bash"]["investigator_warning"]
        if key == "omp_with_bash"
        else None
    )
    return {
        "engine": engine,
        "role": "investigator",
        "level": base["level"],
        "read_only_enforced": read_only_enforced,
        "shell_allowed": shell_allowed,
        "os_readonly_sandbox": os_readonly,
        "mutation_guard": True,
        "notes": notes,
        "warning": warning,
    }
