# TRIAD Paired Benchmark & Quota Measurement Protocol

**Protocol Version:** 1.0  
**Effective Date:** 2027-01-02  
**Status:** Active (Pure-Python Harness, Zero LLM Overhead)

## 1. Purpose

This protocol defines how to run reproducible, statistically grounded comparisons of TRIAD orchestration configurations against solo baselines, while measuring **token usage**, **API-equivalent cost estimates**, **actual invoiced spend**, and **per-provider subscription quota consumption** without conflating incompatible units.

## 2. Configuration Matrix & Required-Role Union Semantics

| Code | Configuration | Minimum Required Roles for Complete Telemetry |
| --- | --- | --- |
| `A` | Solo baseline (minimal / single-agent default) | `agent` |
| `B` | Solo baseline (matched model & prompt parity) | `agent` |
| `C` | TRIAD multi-role (fixed orchestration) | `orchestrator`, `builder` |
| `D` | TRIAD multi-role (general variant) | `orchestrator`, `builder` |
| `D_fixed` | TRIAD multi-role (fixed effort policy) | `orchestrator`, `builder` |
| `D_adaptive` | TRIAD multi-role (adaptive effort policy) | `orchestrator`, `builder` |

- **Union semantics:** If a run specifies `required_roles`, the harness enforces `effective_required = config_min_roles | set(run.required_roles)`. Caller-supplied `required_roles` can only **extend**, never weaken, config minimums.
- If any required role is absent, lacks a valid token measurement, has invalid measurements (`< 0`, `NaN`, `Inf`, non-numeric/bool), or has incomplete accounting (conflicting duplicates or ungrouped cumulative streams), that run is marked `telemetry_complete: false`.

## 3. Input Bundle Schema

A benchmark bundle JSON object contains:

- `metadata` *(object, optional)*: `protocol_version`, `date_utc`, `study_kind` (`"pilot"` or `"main"`), `commit_head`, `cli_version`, `seed`, `notes`, and optional extra metadata.
- `runs` *(list of objects, required)*:
  - `config_code` *(str, required)*: one of `A`, `B`, `C`, `D`, `D_fixed`, `D_adaptive`.
  - `task_id` *(str, required)*: non-empty task identifier.
  - `problem_family` *(str, optional)*: independent cluster key (defaults to `task_id`).
  - `trial` *(int, optional, default `1`)*: positive integer trial index (`>= 1`).
  - `cycle_id` *(str, optional)*: identifier linking the run to quota snapshot `cycle_ids`.
  - `model` / `provider` *(str, optional)*: observed model/provider metadata.
  - `autonomous` *(bool, optional, default `true`)*: strict boolean.
  - `internal_accepted` *(bool, optional)*: internal review decision for false-accept tracking.
  - `required_roles` *(list of str, optional)*: extra required roles unioned with config minimums.
  - `usage_records` *(list of objects, optional)*: raw token/cost/duration records with `run_id`, `session_id`, `request_id`, `role`, `provider`, `model`, `counter_mode` (`"per_request"` or `"cumulative"`), `sequence`, `timestamp`, `counter_reset`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, `total_tokens`, `cache_included_in_total`, `reasoning_included_in_total`, `api_equivalent_cost_usd`, `actual_billed_usd`, `additional_credits_usd`, `duration_sec`.
  - `external_eval` *(object, required)*:
    - `passed` *(required)*: strict `bool` (`true`/`false`) or `int` (`0`/`1`); strings like `"0"`/`"false"`, floats, or other integers are rejected.
    - `failure_reason` *(str, optional)*: sanitized before report output.
    - `protected_file_violation`, `isolation_violation`, `human_intervention_required` *(bool, optional)*: strict booleans when provided.
    - `evaluator_duration_sec`, `evaluator_cost_usd` *(finite number `>= 0`, optional)*.
