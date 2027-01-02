#!/usr/bin/env python3
"""
Cross-cycle telemetry aggregation and read-only workflow evaluation reports for TRIAD-Orchestration.

Links Builder attempts, retries, escalations, Reviewer Pass 1/Pass 2 runs, and explicit
cycle acceptance outcomes by shared `cycle_id`, stratifying comparisons by
`(project_type, task_type, complexity, harness)` so different workloads are never conflated.

Design invariants:
  - Read-only evaluation: NEVER modifies `.triad/profile.json` or any project source file.
  - Honest outcome separation: distinguishes `succeeded` (explicitly accepted), `incomplete`
    (runs finished without explicit acceptance), `failed`, and `blocked` (quota, tool,
    content_filter, budget, lock, timeout). Never treats Reviewer `rc == 0` as acceptance.
  - Strict cost separation: `api_equivalent_cost_usd` (CLI list-rate estimate) is NEVER
    equated with `actual_billed_usd` or subscription quota percentages; subscription quota
    deltas are grouped strictly by `(provider, window)` and never converted from tokens/USD.
  - Uncertainty gating: enforces minimum resolved sample sizes (`min_samples`, default 5)
    and surfaces sample counts, coverage gaps, and methodological limitations on every
    recommendation.
  - Privacy-safe output: strips local filesystem paths and raw prompts from reports.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import pathlib
import re
import statistics
import sys
from typing import Any

PASS_VERDICTS = ("pass", "fail", "skipped", "not_applicable", "invalid_run", "unknown")
ACCEPTANCE_STATUSES = (
    "accepted",
    "incomplete",
    "failed",
    "blocked_quota",
    "blocked_tool",
    "blocked_content_filter",
    "blocked_network",
    "blocked_budget",
    "blocked_lock",
    "timed_out",
)
BLOCKED_STATUSES = frozenset(
    {
        "blocked_quota",
        "blocked_tool",
        "blocked_content_filter",
        "blocked_network",
        "blocked_budget",
        "blocked_lock",
        "timed_out",
    }
)
BILLING_MODES = ("unknown", "subscription", "api", "mixed")
MEASUREMENT_KINDS = ("measured", "estimated", "inferred", "unknown")
RETRY_REASONS = (
    "impl_revision",
    "user_scope_change",
    "network_error",
    "tool_error",
    "quota_limit",
    "unknown",
)
NON_IMPL_RETRY_REASONS = frozenset(
    {"user_scope_change", "network_error", "quota_limit", "tool_error"}
)
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
EFFORT_RANK = {name: idx for idx, name in enumerate(EFFORT_ORDER)}

DEFAULT_MIN_SAMPLES = 5
DEFAULT_DIRECTIONAL_SAMPLES = 15
DEFAULT_MAX_QUALITY_DROP = 0.10
DEFAULT_MIN_ACCEPTANCE_FLOOR = 0.50

COST_ACCOUNTING_DISCLAIMER = (
    "api_equivalent_cost_usd is a list-rate estimate reported by CLI logs and MUST NOT be "
    "equated with actual_billed_usd or subscription quota consumption. Subscription quota "
    "deltas are tracked strictly per (provider, window) and are never converted from tokens or USD."
)

_BLOCKER_BY_STATUS = {
    "blocked_quota": "quota_exceeded",
    "blocked_tool": "tool_error",
    "blocked_content_filter": "content_filter",
    "blocked_network": "network_error",
    "blocked_budget": "budget_exceeded",
    "blocked_lock": "workspace_lock",
    "timed_out": "timeout",
}

_TOOL_ERROR_KINDS = frozenset(
    {
        "tool_error",
        "mcp_error",
        "cli_not_found",
        "permission_denied",
        "sandbox_error",
        "environment_error",
    }
)

_SHADOW_REC_ALLOWED_KEYS = (
    "rule",
    "recommended_action",
    "actual_action",
    "reason",
    "applied",
    "role",
    "run_id",
    "cycle_id",
)

_PRIVACY_SEG = r"[\w.()+-]+(?:'[\w.()+-]+)*"
_PRIVACY_PATH_PATTERNS = (
    re.compile(r"file://(?:[^\r\n\"'`,;|<>\]}]|'(?=[\w.()+-]))+", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/](?:[^\r\n\"'`,;|<>\]}]|'(?=[\w.()+-]))+"),
    re.compile(r"\\\\(?:[^\r\n\"'`,;|<>\]}]|'(?=[\w.()+-]))+"),
    re.compile(r"(?<![A-Za-z0-9/])/(?:home|Users|mnt|tmp|var|opt|etc|root|srv|private|Volumes|usr|bin|lib|proc|dev|sys|workspace)/(?:[^\r\n\"'`,;|<>\]}]|'(?=[\w.()+-]))*"),
    re.compile(rf"(?<![^\W_])(?<![/-])/(?![/\s]){_PRIVACY_SEG}(?: (?!\(){_PRIVACY_SEG})*(?:/{_PRIVACY_SEG}(?: (?!\(){_PRIVACY_SEG})*)+/?"),
    re.compile(r"(?:^|(?<=[\s\"'(\[{:=|,;]))/(?![/\s])(?:(?:\.[\w.()+-]+)|[\w()+-]|'(?=[\w.()+-]))+"),
)


def _redact_path_match(match: re.Match[str]) -> str:
    s = match.group(0)
    suffix = ""
    while s.endswith(")") and s.count(")") > s.count("("):
        s = s[:-1]
        suffix = ")" + suffix
    if not s:
        return match.group(0)
    return "<redacted-path>" + suffix


def _sanitize_report_str(val: Any) -> str:
    """Scrub absolute filesystem paths and normalize newlines in report metadata strings."""
    if not isinstance(val, str):
        return ""
    text = re.sub(r"[\r\n\t]+", " ", val).strip()
    for pat in _PRIVACY_PATH_PATTERNS:
        text = pat.sub(_redact_path_match, text)
    return text


def _sanitize_shadow_recommendation(raw: Any) -> dict[str, Any] | None:
    """Return a privacy-safe copy of a shadow_recommendation dict containing allowlisted keys only."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for key in _SHADOW_REC_ALLOWED_KEYS:
        if key not in raw or raw[key] is None:
            continue
        val = raw[key]
        if key == "applied":
            if isinstance(val, bool):
                out[key] = val
        else:
            if not isinstance(val, str):
                continue
            cleaned = _sanitize_report_str(val)
            if cleaned:
                out[key] = cleaned
    return out if out else None


def _extract_shadow_recommendations(rec: dict[str, Any]) -> list[dict[str, Any]]:
    raw_sr = rec.get("shadow_recommendation")
    items: list[dict[str, Any]] = []
    if isinstance(raw_sr, dict):
        sanitized = _sanitize_shadow_recommendation(raw_sr)
        if sanitized is not None:
            items.append(sanitized)
    elif isinstance(raw_sr, list):
        for elem in raw_sr:
            sanitized = _sanitize_shadow_recommendation(elem)
            if sanitized is not None:
                items.append(sanitized)
    return items


def _clean_tag(val: Any, default: str) -> str:
    if val is None:
        return default
    s = str(val).strip()
    return s if s else default


def _finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _nonneg_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = int(val)
    except (TypeError, ValueError):
        return None
    return num if num >= 0 else None


def _extract_tokens(rec: dict[str, Any]) -> int | None:
    direct = _nonneg_int(rec.get("tokens"))
    if direct is not None:
        return direct
    usage = rec.get("usage")
    if isinstance(usage, dict):
        tot = _nonneg_int(usage.get("total_tokens"))
        if tot is not None:
            return tot
        parts = [
            _nonneg_int(usage.get(k))
            for k in (
                "input_tokens",
                "output_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
                "reasoning_tokens",
            )
        ]
        present = [p for p in parts if p is not None]
        if present:
            return sum(present)
    return None


def _extract_api_equiv_cost(rec: dict[str, Any]) -> float | None:
    for key in ("api_equivalent_cost_usd", "cost_usd"):
        num = _finite_float(rec.get(key))
        if num is not None and num >= 0.0:
            return num
    return None


