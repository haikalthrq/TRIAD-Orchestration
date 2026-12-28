---
name: triad-orchestrator
description: "Orchestrate an autonomous Builder CLI and isolated Independent Reviewer CLI across claude, codex, agy, and omp engines with anti-bias 2-pass review, adaptive low/medium/high/xhigh effort, 1-turn contact sheets, and zero-bloat CLI flags."
---

# TRIAD-Orchestrator Skill

Use this skill when acting as the **Orchestrator** (inside Antigravity, Claude Code, Codex, OMP, or any host agent) coordinating a separate **Builder CLI** and **Independent Reviewer CLI** (`--engine claude | codex | agy | omp`) on any repository.

> **CLI invocation from any repository:** Install once with `python core/install_global.py` (verify with `triad doctor`), then invoke `triad init`, `triad builder`, `triad reviewer`, `triad diff-guard`, `triad contact-sheet`, and `triad ledger` directly from any repo; otherwise run `python "$TRIAD_HOME/core/orchestrator.py"` (or `python core/orchestrator.py` inside the TRIAD repo itself).

## Workflow (Follow Strictly)

0. **Adaptive Repo Bootstrap & Profile Resolution (Zero-Token, Any Stack):**
   - Profile resolution is automatic when `--profile` is omitted: `$TRIAD_PROFILE` → unique repo-local `.runtime/triad*.profile.json` → repo `.triad/profile.json` → `~/.config/triad/default.profile.json` → core defaults (walking up to the Git root when invoked from nested subdirectories).
   - Run `triad init --repo <repo>` (or `--stdout` / `--profile auto` for read-only discovery; detects multi-stack repos and zero-build vanilla `web-static` dashboards too) whenever a repo needs stack-specific verifier/guard discovery.
   - Inspect `workflow.visual_pass_applicable` and `verifier.command` from the active/discovered profile: skip browser/screenshot Pass 1 when the repo has no visual/UI surface (or when UI files were untouched), and run Pass 2 technical verification only.
1. **Backup & Read-Only Discovery (Factual Context Index — Orchestrator):**
   - Create a local checkpoint/backup if modifying binary or non-Git artifacts.
   - Run **1 fast read-only discovery query** to collect raw paths, symbols, counts, or configs for the **Factual Context Index** (saves Builder exploration turns across any stack without dictating *HOW*).
   - Keep the Orchestrator strictly non-mutating on project deliverables: route even deterministic, zero-taste mechanical edits (renaming, deleting duplicates/unused items, moving/reparenting files, single-constant bumps) through **Builder** with **mandatory `effort = low` regardless of model/engine** (auto-enforced under `--tier auto`).
2. **Write a Lean ~1-Page Builder Brief (Rule 1 — Orchestrator):**
   - Limit each session to `<= 2–3` focused targets (~20–50 turns).
   - Include only: target repo/artifact, safety invariants, verbatim user goals + canonical references (on visual-parity tasks, pack canonical references into **1 compact `<=1280px` Reference Board** and have Builder inspect it first), unfiltered prior defects, and the read-only Factual Context Index. Never dictate micro-recipes.
   - Instruct Builder to perform at most **1× quick sanity check before save** suited to the stack (compile/typecheck/smoke check, or <=1 final capture per changed view) and leave full verification/audits to Orchestrator + Reviewer.
   - If a task mixes mechanical/cosmetic (`low`) and heavy engineering (`medium`) work, split it into 2 short sessions.
3. **Run Builder via `triad builder --tier auto` (`--engine claude | codex | agy | omp`):**
   - Defaults to `claude` (`--strict-mcp-config`, `--no-chrome`, `--disable-slash-commands`, `--disallowedTools`; pass `--disable-user-hooks` or set `builder.disable_user_hooks: true` if user hooks in `~/.claude/settings.json` conflict with stripped MCPs).
   - Also supports `codex` (`-s workspace-write`), `agy` (`--mode accept-edits --sandbox`, native or Windows→WSL via `agy_wsl_distro` / `TRIAD_AGY_WSL_DISTRO`), and `omp` (`-p --mode json --no-tools --tools read,edit,write,bash,grep,glob --no-extensions --no-skills --no-rules --no-context-files --no-lsp --no-session`).
   - Supports adaptive `--effort` (`low`/`medium`/`high`/`xhigh`), mandatory `effort = low` for zero-taste mechanical edits across any model/engine, cross-engine-safe `models_by_tier` routing, and named Executor sub-modes (`--mode playtest`) with no artificial USD hard cap.
   - Maintain strict single-writer exclusivity: never mutate the target workspace/tool from the Orchestrator while Builder owns execution.
4. **Capture Neutral Evidence & 1-Turn Contact Sheet (Visual Tasks Only):**
   - Run `triad contact-sheet --inputs ... --out-dir ... --max-width 1280` (use `1024` for narrow micro-fixes; add `--pair <ref> <candidate>` on visual-parity tasks to generate a side-by-side `compare_pair.jpg`).
   - Inspect `contact_sheet.jpg` in **1 single read turn** rather than reading N individual images sequentially.
5. **Run Isolated 2-Pass Independent Review via `triad reviewer --tier auto` (`--engine codex | claude | agy | omp`):**
   - Defaults to `codex` (`--ignore-user-config`, `-s read-only --ephemeral`, Windows `unelevated` sandbox, adaptive **`high` ↔ `xhigh`** effort range); also supports `claude` (`--safe-mode --permission-mode plan --permission-prompts none`), `agy` (`--mode plan --sandbox --settings <deny-json>`, auto-translating Windows image paths when using WSL bridge), and `omp` (`-p --mode json --no-tools --tools read,grep,glob[,bash] --no-extensions --no-skills --no-rules --no-context-files --no-session`). Pass `--no-ephemeral` only when local session-based telemetry tools need persisted Reviewer session files.
   - **Pass 1 (`--pass visual`, if visual):** Max 4–8 neutral-labeled captures, zero builder self-reports or technical checklists. On visual-parity tasks, reserve `1–2` of those slots for the Reference Board and/or `--pair` comparison so candidate shots never crowd out ground truth. (`codex` uses `-i`; `claude`, `agy`, and `omp` inspect explicit neutral paths via their read tool.)
   - **Pass 2 (`--pass binary`):** Zero images; Reviewer inspects & runs `triad diff-guard` (plus any repo-owned domain verifier) and adds targeted checks only for changed zones. On Windows `-s read-only`, if `diff_guard.py --run-verifier` emits a `sandbox_env_hint`, re-run `triad diff-guard --run-verifier` on the host (or pass `--verifier-tempdir`) while keeping Reviewer read-only.
6. **Unfiltered Relay, Session Hygiene & Anti-Loop Cap (Rules 3 & 5):**
   - Present raw Reviewer verdicts and `--ledger` cost/token stats directly to the user without softening.
   - Escalate effort (`--escalated-from low|medium|high`) only when a lower tier hits a verified blocker. Cap visual ping-pong at 1–2 passes and let the user decide subjective polish.
   - Keep the Orchestrator thread concise: compact (`/compact`) or open a fresh session with a handoff every 1–2 cycles so cumulative cache-read tokens stay low (`< 150k–200k`/turn).