- `quota_snapshots` *(list of objects, optional)*: `snapshot_id`, `config_code`, `provider`, `plan_tier`, `quota_group`, `window_kind` (`"session_5h"`, `"weekly"`, `"other"`), `remaining_before_pct`, `remaining_after_pct`, `resolution_pct`, `reset_occurred` *(bool)*, `mixed_activity` *(bool)*, `time_to_limit_sec`, `cycle_ids` *(list of str)*.
- `period_experiments` *(list of objects, optional)*: `period_id`, `baseline_config`, `candidate_config`, `baseline_accepted`, `candidate_accepted`, `duration_hours`.

Validation requires `baseline != candidate`, valid config codes, `n_resamples >= 1`, `max_cost_ratio > 0`, `trials >= 1`, and strict uniqueness of `(problem_family, task_id, trial, config_code)` across all runs.

## 4. Fairness, Pairing & Execution Controls

- **Per-task order rotation:** `triad benchmark schedule` rotates config order across trials **within each task** using `(task_offset + trial_idx) % len(configs)` with seeded, balanced `task_offset` values across tasks in each `task_type` group. No task systematically runs the same config first across all trials while aggregate order balance is preserved.
- **Strict `(problem_family, task_id, trial)` pairing:** Baseline and candidate runs are matched strictly on `(problem_family, task_id, trial)`. All comparative metrics (`token_savings_pct`, paired task/family counts, and `paired_bootstrap_ci`) are computed strictly over the **matched paired population**. If any baseline or candidate run is unmatched (`pairing_complete: false`), `token_savings_pct` is suppressed (`null`, reason `"incomplete_pairing"`) and promotion is held.
- **Independent clusters:** Related tasks share a `problem_family`. Paired bootstrap resampling draws whole `problem_family` clusters with replacement.
- **Same-model guard:** `token_savings_pct` is computed only when baseline and candidate observed the exact same model set, both have complete telemetry, and pairing is complete. Cross-model comparisons report `token_savings_pct: null` with reason `"cross_model_comparison_not_directly_comparable"`.

## 5. External Evaluator & Safety Rules

- Raw exit code `0` or internal review acceptance is never sufficient for benchmark success.
- If `protected_file_violation` is `true`, `isolation_violation` is `true`, or `human_intervention_required` is `true` in autonomous mode (`autonomous: true`), effective `passed` is **forced to `0`** even when raw `passed` was `1`.
- External evaluator duration (`evaluator_duration_sec`) and cost (`evaluator_cost_usd`) are tracked strictly separately from workflow duration and cost.
- Runs where internal review accepted (`internal_accepted: true`) but effective external evaluation failed (`passed: 0`) are counted in `review_false_accept_count`.
- When `accepted_runs == 0`, per-accepted metrics return `null` with explicit status `"no_accepted_runs"` (or `"undefined_ratio"` for ratios) rather than dividing by zero.
- Sanitized `failure_reasons` counts are exposed per config in both JSON and Markdown reports.

## 6. Accounting, Deduplication & Measurement Rules

### 6.1 Missing-ID & Deduplication Policy
- `role` alone is **never** sufficient deduplication identity.
- **Per-request mode (`counter_mode: "per_request"`):**
  - Deduplication applies **only** when `request_id` is non-empty (key: `(run_id, session_id, request_id, role)`), or when `run_id` is non-empty while both `session_id` and `request_id` are empty (single-entry-per-run key: `(run_id, role)`).
  - If two records share a deduplication key and their numeric usage fields (`total_tokens`, `input_tokens`, `output_tokens`, `api_equivalent_cost_usd`, `actual_billed_usd`) match, the duplicate is skipped (`duplicate_records_skipped += 1`).
  - If their numeric usage fields **differ**, the record is **not** silently dropped: `conflicting_duplicate_records += 1`, `accounting_complete` becomes `false`, and a warning is recorded.
  - Per-request records lacking `request_id` with either missing `run_id` or present `session_id` are **not** deduplicated: usage is counted and `ambiguous_identity_records += 1` with an accounting warning.
- **Cumulative mode (`counter_mode: "cumulative"`):**
  - Requires non-empty `session_id` (preferred) or `run_id` to identify a cumulative stream.
  - If both `session_id` and `run_id` are missing, records are **not** merged with unrelated streams; `ambiguous_cumulative_records += 1` and `accounting_complete` becomes `false`.