def _normalize_quota_deltas(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        provider = _clean_tag(item.get("provider"), "")
        window = _clean_tag(item.get("window"), "")
        if not provider or not window:
            continue
        measured = bool(item.get("measured", True))
        delta = _finite_float(item.get("delta_pct"))
        if delta is None:
            measured = False
        entry: dict[str, Any] = {
            "provider": provider.lower(),
            "window": window.lower(),
            "delta_pct": round(delta, 4) if (measured and delta is not None) else None,
            "measured": measured,
        }
        note = _clean_tag(item.get("note"), "")
        if note:
            entry["note"] = note
        out.append(entry)
    return out


def build_cycle_outcome_record(
    *,
    cycle_id: str,
    acceptance: str,
    pass1_verdict: str = "not_applicable",
    pass2_verdict: str = "unknown",
    task_id: str | None = None,
    project_type: str | None = None,
    task_type: str | None = None,
    complexity: str | None = None,
    harness: str | None = None,
    billing_mode: str = "unknown",
    actual_billed_usd: float | None = None,
    subscription_quota_deltas: list[dict[str, Any]] | None = None,
    blocker_kind: str | None = None,
    telemetry_source: str | None = None,
    measurement_kind: str | None = None,
    external_observer_id: str | None = None,
    retry_reason: str | None = None,
    resume_from_cycle_id: str | None = None,
    paused_at: str | None = None,
    resumed_at: str | None = None,
    notes: str | None = None,
    timestamp_utc: str | None = None,
) -> dict[str, Any]:
    """Build and validate a `record_type='cycle_outcome'` JSONL ledger event."""
    cid = _sanitize_report_str(cycle_id) if isinstance(cycle_id, str) else ""
    if not cid:
        raise ValueError("cycle_id must be a non-empty string")
    acc = str(acceptance or "").strip().lower()
    if acc not in ACCEPTANCE_STATUSES:
        raise ValueError(f"Invalid acceptance {acceptance!r}: expected one of {ACCEPTANCE_STATUSES}")
    p1 = str(pass1_verdict or "not_applicable").strip().lower()
    if p1 not in PASS_VERDICTS:
        raise ValueError(f"Invalid pass1_verdict {pass1_verdict!r}: expected one of {PASS_VERDICTS}")
    p2 = str(pass2_verdict or "unknown").strip().lower()
    if p2 not in PASS_VERDICTS:
        raise ValueError(f"Invalid pass2_verdict {pass2_verdict!r}: expected one of {PASS_VERDICTS}")
    bmode = str(billing_mode or "unknown").strip().lower()
    if bmode not in BILLING_MODES:
        raise ValueError(f"Invalid billing_mode {billing_mode!r}: expected one of {BILLING_MODES}")

    comp_norm: str | None = None
    if complexity is not None and str(complexity).strip():
        comp_norm = str(complexity).strip().lower()
        if comp_norm not in EFFORT_ORDER:
            raise ValueError(f"Invalid complexity {complexity!r}: expected one of {EFFORT_ORDER}")

    mk_norm: str | None = None
    if measurement_kind is not None and str(measurement_kind).strip():
        mk_norm = str(measurement_kind).strip().lower()
        if mk_norm not in MEASUREMENT_KINDS:
            raise ValueError(
                f"Invalid measurement_kind {measurement_kind!r}: expected one of {MEASUREMENT_KINDS}"
            )

    rr_norm: str | None = None
    if retry_reason is not None and str(retry_reason).strip():
        rr_norm = str(retry_reason).strip().lower()
        if rr_norm not in RETRY_REASONS:
            raise ValueError(
                f"Invalid retry_reason {retry_reason!r}: expected one of {RETRY_REASONS}"
            )

    actual_val: float | None = None
    if actual_billed_usd is not None:
        parsed_actual = _finite_float(actual_billed_usd)
        if parsed_actual is None or parsed_actual < 0.0:
            raise ValueError(f"Invalid actual_billed_usd {actual_billed_usd!r}: expected non-negative finite number")
        actual_val = round(parsed_actual, 6)

    inferred_blocker = _clean_tag(blocker_kind, "") or _BLOCKER_BY_STATUS.get(acc) or None
    if acc == "accepted":
        inferred_blocker = None

    rec: dict[str, Any] = {
        "timestamp_utc": timestamp_utc or dt.datetime.now(dt.timezone.utc).isoformat(),
        "record_type": "cycle_outcome",
        "cycle_id": cid,
        "pass1_verdict": p1,
        "pass2_verdict": p2,
        "acceptance": acc,
        "blocker_kind": inferred_blocker,
        "billing_mode": bmode,
        "actual_billed_usd": actual_val,
        "subscription_quota_deltas": _normalize_quota_deltas(subscription_quota_deltas or []),
    }
    if task_id and str(task_id).strip():
        rec["task_id"] = str(task_id).strip()
    if project_type and str(project_type).strip():
        rec["project_type"] = str(project_type).strip()
    if task_type and str(task_type).strip():
        rec["task_type"] = str(task_type).strip()
    if comp_norm:
        rec["complexity"] = comp_norm
    if harness and str(harness).strip():
        rec["harness"] = str(harness).strip()
    if telemetry_source and str(telemetry_source).strip():
        rec["telemetry_source"] = str(telemetry_source).strip()
    if mk_norm:
        rec["measurement_kind"] = mk_norm
    if external_observer_id and str(external_observer_id).strip():
        rec["external_observer_id"] = str(external_observer_id).strip()
    if rr_norm:
        rec["retry_reason"] = rr_norm
    if isinstance(resume_from_cycle_id, str):
        rf_clean = _sanitize_report_str(resume_from_cycle_id)
        if rf_clean:
            rec["resume_from_cycle_id"] = rf_clean
    if paused_at and str(paused_at).strip():
        rec["paused_at"] = str(paused_at).strip()
    if resumed_at and str(resumed_at).strip():
        rec["resumed_at"] = str(resumed_at).strip()
    if notes and str(notes).strip():
        rec["notes"] = str(notes).strip()
    return rec


def append_cycle_outcome(ledger_path: pathlib.Path, record: dict[str, Any]) -> dict[str, Any]:
    """Append a validated cycle_outcome record to a JSONL ledger file."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_ledger_records(ledger_paths: list[pathlib.Path | str]) -> dict[str, Any]:
    """Load and deduplicate records across one or more JSONL ledger files."""
    raw_runs: list[dict[str, Any]] = []
    outcomes: list[dict[str, Any]] = []
    malformed_lines = 0
    missing_files: list[str] = []

    for item in ledger_paths:
        p = pathlib.Path(item)
        if not p.exists():
            missing_files.append(p.name)
            continue
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                except json.JSONDecodeError:
                    malformed_lines += 1
                    continue
                if not isinstance(rec, dict):
                    malformed_lines += 1
                    continue
                rtype = str(rec.get("record_type") or "run").strip().lower()
                if rtype == "cycle_outcome":
                    outcomes.append(rec)
                else:
                    raw_runs.append(rec)

    # Anti-double-counting: deduplicate run records sharing the same non-empty run_id
    # (keeping the latest occurrence while preserving original chronological position).
    deduped_runs: list[dict[str, Any]] = []
    seen_index_by_run_id: dict[str, int] = {}
    duplicate_run_ids_skipped = 0
    for rec in raw_runs:
        rid = str(rec.get("run_id") or "").strip()
        if rid:
            if rid in seen_index_by_run_id:
                deduped_runs[seen_index_by_run_id[rid]] = rec
                duplicate_run_ids_skipped += 1
            else:
                seen_index_by_run_id[rid] = len(deduped_runs)
                deduped_runs.append(rec)
        else:
            deduped_runs.append(rec)

    # Non-destructive cross-system diagnostics: count distinct run_ids sharing the same
    # (engine, session_id/conversation_id) without dropping any rows.
    run_ids_by_session: dict[tuple[str, str], set[str]] = {}
    measurement_kind_counts: dict[str, int] = {}
    telemetry_sources_set: set[str] = set()
    for rec in deduped_runs:
        rid = str(rec.get("run_id") or "").strip()
        eng = _clean_tag(rec.get("engine"), "unknown").lower()
        sid = str(rec.get("session_id") or rec.get("conversation_id") or "").strip()
        if rid and sid:
            run_ids_by_session.setdefault((eng, sid), set()).add(rid)
    duplicate_session_ids_detected = sum(
        len(rids) for rids in run_ids_by_session.values() if len(rids) > 1
    )
    for rec in (*deduped_runs, *outcomes):
        mk = _clean_tag(rec.get("measurement_kind"), "").lower()
        if mk:
            measurement_kind_counts[mk] = measurement_kind_counts.get(mk, 0) + 1
        tsrc = _sanitize_report_str(rec.get("telemetry_source"))
        if tsrc:
            telemetry_sources_set.add(tsrc)

    return {
        "runs": deduped_runs,
        "outcomes": outcomes,
        "malformed_lines": malformed_lines,
        "duplicate_run_ids_skipped": duplicate_run_ids_skipped,
        "duplicate_session_ids_detected": duplicate_session_ids_detected,
        "measurement_kind_counts": measurement_kind_counts,
        "telemetry_sources": sorted(telemetry_sources_set),
        "missing_files": missing_files,
    }


def classify_run_outcome(rec: dict[str, Any]) -> tuple[str, str, str | None]:
    """Classify a single run record into `(category, detail, blocker_kind)`."""
    status = str(rec.get("status") or "").strip().lower()
    err_kind = str(rec.get("error_kind") or "").strip().lower()
    timed_out = bool(rec.get("timed_out", False))

    if status == "blocked_quota" or err_kind == "quota_exceeded":
        return ("blocked", "blocked_quota", "quota_exceeded")
    if status == "blocked_content_filter" or err_kind == "content_filter":
        return ("blocked", "blocked_content_filter", "content_filter")
    if status == "blocked_network" or err_kind == "network_error":
        return ("blocked", "blocked_network", "network_error")
    if status == "blocked_budget" or err_kind in (
        "reviewer_pass_cap_exceeded",
        "reviewer_token_budget_exceeded",
    ):
        return ("blocked", "blocked_budget", "budget_exceeded")
    if status == "blocked_lock" or err_kind == "workspace_locked":
        return ("blocked", "blocked_lock", "workspace_lock")
    if status == "timed_out" or timed_out or err_kind == "timeout":
        return ("blocked", "timed_out", "timeout")
    if status == "blocked_tool" or err_kind in _TOOL_ERROR_KINDS:
        return ("blocked", "blocked_tool", "tool_error")

    rc = rec.get("rc")
    is_err = bool(rec.get("is_error", False))
    mutated = bool(rec.get("reviewer_mutated_workspace", False))
    if status == "failed" or is_err or mutated or (rc is not None and int(rc) != 0):
        return ("failed", "failed", None)
    return ("completed", "completed", None)


def _merge_quota_buckets(
    target: dict[str, dict[str, Any]],
    deltas: list[dict[str, Any]],
) -> None:
    for item in deltas:
        prov = item["provider"]
        win = item["window"]
        key = f"{prov}:{win}"
        bucket = target.setdefault(
            key,
            {
                "provider": prov,
                "window": win,
                "measured_events": 0,
                "unmeasured_events": 0,
                "total_delta_pct": None,
            },
        )
        if item.get("measured") and item.get("delta_pct") is not None:
            bucket["measured_events"] += 1
            prev = 0.0 if bucket["total_delta_pct"] is None else float(bucket["total_delta_pct"])
            bucket["total_delta_pct"] = round(prev + float(item["delta_pct"]), 4)
        else:
            bucket["unmeasured_events"] += 1


def _is_investigator_run(rec: dict[str, Any]) -> bool:
    return (
        str(rec.get("role") or "") == "investigator"
        or str(rec.get("record_type") or "").strip().lower() == "investigator_run"
        or rec.get("non_blocking") is True
    )


def aggregate_cycles(loaded: dict[str, Any]) -> dict[str, Any]:
    """Group linked ledger runs and outcomes by `cycle_id` with full end-to-end totals."""
    runs: list[dict[str, Any]] = loaded["runs"]
    outcomes: list[dict[str, Any]] = loaded["outcomes"]

    cycles_order: list[str] = []
    runs_by_cycle: dict[str, list[dict[str, Any]]] = {}
    outcomes_by_cycle: dict[str, list[dict[str, Any]]] = {}
    unlinked_runs: list[dict[str, Any]] = []

    for rec in runs:
        raw_cid = rec.get("cycle_id")
        cid = _sanitize_report_str(raw_cid) if isinstance(raw_cid, str) else ""
        if not cid:
            unlinked_runs.append(rec)
            continue
        if cid not in runs_by_cycle and cid not in outcomes_by_cycle:
            cycles_order.append(cid)
        runs_by_cycle.setdefault(cid, []).append(rec)

    for rec in outcomes:
        raw_cid = rec.get("cycle_id")
        cid = _sanitize_report_str(raw_cid) if isinstance(raw_cid, str) else ""
        if not cid:
            continue
        if cid not in runs_by_cycle and cid not in outcomes_by_cycle:
            cycles_order.append(cid)
        outcomes_by_cycle.setdefault(cid, []).append(rec)

    cycles: list[dict[str, Any]] = []
    for cid in cycles_order:
        c_runs = runs_by_cycle.get(cid, [])
        c_outcomes = outcomes_by_cycle.get(cid, [])
        latest_outcome = c_outcomes[-1] if c_outcomes else None

        investigator_runs = [r for r in c_runs if _is_investigator_run(r)]
        blocking_runs = [r for r in c_runs if not _is_investigator_run(r)]
        builder_runs = [r for r in blocking_runs if str(r.get("role") or "") == "builder"]
        pass1_runs = [r for r in blocking_runs if str(r.get("role") or "") == "reviewer-visual"]
        pass2_runs = [r for r in blocking_runs if str(r.get("role") or "") == "reviewer-binary"]

        def _pick_meta(key: str, default: str) -> str:
            if latest_outcome and _clean_tag(latest_outcome.get(key), ""):
                return _clean_tag(latest_outcome.get(key), default)
            for r in builder_runs:
                val = _clean_tag(r.get(key), "")
                if val:
                    return val
            for r in blocking_runs:
                val = _clean_tag(r.get(key), "")
                if val:
                    return val
            return default

        project_type = _pick_meta("project_type", "unspecified")
        task_type = _pick_meta("task_type", "unspecified")
        task_id = _pick_meta("task_id", "") or None
        harness = _pick_meta("harness", "triad")

        # Complexity prefers explicit tag, then initial routing_tier / effort on Builder
        complexity = _pick_meta("complexity", "")
        if not complexity and builder_runs:
            complexity = _clean_tag(
                builder_runs[0].get("routing_tier") or builder_runs[0].get("effort"),
                "unknown",
            ).lower()
        if not complexity:
            complexity = "unknown"

        # Builder configuration (initial policy vs final escalated state)
        if builder_runs:
            first_b = builder_runs[0]
            last_b = builder_runs[-1]
            initial_builder = {
                "engine": _clean_tag(first_b.get("engine"), "unknown").lower(),
                "model": _clean_tag(first_b.get("model"), "unknown"),
                "effort": _clean_tag(first_b.get("effort"), "unknown").lower(),
                "mode": _clean_tag(first_b.get("mode"), "default"),
                "guidance_mode": _clean_tag(first_b.get("guidance_mode"), "autonomous"),
            }
            final_builder = {
                "engine": _clean_tag(last_b.get("engine"), "unknown").lower(),
                "model": _clean_tag(last_b.get("model"), "unknown"),
                "effort": _clean_tag(last_b.get("effort"), "unknown").lower(),
                "mode": _clean_tag(last_b.get("mode"), "default"),
                "guidance_mode": _clean_tag(last_b.get("guidance_mode"), "autonomous"),
            }
        else:
            initial_builder = {
                "engine": "none",
                "model": "none",
                "effort": "none",
                "mode": "none",
                "guidance_mode": "none",
            }
            final_builder = dict(initial_builder)

        # Retries, escalations, fallbacks, and additive retry_reason breakdown
        builder_retries = max(0, len(builder_runs) - 1)
        reviewer_retries = max(0, len(pass1_runs) - 1) + max(0, len(pass2_runs) - 1)
        retry_reason_breakdown: dict[str, int] = {}
        explicit_outcome_retry_reason = (
            _clean_tag(latest_outcome.get("retry_reason"), "").lower()
            if latest_outcome is not None
            else ""
        )
        if explicit_outcome_retry_reason not in RETRY_REASONS:
            explicit_outcome_retry_reason = ""

        def _infer_retry_reason_from_prev(prev_run: dict[str, Any]) -> str:
            p_err = _clean_tag(prev_run.get("error_kind"), "").lower()
            p_stat = _clean_tag(prev_run.get("status"), "").lower()
            if p_err == "network_error" or p_stat == "blocked_network":
                return "network_error"
            if p_err == "quota_exceeded" or p_stat == "blocked_quota":
                return "quota_limit"
            if p_err in _TOOL_ERROR_KINDS or p_stat == "blocked_tool":
                return "tool_error"
            return ""

        for role_runs in (builder_runs, pass1_runs, pass2_runs):
            for idx in range(1, len(role_runs)):
                cur_r = role_runs[idx]
                rr = _clean_tag(cur_r.get("retry_reason"), "").lower()
                if rr not in RETRY_REASONS:
                    rr = _infer_retry_reason_from_prev(role_runs[idx - 1]) or explicit_outcome_retry_reason or "unknown"
                retry_reason_breakdown[rr] = retry_reason_breakdown.get(rr, 0) + 1
        if not retry_reason_breakdown:
            # Capture explicit retry_reason tags even when only a single attempt ran in this cycle.
            # Prefer explicit run-level tags over outcome-level tags so a single logical retry tagged
            # on both the resumed run and the cycle outcome is not double-counted.
            run_retry_reasons = [
                rr
                for rec_item in c_runs
                if (rr := _clean_tag(rec_item.get("retry_reason"), "").lower()) in RETRY_REASONS
            ]
            if run_retry_reasons:
                for rr in run_retry_reasons:
                    retry_reason_breakdown[rr] = retry_reason_breakdown.get(rr, 0) + 1
            elif explicit_outcome_retry_reason:
                retry_reason_breakdown[explicit_outcome_retry_reason] = 1
        escalations = 0
        fallback_uses = 0
        prev_builder_rank: int | None = None
        for r in blocking_runs:
            if bool(r.get("using_fallback", False)):
                fallback_uses += 1
            esc_from = _clean_tag(r.get("escalated_from"), "")
            counted_here = False
            if esc_from:
                escalations += 1
                counted_here = True
            if str(r.get("role") or "") == "builder":
                cur_eff = _clean_tag(r.get("effort"), "").lower()
                cur_rank = EFFORT_RANK.get(cur_eff)
                if cur_rank is not None:
                    if not counted_here and prev_builder_rank is not None and cur_rank > prev_builder_rank:
                        escalations += 1
                    prev_builder_rank = cur_rank

        # Resource totals across the ENTIRE cycle (Builder + Pass 1 + Pass 2 + Investigator + retries)
        total_duration_sec = 0.0
        builder_duration_sec = 0.0
        reviewer_duration_sec = 0.0
        investigator_duration_sec = 0.0
        total_tokens = 0
        builder_tokens = 0
        reviewer_tokens = 0
        investigator_tokens = 0
        tokens_reported_runs = 0
        tokens_by_engine: dict[str, int] = {}
        tokens_by_model: dict[str, int] = {}

        api_equiv_cost_usd = 0.0
        cost_reported_runs = 0
        actual_billed_values: list[float] = []
        quota_deltas: list[dict[str, Any]] = []
        billing_modes_set: set[str] = set()

        for r in c_runs:
            role = str(r.get("role") or "")
            is_investigator = _is_investigator_run(r)
            dur = _finite_float(r.get("duration_sec")) or 0.0
            if dur < 0.0:
                dur = 0.0
            total_duration_sec += dur
            if is_investigator:
                investigator_duration_sec += dur
            elif role == "builder":
                builder_duration_sec += dur
            elif role.startswith("reviewer"):
                reviewer_duration_sec += dur

            tok = _extract_tokens(r)
            if tok is not None:
                tokens_reported_runs += 1
                total_tokens += tok
                if is_investigator:
                    investigator_tokens += tok
                elif role == "builder":
                    builder_tokens += tok
                elif role.startswith("reviewer"):
                    reviewer_tokens += tok
                eng = _clean_tag(r.get("engine"), "unknown").lower()
                mod = _clean_tag(r.get("model"), "unknown")
                tokens_by_engine[eng] = tokens_by_engine.get(eng, 0) + tok
                tokens_by_model[mod] = tokens_by_model.get(mod, 0) + tok

            c_est = _extract_api_equiv_cost(r)
            if c_est is not None:
                cost_reported_runs += 1
                api_equiv_cost_usd += c_est

            act = _finite_float(r.get("actual_billed_usd"))
            if act is not None and act >= 0.0:
                actual_billed_values.append(act)

            bm = _clean_tag(r.get("billing_mode"), "unknown").lower()
            if bm != "unknown":
                billing_modes_set.add(bm)

            quota_deltas.extend(_normalize_quota_deltas(r.get("subscription_quota_deltas")))

        outcome_actual_usd: float | None = None
        outcome_quota_deltas: list[dict[str, Any]] | None = None
        for out_ev in c_outcomes:
            act = _finite_float(out_ev.get("actual_billed_usd"))
            if act is not None and act >= 0.0:
                outcome_actual_usd = act
            bm = _clean_tag(out_ev.get("billing_mode"), "unknown").lower()
            if bm != "unknown":
                billing_modes_set.add(bm)
            qd = _normalize_quota_deltas(out_ev.get("subscription_quota_deltas"))
            if qd:
                outcome_quota_deltas = qd

        # Latest outcome's cycle-level actual billing / quota overrides earlier outcome snapshots
        # to prevent double-counting when a cycle outcome is updated from incomplete -> accepted.
        final_actual_billed_usd: float | None = (
            round(outcome_actual_usd, 6)
            if outcome_actual_usd is not None
            else (round(sum(actual_billed_values), 6) if actual_billed_values else None)
        )
        if outcome_quota_deltas is not None:
            quota_deltas.extend(outcome_quota_deltas)

        quota_buckets: dict[str, dict[str, Any]] = {}
        _merge_quota_buckets(quota_buckets, quota_deltas)

        # Reviewer pass verdicts
        def _infer_pass_verdict(pass_runs: list[dict[str, Any]], explicit_key: str) -> str:
            if latest_outcome and _clean_tag(latest_outcome.get(explicit_key), ""):
                return _clean_tag(latest_outcome.get(explicit_key), "unknown").lower()
            if not pass_runs:
                return "not_recorded"
            if any(bool(r.get("verdict_valid", False)) for r in pass_runs):
                return "pending_inspection"
            return "invalid_run"

        pass1_verdict = _infer_pass_verdict(pass1_runs, "pass1_verdict")
        pass2_verdict = _infer_pass_verdict(pass2_runs, "pass2_verdict")

        # Final cycle outcome category & detail
        if latest_outcome is not None:
            acc = str(latest_outcome.get("acceptance") or "incomplete").strip().lower()
            if acc == "accepted":
                outcome_category = "succeeded"
                outcome_detail = "accepted"
                blocker_kind = None
            elif acc == "incomplete":
                outcome_category = "incomplete"
                outcome_detail = "incomplete"
                blocker_kind = latest_outcome.get("blocker_kind")
            elif acc == "failed":
                outcome_category = "failed"
                outcome_detail = "failed"
                blocker_kind = latest_outcome.get("blocker_kind")
            elif acc in BLOCKED_STATUSES:
                outcome_category = "blocked"
                outcome_detail = acc
                blocker_kind = latest_outcome.get("blocker_kind") or _BLOCKER_BY_STATUS.get(acc)
            else:
                outcome_category = "incomplete"
                outcome_detail = "incomplete"
                blocker_kind = None
            outcome_source = "explicit_outcome"
        else:
            outcome_source = "inferred_from_runs"
            if not blocking_runs:
                outcome_category = "incomplete"
                outcome_detail = "incomplete"
                blocker_kind = None
            else:
                last_cat, last_det, last_blk = classify_run_outcome(blocking_runs[-1])
                if last_cat == "blocked":
                    outcome_category, outcome_detail, blocker_kind = last_cat, last_det, last_blk
                elif last_cat == "failed":
                    outcome_category, outcome_detail, blocker_kind = "failed", "failed", None
                else:
                    # Completed runs with no explicit acceptance are ALWAYS `incomplete`
                    # (Rule 2: never equate Reviewer rc == 0 with acceptance).
                    outcome_category, outcome_detail, blocker_kind = "incomplete", "incomplete", None

        first_pass_succeeded = (
            outcome_category == "succeeded" and builder_retries == 0 and escalations == 0
        )

        # Reviewer configurations summary (privacy-safe: engine/model/effort only)
        def _summarize_reviewers(pass_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [
                {
                    "engine": _clean_tag(r.get("engine"), "unknown").lower(),
                    "model": _clean_tag(r.get("model"), "unknown"),
                    "effort": _clean_tag(r.get("effort"), "unknown").lower(),
                    "status": _clean_tag(r.get("status"), "unknown").lower(),
                    "using_fallback": bool(r.get("using_fallback", False)),
                }
                for r in pass_runs
            ]

        # Additive resume lineage, shadow recommendations, and telemetry provenance
        resume_from_val = ""
        paused_at_val = ""
        resumed_at_val = ""
        tel_source_val = ""
        meas_kind_val = ""
        ext_obs_val = ""
        for rec_item in (*c_outcomes, *c_runs):
            if not resume_from_val:
                raw_rf = rec_item.get("resume_from_cycle_id")
                resume_from_val = _sanitize_report_str(raw_rf) if isinstance(raw_rf, str) else ""
            if not paused_at_val:
                paused_at_val = _clean_tag(rec_item.get("paused_at"), "")
            if not resumed_at_val:
                resumed_at_val = _clean_tag(rec_item.get("resumed_at"), "")
            if not tel_source_val:
                tel_source_val = _sanitize_report_str(rec_item.get("telemetry_source"))
            if not meas_kind_val:
                meas_kind_val = _sanitize_report_str(rec_item.get("measurement_kind")).lower()
            if not ext_obs_val:
                ext_obs_val = _sanitize_report_str(rec_item.get("external_observer_id"))

        resume_lineage: dict[str, str] = {}
        if resume_from_val:
            resume_lineage["resume_from_cycle_id"] = resume_from_val
        if paused_at_val:
            resume_lineage["paused_at"] = paused_at_val
        if resumed_at_val:
            resume_lineage["resumed_at"] = resumed_at_val

        telemetry_provenance: dict[str, str] = {}
        if tel_source_val:
            telemetry_provenance["telemetry_source"] = tel_source_val
        if meas_kind_val:
            telemetry_provenance["measurement_kind"] = meas_kind_val
        if ext_obs_val:
            telemetry_provenance["external_observer_id"] = ext_obs_val

        shadow_recommendations: list[dict[str, Any]] = []
        for r in c_runs:
            shadow_recommendations.extend(_extract_shadow_recommendations(r))

        cycle_entry: dict[str, Any] = {
                "cycle_id": cid,
                "task_id": task_id,
                "project_type": project_type,
                "task_type": task_type,
                "complexity": complexity,
                "harness": harness,
                "stratum_key": f"{project_type} | {task_type} | {complexity} | {harness}",
                "initial_builder": initial_builder,
                "final_builder": final_builder,
                "pass1_runs_summary": _summarize_reviewers(pass1_runs),
                "pass2_runs_summary": _summarize_reviewers(pass2_runs),
                "pass1_verdict": pass1_verdict,
                "pass2_verdict": pass2_verdict,
                "outcome_category": outcome_category,
                "outcome_detail": outcome_detail,
                "blocker_kind": blocker_kind,
                "outcome_source": outcome_source,
                "outcome_events_count": len(c_outcomes),
                "first_pass_succeeded": first_pass_succeeded,
                "runs": {
                    "total": len(c_runs),
                    "builder": len(builder_runs),
                    "reviewer": len(pass1_runs) + len(pass2_runs),
                    "pass1_visual": len(pass1_runs),
                    "pass2_binary": len(pass2_runs),
                    "investigator": len(investigator_runs),
                },
                "investigator_runs": len(investigator_runs),
                "investigator_tokens": investigator_tokens,
                "investigator_duration_sec": round(investigator_duration_sec, 2),
                "builder_retries": builder_retries,
                "reviewer_retries": reviewer_retries,
                "escalations": escalations,
                "fallback_uses": fallback_uses,
                "duration_sec": {
                    "total": round(total_duration_sec, 2),
                    "builder": round(builder_duration_sec, 2),
                    "reviewer": round(reviewer_duration_sec, 2),
                    "investigator": round(investigator_duration_sec, 2),
                },
                "tokens": {
                    "total": total_tokens if tokens_reported_runs > 0 else None,
                    "builder": builder_tokens if tokens_reported_runs > 0 else None,
                    "reviewer": reviewer_tokens if tokens_reported_runs > 0 else None,
                    "investigator": investigator_tokens if tokens_reported_runs > 0 else None,
                    "reported_runs": tokens_reported_runs,
                    "total_runs": len(c_runs),
                    "complete_coverage": len(c_runs) > 0 and tokens_reported_runs == len(c_runs),
                    "by_engine": tokens_by_engine,
                    "by_model": tokens_by_model,
                },
                "cost_accounting": {
                    "billing_modes": sorted(billing_modes_set) if billing_modes_set else ["unknown"],
                    "api_equivalent_cost_usd": round(api_equiv_cost_usd, 6) if cost_reported_runs > 0 else None,
                    "api_equivalent_reported_runs": cost_reported_runs,
                    "api_equivalent_total_runs": len(c_runs),
                    "api_equivalent_complete_coverage": len(c_runs) > 0 and cost_reported_runs == len(c_runs),
                    "actual_billed_usd": final_actual_billed_usd,
                    "subscription_quota_by_provider_window": quota_buckets,
                },
            }
        if retry_reason_breakdown:
            cycle_entry["retry_reason_breakdown"] = retry_reason_breakdown
        if resume_lineage:
            cycle_entry["resume_lineage"] = resume_lineage
        if telemetry_provenance:
            cycle_entry["telemetry_provenance"] = telemetry_provenance
        if shadow_recommendations:
            cycle_entry["shadow_recommendations"] = shadow_recommendations
        cycles.append(cycle_entry)

    unlinked_shadow_recommendations: list[dict[str, Any]] = []
    for r in unlinked_runs:
        unlinked_shadow_recommendations.extend(_extract_shadow_recommendations(r))

    return {
        "cycles": cycles,
        "unlinked_runs_count": len(unlinked_runs),
        "unlinked_shadow_recommendations": unlinked_shadow_recommendations,
        "duplicate_run_ids_skipped": loaded["duplicate_run_ids_skipped"],
        "duplicate_session_ids_detected": loaded.get("duplicate_session_ids_detected", 0),
        "measurement_kind_counts": loaded.get("measurement_kind_counts", {}),
        "telemetry_sources": loaded.get("telemetry_sources", []),
        "malformed_lines": loaded["malformed_lines"],
        "missing_files": loaded["missing_files"],
    }


def _build_resume_lineage_summary(cycles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build read-only resume chains linking `resume_from_cycle_id -> cycle_id` without double-counting base totals."""
    by_id: dict[str, dict[str, Any]] = {str(c["cycle_id"]): c for c in cycles}
    children_by_parent: dict[str, list[str]] = {}
    resumed_ids: set[str] = set()
    for c in cycles:
        rl = c.get("resume_lineage") or {}
        raw_parent = rl.get("resume_from_cycle_id")
        parent = _sanitize_report_str(raw_parent) if isinstance(raw_parent, str) else ""
        cid = str(c["cycle_id"])
        if parent and parent != cid:
            children_by_parent.setdefault(parent, []).append(cid)
            resumed_ids.add(cid)

    if not children_by_parent:
        return []

    candidate_starts: list[str] = []
    seen_starts: set[str] = set()
    for parent in sorted(children_by_parent):
        if parent not in resumed_ids and parent not in seen_starts:
            seen_starts.add(parent)
            candidate_starts.append(parent)
    # Include cyclic components deterministically even when rooted chains also exist.
    for parent in sorted(children_by_parent):
        if parent not in seen_starts:
            seen_starts.add(parent)
            candidate_starts.append(parent)

    chains: list[dict[str, Any]] = []
    global_visited: set[str] = set()
    for root in candidate_starts:
        if root in global_visited:
            continue
        chain_ids: list[str] = []
        queue = [root]
        while queue:
            cur = queue.pop(0)
            if cur in global_visited:
                continue
            global_visited.add(cur)
            chain_ids.append(cur)
            for nxt in children_by_parent.get(cur, []):
                if nxt not in global_visited:
                    queue.append(nxt)

        total_dur = 0.0
        total_tok = 0
        tok_present = False
        total_api_usd = 0.0
        usd_present = False
        for cid in chain_ids:
            cyc = by_id.get(cid)
            if cyc is None:
                continue
            total_dur += float((cyc.get("duration_sec") or {}).get("total") or 0.0)
            ctok = (cyc.get("tokens") or {}).get("total")
            if ctok is not None:
                tok_present = True
                total_tok += int(ctok)
            cusd = (cyc.get("cost_accounting") or {}).get("api_equivalent_cost_usd")
            if cusd is not None:
                usd_present = True
                total_api_usd += float(cusd)

        chains.append(
            {
                "root_cycle_id": root,
                "chain_cycle_ids": chain_ids,
                "present_cycles_count": sum(1 for cid in chain_ids if cid in by_id),
                "total_duration_sec": round(total_dur, 2),
                "total_tokens": total_tok if tok_present else None,
                "api_equivalent_cost_usd": round(total_api_usd, 6) if usd_present else None,
            }
        )
    return chains


def _stat_summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "median": None, "mean": None, "total": None}
    return {
        "count": len(values),
        "median": round(float(statistics.median(values)), 4),
        "mean": round(float(statistics.mean(values)), 4),
        "total": round(float(sum(values)), 4),
    }


