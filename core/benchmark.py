#!/usr/bin/env python3
"""
Pure-Python paired workflow benchmark and subscription quota measurement harness.

Implements the engineering and accounting invariants of paired workflow evaluation:
  - Balanced, deterministic paired execution schedules (`random.Random(seed)`) with
    per-task order rotation across trials.
  - Strict usage telemetry validation, deduplication, and cumulative vs per-request
    accounting (including stream-level reset handling) without double-counting cache
    or reasoning tokens.
  - Measurement availability tracked separately from numeric zero.
  - Strict separation between `api_equivalent_cost_usd`, `actual_billed_usd` (with
    full-coverage gating), `additional_credits_usd`, and collision-safe per-
    (config_code, provider, quota_group, window_kind) subscription quota buckets.
  - Never converts tokens or USD into subscription quota percentages, and never sums
    quota percentages across different providers or window kinds.
  - Quota per accepted run uses distinct covered accepted cycles from measured snapshots.
  - Strict separation between external evaluator cost/duration and workflow cost/duration.
  - Strict typed validation of `external_eval` and mandatory failure enforcement for
    protected-file, isolation, and autonomous human-intervention violations.
  - Strict `(problem_family, task_id, trial)` pairing and uniqueness enforcement.
  - Cluster-resampled paired bootstrap 95% confidence intervals by `problem_family`
    with minimum independent family gating and floating-point boundary epsilon.
  - Hold precedence (`incomplete_telemetry` > `incomplete_pairing` >
    `pilot_descriptive_only`) applied consistently to every exposed decision field.
  - Raw internal identities preserved for dedup/grouping/pairing; privacy-safe output
    sanitization applied across keys and values via `eval_report._sanitize_report_str`.

Zero circular imports: imports only Python stdlib and `eval_report`.
"""
from __future__ import annotations

import math
import random
import statistics
from typing import Any

try:
    from core import eval_report as _eval_report
except ImportError:
    import eval_report as _eval_report  # type: ignore[no-redef]

BENCHMARK_SCHEMA_VERSION = "1.0"
VALID_CONFIG_CODES = ("A", "B", "C", "D", "D_fixed", "D_adaptive")
TRIAD_CONFIG_CODES = ("C", "D", "D_fixed", "D_adaptive")
QUOTA_WINDOW_KINDS = ("session_5h", "weekly", "other")
DEFAULT_MIN_BOOTSTRAP_FAMILIES = 2
BOUNDARY_EPS = 1e-9


def _is_strict_int(val: Any) -> bool:
    return type(val) is int


def _is_number(val: Any) -> bool:
    return type(val) in (int, float)


def _is_finite_number(val: Any) -> bool:
    return _is_number(val) and math.isfinite(float(val))


def _raw_id(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    return str(val).strip()


def _safe_float(val: Any, default: float = 0.0) -> float:
    if not _is_finite_number(val):
        return default
    return float(val)


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _sanitize_str(val: Any) -> str:
    if val is None:
        return ""
    if not isinstance(val, str):
        val = str(val)
    return _eval_report._sanitize_report_str(val)


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, str):
        return _eval_report._sanitize_report_str(val)
    if isinstance(val, list):
        return [_sanitize_value(x) for x in val]
    if isinstance(val, tuple):
        return [_sanitize_value(x) for x in val]
    if isinstance(val, dict):
        return {_sanitize_str(k): _sanitize_value(v) for k, v in val.items()}
    return val


def _parse_nonneg_measurement(rec: dict[str, Any], key: str) -> tuple[str, float | None]:
    """Return ('missing'|'valid'|'invalid', float_value_or_none) for a usage measurement."""
    if key not in rec or rec[key] is None:
        return ("missing", None)
    val = rec[key]
    if not _is_finite_number(val):
        return ("invalid", None)
    fval = float(val)
    if fval < 0.0:
        return ("invalid", None)
    return ("valid", fval)


def _strict_bool_field(obj: dict[str, Any], key: str, default: bool, label: str) -> bool:
    if key not in obj:
        return default
    val = obj[key]
    if type(val) is not bool:
        raise ValueError(f"{label} must be a boolean, got {val!r}")
    return val


def _parse_strict_nonneg_float(obj: dict[str, Any], key: str, default: float, label: str) -> float:
    if key not in obj or obj[key] is None:
        return default
    val = obj[key]
    if not _is_finite_number(val):
        raise ValueError(f"{label} must be a finite non-negative number, got {val!r}")
    fval = float(val)
    if fval < 0.0:
        raise ValueError(f"{label} must be non-negative, got {val!r}")
    return fval


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _validate_config_code(code: Any, label: str = "config code") -> str:
    if not isinstance(code, str) or code not in VALID_CONFIG_CODES:
        raise ValueError(
            f"Invalid {label} {code!r}; expected one of {VALID_CONFIG_CODES}"
        )
    return code