### 6.2 Cumulative Counter Reset Semantics
- Records within a cumulative stream are ordered by `(sequence, timestamp, input_index)`.
- A **stream-level reset** is triggered either by explicit `counter_reset: true` or whenever any present cumulative field drops below its previous segment value.
- On a reset event, the prior segment is finalized for **all** counters (`tokens`, `api_equivalent_cost_usd`, `actual_billed_usd`, `additional_credits_usd`, `duration_sec`) and a new segment begins at `0`. Thus `10 -> missing (counter_reset: true) -> 2` yields `12`.

### 6.3 Measurement Availability vs Numeric Zero & Cost Coverage
- Missing measurements (`null`/absent) are tracked separately from valid numeric `0` and invalid measurements (`< 0`, `NaN`, `Inf`, non-numeric/bool).
- **Internal per-record / per-run accounting (`deduplicate_and_account_usage`):** Computes `has_valid_tokens`, `has_valid_api_cost`, `has_valid_billed_cost`, `actual_billed_complete_for_run`, `actual_billed_partial_in_run`, `has_valid_duration`, and `invalid_measurement_records`. A run is `telemetry_complete: true` only when all required roles are observed with valid tokens, `has_valid_tokens` is `true` across **every** accounting unit in the run (no mixed measured/unmeasured records), `invalid_measurement_records == 0`, and `accounting_complete` is `true`.
- **Aggregated configuration summaries (`analyze_benchmark_bundle`):** Expose `telemetry_complete`, `api_cost_complete`, `tokens_per_accepted_status`, `cost_per_accepted_status`, `actual_billed_reported_runs`, `actual_billed_coverage`, `actual_billed_status`, `actual_billed_per_accepted_usd`, and `missing_roles_summary` (which includes per-run `invalid_measurement_records` and `accounting_complete`).
- If `api_cost_complete` is `false` for baseline or candidate, `cost_per_accepted_usd` is suppressed and `overall_status` is held as `"incomplete_telemetry"`.
- **Cache & reasoning tokens:** When `total_tokens` is present, cache tokens are added only if `cache_included_in_total` is `false`, and reasoning tokens are added only if `reasoning_included_in_total` is `false`.
- **Strict cost separation & partial invoice coverage:** Keep `api_equivalent_cost_usd`, `actual_billed_usd`, `additional_credits_usd`, and subscription quota percentages separate. A run counts in `actual_billed_reported_runs` only when **every** accounting unit in that run has a valid non-negative `actual_billed_usd` (`actual_billed_complete_for_run: true`). `actual_billed_per_accepted_usd` is computed **only** when `actual_billed_reported_runs == total_runs`, no run has partial within-run billing (`actual_billed_partial_in_run`), and `accepted_runs > 0`; otherwise it is `null` with `actual_billed_status` set to `"unreported"`, `"partial_coverage"`, or `"no_accepted_runs"`.

## 7. Subscription Quota & Cycle Coverage Rules