def _evaluate_stratum(
    stratum_cycles: list[dict[str, Any]],
    *,
    min_samples: int,
    directional_samples: int,
    max_quality_drop: float,
    min_acceptance_floor: float,
) -> dict[str, Any]:
    sample0 = stratum_cycles[0]
    by_cfg: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for cyc in stratum_cycles:
        ib = cyc["initial_builder"]
        cfg_key = (ib["engine"], ib["model"], ib["effort"])
        by_cfg.setdefault(cfg_key, []).append(cyc)

    configs_out: list[dict[str, Any]] = []
    for (eng, mod, eff), items in sorted(by_cfg.items()):
        n = len(items)
        succeeded = [c for c in items if c["outcome_category"] == "succeeded"]
        incomplete = [c for c in items if c["outcome_category"] == "incomplete"]
        failed = [c for c in items if c["outcome_category"] == "failed"]
        blocked = [c for c in items if c["outcome_category"] == "blocked"]

        blocked_breakdown: dict[str, int] = {}
        for c in blocked:
            d = c["outcome_detail"]
            blocked_breakdown[d] = blocked_breakdown.get(d, 0) + 1

        resolved_items = succeeded + failed
        resolved = len(resolved_items)
        acc_resolved = round(len(succeeded) / resolved, 4) if resolved > 0 else None
        acc_overall = round(len(succeeded) / n, 4) if n > 0 else None
        first_pass_cnt = sum(1 for c in succeeded if c["first_pass_succeeded"])
        first_pass_rate = round(first_pass_cnt / resolved, 4) if resolved > 0 else None

        escalated_cycles = sum(1 for c in items if c["escalations"] > 0)
        fallback_cycles = sum(1 for c in items if c["fallback_uses"] > 0)

        acc_durs = [float(c["duration_sec"]["total"]) for c in succeeded]
        all_durs = [float(c["duration_sec"]["total"]) for c in items]
        res_durs = [float(c["duration_sec"]["total"]) for c in resolved_items]
        eff_dur_per_acc = (
            round(sum(res_durs) / len(succeeded), 4) if succeeded else None
        )

        acc_toks = [float(c["tokens"]["total"]) for c in succeeded if c["tokens"]["total"] is not None]
        acc_toks_full = sum(1 for c in succeeded if c["tokens"]["complete_coverage"])
        res_toks_full = sum(1 for c in resolved_items if c["tokens"]["complete_coverage"])
        res_toks_vals = [float(c["tokens"]["total"]) for c in resolved_items if c["tokens"]["total"] is not None]
        eff_tok_per_acc = (
            round(sum(res_toks_vals) / len(succeeded), 2)
            if (succeeded and resolved > 0 and res_toks_full == resolved and len(res_toks_vals) == resolved)
            else None
        )

        acc_api_usd = [
            float(c["cost_accounting"]["api_equivalent_cost_usd"])
            for c in succeeded
            if c["cost_accounting"]["api_equivalent_cost_usd"] is not None
        ]
        acc_api_full = sum(1 for c in succeeded if c["cost_accounting"]["api_equivalent_complete_coverage"])
        res_api_full = sum(1 for c in resolved_items if c["cost_accounting"]["api_equivalent_complete_coverage"])
        res_api_vals = [
            float(c["cost_accounting"]["api_equivalent_cost_usd"])
            for c in resolved_items
            if c["cost_accounting"]["api_equivalent_cost_usd"] is not None
        ]
        eff_api_usd_per_acc = (
            round(sum(res_api_vals) / len(succeeded), 6)
            if (succeeded and resolved > 0 and res_api_full == resolved and len(res_api_vals) == resolved)
            else None
        )
        all_api_usd = [
            float(c["cost_accounting"]["api_equivalent_cost_usd"])
            for c in items
            if c["cost_accounting"]["api_equivalent_cost_usd"] is not None
        ]

        acc_actual_usd = [
            float(c["cost_accounting"]["actual_billed_usd"])
            for c in succeeded
            if c["cost_accounting"]["actual_billed_usd"] is not None
        ]
        res_actual_vals = [
            float(c["cost_accounting"]["actual_billed_usd"])
            for c in resolved_items
            if c["cost_accounting"]["actual_billed_usd"] is not None
        ]
        eff_actual_usd_per_acc = (
            round(sum(res_actual_vals) / len(succeeded), 6)
            if (succeeded and resolved > 0 and len(res_actual_vals) == resolved)
            else None
        )
        all_actual_usd = [
            float(c["cost_accounting"]["actual_billed_usd"])
            for c in items
            if c["cost_accounting"]["actual_billed_usd"] is not None
        ]

        quota_buckets: dict[str, dict[str, Any]] = {}
        for c in items:
            for kb in c["cost_accounting"]["subscription_quota_by_provider_window"].values():
                prov = kb["provider"]
                win = kb["window"]
                key = f"{prov}:{win}"
                b = quota_buckets.setdefault(
                    key,
                    {
                        "provider": prov,
                        "window": win,
                        "measured_cycles": 0,
                        "unmeasured_cycles": 0,
                        "total_delta_pct": None,
                    },
                )
                if kb["measured_events"] > 0 and kb["total_delta_pct"] is not None:
                    b["measured_cycles"] += 1
                    prev = 0.0 if b["total_delta_pct"] is None else float(b["total_delta_pct"])
                    b["total_delta_pct"] = round(prev + float(kb["total_delta_pct"]), 4)
                if kb["unmeasured_events"] > 0:
                    b["unmeasured_cycles"] += 1

        configs_out.append(
            {
                "config_id": f"{eng}/{mod}@{eff}",
                "builder_engine": eng,
                "builder_model": mod,
                "builder_effort": eff,
                "sample_size": n,
                "resolved_non_blocked_count": resolved,
                "succeeded_count": len(succeeded),
                "incomplete_count": len(incomplete),
                "failed_count": len(failed),
                "blocked_count": len(blocked),
                "blocked_breakdown": blocked_breakdown,
                "acceptance_rate_resolved": acc_resolved,
                "acceptance_rate_overall": acc_overall,
                "first_pass_acceptance_rate": first_pass_rate,
                "avg_builder_retries": round(sum(c["builder_retries"] for c in items) / n, 3),
                "avg_escalations": round(sum(c["escalations"] for c in items) / n, 3),
                "escalation_rate": round(escalated_cycles / n, 4),
                "fallback_rate": round(fallback_cycles / n, 4),
                "accepted_duration_sec": _stat_summary(acc_durs),
                "all_cycles_duration_sec": _stat_summary(all_durs),
                "effective_duration_sec_per_accepted": eff_dur_per_acc,
                "accepted_tokens": {
                    **_stat_summary(acc_toks),
                    "full_coverage_cycles": acc_toks_full,
                    "accepted_cycles": len(succeeded),
                },
                "effective_tokens_per_accepted": eff_tok_per_acc,
                "resolved_tokens_full_coverage_cycles": res_toks_full,
                "accepted_api_equivalent_cost_usd": {
                    **_stat_summary(acc_api_usd),
                    "full_coverage_cycles": acc_api_full,
                    "accepted_cycles": len(succeeded),
                },
                "effective_api_equivalent_cost_usd_per_accepted": eff_api_usd_per_acc,
                "resolved_api_equivalent_full_coverage_cycles": res_api_full,
                "all_cycles_api_equivalent_cost_usd": _stat_summary(all_api_usd),
                "accepted_actual_billed_usd": _stat_summary(acc_actual_usd),
                "effective_actual_billed_usd_per_accepted": eff_actual_usd_per_acc,
                "all_cycles_actual_billed_usd": _stat_summary(all_actual_usd),
                "subscription_quota_by_provider_window": quota_buckets,
            }
        )

    # Read-only advisory recommendation with strict sample-size & quality gating
    builder_configs = [c for c in configs_out if c["builder_engine"] != "none"]
    qualified = [
        c
        for c in builder_configs
        if c["resolved_non_blocked_count"] >= min_samples and c["succeeded_count"] > 0
    ]

    limitations: list[str] = [
        "Observational telemetry only (non-randomized): use paired controlled benchmarks before claiming causal savings.",
        COST_ACCOUNTING_DISCLAIMER,
        "Read-only advisory output: does NOT modify profile.json automatically.",
    ]

    total_incomplete = sum(c["incomplete_count"] for c in configs_out)
    total_blocked = sum(c["blocked_count"] for c in configs_out)
    if total_incomplete > 0:
        limitations.append(
            f"{total_incomplete} cycle(s) in this stratum are still `incomplete` (excluded from acceptance_rate_resolved)."
        )
    if total_blocked > 0:
        limitations.append(
            f"{total_blocked} cycle(s) in this stratum were `blocked` by quota/tool/lock/timeout (excluded from acceptance_rate_resolved)."
        )

    partial_tok = any(
        c["accepted_tokens"]["full_coverage_cycles"] < c["accepted_tokens"]["accepted_cycles"]
        for c in builder_configs
        if c["accepted_tokens"]["accepted_cycles"] > 0
    )
    partial_usd = any(
        c["accepted_api_equivalent_cost_usd"]["full_coverage_cycles"]
        < c["accepted_api_equivalent_cost_usd"]["accepted_cycles"]
        for c in builder_configs
        if c["accepted_api_equivalent_cost_usd"]["accepted_cycles"] > 0
    )
    if partial_tok:
        limitations.append(
            "Token telemetry coverage is partial across runs in this stratum; token comparisons may undercount runs without token logs."
        )
    if partial_usd:
        limitations.append(
            "API-equivalent USD coverage is partial across engines (e.g., some CLIs report tokens without USD estimates)."
        )

    if not qualified:
        max_res = max((c["resolved_non_blocked_count"] for c in builder_configs), default=0)
        recommendation: dict[str, Any] = {
            "advisory_only": True,
            "auto_apply": False,
            "status": "insufficient_data",
            "confidence": "insufficient",
            "min_samples_required": min_samples,
            "recommended_config": None,
            "reason": (
                f"Insufficient resolved samples in this stratum: max resolved non-blocked n={max_res} "
                f"< min_samples={min_samples} (or 0 accepted tasks). Collect more completed cycles "
                "with explicit acceptance verdicts before relying on recommendations."
            ),
            "limitations": limitations,
        }
    else:
        best_acc = max(float(c["acceptance_rate_resolved"] or 0.0) for c in qualified)
        if best_acc < min_acceptance_floor:
            recommendation = {
                "advisory_only": True,
                "auto_apply": False,
                "status": "no_reliable_candidate",
                "confidence": "insufficient",
                "min_samples_required": min_samples,
                "recommended_config": None,
                "reason": (
                    f"Best resolved acceptance rate in this stratum is {best_acc:.1%}, below the "
                    f"minimum reliability floor ({min_acceptance_floor:.0%}). Investigate prompt/workflow "
                    "defects before selecting a default model."
                ),
                "limitations": limitations,
            }
        else:
            quality_floor = max(min_acceptance_floor, best_acc - max_quality_drop)
            eligible = [
                c
                for c in qualified
                if float(c["acceptance_rate_resolved"] or 0.0) >= quality_floor
            ]

            all_have_eff_actual_usd = all(
                c["effective_actual_billed_usd_per_accepted"] is not None for c in eligible
            )
            all_have_eff_api_usd = all(
                c["effective_api_equivalent_cost_usd_per_accepted"] is not None for c in eligible
            )
            distinct_models = {(c["builder_engine"], c["builder_model"]) for c in eligible}
            same_model_pool = len(distinct_models) == 1
            all_have_eff_tok = all(
                c["effective_tokens_per_accepted"] is not None for c in eligible
            )
            # Raw tokens are only unit-cost comparable across the SAME (engine, model).
            use_token_ranking = same_model_pool and all_have_eff_tok
            cross_model_token_skipped = (not same_model_pool) and (not all_have_eff_actual_usd) and (not all_have_eff_api_usd)
            if cross_model_token_skipped:
                limitations.append(
                    "Eligible candidates span different engines/models without full USD billing coverage: "
                    "raw token counts are NOT unit-cost equivalent across models and were excluded from ranking; "
                    "compare per-provider subscription quota or actual billing alongside duration."
                )

            def _rank_key(c: dict[str, Any]) -> tuple[Any, ...]:
                # Within the quality tolerance band, rank by effective end-to-end resource spent
                # per accepted task (resolved total / succeeded_count — pricing in retries, escalations,
                # and wasted failed-cycle spend), using retries/escalations only as tie-breakers.
                actual_usd_term = (
                    float(c["effective_actual_billed_usd_per_accepted"])
                    if all_have_eff_actual_usd
                    else 0.0
                )
                api_usd_term = (
                    float(c["effective_api_equivalent_cost_usd_per_accepted"])
                    if (all_have_eff_api_usd and not all_have_eff_actual_usd)
                    else 0.0
                )
                tok_term = (
                    float(c["effective_tokens_per_accepted"])
                    if (use_token_ranking and not all_have_eff_actual_usd and not all_have_eff_api_usd)
                    else 0.0
                )
                dur_term = float(
                    c["effective_duration_sec_per_accepted"]
                    if c["effective_duration_sec_per_accepted"] is not None
                    else (c["accepted_duration_sec"]["median"] or 0.0)
                )
                return (
                    round(actual_usd_term, 6),
                    round(api_usd_term, 6),
                    round(tok_term, 2),
                    round(dur_term, 2),
                    -float(c["acceptance_rate_resolved"] or 0.0),
                    round(float(c["avg_escalations"]), 3),
                    round(float(c["avg_builder_retries"]), 3),
                    -int(c["resolved_non_blocked_count"]),
                )

            ranked = sorted(eligible, key=_rank_key)
            winner = ranked[0]
            if len(qualified) < 2:
                limitations.append(
                    f"Only 1 configuration met min_samples={min_samples} in this stratum; no head-to-head peer comparison yet."
                )
            confidence = (
                "directional"
                if (
                    len(qualified) >= 2
                    and winner["resolved_non_blocked_count"] >= directional_samples
                    and not partial_tok
                    and not cross_model_token_skipped
                )
                else "preliminary"
            )
            basis_parts = ["quality_gate"]
            if all_have_eff_actual_usd:
                basis_parts.append("effective_actual_billed_usd_per_accepted")
            elif all_have_eff_api_usd:
                basis_parts.append("effective_api_equiv_usd_per_accepted")
            elif use_token_ranking:
                basis_parts.append("effective_same_model_tokens_per_accepted")
            basis_parts.append("effective_duration_sec_per_accepted")
            basis_parts.append("tiebreak_acceptance_escalations_retries")

            recommendation = {
                "advisory_only": True,
                "auto_apply": False,
                "status": "advisory_candidate",
                "confidence": confidence,
                "min_samples_required": min_samples,
                "max_quality_drop": max_quality_drop,
                "ranking_basis": basis_parts,
                "cross_model_token_comparison_skipped": cross_model_token_skipped,
                "recommended_config": {
                    "config_id": winner["config_id"],
                    "builder_engine": winner["builder_engine"],
                    "builder_model": winner["builder_model"],
                    "builder_effort": winner["builder_effort"],
                    "sample_size": winner["sample_size"],
                    "resolved_non_blocked_count": winner["resolved_non_blocked_count"],
                    "succeeded_count": winner["succeeded_count"],
                    "acceptance_rate_resolved": winner["acceptance_rate_resolved"],
                    "first_pass_acceptance_rate": winner["first_pass_acceptance_rate"],
                    "avg_builder_retries": winner["avg_builder_retries"],
                    "avg_escalations": winner["avg_escalations"],
                    "effective_duration_sec_per_accepted": winner["effective_duration_sec_per_accepted"],
                    "effective_tokens_per_accepted": winner["effective_tokens_per_accepted"],
                    "effective_api_equivalent_cost_usd_per_accepted": winner["effective_api_equivalent_cost_usd_per_accepted"],
                    "effective_actual_billed_usd_per_accepted": winner["effective_actual_billed_usd_per_accepted"],
                    "median_accepted_duration_sec": winner["accepted_duration_sec"]["median"],
                    "median_accepted_tokens": winner["accepted_tokens"]["median"],
                    "median_accepted_api_equivalent_cost_usd": winner["accepted_api_equivalent_cost_usd"]["median"],
                },
                "peer_candidates_count": len(qualified),
                "reason": (
                    f"{winner['config_id']} met quality floor (>= {quality_floor:.1%}; observed "
                    f"{float(winner['acceptance_rate_resolved'] or 0.0):.1%} over "
                    f"n={winner['resolved_non_blocked_count']} resolved cycles) with lowest effective "
                    f"end-to-end resource footprint per accepted task among {len(eligible)} eligible candidate(s)."
                ),
                "limitations": limitations,
            }

    return {
        "stratum": {
            "project_type": sample0["project_type"],
            "task_type": sample0["task_type"],
            "complexity": sample0["complexity"],
            "harness": sample0["harness"],
            "key": sample0["stratum_key"],
        },
        "cycle_count": len(stratum_cycles),
        "configs": configs_out,
        "recommendation": recommendation,
    }


