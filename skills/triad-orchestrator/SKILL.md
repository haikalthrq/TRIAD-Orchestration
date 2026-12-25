---
name: triad-orchestrator
description: "Orchestrate an autonomous Builder CLI (Claude Code, any model) and an isolated Independent Reviewer CLI (Codex CLI, any model) with anti-bias 2-pass review, adaptive low/medium/high effort, 1-turn contact sheets, and zero-bloat CLI flags."
---

# TRIAD-Orchestrator Skill

Use this skill when acting as the **Orchestrator** coordinating a separate **Builder CLI** and **Independent Reviewer CLI** on any repository.

## Workflow (Follow Strictly)

0. **Adaptive Repo Bootstrap (Zero-Token, Any Stack):**
   - If the target repository has no `.triad/profile.json` and no explicit adapter passed, run `python core/orchestrator.py init --repo <repo>` (or `--stdout` / `--profile auto` for read-only discovery).
   - Inspect `workflow.visual_pass_applicable` and `verifier.command` from the generated profile: skip browser/screenshot Pass 1 when the repo has no visual/UI surface (or when UI files were untouched), and run Pass 2 technical verification only.
1. **Backup & Read-Only Discovery (Factual Context Index):**
   - Create a local checkpoint/backup if modifying binary or non-Git artifacts.
   - Run **1 fast read-only discovery command** to collect raw paths, counts, or existing symbols.
   - Execute purely deterministic, zero-taste mechanical tasks directly (`$0` Builder quota).
2. **Write a Lean ~1-Page Builder Brief (Rule 1):**
   - Limit each session to `<= 2–3` focused targets (~20–60 turns).
   - Include only: target repo/artifact, safety invariants, verbatim user goals + canonical references, unfiltered prior defects, and the read-only Factual Context Index. Never dictate micro-recipes.
   - If a task mixes cosmetic (`low`) and heavy engineering (`medium`) work, split it into 2 short sessions.
3. **Run Builder via `core/orchestrator.py builder --tier auto`:**
   - Enforces `--strict-mcp-config`, `--no-chrome`, `--disable-slash-commands`, `--disallowedTools`, and adaptive `--effort` (`low`/`medium`/`high`) with no artificial USD hard cap.
   - Maintain single-writer exclusivity: never mutate the target workspace/tool while Builder is running.
4. **Capture Neutral Evidence & 1-Turn Contact Sheet (Visual Tasks Only):**
   - Run `python core/make_contact_sheet.py --inputs ... --out-dir ... --max-width 1280` (use `1024` for narrow micro-fixes).
   - Inspect `contact_sheet.jpg` in **1 single read turn** rather than reading N individual images sequentially.
5. **Run Isolated 2-Pass Independent Review via `core/orchestrator.py reviewer --tier auto`:**
   - Enforces `--ignore-user-config` (0 user MCPs, 0 plugins, 0 Stop hooks), `-s read-only --ephemeral`, and Windows `unelevated` sandbox.
   - **Pass 1 (`--pass visual`, if visual):** Max 4–8 neutral-labeled captures, zero builder self-reports or technical checklists.
   - **Pass 2 (`--pass binary`):** Zero images; Reviewer inspects & runs `core/diff_guard.py` (plus any repo-owned domain verifier) and adds targeted checks only for changed zones.
6. **Unfiltered Relay & Anti-Loop Cap (Rules 3 & 5):**
   - Present raw Reviewer verdicts and `--ledger` cost/token stats directly to the user without softening.
   - Escalate effort (`--escalated-from low|medium`) only when a lower tier hits a verified blocker. Cap visual ping-pong at 1–2 passes and let the user decide subjective polish.
