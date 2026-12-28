# TRIAD-Orchestration Protocol (Rules 1–5)

A domain-agnostic, model-agnostic multi-agent operating protocol separating **coordination**, **execution**, and **independent verification**.

---

## Roles & Strict Isolation

| Role | Responsibility | Boundaries |
| :--- | :--- | :--- |
| **Orchestrator** | Scopes short sessions, creates backups, builds read-only Factual Context Indexes, writes concise ~1-page briefs, captures neutral visual evidence, relays unfiltered verdicts (can run inside Antigravity, Claude Code, Codex, OMP, or any host agent) | Strict non-mutator on project deliverables (single-writer lock stays exclusively on Builder, including mechanical/zero-taste edits); never micromanages Builder recipes; never steers Reviewer conclusions |
| **Builder (Executor CLI)** | Full autonomous creative & engineering ownership over scoped changes (including mechanical/zero-taste edits at mandatory `low` effort), bounded 1× quick sanity check before save, and saving work (`--engine claude \| codex \| agy \| omp`) | Single-writer lock; no repeated self-QA loops (leave full audits & multi-angle neutral captures to Orchestrator + Reviewer); stripped of unused MCP tools, slash commands, skills, and browser/cloud deploy actions not required for the pass |
| **Independent Reviewer (Reviewer CLI)** | Adversarial visual & technical QA against ground-truth references, invariants, and artifacts (`--engine codex \| claude \| agy \| omp`) | Physically isolated read-only mode (zero write/MCP access, zero shared Builder conversation context, ephemeral by default) |

---

## Rule 1 — Lean, Autonomous Briefs + Factual Context Index

Over-specifying Builder prompts with rigid micro-recipes suppresses creative/engineering judgment and propagates legacy assumptions.

- The **Orchestrator** owns keeping Builder briefs **concise (~1 page max)** and supplying raw discovery context:
  1. Target repository/artifact & backup pointer,
  2. Non-negotiable safety boundaries & project invariants,
  3. Verbatim human goals + canonical references (for visual-parity / design-matching / 3D-reconstruction tasks, bundle canonical references into **1 compact Reference Board `<=1280px`** and explicitly require the Builder to inspect it first instead of relying on transcribed measurements alone),
  4. Unfiltered Reviewer defect list (if iterating),
  5. **Factual Context Index** (Orchestrator-supplied) — raw file/symbol/asset paths, counts, configs, or materials gathered in **1 fast read-only Orchestrator query** (saves 30–50 exploration turns across any stack **without** dictating *HOW* to implement).
- **Forbidden:** Step-by-step micro-recipes, hardcoded coordinates/layouts that bypass Builder inspection, or biased framing. The Orchestrator defines *WHAT* and safety guardrails; the Builder retains full *HOW* autonomy.

---

## Rule 2 — Mandatory 2-Pass Unbiased Review

Mixing visual/UX critique and deep technical/binary audits into one Reviewer call causes the Reviewer to spend 80–90% of its reasoning on checklists and produce shallow visual feedback. Split every audit into two strictly separate invocations:

1. **Pass 1 — Pure Visual / UX Adversarial Diff:**
   - Attach **at most 4–8 neutral screenshots** (target `2–4` for micro-fixes, `4–6` for full diffs), resized to `1024–1280px` JPEG via `core/make_contact_sheet.py`.
   - **Ground-Truth Reference Parity:** For visual-parity, mockup-matching, or 3D-reconstruction tasks, reserve `1–2` of the `<=8` image slots for the canonical **Reference Board** and/or a **`--pair REF CANDIDATE`** side-by-side sheet (`core/make_contact_sheet.py --pair ...`) so candidate screenshots never crowd out ground-truth comparison.
   - Label captures strictly by **neutral viewpoint/state** (e.g., `view_01_desktop_home.jpg`, `view_02_portal_front.jpg`), never flattering claims.
   - **Forbidden in Pass 1:** Builder self-reports, contracts, telemetry logs, or code/binary checklists.
   - **Mandate:** Treat the output as **wrong until proven faithful**.
2. **Pass 2 — Technical, Diff & Invariant Audit:**
   - Separate read-only invocation with **zero images**.
   - Inspects and executes the repo's transparent deterministic verifier (`core/diff_guard.py` + optional domain verifier) in seconds, then writes targeted custom probes only for changed areas or anomalies.
   - **Windows read-only sandbox note:** On Windows, `codex exec -s read-only` blocks `tempfile.TemporaryDirectory()` inside unit tests. If `diff_guard.py --run-verifier` emits a `sandbox_env_hint`, run `diff_guard.py --run-verifier` on the host (or pass `--verifier-tempdir`) while keeping the Reviewer inside `-s read-only` for static & in-memory audits.