def build_evaluation_report(
    ledger_paths: list[pathlib.Path | str],
    *,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    directional_samples: int = DEFAULT_DIRECTIONAL_SAMPLES,
    max_quality_drop: float = DEFAULT_MAX_QUALITY_DROP,
    min_acceptance_floor: float = DEFAULT_MIN_ACCEPTANCE_FLOOR,
    filter_project_type: str | None = None,
    filter_task_type: str | None = None,
    filter_complexity: str | None = None,
    filter_harness: str | None = None,
) -> dict[str, Any]:
    """Build a complete, privacy-safe, read-only workflow evaluation report from JSONL ledgers."""
    if min_samples < 1:
        raise ValueError("min_samples must be >= 1")
    loaded = load_ledger_records(ledger_paths)
    agg = aggregate_cycles(loaded)
    all_cycles: list[dict[str, Any]] = agg["cycles"]

    def _matches(c: dict[str, Any]) -> bool:
        if filter_project_type and c["project_type"].lower() != filter_project_type.strip().lower():
            return False
        if filter_task_type and c["task_type"].lower() != filter_task_type.strip().lower():
            return False
        if filter_complexity and c["complexity"].lower() != filter_complexity.strip().lower():
            return False
        if filter_harness and c["harness"].lower() != filter_harness.strip().lower():
            return False
        return True

    cycles = [c for c in all_cycles if _matches(c)]

    outcome_counts = {"succeeded": 0, "incomplete": 0, "failed": 0, "blocked": 0}
    blocked_breakdown: dict[str, int] = {}
    total_runs = 0
    total_tokens = 0
    tokens_reported_runs = 0
    tokens_by_engine: dict[str, int] = {}
    tokens_by_model: dict[str, int] = {}
    total_api_equiv_usd = 0.0
    api_equiv_reported_runs = 0
    actual_billed_values: list[float] = []
    quota_global: dict[str, dict[str, Any]] = {}
    total_duration_sec = 0.0

    for c in cycles:
        cat = c["outcome_category"]
        outcome_counts[cat] = outcome_counts.get(cat, 0) + 1
        if cat == "blocked":
            det = c["outcome_detail"]
            blocked_breakdown[det] = blocked_breakdown.get(det, 0) + 1
        total_runs += int(c["runs"]["total"])
        total_duration_sec += float(c["duration_sec"]["total"])
        if c["tokens"]["total"] is not None:
            total_tokens += int(c["tokens"]["total"])
        tokens_reported_runs += int(c["tokens"]["reported_runs"])
        for eng, tv in c["tokens"]["by_engine"].items():
            tokens_by_engine[eng] = tokens_by_engine.get(eng, 0) + int(tv)
        for mod, tv in c["tokens"]["by_model"].items():
            tokens_by_model[mod] = tokens_by_model.get(mod, 0) + int(tv)

        ca = c["cost_accounting"]
        if ca["api_equivalent_cost_usd"] is not None:
            total_api_equiv_usd += float(ca["api_equivalent_cost_usd"])
        api_equiv_reported_runs += int(ca["api_equivalent_reported_runs"])
        if ca["actual_billed_usd"] is not None:
            actual_billed_values.append(float(ca["actual_billed_usd"]))
        for kb in ca["subscription_quota_by_provider_window"].values():
            prov = kb["provider"]
            win = kb["window"]
            key = f"{prov}:{win}"
            gb = quota_global.setdefault(
                key,
                {
                    "provider": prov,
                    "window": win,
                    "measured_cycles": 0,
                    "unmeasured_cycles": 0,
                    "total_delta_pct": None,
                },
            )
            if kb["measured_events"] > 0 and kb["total_delta_pct"] is not None:
                gb["measured_cycles"] += 1
                prev = 0.0 if gb["total_delta_pct"] is None else float(gb["total_delta_pct"])
                gb["total_delta_pct"] = round(prev + float(kb["total_delta_pct"]), 4)
            if kb["unmeasured_events"] > 0:
                gb["unmeasured_cycles"] += 1

    by_stratum: dict[str, list[dict[str, Any]]] = {}
    for c in cycles:
        by_stratum.setdefault(c["stratum_key"], []).append(c)

    strata_reports = [
        _evaluate_stratum(
            items,
            min_samples=min_samples,
            directional_samples=directional_samples,
            max_quality_drop=max_quality_drop,
            min_acceptance_floor=min_acceptance_floor,
        )
        for _, items in sorted(by_stratum.items())
    ]

    # Additive Phase 1 summaries (retry reasons, resume lineage, policy shadow mode)
    retry_by_reason: dict[str, int] = {}
    shadow_by_rule: dict[str, int] = {}
    shadow_by_action: dict[str, int] = {}
    shadow_total = 0
    shadow_cycles = 0
    for c in cycles:
        for rr, cnt in (c.get("retry_reason_breakdown") or {}).items():
            retry_by_reason[rr] = retry_by_reason.get(rr, 0) + int(cnt)
        srs = c.get("shadow_recommendations") or []
        if srs:
            shadow_cycles += 1
            for item in srs:
                shadow_total += 1
                rule_name = _sanitize_report_str(_clean_tag(item.get("rule"), "unknown")) or "unknown"
                act_name = _sanitize_report_str(_clean_tag(item.get("recommended_action"), "unknown")) or "unknown"
                shadow_by_rule[rule_name] = shadow_by_rule.get(rule_name, 0) + 1
                shadow_by_action[act_name] = shadow_by_action.get(act_name, 0) + 1

    # Also aggregate shadow recommendations from unlinked runs without inflating cycles_with_recommendations.
    for item in agg.get("unlinked_shadow_recommendations") or []:
        shadow_total += 1
        rule_name = _sanitize_report_str(_clean_tag(item.get("rule"), "unknown")) or "unknown"
        act_name = _sanitize_report_str(_clean_tag(item.get("recommended_action"), "unknown")) or "unknown"
        shadow_by_rule[rule_name] = shadow_by_rule.get(rule_name, 0) + 1
        shadow_by_action[act_name] = shadow_by_action.get(act_name, 0) + 1

    non_impl_breakdown = {
        k: retry_by_reason.get(k, 0)
        for k in ("user_scope_change", "network_error", "quota_limit", "tool_error")
    }
    retry_reason_summary = {
        "impl_revision": retry_by_reason.get("impl_revision", 0),
        "non_impl_retries": sum(non_impl_breakdown.values()),
        "non_impl_breakdown": non_impl_breakdown,
        "unknown": retry_by_reason.get("unknown", 0),
        "by_reason": retry_by_reason,
    }
    resume_lineage_summary = _build_resume_lineage_summary(cycles)
    policy_shadow_summary = {
        "total_recommendations": shadow_total,
        "cycles_with_recommendations": shadow_cycles,
        "by_rule": shadow_by_rule,
        "by_action": shadow_by_action,
    }

    global_limitations: list[str] = [COST_ACCOUNTING_DISCLAIMER]
    if agg["unlinked_runs_count"] > 0:
        global_limitations.append(
            f"{agg['unlinked_runs_count']} legacy run(s) had no `cycle_id` and were excluded from cycle-level evaluation. Pass `--cycle-id` on builder/reviewer runs to link full cycles."
        )
    if agg["duplicate_run_ids_skipped"] > 0:
        global_limitations.append(
            f"{agg['duplicate_run_ids_skipped']} duplicate run record(s) with identical `run_id` were deduplicated."
        )
    if agg.get("duplicate_session_ids_detected", 0) > 0:
        global_limitations.append(
            f"{agg['duplicate_session_ids_detected']} distinct `run_id` record(s) shared an `(engine, session_id/conversation_id)` pair (retained non-destructively for multi-turn/resumed diagnostics)."
        )
    if agg["malformed_lines"] > 0:
        global_limitations.append(f"{agg['malformed_lines']} malformed JSONL line(s) were skipped.")
    if agg["missing_files"]:
        global_limitations.append(f"Missing ledger file(s): {', '.join(agg['missing_files'])}.")
    if not cycles:
        global_limitations.append("No linked cycles matched the active filters.")

    return {
        "schema_version": "triad.eval.v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "advisory_only": True,
        "auto_apply": False,
        "settings": {
            "min_samples": min_samples,
            "directional_samples": directional_samples,
            "max_quality_drop": max_quality_drop,
            "min_acceptance_floor": min_acceptance_floor,
            "filters": {
                "project_type": filter_project_type,
                "task_type": filter_task_type,
                "complexity": filter_complexity,
                "harness": filter_harness,
            },
        },
        "summary": {
            "total_cycles": len(cycles),
            "total_linked_runs": total_runs,
            "outcome_counts": outcome_counts,
            "blocked_breakdown": blocked_breakdown,
            "total_duration_sec": round(total_duration_sec, 2),
        },
        "data_quality": {
            "unlinked_runs_count": agg["unlinked_runs_count"],
            "duplicate_run_ids_skipped": agg["duplicate_run_ids_skipped"],
            "duplicate_session_ids_detected": agg.get("duplicate_session_ids_detected", 0),
            "measurement_kind_counts": agg.get("measurement_kind_counts", {}),
            "telemetry_sources": sorted(
                {
                    cleaned
                    for src in (agg.get("telemetry_sources") or [])
                    if (cleaned := _sanitize_report_str(src))
                }
            ),
            "malformed_lines": agg["malformed_lines"],
            "missing_files": agg["missing_files"],
            "tokens_coverage": f"{tokens_reported_runs}/{total_runs}" if total_runs > 0 else "0/0",
            "api_equivalent_cost_coverage": f"{api_equiv_reported_runs}/{total_runs}" if total_runs > 0 else "0/0",
        },
        "retry_reason_summary": retry_reason_summary,
        "resume_lineage_summary": resume_lineage_summary,
        "policy_shadow_summary": policy_shadow_summary,
        "cost_accounting": {
            "disclaimer": COST_ACCOUNTING_DISCLAIMER,
            "api_equivalent_cost_usd_total": round(total_api_equiv_usd, 6) if api_equiv_reported_runs > 0 else None,
            "api_equivalent_reported_runs": api_equiv_reported_runs,
            "actual_billed_usd_total": round(sum(actual_billed_values), 6) if actual_billed_values else None,
            "actual_billed_cycles_count": len(actual_billed_values),
            "tokens_total": total_tokens if tokens_reported_runs > 0 else None,
            "tokens_by_engine": tokens_by_engine,
            "tokens_by_model": tokens_by_model,
            "subscription_quota_by_provider_window": quota_global,
        },
        "limitations": global_limitations,
        "strata": strata_reports,
        "cycles": cycles,
    }