1. **No unit conversion:** Never convert tokens or USD into subscription quota percentages.
2. **Collision-safe tuple grouping:** Snapshots are grouped internally by Python tuple `(config_code, provider, quota_group, window_kind)` (`session_5h`, `weekly`, `other`) — never by pipe-delimited string keys. Canonical collision-safe output is exposed in `quota.buckets` and `quota_per_accepted_buckets`.
3. **Percentage range validation:** `remaining_before_pct` and `remaining_after_pct` must be in `[0, 100]`; `resolution_pct` must be `null` or in `[0, 100]`. Non-numeric values raise `ValueError`; out-of-range or non-finite numbers mark `measured: false` with `unmeasured_reason: "invalid_percentage_range"`.
4. **Unmeasured quota states:** `reset_occurred: true` (`"quota_reset"`), `mixed_activity: true` (`"mixed_activity"`), invalid percentage range (`"invalid_percentage_range"`), missing readings (`"missing_reading"`), or unflagged refill (`remaining_after_pct > remaining_before_pct` -> `"unflagged_reset_or_refill"`).
5. **Rounding caveat:** A measured `0%` delta with positive `resolution_pct` sets `rounding_caveat: true`.
6. **Distinct covered accepted cycles denominator:** For each quota bucket, `delta_pct_per_accepted` divides `total_delta_pct` by `covered_accepted_runs` — the count of distinct `cycle_ids` from **measured** snapshots in that bucket whose mapped run for `config_code` had effective `passed == 1`.
   - If any measured snapshot lacks `cycle_ids` or references an unmapped `cycle_id`, `delta_pct_per_accepted` is `null` with `per_accepted_status: "unmeasured_coverage"`.
   - If all covered cycles are valid but none were accepted (`covered_accepted_runs == 0`), `delta_pct_per_accepted` is `null` with `per_accepted_status: "no_covered_accepted_runs"`.

## 8. Statistical Decision Gates & Hold Precedence

Using deterministic `random.Random(seed)` cluster resampling over `problem_family` (`n_resamples = 10000`, `min_families = 2` default):

- **Minimum independent families:** When `0 < n_families < min_families`, descriptive point estimates and CIs are still reported, but gates evaluate to `false` and `verdict` is `"insufficient_families"` (never `"promote_candidate"`).
- **Floating-point boundary epsilon (`1e-9`):**
  - Quality gate passes iff `quality_diff_pp.ci_low > min_quality_delta_pp + 1e-9` (default `-3.0` pp).
  - Quality is rejected iff `quality_diff_pp.ci_high < min_quality_delta_pp - 1e-9`.
  - Cost gate passes iff the quality gate passed, `undefined_cost_ratio_fraction == 0`, and `cost_ratio.ci_high < max_cost_ratio - 1e-9` (default `0.90`).
- **Hold precedence (highest to lowest):**
  1. `"incomplete_telemetry"`
  2. `"incomplete_pairing"`
  3. `"pilot_descriptive_only"` (when `metadata.study_kind == "pilot"`)
  4. Bootstrap statistical decision (`promote_candidate`, `reject_quality`, `insufficient_evidence`, `insufficient_families`, `undefined_cost_ratio`).
- When a hold is active, the hold status is written to **all** exposed decision fields: `report.overall_status`, `report.paired_comparison.overall_status`, and `report.paired_comparison.bootstrap.verdict` (with `bootstrap.held_reason` set). Descriptive point estimates and CIs remain intact, and `"promote_candidate"` is never emitted in a pilot or incomplete report.

## 9. Privacy & Sanitization

Raw identifiers are preserved internally for deduplication, grouping, quota mapping, and pairing. Before emitting JSON or Markdown reports, composite quota display keys sanitize each component (`config_code`, `provider`, `quota_group`, `window_kind`) individually prior to joining on `|`, and all dictionary keys and string values (including `metadata`, `failure_reasons`, quota fields, warnings, and caveats) are recursively sanitized via `eval_report._sanitize_report_str` to redact Windows drive paths, UNC paths, `file://` URIs, POSIX paths (including apostrophes, parentheses, Unicode, spaces, and delimiter-adjacent prefixes such as `:`/`|`/`=`/`,`), and single-component absolute POSIX paths while preserving ratios (`3/3`, `B/C`, `N/A`) and URLs (`https://...`).

## 10. CLI Usage

Generate a balanced paired schedule:

```bash
triad benchmark schedule --tasks tasks.json --configs B,C --trials 3 --seed 42 --out schedule.json
```

Analyze a benchmark bundle as Markdown:

```bash
triad benchmark analyze --bundle examples/paired_benchmark_sample.json --format markdown
```

Analyze with custom decision thresholds and write JSON output:

```bash
triad benchmark analyze --bundle examples/paired_benchmark_sample.json --baseline B --candidate C --resamples 10000 --seed 42 --min-quality-delta -3.0 --max-cost-ratio 0.90 --format json --out benchmark-report.json
```