---

## Rule 3 — Unfiltered Relay

- Always relay **neutral captures** and **raw Reviewer verdicts** directly to the human owner and Builder without softening scores, hiding defects, or cherry-picking passing views.

---

## Rule 4 — Mechanically Enforced CLI Isolation (Model-Agnostic)

Never rely on prose instructions alone to prevent token bloat or accidental tool use. Enforce boundaries via `core/orchestrator.py` across all 8 `(role, engine)` pairs (`--engine claude | codex | agy | omp`):

| Role | `claude` | `codex` | `agy` (Antigravity CLI) | `omp` (Oh-My-Pi CLI) |
| :--- | :--- | :--- | :--- | :--- |
| **Builder** *(default: `claude`)* | `-p`, `--strict-mcp-config`, `--no-chrome`, `--disable-slash-commands`, explicit `--allowedTools`/`--disallowedTools`, adaptive `--effort` | `exec`, optional `--ignore-user-config`, `-c approval_policy="never"`, `-s workspace-write`, Windows `unelevated` sandbox, `--ephemeral` by default (`--no-ephemeral` to persist sessions) | `--input-format stream-json --output-format stream-json` (no `-p`), `--mode accept-edits`, `--disable-slash-commands`, `--no-server`, `--sandbox` | `-p --mode json`, `--thinking <effort\|auto>`, `--no-tools --tools read,edit,write,bash,grep,glob` (zero MCP/LSP/memory), `--no-extensions --no-skills --no-rules --no-context-files --no-lsp --no-title --no-judge --no-spotlight`, `--no-session` (unless `--no-ephemeral`) |
| **Reviewer** *(default: `codex`)* | `--safe-mode`, `--strict-mcp-config`, `--permission-mode plan`, `--permission-prompts none`, `--no-chrome`, `--disable-slash-commands`, `--no-session-persistence` (unless `--no-ephemeral`); Pass 1 blocks `Bash` & writes, reads neutral image paths via `Read` | `--ignore-user-config`, `-c approval_policy="never"`, Windows `unelevated` sandbox, `-s read-only`, `--ephemeral` (unless `--no-ephemeral`); native `-i` images on Pass 1, zero images on Pass 2 | `--input-format stream-json --output-format stream-json`, `--mode plan`, `--sandbox`, `--disable-slash-commands`, `--no-server`, ephemeral `--settings` denying `write_file(*)`, `mcp(*)`, `read_url(*)`, `execute_url(*)` (+ `command(*)` on Pass 1); reads neutral image paths via `read_file` | `-p --mode json`, `--thinking <effort>`, `--no-tools --tools read,grep,glob` (Pass 1, reads neutral image paths via `read`) or `read,grep,glob,bash` (Pass 2, zero write/edit/MCP/web/memory), `--no-extensions --no-skills --no-rules --no-context-files --no-lsp --no-title --no-judge --no-spotlight`, `--no-session` (unless `--no-ephemeral`) |

- **No artificial USD hard caps:** Never pass `--max-budget-usd` that could terminate a Builder session mid-save.
- **Claude Builder user-hook isolation (`--disable-user-hooks` / `--setting-sources project,local`):** Because `--strict-mcp-config` strips user MCP servers, user-level pre-tool hooks in `~/.claude/settings.json` that redirect tool calls to stripped MCP tools can trigger repeated denials and turn-count bloat. Set `builder.disable_user_hooks: true` (or pass `--disable-user-hooks` / `--setting-sources project,local`) to skip user-level hooks while preserving OAuth auth and repo-level settings.
- **Session persistence opt-in (`--no-ephemeral`):** Ephemeral mode keeps Reviewer runs strictly isolated and avoids cluttering local session stores. Pass `--no-ephemeral` when you intentionally want session-based local usage trackers to record Codex, Claude, or OMP sessions.
- **Prerequisites for `--engine agy` / `--engine omp`:** `--engine agy` requires the Antigravity CLI (`agy`) on `PATH`, in `~/.gemini/bin/agy(.exe)` / `~/.local/bin/agy(.exe)`, pointed to by `TRIAD_AGY_EXE`, or on Windows inside WSL via `agy_wsl_distro` / `TRIAD_AGY_WSL_DISTRO` (e.g., `Debian`). `--engine omp` requires Oh-My-Pi (`omp`) on `PATH` (or `TRIAD_OMP_EXE`); on Windows, OMP's `antigravity-cli/*` provider also requires `nc` (e.g., MSYS2 `openbsd-netcat`) on `PATH` for its tool bridge.
- **Hard image guards on all engines:** Pass 1 enforces `1 <= images <= max_images` (`<= 8` default); Pass 2 forbids images (`0`).