def summarize_ledger_fast(ledger_path: pathlib.Path | str) -> dict[str, Any]:
    """Single-pass JSONL ledger summary with deduplication and lightweight cycle outcome counts."""
    p = pathlib.Path(ledger_path)
    if not p.exists():
        return {
            "runs": 0,
            "total_cost_usd": 0.0,
            "total_api_equivalent_cost_usd": 0.0,
            "total_tokens": 0,
            "total_codex_tokens": 0,
            "by_role": {},
            "cycles_linked": 0,
            "cycle_outcomes_recorded": 0,
            "outcome_counts": {"succeeded": 0, "incomplete": 0, "failed": 0, "blocked": 0},
            "duplicate_run_ids_skipped": 0,
            "cost_basis_note": COST_ACCOUNTING_DISCLAIMER,
        }

    loaded = load_ledger_records([p])
    runs_list: list[dict[str, Any]] = loaded["runs"]
    outcomes_list: list[dict[str, Any]] = loaded["outcomes"]

    total_cost = 0.0
    total_tokens = 0
    by_role: dict[str, dict[str, Any]] = {}
    last_run_by_cycle: dict[str, dict[str, Any]] = {}
    cycle_ids: set[str] = set()

    for rec in runs_list:
        is_investigator = _is_investigator_run(rec)
        role = "investigator" if is_investigator else str(rec.get("role", "unknown"))
        bucket = by_role.setdefault(role, {"runs": 0, "cost_usd": 0.0, "tokens": 0, "duration_sec": 0.0})
        bucket["runs"] += 1
        c = _extract_api_equiv_cost(rec) or 0.0
        tok = _extract_tokens(rec) or 0
        dur = _finite_float(rec.get("duration_sec")) or 0.0
        bucket["cost_usd"] = round(bucket["cost_usd"] + c, 6)
        bucket["tokens"] += tok
        bucket["duration_sec"] = round(bucket["duration_sec"] + dur, 2)
        total_cost += c
        total_tokens += tok
        cid = str(rec.get("cycle_id") or "").strip()
        if cid:
            cycle_ids.add(cid)
            if not is_investigator or cid not in last_run_by_cycle:
                last_run_by_cycle[cid] = rec

    latest_outcome_by_cycle: dict[str, dict[str, Any]] = {}
    for ev in outcomes_list:
        cid = str(ev.get("cycle_id") or "").strip()
        if cid:
            cycle_ids.add(cid)
            latest_outcome_by_cycle[cid] = ev

    outcome_counts = {"succeeded": 0, "incomplete": 0, "failed": 0, "blocked": 0}
    for cid in cycle_ids:
        out_ev = latest_outcome_by_cycle.get(cid)
        if out_ev is not None:
            acc = str(out_ev.get("acceptance") or "incomplete").strip().lower()
            if acc == "accepted":
                cat = "succeeded"
            elif acc == "failed":
                cat = "failed"
            elif acc in BLOCKED_STATUSES:
                cat = "blocked"
            else:
                cat = "incomplete"
        else:
            last_r = last_run_by_cycle.get(cid)
            if last_r is None:
                cat = "incomplete"
            else:
                rcat, _, _ = classify_run_outcome(last_r)
                cat = rcat if rcat in ("blocked", "failed") else "incomplete"
        outcome_counts[cat] = outcome_counts.get(cat, 0) + 1

    return {
        "runs": len(runs_list),
        "total_cost_usd": round(total_cost, 6),
        "total_api_equivalent_cost_usd": round(total_cost, 6),
        "total_tokens": total_tokens,
        "total_codex_tokens": total_tokens,
        "by_role": by_role,
        "cycles_linked": len(cycle_ids),
        "cycle_outcomes_recorded": len(outcomes_list),
        "outcome_counts": outcome_counts,
        "duplicate_run_ids_skipped": loaded["duplicate_run_ids_skipped"],
        "cost_basis_note": COST_ACCOUNTING_DISCLAIMER,
    }


