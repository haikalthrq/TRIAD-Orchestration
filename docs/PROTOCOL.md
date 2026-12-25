# TRIAD-Orchestration Protocol (Rules 1–5)

A domain-agnostic, model-agnostic multi-agent operating protocol separating **coordination**, **execution**, and **independent verification**.

---

## Roles & Strict Isolation

| Role | Responsibility | Boundaries |
| :--- | :--- | :--- |
| **Orchestrator** | Scopes short sessions, creates backups, builds read-only Factual Context Indexes, captures neutral visual evidence, executes zero-taste deterministic mechanical fixes, relays unfiltered verdicts | Never micromanages Builder recipes; never steers Reviewer conclusions; never holds write lock concurrently with Builder |
| **Builder (Executor CLI)** | Full autonomous creative & engineering ownership over scoped changes, self-verification, and saving work | Single-writer lock; stripped of unused MCP tools, slash commands, skills, and browser/cloud deploy actions not required for the pass |
| **Independent Reviewer (Reviewer CLI)** | Adversarial visual & technical QA against ground-truth references, invariants, and artifacts | Physically isolated (`--ignore-user-config`, `-s read-only --ephemeral`, zero write/MCP access, zero shared Builder conversation context) |

---

## Rule 1 — Lean, Autonomous Briefs + Factual Context Index

Over-specifying Builder prompts with rigid micro-recipes suppresses creative/engineering judgment and propagates legacy assumptions.

- Keep Builder briefs **concise (~1 page max)**:
  1. Target repository/artifact & backup pointer,
  2. Non-negotiable safety boundaries & project invariants,
  3. Verbatim human goals + canonical references,
  4. Unfiltered Reviewer defect list (if iterating),
  5. Optional **Factual Context Index** — raw file/instance paths, counts, and existing materials gathered in 1 read-only Orchestrator query (saves 30–50 exploration turns **without** dictating solutions).
- **Forbidden:** Step-by-step micro-recipes, hardcoded coordinates/layouts that bypass Builder inspection, or biased framing.

---

## Rule 2 — Mandatory 2-Pass Unbiased Review

Mixing visual/UX critique and deep technical/binary audits into one Reviewer call causes the Reviewer to spend 80–90% of its reasoning on checklists and produce shallow visual feedback. Split every audit into two strictly separate invocations:

1. **Pass 1 — Pure Visual / UX Adversarial Diff:**
   - Attach **at most 4–8 neutral screenshots** (target `2–4` for micro-fixes, `4–6` for full diffs), resized to `1024–1280px` JPEG via `core/make_contact_sheet.py`.
   - Label captures strictly by **neutral viewpoint/state** (e.g., `view_01_desktop_home.jpg`, `view_02_portal_front.jpg`), never flattering claims.
   - **Forbidden in Pass 1:** Builder self-reports, contracts, telemetry logs, or code/binary checklists.
   - **Mandate:** Treat the output as **wrong until proven faithful**.
2. **Pass 2 — Technical, Diff & Invariant Audit:**
   - Separate read-only invocation with **zero images**.
   - Inspects and executes the repo's transparent deterministic verifier (`core/diff_guard.py` + optional domain verifier) in seconds, then writes targeted custom probes only for changed areas or anomalies.

---

## Rule 3 — Unfiltered Relay

- Always relay **neutral captures** and **raw Reviewer verdicts** directly to the human owner and Builder without softening scores, hiding defects, or cherry-picking passing views.

---

## Rule 4 — Mechanically Enforced CLI Isolation (Model-Agnostic)

Never rely on prose instructions alone to prevent token bloat or accidental tool use. Enforce boundaries via `core/orchestrator.py`:

- **Builder CLI (`claude -p`):**
  - `--strict-mcp-config` with a minimal task-only MCP config JSON
  - `--no-chrome` and `--disable-slash-commands` (eliminates 100+ slash command & skill definitions from every turn)
  - Explicit `--allowedTools` and `--disallowedTools` stripping all unused MCP tools and destructive/publish endpoints
  - Adaptive `--effort` (`low` / `medium` / `high`) without artificial USD hard caps that could terminate a pass mid-save
- **Reviewer CLI (`codex exec`):**
  - `--ignore-user-config` (physically eliminates all user MCP servers, plugins, and Stop hooks)
  - `-c approval_policy="never"` (and `-c windows.sandbox="unelevated"` on Windows so read-only local verifiers run cleanly)
  - `-s read-only --ephemeral`
  - Hard Pass 1 image cap (`<= 8`) and Pass 2 zero-image enforcement

---

## Rule 5 — Anti-Loop & Adaptive Usage Discipline

LLM CLI cost scales **quadratically `O(N²)`** with session length when screenshots and long tool outputs accumulate across 200+ turns.

1. **Short Scoped Sessions:** Limit each Builder session to `<= 2–3` focused targets (~20–60 turns). Split mixed cosmetic + heavy engineering scopes into separate fresh-context sessions.
2. **Adaptive Effort (`--tier auto`) + Escalation Ladder:**
   - `low`: cosmetic polish, colors, spacing, foliage, copy, micro-fixes, delta reviews.
   - `medium`: heavy 3D/math/geometry, refactors, migrations, concurrency, full visual/technical milestones.
   - `high`: full-system/district redesigns from scratch OR explicit escalation (`--escalated-from medium`) after a `medium` pass stalls on a real P0 blocker. Never start at `high` by default.
3. **Zero-Taste Mechanical Offload:** Execute deterministic mechanical housekeeping (backups, hash checks, reparenting, single numeric offsets, renaming) directly in Orchestrator scripts (`$0` Builder quota).
4. **1-Turn Contact Sheets:** Orchestrator verifies capture framing via 1 `contact_sheet.jpg` read instead of reading N individual screenshots sequentially.
5. **Anti-Ping-Pong Escalation:** Cap visual critic iterations at 1–2 passes; once structural defects are closed and only subjective taste remains, escalate directly to the human Owner.
6. **Transparent Telemetry:** Append every run to a JSONL ledger (`--ledger`) to verify real cost/token/duration efficiency.