---

## Rule 5 — Anti-Loop & Adaptive Usage Discipline

LLM CLI cost scales **quadratically `O(N²)`** with session length when screenshots and long tool outputs accumulate across 200+ turns.

1. **Short Scoped Sessions:** Limit each Builder session to `<= 2–3` focused targets (~20–60 turns). Split mixed cosmetic + heavy engineering scopes into separate fresh-context sessions.
2. **Adaptive Effort (`--tier auto`, `low | medium | high | xhigh`) + Escalation Ladder:**
   - **Builder defaults (`low` / `medium` / `high`):** `low` for cosmetic polish, copy, spacing, micro-fixes; `medium` for heavy 3D/math/geometry, refactors, migrations, concurrency; `high` for full-system redesigns from scratch OR explicit escalation (`--escalated-from medium`). Explicit `--effort xhigh` is supported when needed.
   - **Reviewer adaptive range (`effort_range` / `effort_ranges`) & hybrid tier routing (`models_by_tier`):** Because an isolated Codex Reviewer (`--ignore-user-config`) costs roughly an order of magnitude less per token than a flagship Builder, `core/orchestrator.py` defaults Codex Reviewer to **`high` ↔ `xhigh`** (`high` for targeted micro-fix/delta audits, `xhigh` for full visual reference diffs, milestone Pass 2 audits, or P0 disputes) while letting any profile customize `effort_range`, `effort_ranges[engine]`, or cross-engine-safe `models_by_tier[engine][effort]` (`effort_models` is also accepted as a backward-compatible alias — e.g., routing routine/delta `low`/`medium` reviews to `claude-sonnet-5-6` and automatically escalating `high`/P0/milestone reviews to `claude-opus-5-6`, with explicit `--model` always taking precedence).
3. **Strict Single-Writer Mechanical Routing (`effort = low` Mandatory):** Keep the Orchestrator strictly non-mutating on project deliverables (backups, hash checks, and read-only discovery stay on the Orchestrator). Route **all** project-mutating zero-taste/mechanical edits (renaming, deleting duplicates or unused items, moving/reparenting files or assets, bumping single constants, formatting/typo cleanups) through the **Builder** with **mandatory `effort = low` regardless of engine or model** (`claude | codex | agy | omp`). Under `--tier auto`, `core/orchestrator.py` enforces `low` automatically for purely mechanical briefs—even bypassing higher `builder.effort_range` floors or OMP auto-thinking—unless an explicit override (`--effort` / `--escalated-from`) is supplied.
4. **Bounded 1× Builder Sanity Check Before Save:** Builder owns saving work cleanly plus at most **1 quick sanity check before save** adapted to the project stack (e.g., targeted compile/typecheck/smoke test, or at most 1 final capture per changed view). Do not run repeated mid-loop self-QA or full multi-angle audits inside Builder; full verification belongs to Orchestrator + Independent Reviewer.
5. **1-Turn Contact Sheets:** Orchestrator verifies capture framing via 1 `contact_sheet.jpg` read instead of reading N individual screenshots sequentially.
6. **Anti-Ping-Pong Escalation:** Cap visual critic iterations at 1–2 passes; once structural defects are closed and only subjective taste remains, escalate directly to the human Owner.
7. **Orchestrator Session Hygiene:** Even when TRIAD cuts Orchestrator turns by `36–44%`, keeping the Orchestrator inside one marathon thread causes cumulative `cache_read_tokens` per turn to grow linearly (`2–3×+`), offsetting turn-count savings on raw tokens. Compact (`/compact`) or start a fresh Orchestrator chat with a concise handoff every 1–2 cycles to keep context under `~150k–200k` tokens/turn.
8. **Transparent Telemetry:** Append every run to a JSONL ledger (`--ledger`) to verify real cost/token/duration efficiency.