def generate_paired_schedule(
    tasks: list[dict[str, Any]],
    configs: tuple[str, ...] | list[str] = ("B", "C"),
    trials: int = 3,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate a deterministic, per-task order-rotated paired execution schedule."""
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("tasks must be a non-empty list of task objects")
    if not isinstance(configs, (list, tuple)):
        raise ValueError("configs must be a list or tuple of config codes")
    cfg_list = [_validate_config_code(c) for c in configs]
    if len(cfg_list) < 2:
        raise ValueError("configs must contain at least 2 distinct config codes")
    if len(set(cfg_list)) != len(cfg_list):
        raise ValueError("configs must not contain duplicate config codes")
    if not _is_strict_int(trials) or trials < 1:
        raise ValueError("trials must be a positive integer")
    if not _is_strict_int(seed):
        raise ValueError("seed must be an integer")

    normalized_tasks: list[dict[str, Any]] = []
    for idx, t in enumerate(tasks):
        if not isinstance(t, dict):
            raise ValueError(f"tasks[{idx}] must be an object with a non-empty task_id")
        raw_tid = t.get("task_id")
        if not isinstance(raw_tid, str) or not raw_tid.strip():
            raise ValueError(f"tasks[{idx}] must be an object with a non-empty task_id")
        task_id = raw_tid.strip()
        raw_fam = t.get("problem_family")
        raw_type = t.get("task_type")
        raw_comp = t.get("complexity")
        normalized_tasks.append(
            {
                "task_id": task_id,
                "problem_family": _raw_id(raw_fam) if raw_fam is not None and _raw_id(raw_fam) else task_id,
                "task_type": _raw_id(raw_type) if raw_type is not None and _raw_id(raw_type) else "general",
                "complexity": _raw_id(raw_comp) if raw_comp is not None and _raw_id(raw_comp) else "unspecified",
            }
        )

    rng = random.Random(seed)
    n_cfg = len(cfg_list)

    # Group by task_type so cyclic order rotation stays balanced within each type
    # AND rotates across trials within every individual task.
    by_type: dict[str, list[dict[str, Any]]] = {}
    for task in normalized_tasks:
        by_type.setdefault(task["task_type"], []).append(task)

    type_keys = sorted(by_type.keys())
    schedule: list[dict[str, Any]] = []
    order_balance: dict[str, int] = {cfg: 0 for cfg in cfg_list}
    pair_index = 0

    for task_type in type_keys:
        group = list(by_type[task_type])
        rng.shuffle(group)
        type_offset = rng.randrange(n_cfg)
        task_offsets = [(type_offset + task_idx) % n_cfg for task_idx in range(len(group))]
        for trial_idx in range(trials):
            trial = trial_idx + 1
            for task_idx, task in enumerate(group):
                shift = (task_offsets[task_idx] + trial_idx) % n_cfg
                ordered_cfgs = cfg_list[shift:] + cfg_list[:shift]
                order_balance[ordered_cfgs[0]] += 1
                for order_index, cfg in enumerate(ordered_cfgs):
                    schedule.append(
                        {
                            "pair_index": pair_index,
                            "order_index": order_index,
                            "task_id": task["task_id"],
                            "problem_family": task["problem_family"],
                            "task_type": task["task_type"],
                            "complexity": task["complexity"],
                            "trial": trial,
                            "config_code": cfg,
                        }
                    )
                pair_index += 1

    return _sanitize_value(
        {
            "schema_version": BENCHMARK_SCHEMA_VERSION,
            "seed": seed,
            "configs": cfg_list,
            "trials": trials,
            "total_pairs": pair_index,
            "total_runs": len(schedule),
            "order_balance": order_balance,
            "schedule": schedule,
        }
    )


def _parse_usage_record(rec: dict[str, Any]) -> dict[str, Any]:
    """Parse numeric usage fields while distinguishing missing vs valid vs invalid."""
    input_st, input_val = _parse_nonneg_measurement(rec, "input_tokens")
    output_st, output_val = _parse_nonneg_measurement(rec, "output_tokens")
    cache_r_st, cache_r_val = _parse_nonneg_measurement(rec, "cache_read_tokens")
    cache_w_st, cache_w_val = _parse_nonneg_measurement(rec, "cache_write_tokens")
    reason_st, reason_val = _parse_nonneg_measurement(rec, "reasoning_tokens")
    total_st, total_val = _parse_nonneg_measurement(rec, "total_tokens")

    api_st, api_val = _parse_nonneg_measurement(rec, "api_equivalent_cost_usd")
    billed_st, billed_val = _parse_nonneg_measurement(rec, "actual_billed_usd")
    credits_st, credits_val = _parse_nonneg_measurement(rec, "additional_credits_usd")
    dur_st, dur_val = _parse_nonneg_measurement(rec, "duration_sec")

    all_statuses = (
        input_st,
        output_st,
        cache_r_st,
        cache_w_st,
        reason_st,
        total_st,
        api_st,
        billed_st,
        credits_st,
        dur_st,
    )
    has_invalid = any(s == "invalid" for s in all_statuses)

    token_statuses = (input_st, output_st, cache_r_st, cache_w_st, reason_st, total_st)
    token_invalid = any(s == "invalid" for s in token_statuses)

    eff_tokens: float | None = None
    if total_st == "valid" and total_val is not None and not token_invalid:
        eff = total_val
        cache_inc = rec.get("cache_included_in_total", True)
        if cache_inc is False:
            eff += (cache_r_val or 0.0) + (cache_w_val or 0.0)
        reasoning_inc = rec.get("reasoning_included_in_total", True)
        if reasoning_inc is False:
            eff += reason_val or 0.0
        eff_tokens = eff
    elif total_st == "missing" and not token_invalid:
        present_parts = [
            v
            for v in (input_val, output_val, cache_r_val, cache_w_val, reason_val)
            if v is not None
        ]
        if present_parts:
            eff_tokens = sum(present_parts)

    has_valid_tokens = (eff_tokens is not None) and (not token_invalid)
    signature = (eff_tokens, input_val, output_val, api_val, billed_val)

    return {
        "rec": rec,
        "tokens": eff_tokens,
        "input_tokens": input_val,
        "output_tokens": output_val,
        "api_cost": api_val,
        "billed_cost": billed_val,
        "credits": credits_val,
        "duration": dur_val,
        "has_valid_tokens": has_valid_tokens,
        "has_valid_api_cost": api_st == "valid",
        "has_valid_billed_cost": billed_st == "valid",
        "has_valid_credits": credits_st == "valid",
        "has_valid_duration": dur_st == "valid",
        "has_invalid": has_invalid,
        "token_invalid": token_invalid,
        "signature": signature,
    }


def _accumulate_cumulative_stream(
    sorted_items: list[tuple[Any, dict[str, Any]]],
) -> tuple[dict[str, float], dict[str, bool]]:
    """Accumulate cumulative snapshots with stream-level reset handling across all fields."""
    fields = ("tokens", "api_cost", "billed_cost", "credits", "duration")
    totals: dict[str, float] = {f: 0.0 for f in fields}
    seg_prev: dict[str, float] = {f: 0.0 for f in fields}
    seg_has: dict[str, bool] = {f: False for f in fields}
    has_any: dict[str, bool] = {f: False for f in fields}

    for _, parsed in sorted_items:
        is_reset = parsed["rec"].get("counter_reset") is True
        if not is_reset:
            for f in fields:
                v = parsed[f]
                if v is not None and seg_has[f] and v < seg_prev[f]:
                    is_reset = True
                    break
        if is_reset:
            for f in fields:
                if seg_has[f]:
                    totals[f] += seg_prev[f]
                seg_prev[f] = 0.0
                seg_has[f] = False
        for f in fields:
            v = parsed[f]
            if v is not None:
                has_any[f] = True
                seg_has[f] = True
                seg_prev[f] = float(v)

    for f in fields:
        if seg_has[f]:
            totals[f] += seg_prev[f]

    return totals, has_any


def deduplicate_and_account_usage(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Deduplicate raw usage records and account for cumulative vs per-request counters."""
    if not isinstance(records, list):
        raise ValueError("usage_records must be a list")

    seen_signatures: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    duplicate_records_skipped = 0
    conflicting_duplicate_records = 0
    ambiguous_identity_records = 0
    ambiguous_cumulative_records = 0
    invalid_measurement_records = 0
    accounting_warnings: list[str] = []

    per_request: list[dict[str, Any]] = []
    cumulative_groups: dict[tuple[Any, ...], list[tuple[Any, dict[str, Any]]]] = {}

    roles_observed: set[str] = set()
    roles_with_valid_tokens: set[str] = set()
    providers_observed: set[str] = set()
    models_observed: set[str] = set()
    resumed_from_run_ids: set[str] = set()

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(f"usage_records[{idx}] must be an object")

        raw_mode = _raw_id(rec.get("counter_mode")).lower() or "per_request"
        if raw_mode not in ("per_request", "cumulative"):
            raise ValueError(
                f"usage_records[{idx}].counter_mode must be 'per_request' or 'cumulative', got {raw_mode!r}"
            )
        counter_mode = raw_mode

        run_id = _raw_id(rec.get("run_id"))
        session_id = _raw_id(rec.get("session_id"))
        request_id = _raw_id(rec.get("request_id"))
        role = _raw_id(rec.get("role")).lower()
        provider = _raw_id(rec.get("provider")) or "unknown"
        model = _raw_id(rec.get("model")) or "unknown"

        parsed = _parse_usage_record(rec)
        if parsed["has_invalid"]:
            invalid_measurement_records += 1
            accounting_warnings.append(
                f"Invalid measurement value in usage_records[{idx}] (role={role or 'unknown'})."
            )

        sig = parsed["signature"]
        skip_record = False

        if counter_mode == "per_request":
            dedup_key: tuple[Any, ...] | None = None
            if request_id:
                dedup_key = ("req", run_id, session_id, request_id, role)
            elif run_id and not session_id:
                dedup_key = ("run_only", run_id, role)
            else:
                ambiguous_identity_records += 1
                accounting_warnings.append(
                    f"Per-request record at index {idx} lacks unambiguous deduplication ID "
                    "(missing request_id with missing run_id or present session_id); counted without deduplication."
                )

            if dedup_key is not None:
                if dedup_key in seen_signatures:
                    if seen_signatures[dedup_key] == sig:
                        duplicate_records_skipped += 1
                        skip_record = True
                    else:
                        conflicting_duplicate_records += 1
                        accounting_warnings.append(
                            f"Conflicting duplicate per-request record for key {dedup_key[1:]}; "
                            "record retained and accounting marked incomplete."
                        )
                else:
                    seen_signatures[dedup_key] = sig
        else:
            # cumulative mode
            if not session_id and not run_id:
                ambiguous_cumulative_records += 1
                accounting_warnings.append(
                    f"Cumulative record at index {idx} is missing both session_id and run_id; "
                    "not merged with other streams and accounting marked incomplete."
                )
                group_key: tuple[Any, ...] = ("ungrouped", idx, role, model)
            else:
                if request_id:
                    dedup_key = ("cum_req", run_id, session_id, request_id, role)
                    if dedup_key in seen_signatures:
                        if seen_signatures[dedup_key] == sig:
                            duplicate_records_skipped += 1
                            skip_record = True
                        else:
                            conflicting_duplicate_records += 1
                            accounting_warnings.append(
                                f"Conflicting duplicate cumulative record for key {dedup_key[1:]}; "
                                "record retained and accounting marked incomplete."
                            )
                    else:
                        seen_signatures[dedup_key] = sig
                else:
                    seq_marker = rec.get("sequence")
                    ts_marker = _raw_id(rec.get("timestamp"))
                    if seq_marker is not None or ts_marker:
                        dedup_key = ("cum_noreq", run_id, session_id, role, seq_marker, ts_marker)
                        if dedup_key in seen_signatures:
                            if seen_signatures[dedup_key] == sig:
                                duplicate_records_skipped += 1
                                skip_record = True
                            else:
                                conflicting_duplicate_records += 1
                                accounting_warnings.append(
                                    f"Conflicting duplicate cumulative snapshot at sequence/timestamp "
                                    f"({seq_marker}, {ts_marker}) for role={role or 'unknown'}; "
                                    "record retained and accounting marked incomplete."
                                )
                        else:
                            seen_signatures[dedup_key] = sig
                group_key = (
                    ("session", session_id, role, model)
                    if session_id
                    else ("run", run_id, role, model)
                )

        if skip_record:
            continue

        if role:
            roles_observed.add(role)
            if parsed["has_valid_tokens"]:
                roles_with_valid_tokens.add(role)
        if provider and provider != "unknown":
            providers_observed.add(provider)
        if model and model != "unknown":
            models_observed.add(model)
        resumed = _raw_id(rec.get("resumed_from_run_id"))
        if resumed:
            resumed_from_run_ids.add(resumed)

        if counter_mode == "cumulative":
            seq_val = rec.get("sequence")
            sort_seq = _safe_float(seq_val, float("inf")) if _is_finite_number(seq_val) else float("inf")
            sort_ts = _raw_id(rec.get("timestamp"))
            cumulative_groups.setdefault(group_key, []).append(((sort_seq, sort_ts, idx), parsed))
        else:
            per_request.append(parsed)

    total_tokens_float = 0.0
    has_any_tokens = False
    all_units_have_tokens = True
    tokens_by_provider_model: dict[str, int | float] = {}
    tokens_by_role: dict[str, int | float] = {}

    api_eq_total = 0.0
    has_any_api_cost = False
    all_units_have_api_cost = True

    actual_billed_total = 0.0
    has_any_billed = False
    all_units_have_billed = True

    additional_credits_total = 0.0
    has_any_credits = False

    duration_total = 0.0
    has_any_duration = False
    all_units_have_duration = True

    def _add_token_bucket(d: dict[str, int | float], key: str, val: float) -> None:
        new_val = float(d.get(key, 0.0)) + val
        d[key] = int(round(new_val)) if abs(new_val - round(new_val)) < 1e-9 else round(new_val, 4)

    for parsed in per_request:
        rec = parsed["rec"]
        role = _raw_id(rec.get("role")).lower() or "unknown"
        provider = _raw_id(rec.get("provider")) or "unknown"
        model = _raw_id(rec.get("model")) or "unknown"
        pm_key = f"{provider}:{model}"

        if parsed["tokens"] is not None:
            has_any_tokens = True
            total_tokens_float += parsed["tokens"]
            _add_token_bucket(tokens_by_provider_model, pm_key, parsed["tokens"])
            _add_token_bucket(tokens_by_role, role, parsed["tokens"])
        else:
            all_units_have_tokens = False

        if parsed["api_cost"] is not None:
            has_any_api_cost = True
            api_eq_total += parsed["api_cost"]
        else:
            all_units_have_api_cost = False

        if parsed["billed_cost"] is not None:
            has_any_billed = True
            actual_billed_total += parsed["billed_cost"]
        else:
            all_units_have_billed = False

        if parsed["credits"] is not None:
            has_any_credits = True
            additional_credits_total += parsed["credits"]

        if parsed["duration"] is not None:
            has_any_duration = True
            duration_total += parsed["duration"]
        else:
            all_units_have_duration = False

    for group_key, items in cumulative_groups.items():
        items.sort(key=lambda x: x[0])
        last_rec = items[-1][1]["rec"]
        provider = _raw_id(last_rec.get("provider")) or "unknown"
        role_label = str(group_key[2]) or "unknown"
        model_label = str(group_key[3]) or "unknown"
        pm_key = f"{provider}:{model_label}"

        totals, has_any = _accumulate_cumulative_stream(items)
        if has_any["tokens"]:
            has_any_tokens = True
            total_tokens_float += totals["tokens"]
            _add_token_bucket(tokens_by_provider_model, pm_key, totals["tokens"])
            _add_token_bucket(tokens_by_role, role_label, totals["tokens"])
        else:
            all_units_have_tokens = False

        if has_any["api_cost"]:
            has_any_api_cost = True
            api_eq_total += totals["api_cost"]
        else:
            all_units_have_api_cost = False

        if has_any["billed_cost"]:
            has_any_billed = True
            actual_billed_total += totals["billed_cost"]
        else:
            all_units_have_billed = False

        if has_any["credits"]:
            has_any_credits = True
            additional_credits_total += totals["credits"]

        if has_any["duration"]:
            has_any_duration = True
            duration_total += totals["duration"]
        else:
            all_units_have_duration = False

    processed_count = len(per_request) + sum(len(v) for v in cumulative_groups.values())
    accounting_complete = (
        conflicting_duplicate_records == 0 and ambiguous_cumulative_records == 0
    )

    has_valid_tokens = (
        processed_count > 0
        and has_any_tokens
        and all_units_have_tokens
        and invalid_measurement_records == 0
    )
    has_valid_api_cost = (
        processed_count > 0
        and has_any_api_cost
        and all_units_have_api_cost
        and invalid_measurement_records == 0
    )
    has_valid_billed_cost = has_any_billed and invalid_measurement_records == 0
    actual_billed_complete_for_run = (
        processed_count > 0
        and has_any_billed
        and all_units_have_billed
        and invalid_measurement_records == 0
    )
    actual_billed_partial_in_run = has_any_billed and not all_units_have_billed
    has_valid_duration = (
        processed_count > 0
        and has_any_duration
        and all_units_have_duration
        and invalid_measurement_records == 0
    )

    total_tokens_out: int | float | None = None
    if has_any_tokens:
        total_tokens_out = (
            int(round(total_tokens_float))
            if abs(total_tokens_float - round(total_tokens_float)) < 1e-9
            else round(total_tokens_float, 4)
        )

    return {
        "total_tokens": total_tokens_out,
        "tokens_by_provider_model": dict(sorted(tokens_by_provider_model.items())),
        "tokens_by_role": dict(sorted(tokens_by_role.items())),
        "api_equivalent_cost_usd": round(api_eq_total, 6) if has_any_api_cost else None,
        "actual_billed_usd": round(actual_billed_total, 6) if has_any_billed else None,
        "additional_credits_usd": round(additional_credits_total, 6) if has_any_credits else None,
        "workflow_duration_sec": round(duration_total, 4) if has_any_duration else None,
        "has_valid_tokens": has_valid_tokens,
        "has_valid_api_cost": has_valid_api_cost,
        "has_valid_billed_cost": has_valid_billed_cost,
        "actual_billed_complete_for_run": actual_billed_complete_for_run,
        "actual_billed_partial_in_run": actual_billed_partial_in_run,
        "has_valid_duration": has_valid_duration,
        "invalid_measurement_records": invalid_measurement_records,
        "duplicate_records_skipped": duplicate_records_skipped,
        "conflicting_duplicate_records": conflicting_duplicate_records,
        "ambiguous_identity_records": ambiguous_identity_records,
        "ambiguous_cumulative_records": ambiguous_cumulative_records,
        "accounting_complete": accounting_complete,
        "accounting_warnings": accounting_warnings,
        "records_processed": processed_count,
        "roles_observed": sorted(roles_observed),
        "roles_with_valid_tokens": sorted(roles_with_valid_tokens),
        "providers_observed": sorted(providers_observed),
        "models_observed": sorted(models_observed),
        "resumed_from_run_ids": sorted(resumed_from_run_ids),
    }


def _parse_quota_number(snap: dict[str, Any], key: str, idx: int) -> tuple[bool, float | None]:
    """Return (is_finite_or_missing, value_or_none); raise ValueError for non-numeric types."""
    if key not in snap or snap[key] is None:
        return (True, None)
    val = snap[key]
    if not _is_number(val):
        raise ValueError(f"quota_snapshots[{idx}].{key} must be a number, got {val!r}")
    fval = float(val)
    if not math.isfinite(fval):
        return (False, None)
    return (True, fval)


def evaluate_quota_snapshots(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate subscription quota snapshots strictly per (config, provider, quota_group, window_kind)."""
    if not isinstance(snapshots, list):
        raise ValueError("quota_snapshots must be a list")

    seen_snapshot_ids: set[str] = set()
    duplicate_snapshots_skipped = 0
    evaluated: list[dict[str, Any]] = []
    groups_by_tuple: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    for idx, snap in enumerate(snapshots):
        if not isinstance(snap, dict):
            raise ValueError(f"quota_snapshots[{idx}] must be an object")

        snap_id = _raw_id(snap.get("snapshot_id"))
        if snap_id:
            if snap_id in seen_snapshot_ids:
                duplicate_snapshots_skipped += 1
                continue
            seen_snapshot_ids.add(snap_id)

        provider = _raw_id(snap.get("provider")) or "unknown"
        plan_tier = _raw_id(snap.get("plan_tier")) or "unknown"
        quota_group = _raw_id(snap.get("quota_group")) or "default"
        raw_window = _raw_id(snap.get("window_kind")) or "other"
        window_kind = raw_window if raw_window in QUOTA_WINDOW_KINDS else "other"
        config_code = _raw_id(snap.get("config_code")) or "unassigned"

        raw_cids = snap.get("cycle_ids")
        if raw_cids is None:
            cycle_ids: list[str] = []
        else:
            if not isinstance(raw_cids, list) or not all(isinstance(c, str) for c in raw_cids):
                raise ValueError(f"quota_snapshots[{idx}].cycle_ids must be a list of strings")
            cycle_ids = sorted({c.strip() for c in raw_cids if c.strip()})

        before_ok, before = _parse_quota_number(snap, "remaining_before_pct", idx)
        after_ok, after = _parse_quota_number(snap, "remaining_after_pct", idx)
        res_ok, resolution = _parse_quota_number(snap, "resolution_pct", idx)
        ttl_ok, time_to_limit = _parse_quota_number(snap, "time_to_limit_sec", idx)
        if not ttl_ok:
            time_to_limit = None

        reset_occurred = _strict_bool_field(
            snap, "reset_occurred", False, f"quota_snapshots[{idx}].reset_occurred"
        )
        mixed_activity = _strict_bool_field(
            snap, "mixed_activity", False, f"quota_snapshots[{idx}].mixed_activity"
        )

        pct_out_of_range = (
            (not before_ok)
            or (not after_ok)
            or (not res_ok)
            or (before is not None and not (0.0 <= before <= 100.0))
            or (after is not None and not (0.0 <= after <= 100.0))
            or (resolution is not None and not (0.0 <= resolution <= 100.0))
        )

        measured = False
        unmeasured_reason: str | None = None
        delta_pct: float | None = None
        rounding_caveat = False

        if reset_occurred:
            unmeasured_reason = "quota_reset"
        elif mixed_activity:
            unmeasured_reason = "mixed_activity"
        elif pct_out_of_range:
            unmeasured_reason = "invalid_percentage_range"
        elif before is None or after is None:
            unmeasured_reason = "missing_reading"
        elif after > before:
            unmeasured_reason = "unflagged_reset_or_refill"
        else:
            measured = True
            delta_pct = round(before - after, 4)
            rounding_caveat = (
                delta_pct == 0.0 and resolution is not None and resolution > 0.0
            )

        ev = {
            "snapshot_id": snap_id or None,
            "config_code": config_code,
            "provider": provider,
            "plan_tier": plan_tier,
            "quota_group": quota_group,
            "window_kind": window_kind,
            "remaining_before_pct": before,
            "remaining_after_pct": after,
            "resolution_pct": resolution,
            "measured": measured,
            "delta_pct": delta_pct,
            "unmeasured_reason": unmeasured_reason,
            "rounding_caveat": rounding_caveat,
            "time_to_limit_sec": time_to_limit,
            "cycle_ids": cycle_ids,
        }
        evaluated.append(ev)

        group_tuple = (config_code, provider, quota_group, window_kind)
        grp = groups_by_tuple.setdefault(
            group_tuple,
            {
                "config_code": config_code,
                "provider": provider,
                "plan_tiers": [],
                "quota_group": quota_group,
                "window_kind": window_kind,
                "snapshot_count": 0,
                "measured_count": 0,
                "unmeasured_count": 0,
                "total_delta_pct": None,
                "rounding_caveat_count": 0,
                "unmeasured_reasons": {},
                "time_to_limit_sec_values": [],
                "cycle_ids": [],
                "measured_cycle_ids": [],
                "measured_snapshots_missing_cycle_ids": 0,
            },
        )
        grp["snapshot_count"] += 1
        if plan_tier not in grp["plan_tiers"]:
            grp["plan_tiers"].append(plan_tier)
        if measured and delta_pct is not None:
            grp["measured_count"] += 1
            grp["total_delta_pct"] = round(
                (grp["total_delta_pct"] or 0.0) + delta_pct, 4
            )
            if rounding_caveat:
                grp["rounding_caveat_count"] += 1
            if cycle_ids:
                for cid in cycle_ids:
                    if cid not in grp["measured_cycle_ids"]:
                        grp["measured_cycle_ids"].append(cid)
            else:
                grp["measured_snapshots_missing_cycle_ids"] += 1
        else:
            grp["unmeasured_count"] += 1
            reason = ev["unmeasured_reason"] or "unknown"
            grp["unmeasured_reasons"][reason] = grp["unmeasured_reasons"].get(reason, 0) + 1
        if time_to_limit is not None:
            grp["time_to_limit_sec_values"].append(time_to_limit)
        for cid in cycle_ids:
            if cid not in grp["cycle_ids"]:
                grp["cycle_ids"].append(cid)

    buckets: list[dict[str, Any]] = []
    groups_dict: dict[str, dict[str, Any]] = {}
    used_legacy_keys: set[str] = set()

    for key_tuple in sorted(groups_by_tuple.keys()):
        grp = groups_by_tuple[key_tuple]
        grp["plan_tiers"].sort()
        grp["cycle_ids"].sort()
        grp["measured_cycle_ids"].sort()
        buckets.append(grp)

        base_legacy_key = (
            f"{_sanitize_str(key_tuple[0])}|{_sanitize_str(key_tuple[1])}|"
            f"{_sanitize_str(key_tuple[2])}|{_sanitize_str(key_tuple[3])}"
        )
        legacy_key = base_legacy_key
        suffix_idx = 2
        while legacy_key in used_legacy_keys:
            legacy_key = f"{base_legacy_key}#{suffix_idx}"
            suffix_idx += 1
        used_legacy_keys.add(legacy_key)
        groups_dict[legacy_key] = grp

    return {
        "schema_version": BENCHMARK_SCHEMA_VERSION,
        "snapshots": evaluated,
        "buckets": buckets,
        "groups": groups_dict,
        "duplicate_snapshots_skipped": duplicate_snapshots_skipped,
        "aggregation_rule": (
            "strictly_per_config_provider_quota_group_window_"
            "never_summed_across_providers_or_windows"
        ),
    }


def paired_bootstrap_ci(
    family_pairs: list[dict[str, Any]],
    n_resamples: int = 10000,
    seed: int = 42,
    min_quality_delta_pp: float = -3.0,
    max_cost_ratio: float = 0.90,
    min_families: int = DEFAULT_MIN_BOOTSTRAP_FAMILIES,
) -> dict[str, Any]:
    """Compute cluster-resampled paired bootstrap 95% CIs grouped by problem_family."""
    if not _is_strict_int(n_resamples) or n_resamples < 1:
        raise ValueError("n_resamples must be a positive integer")
    if not _is_strict_int(seed):
        raise ValueError("seed must be an integer")
    if not _is_finite_number(min_quality_delta_pp):
        raise ValueError("min_quality_delta_pp must be a finite number")
    if not _is_finite_number(max_cost_ratio) or float(max_cost_ratio) <= 0.0:
        raise ValueError("max_cost_ratio must be a finite positive number")
    if not _is_strict_int(min_families) or min_families < 1:
        raise ValueError("min_families must be a positive integer")

    clusters: list[tuple[int, float, float, float, float, float, float]] = []
    for fam in family_pairs:
        if not isinstance(fam, dict):
            continue
        tasks = fam.get("tasks") or []
        if not tasks:
            continue
        n_tasks = len(tasks)
        sum_b_pass = sum(_safe_float(t.get("baseline_pass_rate"), 0.0) for t in tasks)
        sum_c_pass = sum(_safe_float(t.get("candidate_pass_rate"), 0.0) for t in tasks)
        sum_b_cost = sum(max(0.0, _safe_float(t.get("baseline_cost"), 0.0)) for t in tasks)
        sum_c_cost = sum(max(0.0, _safe_float(t.get("candidate_cost"), 0.0)) for t in tasks)
        sum_b_acc = sum(max(0.0, _safe_float(t.get("baseline_accepted"), 0.0)) for t in tasks)
        sum_c_acc = sum(max(0.0, _safe_float(t.get("candidate_accepted"), 0.0)) for t in tasks)
        clusters.append(
            (n_tasks, sum_b_pass, sum_c_pass, sum_b_cost, sum_c_cost, sum_b_acc, sum_c_acc)
        )

    n_families = len(clusters)
    if n_families == 0:
        return {
            "n_families": 0,
            "min_families": min_families,
            "n_resamples": n_resamples,
            "seed": seed,
            "min_quality_delta_pp": float(min_quality_delta_pp),
            "max_cost_ratio": float(max_cost_ratio),
            "quality_diff_pp": None,
            "cost_ratio": None,
            "undefined_cost_ratio_fraction": 1.0,
            "quality_gate_passed": False,
            "cost_gate_passed": False,
            "verdict": "insufficient_evidence",
        }

    total_tasks_pt = sum(c[0] for c in clusters)
    pt_b_pass = sum(c[1] for c in clusters) / total_tasks_pt
    pt_c_pass = sum(c[2] for c in clusters) / total_tasks_pt
    pt_diff_pp = (pt_c_pass - pt_b_pass) * 100.0

    pt_b_cost = sum(c[3] for c in clusters)
    pt_c_cost = sum(c[4] for c in clusters)
    pt_b_acc = sum(c[5] for c in clusters)
    pt_c_acc = sum(c[6] for c in clusters)
    pt_b_cpa = (pt_b_cost / pt_b_acc) if pt_b_acc > 0 else None
    pt_c_cpa = (pt_c_cost / pt_c_acc) if pt_c_acc > 0 else None
    pt_cost_ratio = (
        (pt_c_cpa / pt_b_cpa)
        if (pt_b_cpa is not None and pt_c_cpa is not None and pt_b_cpa > 0)
        else None
    )

    rng = random.Random(seed)
    quality_samples: list[float] = []
    cost_ratio_samples: list[float] = []
    undefined_cost_count = 0

    for _ in range(n_resamples):
        s_tasks = 0
        s_b_pass = 0.0
        s_c_pass = 0.0
        s_b_cost = 0.0
        s_c_cost = 0.0
        s_b_acc = 0.0
        s_c_acc = 0.0
        for _ in range(n_families):
            c = clusters[rng.randrange(n_families)]
            s_tasks += c[0]
            s_b_pass += c[1]
            s_c_pass += c[2]
            s_b_cost += c[3]
            s_c_cost += c[4]
            s_b_acc += c[5]
            s_c_acc += c[6]

        quality_samples.append(((s_c_pass / s_tasks) - (s_b_pass / s_tasks)) * 100.0)
        if s_b_acc > 0 and s_c_acc > 0 and s_b_cost > 0:
            b_cpa = s_b_cost / s_b_acc
            c_cpa = s_c_cost / s_c_acc
            cost_ratio_samples.append(c_cpa / b_cpa)
        else:
            undefined_cost_count += 1

    quality_samples.sort()
    cost_ratio_samples.sort()

    q_ci_low = _percentile(quality_samples, 2.5)
    q_ci_high = _percentile(quality_samples, 97.5)
    c_ci_low = _percentile(cost_ratio_samples, 2.5)
    c_ci_high = _percentile(cost_ratio_samples, 97.5)
    undefined_frac = undefined_cost_count / n_resamples

    if n_families < min_families:
        quality_gate_passed = False
        cost_gate_passed = False
        verdict = "insufficient_families"
    else:
        quality_gate_passed = (q_ci_low is not None) and (
            q_ci_low > float(min_quality_delta_pp) + BOUNDARY_EPS
        )
        quality_rejected = (q_ci_high is not None) and (
            q_ci_high < float(min_quality_delta_pp) - BOUNDARY_EPS
        )
        cost_gate_passed = (
            quality_gate_passed
            and undefined_frac == 0.0
            and c_ci_high is not None
            and c_ci_high < float(max_cost_ratio) - BOUNDARY_EPS
        )

        if quality_rejected:
            verdict = "reject_quality"
        elif not quality_gate_passed:
            verdict = "insufficient_evidence"
        elif undefined_frac > 0.0 or c_ci_high is None:
            verdict = "undefined_cost_ratio"
        elif cost_gate_passed:
            verdict = "promote_candidate"
        else:
            verdict = "insufficient_evidence"

    return {
        "n_families": n_families,
        "min_families": min_families,
        "n_resamples": n_resamples,
        "seed": seed,
        "min_quality_delta_pp": float(min_quality_delta_pp),
        "max_cost_ratio": float(max_cost_ratio),
        "quality_diff_pp": {
            "point": round(pt_diff_pp, 4),
            "ci_low": round(q_ci_low, 4) if q_ci_low is not None else None,
            "ci_high": round(q_ci_high, 4) if q_ci_high is not None else None,
        },
        "cost_ratio": {
            "point": round(pt_cost_ratio, 4) if pt_cost_ratio is not None else None,
            "ci_low": round(c_ci_low, 4) if c_ci_low is not None else None,
            "ci_high": round(c_ci_high, 4) if c_ci_high is not None else None,
            "status": "ok" if pt_cost_ratio is not None else "undefined_ratio",
        },
        "undefined_cost_ratio_fraction": round(undefined_frac, 4),
        "quality_gate_passed": quality_gate_passed,
        "cost_gate_passed": cost_gate_passed,
        "verdict": verdict,
    }


def _summarize_config(
    config_code: str,
    runs: list[dict[str, Any]],
) -> dict[str, Any]:
    total_runs = len(runs)
    accepted_runs = sum(1 for r in runs if r["effective_passed"] == 1)
    pass_rate = round(accepted_runs / total_runs, 4) if total_runs > 0 else None

    task_counts: dict[str, tuple[int, int]] = {}
    for r in runs:
        tid = r["task_id"]
        acc, tot = task_counts.get(tid, (0, 0))
        task_counts[tid] = (acc + r["effective_passed"], tot + 1)

    consistency_distribution: dict[str, int] = {}
    for acc, tot in task_counts.values():
        key = f"{acc}/{tot}"
        consistency_distribution[key] = consistency_distribution.get(key, 0) + 1
    consistency_distribution = dict(
        sorted(
            consistency_distribution.items(),
            key=lambda kv: (-int(kv[0].split("/")[0]), -int(kv[0].split("/")[1])),
        )
    )

    token_vals = [r["usage"]["total_tokens"] for r in runs if r["usage"]["total_tokens"] is not None]
    total_tokens_raw = sum(token_vals) if token_vals else (0 if total_runs == 0 else None)
    total_tokens: int | float | None = None
    if total_tokens_raw is not None:
        total_tokens = (
            int(round(total_tokens_raw))
            if abs(float(total_tokens_raw) - round(float(total_tokens_raw))) < 1e-9
            else round(float(total_tokens_raw), 4)
        )

    api_eq_vals = [
        r["usage"]["api_equivalent_cost_usd"]
        for r in runs
        if r["usage"]["api_equivalent_cost_usd"] is not None
    ]
    total_api_eq: float | None = (
        round(sum(api_eq_vals), 6) if api_eq_vals else (0.0 if total_runs == 0 else None)
    )

    actual_billed_vals = [
        r["usage"]["actual_billed_usd"]
        for r in runs
        if r["usage"]["actual_billed_usd"] is not None
    ]
    actual_billed_reported_runs = sum(
        1 for r in runs if r["usage"].get("actual_billed_complete_for_run") is True
    )
    actual_billed_partial_runs = sum(
        1 for r in runs if r["usage"].get("actual_billed_partial_in_run") is True
    )
    actual_billed_coverage = (
        round(actual_billed_reported_runs / total_runs, 4) if total_runs > 0 else 0.0
    )
    total_actual_billed = round(sum(actual_billed_vals), 6) if actual_billed_vals else None

    additional_credits_vals = [
        r["usage"]["additional_credits_usd"]
        for r in runs
        if r["usage"]["additional_credits_usd"] is not None
    ]
    total_additional_credits = (
        round(sum(additional_credits_vals), 6) if additional_credits_vals else None
    )

    tokens_by_pm: dict[str, int | float] = {}
    tokens_by_role: dict[str, int | float] = {}
    for r in runs:
        for k, v in r["usage"]["tokens_by_provider_model"].items():
            nv = float(tokens_by_pm.get(k, 0.0)) + float(v)
            tokens_by_pm[k] = int(round(nv)) if abs(nv - round(nv)) < 1e-9 else round(nv, 4)
        for k, v in r["usage"]["tokens_by_role"].items():
            nv = float(tokens_by_role.get(k, 0.0)) + float(v)
            tokens_by_role[k] = int(round(nv)) if abs(nv - round(nv)) < 1e-9 else round(nv, 4)

    durations = sorted(
        r["usage"]["workflow_duration_sec"]
        for r in runs
        if r["usage"]["workflow_duration_sec"] is not None
    )
    duration_total = round(sum(durations), 4) if durations else (0.0 if total_runs == 0 else None)
    duration_median = round(statistics.median(durations), 4) if durations else None
    duration_p90 = round(_percentile(durations, 90.0), 4) if durations else None

    evaluator_duration_total = round(
        sum(r["external_eval"]["evaluator_duration_sec"] for r in runs), 4
    )
    evaluator_cost_total = round(
        sum(r["external_eval"]["evaluator_cost_usd"] for r in runs), 6
    )

    incomplete_items = [
        {
            "task_id": r["task_id"],
            "trial": r["trial"],
            "cycle_id": r["cycle_id"],
            "missing_roles": r["missing_roles"],
            "roles_missing_valid_tokens": r["roles_missing_valid_tokens"],
            "invalid_measurement_records": r["usage"]["invalid_measurement_records"],
            "accounting_complete": r["usage"]["accounting_complete"],
        }
        for r in runs
        if not r["telemetry_complete"]
    ]
    telemetry_complete = total_runs > 0 and not incomplete_items
    api_cost_complete = total_runs > 0 and all(
        r["usage"]["has_valid_api_cost"] and r["usage"]["invalid_measurement_records"] == 0
        for r in runs
    )

    models_observed: set[str] = set()
    providers_observed: set[str] = set()
    for r in runs:
        if r["model"]:
            models_observed.add(r["model"])
        if r["provider"]:
            providers_observed.add(r["provider"])
        models_observed.update(r["usage"]["models_observed"])
        providers_observed.update(r["usage"]["providers_observed"])

    failure_reasons: dict[str, int] = {}
    for r in runs:
        reason = r["external_eval"]["failure_reason"]
        if reason:
            sanitized_reason = _sanitize_str(reason)
            if sanitized_reason:
                failure_reasons[sanitized_reason] = failure_reasons.get(sanitized_reason, 0) + 1
    failure_reasons = dict(sorted(failure_reasons.items()))

    if not telemetry_complete:
        tokens_per_accepted: float | None = None
        tokens_per_accepted_status = "incomplete_telemetry"
    elif accepted_runs == 0 or total_tokens is None:
        tokens_per_accepted = None
        tokens_per_accepted_status = "no_accepted_runs" if accepted_runs == 0 else "incomplete_telemetry"
    else:
        tokens_per_accepted = round(float(total_tokens) / accepted_runs, 2)
        tokens_per_accepted_status = "ok"

    if not api_cost_complete or not telemetry_complete:
        cost_per_accepted_usd: float | None = None
        cost_per_accepted_status = "incomplete_telemetry"
    elif accepted_runs == 0 or total_api_eq is None:
        cost_per_accepted_usd = None
        cost_per_accepted_status = "no_accepted_runs" if accepted_runs == 0 else "incomplete_telemetry"
    else:
        cost_per_accepted_usd = round(total_api_eq / accepted_runs, 6)
        cost_per_accepted_status = "ok"

    if actual_billed_reported_runs == 0 and actual_billed_partial_runs == 0:
        actual_billed_per_accepted_usd: float | None = None
        actual_billed_status = "unreported"
    elif actual_billed_reported_runs < total_runs or actual_billed_partial_runs > 0:
        actual_billed_per_accepted_usd = None
        actual_billed_status = "partial_coverage"
    elif accepted_runs == 0 or total_actual_billed is None:
        actual_billed_per_accepted_usd = None
        actual_billed_status = "no_accepted_runs"
    else:
        actual_billed_per_accepted_usd = round(total_actual_billed / accepted_runs, 6)
        actual_billed_status = "ok"

    return {
        "config_code": config_code,
        "total_runs": total_runs,
        "accepted_runs": accepted_runs,
        "pass_rate": pass_rate,
        "consistency_distribution": consistency_distribution,
        "total_tokens": total_tokens,
        "tokens_per_accepted": tokens_per_accepted,
        "tokens_per_accepted_status": tokens_per_accepted_status,
        "total_api_equivalent_cost_usd": total_api_eq,
        "cost_per_accepted_usd": cost_per_accepted_usd,
        "cost_per_accepted_status": cost_per_accepted_status,
        "api_cost_complete": api_cost_complete,
        "total_actual_billed_usd": total_actual_billed,
        "actual_billed_reported_runs": actual_billed_reported_runs,
        "actual_billed_coverage": actual_billed_coverage,
        "actual_billed_status": actual_billed_status,
        "actual_billed_per_accepted_usd": actual_billed_per_accepted_usd,
        "total_additional_credits_usd": total_additional_credits,
        "tokens_by_provider_model": dict(sorted(tokens_by_pm.items())),
        "tokens_by_role": dict(sorted(tokens_by_role.items())),
        "workflow_duration_total_sec": duration_total,
        "duration_median_sec": duration_median,
        "duration_p90_sec": duration_p90,
        "evaluator_duration_total_sec": evaluator_duration_total,
        "evaluator_cost_total_usd": evaluator_cost_total,
        "review_false_accept_count": sum(1 for r in runs if r["review_false_accept"]),
        "protected_file_violation_count": sum(
            1 for r in runs if r["external_eval"]["protected_file_violation"]
        ),
        "isolation_violation_count": sum(
            1 for r in runs if r["external_eval"]["isolation_violation"]
        ),
        "human_intervention_count": sum(
            1 for r in runs if r["external_eval"]["human_intervention_required"]
        ),
        "enforced_failure_overrides": sum(
            1 for r in runs if r["enforced_failure_override"]
        ),
        "failure_reasons": failure_reasons,
        "telemetry_complete": telemetry_complete,
        "missing_role_runs": len(incomplete_items),
        "missing_roles_summary": incomplete_items,
        "duplicate_records_skipped": sum(
            r["usage"]["duplicate_records_skipped"] for r in runs
        ),
        "conflicting_duplicate_records": sum(
            r["usage"]["conflicting_duplicate_records"] for r in runs
        ),
        "ambiguous_identity_records": sum(
            r["usage"]["ambiguous_identity_records"] for r in runs
        ),
        "ambiguous_cumulative_records": sum(
            r["usage"]["ambiguous_cumulative_records"] for r in runs
        ),
        "invalid_measurement_records": sum(
            r["usage"]["invalid_measurement_records"] for r in runs
        ),
        "models_observed": sorted(models_observed),
        "providers_observed": sorted(providers_observed),
    }


def _evaluate_period_experiments(raw_periods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(raw_periods, list):
        raise ValueError("period_experiments must be a list")
    results: list[dict[str, Any]] = []
    for idx, p in enumerate(raw_periods):
        if not isinstance(p, dict):
            raise ValueError(f"period_experiments[{idx}] must be an object")
        base_acc = max(0, _safe_int(p.get("baseline_accepted")))
        cand_acc = max(0, _safe_int(p.get("candidate_accepted")))
        dur_h = max(0.0, _safe_float(p.get("duration_hours"), 0.0))
        if base_acc > 0:
            prod_ratio: float | None = round(cand_acc / base_acc, 4)
            prod_status = "ok"
        else:
            prod_ratio = None
            prod_status = "undefined_ratio"
        results.append(
            {
                "period_id": _raw_id(p.get("period_id")),
                "baseline_config": _raw_id(p.get("baseline_config")),
                "candidate_config": _raw_id(p.get("candidate_config")),
                "baseline_accepted": base_acc,
                "candidate_accepted": cand_acc,
                "duration_hours": dur_h,
                "baseline_accepted_per_hour": round(base_acc / dur_h, 4) if dur_h > 0 else None,
                "candidate_accepted_per_hour": round(cand_acc / dur_h, 4) if dur_h > 0 else None,
                "productivity_abs_diff": cand_acc - base_acc,
                "productivity_ratio": prod_ratio,
                "productivity_ratio_status": prod_status,
            }
        )
    return results


def analyze_benchmark_bundle(
    bundle: dict[str, Any],
    baseline: str = "B",
    candidate: str = "C",
    n_resamples: int = 10000,
    seed: int = 42,
    min_quality_delta_pp: float = -3.0,
    max_cost_ratio: float = 0.90,
    min_families: int = DEFAULT_MIN_BOOTSTRAP_FAMILIES,
) -> dict[str, Any]:
    """Analyze a paired benchmark bundle and produce a sanitized comparison report."""
    if not isinstance(bundle, dict):
        raise ValueError("bundle must be a JSON object")
    raw_runs = bundle.get("runs")
    if not isinstance(raw_runs, list):
        raise ValueError("bundle.runs must be a list")

    baseline = _validate_config_code(baseline, "baseline config")
    candidate = _validate_config_code(candidate, "candidate config")
    if baseline == candidate:
        raise ValueError(
            f"baseline and candidate must be distinct config codes, both are {baseline!r}"
        )
    if not _is_strict_int(n_resamples) or n_resamples < 1:
        raise ValueError("n_resamples must be a positive integer")
    if not _is_strict_int(seed):
        raise ValueError("seed must be an integer")
    if not _is_finite_number(min_quality_delta_pp):
        raise ValueError("min_quality_delta_pp must be a finite number")
    if not _is_finite_number(max_cost_ratio) or float(max_cost_ratio) <= 0.0:
        raise ValueError("max_cost_ratio must be a finite positive number")
    if not _is_strict_int(min_families) or min_families < 1:
        raise ValueError("min_families must be a positive integer")

    raw_meta = bundle.get("metadata")
    if raw_meta is None:
        raw_meta = {}
    elif not isinstance(raw_meta, dict):
        raise ValueError("bundle.metadata must be an object")

    raw_snapshots = bundle.get("quota_snapshots")
    if raw_snapshots is None:
        raw_snapshots = []
    elif not isinstance(raw_snapshots, list):
        raise ValueError("bundle.quota_snapshots must be a list")

    raw_periods = bundle.get("period_experiments")
    if raw_periods is None:
        raw_periods = []
    elif not isinstance(raw_periods, list):
        raise ValueError("bundle.period_experiments must be a list")

    processed_runs: list[dict[str, Any]] = []
    runs_by_config: dict[str, list[dict[str, Any]]] = {}
    seen_observations: set[tuple[str, str, int, str]] = set()

    for idx, raw in enumerate(raw_runs):
        if not isinstance(raw, dict):
            raise ValueError(f"bundle.runs[{idx}] must be an object")
        cfg = _validate_config_code(raw.get("config_code"), f"bundle.runs[{idx}].config_code")

        raw_tid = raw.get("task_id")
        if not isinstance(raw_tid, str) or not raw_tid.strip():
            raise ValueError(f"bundle.runs[{idx}] must have a non-empty string task_id")
        task_id = raw_tid.strip()

        raw_fam = raw.get("problem_family")
        if raw_fam is None:
            problem_family = task_id
        elif isinstance(raw_fam, str):
            problem_family = raw_fam.strip() or task_id
        else:
            raise ValueError(f"bundle.runs[{idx}].problem_family must be a string")

        raw_trial = raw.get("trial", 1)
        if not _is_strict_int(raw_trial) or raw_trial < 1:
            raise ValueError(f"bundle.runs[{idx}].trial must be a positive integer, got {raw_trial!r}")
        trial = raw_trial

        obs_key = (problem_family, task_id, trial, cfg)
        if obs_key in seen_observations:
            raise ValueError(
                f"Duplicate observation for (problem_family, task_id, trial, config_code)={obs_key}"
            )
        seen_observations.add(obs_key)

        cycle_id = _raw_id(raw.get("cycle_id"))
        model = _raw_id(raw.get("model"))
        provider = _raw_id(raw.get("provider"))
        autonomous = _strict_bool_field(raw, "autonomous", True, f"bundle.runs[{idx}].autonomous")
        internal_accepted = raw.get("internal_accepted")

        # P0-03: Required-role minimums can only be extended by run-level required_roles.
        config_min_roles = {"orchestrator", "builder"} if cfg in TRIAD_CONFIG_CODES else {"agent"}
        raw_req_roles = raw.get("required_roles")
        if raw_req_roles is not None:
            if not isinstance(raw_req_roles, list) or not all(
                isinstance(r, str) for r in raw_req_roles
            ):
                raise ValueError(f"bundle.runs[{idx}].required_roles must be a list of strings")
            extra_roles = {r.strip().lower() for r in raw_req_roles if r.strip()}
        else:
            extra_roles = set()
        required_roles = sorted(config_min_roles | extra_roles)

        raw_usage = raw.get("usage_records")
        if raw_usage is None:
            raw_usage = []
        usage = deduplicate_and_account_usage(raw_usage)

        observed_set = set(usage["roles_observed"])
        valid_tok_roles = set(usage["roles_with_valid_tokens"])
        missing_roles = [r for r in required_roles if r not in observed_set]
        roles_missing_valid_tokens = [
            r for r in required_roles if r in observed_set and r not in valid_tok_roles
        ]
        telemetry_complete = (
            len(missing_roles) == 0
            and len(roles_missing_valid_tokens) == 0
            and usage["has_valid_tokens"] is True
            and usage["invalid_measurement_records"] == 0
            and usage["accounting_complete"] is True
        )

        # P0-08: Strict typed validation of external_eval.
        ext_raw = raw.get("external_eval")
        if not isinstance(ext_raw, dict):
            raise ValueError(f"bundle.runs[{idx}].external_eval is required and must be an object")
        if "passed" not in ext_raw:
            raise ValueError(f"bundle.runs[{idx}].external_eval.passed is required")
        passed_val = ext_raw["passed"]
        if type(passed_val) is bool:
            raw_passed = 1 if passed_val else 0
        elif type(passed_val) is int and passed_val in (0, 1):
            raw_passed = passed_val
        else:
            raise ValueError(
                f"bundle.runs[{idx}].external_eval.passed must be bool or int 0/1, got {passed_val!r}"
            )

        protected_violation = _strict_bool_field(
            ext_raw,
            "protected_file_violation",
            False,
            f"bundle.runs[{idx}].external_eval.protected_file_violation",
        )
        isolation_violation = _strict_bool_field(
            ext_raw,
            "isolation_violation",
            False,
            f"bundle.runs[{idx}].external_eval.isolation_violation",
        )
        human_intervention = _strict_bool_field(
            ext_raw,
            "human_intervention_required",
            False,
            f"bundle.runs[{idx}].external_eval.human_intervention_required",
        )
        eval_duration_sec = _parse_strict_nonneg_float(
            ext_raw,
            "evaluator_duration_sec",
            0.0,
            f"bundle.runs[{idx}].external_eval.evaluator_duration_sec",
        )
        eval_cost_usd = _parse_strict_nonneg_float(
            ext_raw,
            "evaluator_cost_usd",
            0.0,
            f"bundle.runs[{idx}].external_eval.evaluator_cost_usd",
        )

        override_reasons: list[str] = []
        if protected_violation:
            override_reasons.append("protected_file_violation")
        if isolation_violation:
            override_reasons.append("isolation_violation")
        if autonomous and human_intervention:
            override_reasons.append("human_intervention_required")

        effective_passed = 0 if override_reasons else raw_passed
        enforced_override = raw_passed == 1 and effective_passed == 0

        failure_reason = _raw_id(ext_raw.get("failure_reason"))
        if enforced_override:
            forced_note = "forced_fail:" + ",".join(override_reasons)
            failure_reason = (
                f"{failure_reason} ({forced_note})" if failure_reason else forced_note
            )

        ext_eval = {
            "raw_passed": raw_passed,
            "passed": effective_passed,
            "failure_reason": failure_reason,
            "protected_file_violation": protected_violation,
            "isolation_violation": isolation_violation,
            "human_intervention_required": human_intervention,
            "evaluator_duration_sec": eval_duration_sec,
            "evaluator_cost_usd": eval_cost_usd,
        }

        run_entry = {
            "task_id": task_id,
            "problem_family": problem_family,
            "config_code": cfg,
            "trial": trial,
            "cycle_id": cycle_id,
            "model": model,
            "provider": provider,
            "autonomous": autonomous,
            "internal_accepted": internal_accepted if isinstance(internal_accepted, bool) else None,
            "required_roles": required_roles,
            "missing_roles": missing_roles,
            "roles_missing_valid_tokens": roles_missing_valid_tokens,
            "telemetry_complete": telemetry_complete,
            "usage": usage,
            "external_eval": ext_eval,
            "effective_passed": effective_passed,
            "enforced_failure_override": enforced_override,
            "review_false_accept": (internal_accepted is True and effective_passed == 0),
        }
        processed_runs.append(run_entry)
        runs_by_config.setdefault(cfg, []).append(run_entry)

    config_summaries: dict[str, dict[str, Any]] = {
        cfg: _summarize_config(cfg, runs_by_config[cfg])
        for cfg in sorted(runs_by_config.keys())
    }
    if baseline not in config_summaries:
        config_summaries[baseline] = _summarize_config(baseline, [])
    if candidate not in config_summaries:
        config_summaries[candidate] = _summarize_config(candidate, [])

    base_summary = config_summaries[baseline]
    cand_summary = config_summaries[candidate]

    # P0-06 & P1-03: Quota per accepted run over distinct covered accepted cycles.
    runs_by_cfg_and_cycle: dict[str, dict[str, dict[str, Any]]] = {}
    for r in processed_runs:
        if r["cycle_id"]:
            runs_by_cfg_and_cycle.setdefault(r["config_code"], {})[r["cycle_id"]] = r

    quota_report = evaluate_quota_snapshots(raw_snapshots)
    quota_per_accepted_buckets: list[dict[str, Any]] = []
    quota_per_accepted: dict[str, dict[str, Any]] = {}
    used_qpa_keys: set[str] = set()

    for bucket in quota_report["buckets"]:
        cfg = bucket["config_code"]
        cfg_cycle_map = runs_by_cfg_and_cycle.get(cfg, {})
        total_delta = bucket["total_delta_pct"]
        measured_cids = set(bucket["measured_cycle_ids"])
        missing_cids_snaps = bucket["measured_snapshots_missing_cycle_ids"]
        unmapped_cids = sorted(cid for cid in measured_cids if cid not in cfg_cycle_map)
        covered_cycle_count = len(measured_cids)
        covered_accepted_runs = sum(
            1
            for cid in measured_cids
            if cid in cfg_cycle_map and cfg_cycle_map[cid]["effective_passed"] == 1
        )

        if total_delta is None:
            qpa: float | None = None
            qpa_status = "unmeasured"
        elif missing_cids_snaps > 0 or unmapped_cids:
            qpa = None
            qpa_status = "unmeasured_coverage"
        elif covered_accepted_runs == 0:
            qpa = None
            qpa_status = "no_covered_accepted_runs"
        else:
            qpa = round(total_delta / covered_accepted_runs, 4)
            qpa_status = "measured"

        bucket["covered_cycle_count"] = covered_cycle_count
        bucket["covered_accepted_runs"] = covered_accepted_runs
        bucket["unmapped_cycle_ids"] = unmapped_cids
        bucket["delta_pct_per_accepted"] = qpa
        bucket["per_accepted_status"] = qpa_status

        qpa_entry = {
            "config_code": cfg,
            "provider": bucket["provider"],
            "quota_group": bucket["quota_group"],
            "window_kind": bucket["window_kind"],
            "total_delta_pct": total_delta,
            "covered_cycle_count": covered_cycle_count,
            "covered_accepted_runs": covered_accepted_runs,
            "unmapped_cycle_ids": unmapped_cids,
            "delta_pct_per_accepted": qpa,
            "per_accepted_status": qpa_status,
            "status": qpa_status,
            "rounding_caveat_count": bucket["rounding_caveat_count"],
        }
        quota_per_accepted_buckets.append(qpa_entry)

        base_key = (
            f"{_sanitize_str(cfg)}|{_sanitize_str(bucket['provider'])}|"
            f"{_sanitize_str(bucket['quota_group'])}|{_sanitize_str(bucket['window_kind'])}"
        )
        legacy_key = base_key
        suffix_idx = 2
        while legacy_key in used_qpa_keys:
            legacy_key = f"{base_key}#{suffix_idx}"
            suffix_idx += 1
        used_qpa_keys.add(legacy_key)
        quota_per_accepted[legacy_key] = qpa_entry

    # P0-05: Strict paired (problem_family, task_id, trial) matching.
    base_by_pair: dict[tuple[str, str, int], dict[str, Any]] = {}
    cand_by_pair: dict[tuple[str, str, int], dict[str, Any]] = {}
    for r in processed_runs:
        pkey = (r["problem_family"], r["task_id"], r["trial"])
        if r["config_code"] == baseline:
            base_by_pair[pkey] = r
        elif r["config_code"] == candidate:
            cand_by_pair[pkey] = r

    matched_keys = sorted(set(base_by_pair.keys()) & set(cand_by_pair.keys()))
    unmatched_baseline_runs = len(set(base_by_pair.keys()) - set(cand_by_pair.keys()))
    unmatched_candidate_runs = len(set(cand_by_pair.keys()) - set(base_by_pair.keys()))
    matched_trials_count = len(matched_keys)
    pairing_complete = (
        unmatched_baseline_runs == 0
        and unmatched_candidate_runs == 0
        and matched_trials_count > 0
    )

    matched_base_runs = [base_by_pair[k] for k in matched_keys]
    matched_cand_runs = [cand_by_pair[k] for k in matched_keys]

    task_map: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}
    for pkey in matched_keys:
        fam, tid, _ = pkey
        entry = task_map.setdefault((fam, tid), {baseline: [], candidate: []})
        entry[baseline].append(base_by_pair[pkey])
        entry[candidate].append(cand_by_pair[pkey])

    family_bucket: dict[str, list[dict[str, Any]]] = {}
    for (fam, tid), pair in sorted(task_map.items()):
        b_runs = pair[baseline]
        c_runs = pair[candidate]
        b_acc = sum(r["effective_passed"] for r in b_runs)
        c_acc = sum(r["effective_passed"] for r in c_runs)
        b_cost = sum(
            float(r["usage"]["api_equivalent_cost_usd"])
            for r in b_runs
            if r["usage"]["api_equivalent_cost_usd"] is not None
        )
        c_cost = sum(
            float(r["usage"]["api_equivalent_cost_usd"])
            for r in c_runs
            if r["usage"]["api_equivalent_cost_usd"] is not None
        )
        family_bucket.setdefault(fam, []).append(
            {
                "task_id": tid,
                "baseline_pass_rate": b_acc / len(b_runs),
                "candidate_pass_rate": c_acc / len(c_runs),
                "baseline_cost": b_cost,
                "candidate_cost": c_cost,
                "baseline_accepted": b_acc,
                "candidate_accepted": c_acc,
            }
        )

    family_pairs = [
        {"problem_family": fam, "tasks": tasks}
        for fam, tasks in sorted(family_bucket.items())
    ]

    bootstrap = paired_bootstrap_ci(
        family_pairs,
        n_resamples=n_resamples,
        seed=seed,
        min_quality_delta_pp=min_quality_delta_pp,
        max_cost_ratio=max_cost_ratio,
        min_families=min_families,
    )

    base_models = set(base_summary["models_observed"])
    cand_models = set(cand_summary["models_observed"])
    same_model_comparison = bool(base_models) and (base_models == cand_models)

    telemetry_ok = (
        base_summary["telemetry_complete"]
        and cand_summary["telemetry_complete"]
        and base_summary["api_cost_complete"]
        and cand_summary["api_cost_complete"]
    )

    matched_b_acc = sum(r["effective_passed"] for r in matched_base_runs)
    matched_c_acc = sum(r["effective_passed"] for r in matched_cand_runs)
    matched_b_tok_vals = [
        r["usage"]["total_tokens"]
        for r in matched_base_runs
        if r["usage"]["total_tokens"] is not None
    ]
    matched_c_tok_vals = [
        r["usage"]["total_tokens"]
        for r in matched_cand_runs
        if r["usage"]["total_tokens"] is not None
    ]
    matched_base_tpa = (
        (sum(matched_b_tok_vals) / matched_b_acc)
        if (matched_b_acc > 0 and len(matched_b_tok_vals) == len(matched_base_runs))
        else None
    )
    matched_cand_tpa = (
        (sum(matched_c_tok_vals) / matched_c_acc)
        if (matched_c_acc > 0 and len(matched_c_tok_vals) == len(matched_cand_runs))
        else None
    )

    if not telemetry_ok:
        token_savings_pct: float | None = None
        token_savings_reason = "incomplete_telemetry"
    elif not pairing_complete:
        token_savings_pct = None
        token_savings_reason = "incomplete_pairing"
    elif not same_model_comparison:
        token_savings_pct = None
        token_savings_reason = "cross_model_comparison_not_directly_comparable"
    elif matched_base_tpa is None or matched_cand_tpa is None or matched_base_tpa <= 0:
        token_savings_pct = None
        token_savings_reason = "no_accepted_runs"
    else:
        token_savings_pct = round((1.0 - (matched_cand_tpa / matched_base_tpa)) * 100.0, 2)
        token_savings_reason = "ok"

    # P0-07: Strict hold precedence applied to BOTH overall_status and bootstrap.verdict.
    study_kind = _raw_id(raw_meta.get("study_kind") or "main").lower()
    hold_status: str | None = None
    if not telemetry_ok:
        hold_status = "incomplete_telemetry"
    elif not pairing_complete:
        hold_status = "incomplete_pairing"
    elif study_kind == "pilot":
        hold_status = "pilot_descriptive_only"

    if hold_status is not None:
        overall_status = hold_status
        bootstrap["held_reason"] = hold_status
        bootstrap["verdict"] = hold_status
    else:
        overall_status = bootstrap["verdict"]

    period_experiments = _evaluate_period_experiments(raw_periods)

    caveats: list[str] = [
        "External evaluator cost and duration are tracked separately from workflow cost and duration.",
        "Subscription quota percentages are never converted from tokens/USD and never summed across providers or window kinds.",
    ]
    if hold_status == "incomplete_telemetry":
        caveats.append(
            "Telemetry is incomplete for baseline or candidate (missing required roles, missing valid "
            "token/cost measurements, invalid counters, conflicting duplicates, or ungrouped cumulative "
            "streams); cost and token savings promotion claims are held."
        )
    if hold_status == "incomplete_pairing":
        caveats.append(
            f"Pairing is incomplete (matched_trials={matched_trials_count}, "
            f"unmatched_baseline={unmatched_baseline_runs}, unmatched_candidate={unmatched_candidate_runs}); "
            "comparative token savings and promotion claims are held."
        )
    if study_kind == "pilot":
        caveats.append(
            "Pilot study only (study_kind=pilot): results are descriptive and must not declare a winner."
        )
    if not same_model_comparison:
        caveats.append(
            "Baseline and candidate observed different model sets; raw token_savings_pct is suppressed."
        )
    if bootstrap.get("verdict") == "insufficient_families" or (
        0 < bootstrap["n_families"] < bootstrap["min_families"]
    ):
        caveats.append(
            f"Only {bootstrap['n_families']} independent problem family(ies) observed "
            f"(minimum required for promotion: {bootstrap['min_families']})."
        )
    if any(g["rounding_caveat_count"] > 0 for g in quota_report["buckets"]):
        caveats.append(
            "One or more measured quota snapshots reported 0% delta with positive display resolution; "
            "unchanged display does not prove zero consumption."
        )
    if any(b["per_accepted_status"] == "unmeasured_coverage" for b in quota_per_accepted_buckets):
        caveats.append(
            "One or more measured quota buckets lack complete cycle_ids coverage; "
            "delta_pct_per_accepted is suppressed as unmeasured_coverage."
        )
    if any(s["actual_billed_status"] == "partial_coverage" for s in config_summaries.values()):
        caveats.append(
            "One or more configs reported partial actual_billed_usd invoice coverage; "
            "actual_billed_per_accepted_usd is suppressed."
        )
    total_ambig = sum(s["ambiguous_identity_records"] for s in config_summaries.values())
    if total_ambig > 0:
        caveats.append(
            f"{total_ambig} per-request usage record(s) lacked unambiguous deduplication IDs "
            "and were counted without deduplication."
        )
    total_overrides = sum(s["enforced_failure_overrides"] for s in config_summaries.values())
    if total_overrides > 0:
        caveats.append(
            f"{total_overrides} run(s) had raw passed=1 overridden to 0 due to protected-file, "
            "isolation, or autonomous human-intervention violations."
        )

    report = {
        "schema_version": BENCHMARK_SCHEMA_VERSION,
        "overall_status": overall_status,
        "metadata": raw_meta,
        "cost_accounting_disclaimer": _eval_report.COST_ACCOUNTING_DISCLAIMER,
        "config_summaries": config_summaries,
        "quota": quota_report,
        "quota_per_accepted": quota_per_accepted,
        "quota_per_accepted_buckets": quota_per_accepted_buckets,
        "paired_comparison": {
            "baseline": baseline,
            "candidate": candidate,
            "same_model_comparison": same_model_comparison,
            "matched_trials_count": matched_trials_count,
            "unmatched_baseline_runs": unmatched_baseline_runs,
            "unmatched_candidate_runs": unmatched_candidate_runs,
            "pairing_complete": pairing_complete,
            "token_savings_pct": token_savings_pct,
            "token_savings_reason": token_savings_reason,
            "n_paired_families": len(family_pairs),
            "n_paired_tasks": sum(len(f["tasks"]) for f in family_pairs),
            "bootstrap": bootstrap,
            "overall_status": overall_status,
        },
        "period_experiments": period_experiments,
        "caveats": caveats,
    }
    return _sanitize_value(report)


def _fmt_num(val: Any, suffix: str = "", default: str = "n/a") -> str:
    if val is None:
        return default
    return f"{val}{suffix}"


def render_benchmark_markdown(report: dict[str, Any]) -> str:
    """Render an analyzed benchmark report dict as a clean sanitized Markdown document."""
    safe = _sanitize_value(report)
    meta = safe.get("metadata") or {}
    comp = safe.get("paired_comparison") or {}
    boot = comp.get("bootstrap") or {}
    configs = safe.get("config_summaries") or {}
    quota_buckets = (safe.get("quota") or {}).get("buckets")
    if quota_buckets is None:
        quota_groups = (safe.get("quota") or {}).get("groups") or {}
        quota_buckets = [quota_groups[k] for k in sorted(quota_groups.keys())]
    periods = safe.get("period_experiments") or []
    caveats = safe.get("caveats") or []

    lines: list[str] = [
        "# TRIAD Paired Benchmark Report",
        "",
        "## Metadata & Accounting Disclaimer",
        "",
        f"- **Schema Version:** {safe.get('schema_version', BENCHMARK_SCHEMA_VERSION)}",
        f"- **Protocol Version:** {meta.get('protocol_version', 'unspecified')}",
        f"- **Date (UTC):** {meta.get('date_utc', 'unspecified')}",
        f"- **Study Kind:** {meta.get('study_kind', 'unspecified')}",
        f"- **Overall Status:** `{safe.get('overall_status', comp.get('overall_status', 'unknown'))}`",
    ]
    if meta.get("notes"):
        lines.append(f"- **Notes:** {_sanitize_str(meta['notes'])}")
    lines.extend(
        [
            "",
            f"> **Cost Accounting:** {safe.get('cost_accounting_disclaimer', _eval_report.COST_ACCOUNTING_DISCLAIMER)}",
            "",
            "## Config Summary",
            "",
            "| Config | Accepted / Total | Pass Rate | Tokens / Accepted | API-Eq USD / Accepted | Actual Billed / Accepted | Median / P90 Dur (s) | Eval Dur (s) / USD | False Accepts | Telemetry Complete |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )

    for cfg_code in sorted(configs.keys()):
        s = configs[cfg_code]
        tpa_str = (
            _fmt_num(s["tokens_per_accepted"])
            if s["tokens_per_accepted"] is not None
            else f"n/a ({s.get('tokens_per_accepted_status', 'unknown')})"
        )
        cpa_str = (
            f"${s['cost_per_accepted_usd']:.6f}"
            if s["cost_per_accepted_usd"] is not None
            else f"n/a ({s.get('cost_per_accepted_status', 'unknown')})"
        )
        bpa_str = (
            f"${s['actual_billed_per_accepted_usd']:.6f}"
            if s["actual_billed_per_accepted_usd"] is not None
            else s.get("actual_billed_status", "unreported")
        )
        dur_str = f"{_fmt_num(s['duration_median_sec'])} / {_fmt_num(s['duration_p90_sec'])}"
        eval_str = f"{s['evaluator_duration_total_sec']:.2f}s / ${s['evaluator_cost_total_usd']:.4f}"
        lines.append(
            f"| `{cfg_code}` | {s['accepted_runs']}/{s['total_runs']} | "
            f"{_fmt_num(s['pass_rate'])} | {tpa_str} | {cpa_str} | {bpa_str} | "
            f"{dur_str} | {eval_str} | {s['review_false_accept_count']} | "
            f"{'yes' if s['telemetry_complete'] else 'NO (' + str(s['missing_role_runs']) + ' incomplete)'} |"
        )

    lines.extend(["", "## Consistency Distribution", ""])
    for cfg_code in sorted(configs.keys()):
        dist = configs[cfg_code].get("consistency_distribution") or {}
        dist_str = ", ".join(f"`{k}`: {v}" for k, v in dist.items()) or "none"
        lines.append(f"- **`{cfg_code}`:** {dist_str}")

    if any(configs[c].get("failure_reasons") for c in configs):
        lines.extend(["", "## Failure Reasons", ""])
        for cfg_code in sorted(configs.keys()):
            freasons = configs[cfg_code].get("failure_reasons") or {}
            for reason, count in sorted(freasons.items()):
                lines.append(f"- **`{cfg_code}`:** {reason} ({count})")

    lines.extend(
        [
            "",
            "## Per-Provider Subscription Quota (Strictly Unsummed)",
            "",
        ]
    )
    if quota_buckets:
        lines.extend(
            [
                "| Config | Provider | Quota Group | Window | Measured / Total | Total Delta (%) | Covered Cycles (Accepted) | Delta % / Covered Accepted | Rounding Caveats | Unmeasured Reasons |",
                "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for g in quota_buckets:
            delta_str = _fmt_num(g.get("total_delta_pct"), "%")
            covered_str = f"{g.get('covered_cycle_count', 0)} ({g.get('covered_accepted_runs', 0)})"
            dpa_str = (
                f"{g['delta_pct_per_accepted']}%"
                if g.get("delta_pct_per_accepted") is not None
                else f"n/a ({g.get('per_accepted_status', 'unmeasured')})"
            )
            reasons_str = (
                ", ".join(f"{k}:{v}" for k, v in sorted((g.get("unmeasured_reasons") or {}).items()))
                or "none"
            )
            lines.append(
                f"| `{g['config_code']}` | {g['provider']} | {g['quota_group']} | "
                f"`{g['window_kind']}` | {g['measured_count']}/{g['snapshot_count']} | "
                f"{delta_str} | {covered_str} | {dpa_str} | {g['rounding_caveat_count']} | {reasons_str} |"
            )
    else:
        lines.append("_No subscription quota snapshots provided._")

    q_diff = boot.get("quality_diff_pp") or {}
    c_ratio = boot.get("cost_ratio") or {}
    ts_str = (
        f"{comp.get('token_savings_pct')}%"
        if comp.get("token_savings_pct") is not None
        else f"n/a ({comp.get('token_savings_reason')})"
    )
    lines.extend(
        [
            "",
            "## Paired Comparison & 95% Bootstrap CI",
            "",
            f"- **Baseline vs Candidate:** `{comp.get('baseline')}` vs `{comp.get('candidate')}`",
            f"- **Same-Model Comparison:** {'yes' if comp.get('same_model_comparison') else 'no'}",
            f"- **Pairing Complete:** {'yes' if comp.get('pairing_complete') else 'no'} "
            f"(matched={comp.get('matched_trials_count', 0)}, "
            f"unmatched_baseline={comp.get('unmatched_baseline_runs', 0)}, "
            f"unmatched_candidate={comp.get('unmatched_candidate_runs', 0)})",
            f"- **Token Savings (per accepted):** {ts_str}",
            f"- **Paired Families / Tasks:** {comp.get('n_paired_families', 0)} / {comp.get('n_paired_tasks', 0)} "
            f"(min families={boot.get('min_families', DEFAULT_MIN_BOOTSTRAP_FAMILIES)})",
            f"- **Bootstrap Resamples / Seed:** {boot.get('n_resamples', 0)} / {boot.get('seed', 0)}",
            f"- **Quality Diff (pp):** point={_fmt_num(q_diff.get('point'))}, "
            f"95% CI=[{_fmt_num(q_diff.get('ci_low'))}, {_fmt_num(q_diff.get('ci_high'))}] "
            f"(gate > {boot.get('min_quality_delta_pp')} pp -> {boot.get('quality_gate_passed')})",
            f"- **API-Eq Cost Ratio (cand/base):** point={_fmt_num(c_ratio.get('point'))}, "
            f"95% CI=[{_fmt_num(c_ratio.get('ci_low'))}, {_fmt_num(c_ratio.get('ci_high'))}] "
            f"(gate < {boot.get('max_cost_ratio')} -> {boot.get('cost_gate_passed')}, "
            f"undefined_frac={boot.get('undefined_cost_ratio_fraction')})",
            f"- **Bootstrap Verdict:** `{boot.get('verdict', 'unknown')}`",
        ]
    )
    if boot.get("held_reason"):
        lines.append(f"- **Held Reason:** `{boot['held_reason']}`")

    if periods:
        lines.extend(
            [
                "",
                "## Period Productivity",
                "",
                "| Period | Baseline -> Candidate | Accepted (B -> C) | Duration (h) | Abs Diff | Ratio |",
                "| --- | --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for p in periods:
            ratio_str = (
                _fmt_num(p["productivity_ratio"])
                if p["productivity_ratio"] is not None
                else f"n/a ({p['productivity_ratio_status']})"
            )
            lines.append(
                f"| `{p['period_id']}` | `{p['baseline_config']}` -> `{p['candidate_config']}` | "
                f"{p['baseline_accepted']} -> {p['candidate_accepted']} | {p['duration_hours']} | "
                f"{p['productivity_abs_diff']:+d} | {ratio_str} |"
            )

    lines.extend(["", "## Caveats & Holds", ""])
    for c in caveats:
        lines.append(f"- {c}")

    return "\n".join(lines) + "\n"