def _fmt_pct(val: float | None) -> str:
    return "n/a" if val is None else f"{val * 100:.1f}%"


def _fmt_num(val: float | None, suffix: str = "", prefix: str = "", decimals: int = 2) -> str:
    if val is None:
        return "n/a"
    return f"{prefix}{val:.{decimals}f}{suffix}"


def _fmt_int(val: float | int | None) -> str:
    if val is None:
        return "n/a"
    return f"{int(round(float(val))):,}"


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a read-only Markdown workflow evaluation report (privacy-safe, zero local paths)."""
    lines: list[str] = []
    s = report["summary"]
    dq = report["data_quality"]
    ca = report["cost_accounting"]
    oc = s["outcome_counts"]

    lines.append("# TRIAD Workflow Telemetry Evaluation Report (Read-Only)")
    lines.append("")
    lines.append(
        f"- **Generated (UTC):** `{report['generated_at_utc']}` | "
        f"**Advisory Only:** `{report['advisory_only']}` (does NOT auto-modify profiles)"
    )
    lines.append(
        f"- **Cycles:** `{s['total_cycles']}` linked (`{s['total_linked_runs']}` runs) — "
        f"**Succeeded:** `{oc['succeeded']}` | **Incomplete:** `{oc['incomplete']}` | "
        f"**Failed:** `{oc['failed']}` | **Blocked:** `{oc['blocked']}`"
    )
    if s["blocked_breakdown"]:
        bb = ", ".join(f"{k}={v}" for k, v in sorted(s["blocked_breakdown"].items()))
        lines.append(f"- **Blocked Breakdown:** `{bb}`")
    lines.append(
        f"- **Data Quality:** unlinked runs=`{dq['unlinked_runs_count']}`, "
        f"deduped `run_id`s=`{dq['duplicate_run_ids_skipped']}`, "
        f"token coverage=`{dq['tokens_coverage']}`, "
        f"API-equiv USD coverage=`{dq['api_equivalent_cost_coverage']}`"
    )
    inv_cycles = [
        c
        for c in report.get("cycles", [])
        if int(c.get("investigator_runs") or (c.get("runs") or {}).get("investigator") or 0) > 0
    ]
    if inv_cycles:
        inv_runs_total = sum(
            int(c.get("investigator_runs") or (c.get("runs") or {}).get("investigator") or 0)
            for c in inv_cycles
        )
        inv_tok_total = sum(int(c.get("investigator_tokens") or 0) for c in inv_cycles)
        inv_dur_total = sum(float(c.get("investigator_duration_sec") or 0.0) for c in inv_cycles)
        lines.append(
            f"- **Investigator Breakdown (non-blocking):** `{inv_runs_total}` run(s) | "
            f"`{_fmt_int(inv_tok_total)}` tokens | `{inv_dur_total:.1f}s` duration"
        )
    lines.append("")

    lines.append("## Cost & Quota Accounting Separation")
    lines.append("")
    lines.append(f"> {ca['disclaimer']}")
    lines.append("")
    lines.append("| Accounting Dimension | Observed Total | Scope / Notes |")
    lines.append("| :--- | ---: | :--- |")
    lines.append(
        f"| **API-Equivalent Cost Estimate** | {_fmt_num(ca['api_equivalent_cost_usd_total'], prefix='$', decimals=4)} "
        f"| List-rate CLI estimate across `{dq['api_equivalent_cost_coverage']}` runs (NOT invoice/quota) |"
    )
    lines.append(
        f"| **Actual Billed USD** | {_fmt_num(ca['actual_billed_usd_total'], prefix='$', decimals=4)} "
        f"| Explicitly recorded across `{ca['actual_billed_cycles_count']}` cycle(s) |"
    )
    lines.append(
        f"| **Tokens Observed** | {_fmt_int(ca['tokens_total'])} "
        f"| Coverage `{dq['tokens_coverage']}` runs |"
    )
    if ca["subscription_quota_by_provider_window"]:
        for key, qb in sorted(ca["subscription_quota_by_provider_window"].items()):
            delta_str = (
                f"{qb['total_delta_pct']:.2f} pp"
                if qb["total_delta_pct"] is not None
                else "n/a (unmeasured)"
            )
            lines.append(
                f"| **Subscription Quota (`{key}`)** | {delta_str} "
                f"| Measured `{qb['measured_cycles']}` cycle(s), unmeasured `{qb['unmeasured_cycles']}` (never summed across providers/windows) |"
            )
    else:
        lines.append("| **Subscription Quota Deltas** | n/a | None recorded yet (`--quota-provider/--quota-window/--quota-delta-pct`) |")
    lines.append("")

    lines.append("## Stratified Comparisons & Read-Only Recommendations")
    lines.append("")
    if not report["strata"]:
        lines.append("_No linked cycles available for stratified comparison yet._")
        lines.append("")
    else:
        for st in report["strata"]:
            info = st["stratum"]
            rec = st["recommendation"]
            lines.append(
                f"### Stratum: `{info['project_type']}` / `{info['task_type']}` / "
                f"`{info['complexity']}` / `{info['harness']}` (n={st['cycle_count']})"
            )
            lines.append("")
            lines.append(
                "| Builder Config | n | Succ | Inc | Fail | Blk | Accept (Resolved) | 1st-Pass | "
                "Avg Retries | Avg Esc | Eff Dur/Acc | Eff Tokens/Acc | Eff API-USD/Acc |"
            )
            lines.append(
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
            )
            for c in st["configs"]:
                lines.append(
                    f"| `{c['config_id']}` | {c['sample_size']} | {c['succeeded_count']} | "
                    f"{c['incomplete_count']} | {c['failed_count']} | {c['blocked_count']} | "
                    f"{_fmt_pct(c['acceptance_rate_resolved'])} | {_fmt_pct(c['first_pass_acceptance_rate'])} | "
                    f"{c['avg_builder_retries']:.2f} | {c['avg_escalations']:.2f} | "
                    f"{_fmt_num(c['effective_duration_sec_per_accepted'], suffix='s', decimals=1)} | "
                    f"{_fmt_int(c['effective_tokens_per_accepted'])} | "
                    f"{_fmt_num(c['effective_api_equivalent_cost_usd_per_accepted'], prefix='$', decimals=4)} |"
                )
            lines.append("")
            rcfg = rec.get("recommended_config")
            if rcfg:
                lines.append(
                    f"- **Advisory Candidate (`{rec['confidence']}`):** `{rcfg['config_id']}` "
                    f"(resolved `n={rcfg['resolved_non_blocked_count']}`, accepted `{_fmt_pct(rcfg['acceptance_rate_resolved'])}`) — {rec['reason']}"
                )
            else:
                lines.append(
                    f"- **Recommendation (`{rec['status']}` / `{rec['confidence']}`):** None — {rec['reason']}"
                )
            lines.append("- **Limitations:**")
            for lim in rec.get("limitations", []):
                lines.append(f"  - {lim}")
            lines.append("")

    if report["cycles"]:
        lines.append("## Cycle Traceability")
        lines.append("")
        lines.append(
            "| Cycle ID | Stratum | Builder (Initial -> Final) | P1 | P2 | Retries | Esc | Dur (s) | Tokens | API-Equiv USD | Outcome |"
        )
        lines.append(
            "| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |"
        )
        for c in report["cycles"]:
            ib = c["initial_builder"]
            fb = c["final_builder"]
            b_init = f"{ib['engine']}/{ib['model']}@{ib['effort']}"
            b_fin = f"{fb['engine']}/{fb['model']}@{fb['effort']}"
            b_disp = b_init if b_init == b_fin else f"{b_init} -> {b_fin}"
            lines.append(
                f"| `{c['cycle_id']}` | `{c['project_type']}/{c['task_type']}/{c['complexity']}/{c['harness']}` | "
                f"`{b_disp}` | `{c['pass1_verdict']}` | `{c['pass2_verdict']}` | "
                f"{c['builder_retries']} | {c['escalations']} | "
                f"{c['duration_sec']['total']:.1f} | {_fmt_int(c['tokens']['total'])} | "
                f"{_fmt_num(c['cost_accounting']['api_equivalent_cost_usd'], prefix='$', decimals=4)} | "
                f"`{c['outcome_category']}:{c['outcome_detail']}` |"
            )
        lines.append("")

        if inv_cycles:
            lines.append("### Investigator Breakdown (Non-Blocking)")
            lines.append("")
            lines.append("| Cycle ID | Inv Runs | Inv Duration (s) | Inv Tokens |")
            lines.append("| :--- | ---: | ---: | ---: |")
            for c in inv_cycles:
                ir = int(c.get("investigator_runs") or (c.get("runs") or {}).get("investigator") or 0)
                id_sec = float(c.get("investigator_duration_sec") or 0.0)
                itok = int(c.get("investigator_tokens") or 0)
                lines.append(
                    f"| `{c['cycle_id']}` | {ir} | {id_sec:.1f} | {_fmt_int(itok)} |"
                )
            lines.append("")

    # Conditionally render Phase 1 additive sections only when data is present
    rr_sum = report.get("retry_reason_summary") or {}
    rr_by = rr_sum.get("by_reason") or {}
    if rr_by:
        lines.append("## Retry Reasons")
        lines.append("")
        lines.append(
            f"- **Implementation Revisions (`impl_revision`):** `{rr_sum.get('impl_revision', 0)}` | "
            f"**Non-Implementation Retries:** `{rr_sum.get('non_impl_retries', 0)}` | "
            f"**Unknown:** `{rr_sum.get('unknown', 0)}`"
        )
        rr_pairs = ", ".join(f"{k}={v}" for k, v in sorted(rr_by.items()))
        lines.append(f"- **Breakdown:** `{rr_pairs}`")
        lines.append("")

    resume_chains = report.get("resume_lineage_summary") or []
    if resume_chains:
        lines.append("## Resume Lineage")
        lines.append("")
        lines.append("| Chain | Cycles Present | Total Dur (s) | Total Tokens | API-Equiv USD |")
        lines.append("| :--- | ---: | ---: | ---: | ---: |")
        for ch in resume_chains:
            chain_str = " -> ".join(f"`{cid}`" for cid in ch.get("chain_cycle_ids", []))
            lines.append(
                f"| {chain_str} | {ch.get('present_cycles_count', 0)} | "
                f"{float(ch.get('total_duration_sec') or 0.0):.1f} | "
                f"{_fmt_int(ch.get('total_tokens'))} | "
                f"{_fmt_num(ch.get('api_equivalent_cost_usd'), prefix='$', decimals=4)} |"
            )
        lines.append("")

    ps_sum = report.get("policy_shadow_summary") or {}
    if int(ps_sum.get("total_recommendations") or 0) > 0:
        lines.append("## Policy Shadow Summary (Log-Only, Not Applied)")
        lines.append("")
        lines.append(
            f"- **Triggered Recommendations:** `{ps_sum['total_recommendations']}` across "
            f"`{ps_sum.get('cycles_with_recommendations', 0)}` cycle(s) (`applied=false`)"
        )
        if ps_sum.get("by_rule"):
            rules_str = ", ".join(
                f"{_sanitize_report_str(k)}={v}" for k, v in sorted(ps_sum["by_rule"].items())
            )
            lines.append(f"- **By Rule:** `{rules_str}`")
        if ps_sum.get("by_action"):
            acts_str = ", ".join(
                f"{_sanitize_report_str(k)}={v}" for k, v in sorted(ps_sum["by_action"].items())
            )
            lines.append(f"- **By Recommended Action:** `{acts_str}`")
        lines.append("")

    tel_sources = [
        cleaned
        for src in (dq.get("telemetry_sources") or [])
        if (cleaned := _sanitize_report_str(src))
    ]
    mk_counts = dq.get("measurement_kind_counts") or {}
    dup_sess = int(dq.get("duplicate_session_ids_detected") or 0)
    if tel_sources or mk_counts or dup_sess > 0:
        lines.append("## Telemetry Provenance")
        lines.append("")
        if tel_sources:
            lines.append(f"- **Sources:** `{', '.join(tel_sources)}`")
        if mk_counts:
            mk_str = ", ".join(f"{k}={v}" for k, v in sorted(mk_counts.items()))
            lines.append(f"- **Measurement Kinds:** `{mk_str}`")
        if dup_sess > 0:
            lines.append(
                f"- **Duplicate Session IDs Detected (non-destructive):** `{dup_sess}` distinct `run_id`(s) shared `(engine, session_id/conversation_id)`"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _build_cli_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="eval_report.py",
        description="TRIAD cross-cycle telemetry evaluator (read-only local reports)",
    )
    ap.add_argument(
        "--ledger",
        action="append",
        required=True,
        help="Path to a TRIAD JSONL ledger file (pass multiple times to merge ledgers)",
    )
    ap.add_argument("--format", choices=["json", "markdown"], default="json")
    ap.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    ap.add_argument("--directional-samples", type=int, default=DEFAULT_DIRECTIONAL_SAMPLES)
    ap.add_argument("--max-quality-drop", type=float, default=DEFAULT_MAX_QUALITY_DROP)
    ap.add_argument("--project-type", default=None)
    ap.add_argument("--task-type", default=None)
    ap.add_argument("--complexity", default=None)
    ap.add_argument("--harness", default=None)
    ap.add_argument("--out", default=None, help="Optional file path to write the rendered report")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _build_cli_parser().parse_args(argv)
    report = build_evaluation_report(
        args.ledger,
        min_samples=args.min_samples,
        directional_samples=args.directional_samples,
        max_quality_drop=args.max_quality_drop,
        filter_project_type=args.project_type,
        filter_task_type=args.task_type,
        filter_complexity=args.complexity,
        filter_harness=args.harness,
    )
    rendered = render_markdown_report(report) if args.format == "markdown" else (json.dumps(report, indent=2) + "\n")
    if args.out:
        out_path = pathlib.Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
