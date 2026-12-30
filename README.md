# TRIAD-Orchestration

[![CI](https://github.com/haikalthrq/TRIAD-Orchestration/actions/workflows/ci.yml/badge.svg)](https://github.com/haikalthrq/TRIAD-Orchestration/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Zero Core Dependencies](https://img.shields.io/badge/core%20deps-stdlib%20only-brightgreen)
![Engines](https://img.shields.io/badge/engines-claude%20%7C%20codex%20%7C%20agy%20%7C%20omp-purple)

A **model-agnostic, engine-swappable, anti-bias Tri-Agent orchestration framework** for running an **Orchestrator + Autonomous Builder CLI + Isolated Independent Reviewer CLI** (plus an optional read-only **Investigator** helper, `triad investigator`, for deeper discovery/triage) across software, 3D, and multi-file engineering repositories.

Built from real multi-day production runs (`5,535` logged turns across 3 CLI engines) where unchecked 250-turn sessions, leaked MCP tool schemas, Stop hooks, and bloated `350k+`-token orchestrator threads inflated usage 3–10× while biased prompts muted reviewer critique.

> **Headline Verified Results (Real Production Telemetry, Zero Synthetic Benchmarks):**
> **`-92%`** Builder API-equivalent cost · **`-78%` / `-73%`** Reviewer Pass 1 & Pass 2 tokens · **`2.5×`** Orchestrator daily quota offload vs solo · **`86.5%`** of Orchestrator spend traced to `>200k` context threads → fixed by Rule 5 Session Hygiene

---

## Architecture

```mermaid
flowchart LR
    O["Orchestrator\n(Antigravity, Claude Code, Codex, or OMP)\n• Scopes short sessions (<200k ctx)\n• Factual Context Index & ~1p briefs\n• Read-only discovery & backups\n• 1-turn Contact Sheet & raw relay"]
    B["Builder CLI\n(--engine claude | codex | agy | omp)\n• Strict single-writer (incl. mechanical=low)\n• Strict MCP/tool isolation\n• Bounded 1x sanity check before save"]
    R1["Reviewer Pass 1\n(--engine codex | claude | agy | omp)\n• Pure Visual / UX Diff\n• Read-only / 0 MCPs / 0 hooks"]
    R2["Reviewer Pass 2\n(--engine codex | claude | agy | omp)\n• Read-only Technical Audit\n• Transparent repo verifier\n• Delta or full scope"]

    O -->|"Lean 1-page brief + facts"| B
    B -->|"Saved artifacts"| O
    O -->|"Neutral captures (<=8)"| R1
    O -->|"Repo + diff_guard/verifier"| R2
    R1 -->|"Raw unfiltered verdict"| O
    R2 -->|"Raw unfiltered verdict"| O
```

---

## Verified Production Telemetry & Economics

All figures below come directly from real local CLI logs and 7-day plan-equivalent usage telemetry (`5,535` turns across 3 CLI engines on an 84 MB 3D/codebase repository — same model families, zero reduction in deliverable quality, `$0.00` direct API billed under flat subscription plans).

### 1. Before vs. After TRIAD (Single-Cycle Isolation & Tool Trimming)

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/triad_savings_dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/triad_savings_light.svg">
    <img alt="Before vs. After TRIAD Optimization" src="docs/assets/triad_savings_dark.svg" width="100%">
  </picture>
</p>

| Role | Before TRIAD Optimization | With TRIAD Optimization | Measured Delta |
| :--- | :--- | :--- | :--- |
| **Builder (Claude CLI)** | `$15.45–$20.95` single pass (`$60–$79` window; `228–281` turns, `116` slash cmds + `84` skills loaded per turn) | **`$1.29`** single pass (`$4.56` window; `34` turns, `0` slash cmds, `0` skills, `45` unused MCP tools stripped) | **`-92%` cost** |
| **Reviewer Pass 1 (Visual)** | `40,530` tokens (`3m 09s`, `4` Stop hooks, `4` MCP calls) | **`8,815` tokens** (`25.7s`, `0` Stop hooks, `0` MCP calls via `--ignore-user-config`) | **`-78%` tokens / `-86%` time** |
| **Reviewer Pass 2 (Technical)** | `108,691` tokens (`14m 02s`, rewrote binary parser from scratch every `--ephemeral` run) | **`29,281` tokens** (`8m 10s`, transparent repo verifier + delta checks, `0` hooks/MCPs) | **`-73%` tokens / `-42%` time** |
| **Orchestrator Cycle Load** | `39–45` turns, `2.45 MB` raw captures (`9–10` sequential image reads) | **`25` turns**, **`336 KB` (`-86%`)** resized JPEGs + **1 labeled contact sheet (`1` read turn)** | **`-36%` to `-44%` turns / `-89%` image reads** |

> **Measurement Scope & Methodology Notes:** To keep economic claims transparent for external reviewers, separate three distinct layers: **(1) Token reduction** (`-78%` / `-73%` reviewer tokens), **(2) API-equivalent cost estimate** (`$15.45–$20.95` → `$1.29`, arithmetically `91.65%–93.84%`), and **(3) Direct API billing (`$0.00` actual spend under flat subscription plans)**. Because before/after cycles reflect real repository work rather than synthetic micro-benchmarks, turn counts, stripped MCP tools/skills/hooks, and task complexity differ across runs—treat these figures as scoped operational observations from one 84 MB repo, not universal guarantees. Use `python core/orchestrator.py ledger` to collect comparable JSONL telemetry on your own workspace.

### 2. 7-Day Multi-Agent Telemetry Insights (`5,535` Real Turns)

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/context_depth_cliff_dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/context_depth_cliff_light.svg">
    <img alt="The 86.5% Context-Depth Cliff" src="docs/assets/context_depth_cliff_dark.svg" width="100%">
  </picture>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/quota_and_economics_dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/quota_and_economics_light.svg">
    <img alt="Subscription Quota Offload and Asymmetric Engine Economics" src="docs/assets/quota_and_economics_dark.svg" width="100%">
  </picture>
</p>

| Finding | Real Production Measurement | Architectural Takeaway in TRIAD |
| :--- | :--- | :--- |
| **Subscription Quota Offload (Solo vs. TRIAD)** | Running the Orchestrator solo burned **`438` turns / `144.8M` tokens in 1 day**. Offloading execution to Builder + Reviewer dropped Orchestrator load to **`194` turns / `57.9M` tokens/day** avg while Builder absorbed **`2,422` turns (`436.8M` tokens)** on a separate quota pool. | Splits 5-hour burst & weekly subscription limits across **3 independent quota pools** (`2.3×` fewer turns / `2.5×` fewer tokens on Orchestrator). |
| **The `86.5%` Context-Depth Cliff** | Across `2,717` Orchestrator turns (`821.5M` tokens), **`86.5%` of total spend** occurred above `200k` tokens/turn (`3.2×` higher cost/turn at `350k–500k` vs `<100k`). Just **`6.5%` of turns** (`176` cache-miss turns with `>=50k` uncached input) accounted for **`33.2%` of total spend**. | **Honesty note:** cutting turns `-44%` inside a bloated `352k`-token thread leaves raw Orchestrator USD nearly flat (`$2.70 → $2.78`). Pair TRIAD with **Rule 5 Session Hygiene** (`/compact` or fresh handoff `<150k–200k` tokens/turn) to capture the full `~45%+` Orchestrator savings. |
| **Asymmetric Reviewer Leverage (`medium` ↔ `high` + Hard Pass Cap)** | Effective Reviewer unit cost (`~$0.30 / 1M` tokens) measured **`~11×` cheaper per token** than flagship Builder (`~$3.36 / 1M` tokens), while 5-hour subscription buckets still cap repeated `high`/`xhigh` marathon loops. | Once `--ignore-user-config` removes `73%–78%` bloat, Codex Reviewer defaults to subscription-safe **`medium` ↔ `high`** (`effort_ranges.codex`), auto-clamps follow-up passes to `--scope delta`, and mechanically enforces `--max-passes 2` + `--max-reviewer-tokens 250000` (`--allow-extra-pass` requires explicit user approval). |

---

## Key Capabilities

- **Zero-Token Adaptive Repo Bootstrap (`core/auto_profile.py` & `triad init`):** Point `python core/orchestrator.py init --repo /path/to/any-project` (or pass `--profile auto`) at any repository — even stacks without a dedicated adapter or multi-stack monorepos (Python, Rust, Go, Node/TS, Flutter/Dart, Unity/.NET, PHP, JVM, or custom). Inspects real files on disk to synthesize `.triad/profile.json` with verified `verifier.command`s, stack-specific forbidden globs & watched hashes, `visual_pass_applicable`, and tailored effort signals — never guessing scripts that do not exist.
- **Full Multi-Engine Role-Swapping (`--engine claude | codex | agy | omp`):** Run **any** host agent (Antigravity, Claude Code, Codex, or Oh-My-Pi) as Orchestrator and freely assign `claude`, `codex`, `agy` (Antigravity CLI, native or Windows→WSL bridge), or `omp` (Oh-My-Pi CLI) as Builder **or** Reviewer — with mechanically enforced isolation across all 8 `(role, engine)` pairs, engine-aware default model resolution, optional `--disable-user-hooks` for Claude Builder, and `--no-ephemeral` when you want local session-based trackers to record Reviewer/Codex/OMP sessions.
- **Optional Read-Only Investigator Role (`triad investigator`):** Keeps the core 3-role execution/review architecture (*Orchestrator + Builder + Reviewer*) intact while giving the Orchestrator a dedicated read-only helper whenever discovery, log/binary triage, or root-cause tracing exceeds ~2 quick lookups — keeping Orchestrator context lean and token usage low. Supports `claude`, `codex`, `agy`, and `omp` (native or WSL via `--codex-wsl-distro` / `--agy-wsl-distro`), adaptive effort (`low..max`, previewable via `triad classify --role investigator`), optional profile `"investigator"` config + `--use-fallback` (legacy profiles omitting `"investigator"` remain backward compatible), `--guidance-mode directed` / `investigator.guidance_mode: "directed"` (anti-loop read-only guard + `300s` default timeout vs `600s` autonomous, recommended for fast/budget models like Helium & Luna), `--no-shell` (disallows `Bash` on Claude & denies `command(*)` on AGY; otherwise AGY read-only settings grant `permissions.allow: ["command(*)"]`), and opt-in `--omp-allow-investigator-bash`. Writes `<out_dir>/<run_name>_full.md` plus a per-run archive under `<out_dir>/runs/<run_name>_<run_id>/` (`--out-dir` must not equal or contain `workdir`), enforces a strict post-run workspace mutation guard including gitignored sensitive files such as `.env` (`rc = 2`, `error_kind = "investigator_workspace_mutation"`), and writes non-blocking ledger telemetry (`record_type = "investigator_run"`, never consuming Reviewer pass caps or token budgets).
- **Codex WSL Bridge & Disjoint Parallel Builders:** On Windows, route Codex through `codex_wsl_distro` / `--codex-wsl-distro`; timed-out WSL runs clean up only processes tagged with their `TRIAD_RUN_ID`. `triad parallel-builders --manifest` runs concurrent workers with disjoint file ownership, one parent workspace lock, and a post-run scope audit.
- **Model-Agnostic CLI Wrappers (`core/orchestrator.py` & `core/invoke_agents.ps1`):** Works with any Claude Code, Codex, Antigravity, or Oh-My-Pi provider/model (`--model`), enforcing isolation flags mechanically instead of relying on prose reminders.
- **Deterministic Adaptive Effort (`--tier auto`, `low | medium | high | xhigh | max`), Directed Anti-Loop Builder Mode, Hybrid Tier & Per-Pass Reviewer Routing (`models_by_tier`, `reviewer.passes`), & Mechanical Reviewer Budget Guards:** Zero-token local classifier chooses effort from bilingual English/Indonesian brief signals (with no artificial USD hard cap that could interrupt Builder saves mid-session) while stripping file/instance paths and prohibition/negation clauses (e.g., *"Do NOT modify auth/schema"*, *"Jangan ubah migrasi"*) so Hard Boundaries never cause false escalations, and defaulting ambiguous unrecognized non-trivial briefs safely to `medium`. Supports per-role/per-engine `effort_range` / `effort_ranges` up to `max` (e.g., `["high", "max"]` mapping `low → high`, `medium → xhigh`, `high → max`, while Codex Reviewer defaults to subscription-safe **`medium` ↔ `high`**), opt-in `builder.guidance_mode: "directed"` (`--guidance-mode directed`) that prepends an anti-loop scope/retry guard and tightens default Builder timeout to `900s` for models needing explicit blueprints, cross-engine-safe `models_by_tier` routing supporting both model strings and `{"model", "effort"}` effort-remapped objects (e.g. Sonnet `low–high` + Opus `low–medium`), per-pass `reviewer.passes.<visual|binary>` overrides with declarative `fallback` (`--use-fallback`), automatic `--scope delta` clamping on follow-up reviews, mechanical `--max-passes 2` / `--max-reviewer-tokens 250000` caps (`--allow-extra-pass` opt-in), `content_filter` + `quota_exceeded` log detection, per-stage graceful `--timeout` (`1800s`/`900s`, `rc = 124`), persistent `--state-file` checkpoints (`triad status`), and named Executor sub-modes via `builder.modes`.
- **Physical Reviewer Isolation & Runtime Safety Guards:** Passes `--ignore-user-config` + `-s read-only --ephemeral` (Codex), `--safe-mode --permission-mode plan --permission-prompts none` (Claude), `--mode plan --sandbox --settings <deny-json>` (Antigravity CLI), or `--no-tools --tools read,grep,glob --no-extensions --no-skills --no-rules --no-context-files --no-session` (Oh-My-Pi CLI; Pass 2 `bash` is disabled by default because OMP lacks an OS-level read-only sandbox and requires explicit `--omp-allow-reviewer-bash` opt-in) so **zero user MCP servers, zero plugins, and zero Stop hooks** load during read-only reviews. Enforces an atomic runtime workspace lock (outside the Git tree), unique `run_id` + artifact-identity binding, stale-verdict prevention, post-run Reviewer workspace mutation checks, and normalized nonzero exit codes across all 4 engines.
- **1-Turn Visual Contact Sheets (`core/make_contact_sheet.py`):** Resizes captures to `1024–1280px` JPEG for Reviewer Pass 1 and composes one labeled grid image for the Orchestrator.
- **Universal Pass 2 Verifier (`core/diff_guard.py`):** Transparent read-only check using NUL-delimited Git parsing (covering spaces, quotes, Unicode, and both source & target paths on renames/copies), post-verifier mutation re-checks, explicit check states (`passed | failed | skipped | unconfigured | incomplete`), informational `watch_hashes` vs strict `required_hashes`, and optional project verifier commands.
- **Cross-Cycle Telemetry & Read-Only Workflow Evaluation (`core/eval_report.py`, `triad cycle`, `triad eval`, `triad ledger`):** Links Builder attempts, retries, escalations, and Pass 1/Pass 2 Reviewer runs under a shared `--cycle-id` (scoping reviewer pass/token caps per cycle in multi-cycle ledgers), records explicit verified verdicts (`triad cycle record`) separating `succeeded`, `incomplete`, `failed`, and `blocked` (`quota`, `tool`, `content_filter`, `budget`, `lock`, `timeout`) outcomes, and renders local read-only JSON/Markdown reports stratified by `(project_type, task_type, complexity, harness)`. Strictly separates `api_equivalent_cost_usd` from `actual_billed_usd` and per-provider/window subscription quota deltas, enforces `--min-samples` uncertainty gating (`insufficient_data` vs `preliminary` / `directional`), strips local file paths/prompts, and never auto-mutates `profile.json`.
- **Global Cross-Platform CLI & Installer (`core/install_global.py` & `triad doctor`):** Install physical (non-symlink) copies of `skills/triad-orchestrator/` across Antigravity, Claude Code, Codex, and `.agents/skills`, generate a `triad` / `triad.cmd` CLI shim on `PATH`, and initialize `~/.config/triad/default.profile.json` without overwriting existing user profiles. Omitting `--profile` automatically resolves `$TRIAD_PROFILE` → repo `.runtime/triad*.profile.json` → repo `.triad/profile.json` → `~/.config/triad/default.profile.json` → core defaults, and `triad diff-guard` / `triad contact-sheet` / `triad doctor` work from any repository.
- **Portable Agent Skill (`skills/triad-orchestrator/SKILL.md`):** Drop directly into Antigravity, Claude Code, Codex, or Cursor workspaces.

---

## Quickstart

### Prerequisites
- Python 3.10+ (standard library for core; `pip install pillow` for `make_contact_sheet.py`)
- Optional CLIs for live agent execution: [Claude Code CLI](https://docs.anthropic.com) (`claude`), [Codex CLI](https://github.com/openai/codex) (`codex`), Antigravity CLI (`agy`, authenticated and on `PATH` for `--engine agy`), and/or Oh-My-Pi CLI (`omp`, on `PATH` or `TRIAD_OMP_EXE` for `--engine omp`; Windows `antigravity-cli/*` models require `nc` on `PATH`)

### 0. Install globally once (use `triad` across all repositories)
```bash
# Preview first (no writes), then apply physical skill copies + `triad` CLI shim + default profile
python core/install_global.py --dry-run
python core/install_global.py

# Verify installed skills, CLI shims, available engines, and active profile resolution
triad doctor
# Check a WSL Codex toolchain and include it in strict diagnostics
triad doctor --wsl Debian --strict
```
Pass `--with-rules` if you also want the installer to append a concise `# TRIAD orchestration` section to your global agent instruction files (idempotent, preserves line endings). Once installed, run `triad init`, `triad builder`, `triad reviewer`, `triad diff-guard`, `triad contact-sheet`, and `triad ledger` from any repo without repeating absolute paths.

### 1. Auto-bootstrap ANY repository (`$0` tokens, no adapter required)
```bash
# Generates <repo>/.triad/profile.json from real files on disk (or pass --stdout to preview)
triad init --repo /path/to/any-project
```
For independent multi-file tasks, provide a JSON manifest with non-overlapping `owned_files` to `triad parallel-builders --manifest workers.json --out-dir .triad-runs/parallel --workdir .`; use `--dry-run` to inspect plans first.
Once `.runtime/triad*.profile.json` or `.triad/profile.json` exists, `builder`, `reviewer`, `classify`, and `diff-guard` auto-load it automatically, falling back to `~/.config/triad/default.profile.json` when absent (or pass `--profile auto` for in-memory on-the-fly discovery without writing any file).

### 2. Classify a brief's adaptive effort (`$0`, local)
```bash
python core/orchestrator.py classify \
  --prompt templates/builder_brief.md \
  --profile examples/generic-code-repo/profile.json
```

### 3. Dry-run Builder & Reviewer commands (any model)
```bash
# Builder (default: Claude CLI — swap with --engine codex or --engine agy)
python core/orchestrator.py builder \
  --prompt templates/builder_brief.md \
  --out-dir .triad-runs/demo \
  --profile examples/generic-code-repo/profile.json \
  --engine claude \
  --model claude-opus-5-6 \
  --tier auto --dry-run

# Reviewer Pass 2 (default: Codex CLI — swap with --engine claude or --engine agy)
python core/orchestrator.py reviewer \
  --prompt templates/reviewer_pass2_technical.md \
  --out-dir .triad-runs/demo \
  --pass binary \
  --profile examples/generic-code-repo/profile.json \
  --engine codex \
  --model gpt-6.3-astra \
  --tier auto --dry-run

# Example: Claude Code as Orchestrator calling Antigravity (agy) as Builder & Claude as read-only Reviewer
python core/orchestrator.py builder \
  --prompt templates/builder_brief.md \
  --out-dir .triad-runs/demo \
  --profile auto --engine agy --tier auto --dry-run
python core/orchestrator.py reviewer \
  --prompt templates/reviewer_pass1_visual.md \
  --out-dir .triad-runs/demo \
  --pass visual --images view_01.jpg \
  --profile auto --engine claude --tier auto --dry-run
```

### 4. Run universal Pass 2 Git/protected-path/hash verification
```bash
python core/diff_guard.py \
  --repo /path/to/your/repo \
  --profile examples/generic-code-repo/profile.json \
  --run-verifier
```

### 5. Build resized neutral views + 1-turn Orchestrator contact sheet
```bash
python core/make_contact_sheet.py \
  --inputs raw_1.png=view_01.jpg raw_2.png=view_02.jpg \
  --out-dir .triad-runs/demo/neutral_views \
  --max-width 1280 --cols 4
```

### 6. Run the test suite
```bash
python -m unittest discover -s tests -v
```

---

## Repository Layout

| Path | Status | Purpose |
| :--- | :--- | :--- |
| `core/` | Tested | Cross-platform Python engine, zero-token `auto_profile.py` (`init`), cross-cycle telemetry evaluator (`eval_report.py`), global installer (`install_global.py`), contact-sheet tool, `diff_guard.py`, Windows PS1 shim |
| `docs/` | Canonical | `PROTOCOL.md` (5 rules), `ADAPTER-GUIDE.md`, and Light/Dark telemetry SVGs under `docs/assets/` |
| `scripts/` | Tested | Deterministic stdlib `generate_charts.py` reproducing all `docs/assets/*.svg` charts |
| `templates/` | Ready | Declarative profile schema + Rule 1/Rule 2 brief & review templates |
| `adapters/roblox-studio/` | **Production-verified** | Generic Roblox Studio single-writer MCP profile, 45 disallowed tools, Lune hook pattern |
| `adapters/web-frontend/` | **Workflow-verified** | React/TypeScript/Vite profile, isolated multi-viewport visual QA workflow, and read-only `verifier.py` |
| `examples/generic-code-repo/` | **CI/test-verified** | Minimal generic code repository profile validated by `tests/test_triad.py` |
| `skills/triad-orchestrator/` | Ready | Portable drop-in `SKILL.md` for AI coding harnesses |
| `tests/` | Automated | End-to-end unit & integration suite covering every core component |

> **Honesty policy on adapters:** This repo intentionally ships **only** adapters that have been genuinely verified in real workflows (`adapters/roblox-studio/`, `adapters/web-frontend/`) or exercised by automated tests (`examples/generic-code-repo/`). Domain adapters such as `backend-api` or `mobile-native` are welcomed via PRs backed by real usage evidence — see [`docs/ADAPTER-GUIDE.md`](docs/ADAPTER-GUIDE.md).

---

## License

[MIT](LICENSE)
