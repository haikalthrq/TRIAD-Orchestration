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
- **Forbidden (default `autonomous` mode):** Step-by-step micro-recipes, hardcoded coordinates/layouts that bypass Builder inspection, or biased framing. The Orchestrator defines *WHAT* and safety guardrails; the Builder retains full *HOW* autonomy.
- **Opt-In `builder.guidance_mode: "directed"` (`--guidance-mode directed`):** For specialized or lower-autonomy Builder models that tend to loop when left open-ended, profiles may opt into `directed` mode. The Orchestrator supplies a concise contract blueprint (exact target file scope, ordered technical steps, and edge-case invariants), while `core/orchestrator.py` mechanically prepends a `DIRECTED EXECUTION MODE` anti-loop guard (forbidding free-roaming outside the named scope and capping sanity checks + repair retries before hard-stopping) and tightens the default Builder timeout to `900s` (overridable via `builder.timeout_sec` or `--timeout`).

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
| **Reviewer** *(default: `codex`)* | `--safe-mode`, `--strict-mcp-config`, `--permission-mode plan`, `--permission-prompts none`, `--no-chrome`, `--disable-slash-commands`, `--no-session-persistence` (unless `--no-ephemeral`); Pass 1 blocks `Bash` & writes, reads neutral image paths via `Read` | `--ignore-user-config`, `-c approval_policy="never"`, Windows `unelevated` sandbox, `-s read-only`, `--ephemeral` (unless `--no-ephemeral`); native `-i` images on Pass 1, zero images on Pass 2 | `--input-format stream-json --output-format stream-json`, `--mode plan`, `--sandbox`, `--disable-slash-commands`, `--no-server`, ephemeral `--settings` denying `write_file(*)`, `mcp(*)`, `read_url(*)`, `execute_url(*)` (+ `command(*)` on Pass 1); reads neutral image paths via `read_file` | `-p --mode json`, `--thinking <effort>`, `--no-tools --tools read,grep,glob` on **both** Pass 1 & Pass 2 by default (zero write/edit/bash/MCP/web/memory; Pass 2 `bash` is opt-in only via `--omp-allow-reviewer-bash` / `reviewer.omp_allow_bash`), `--no-extensions --no-skills --no-rules --no-context-files --no-lsp --no-title --no-judge --no-spotlight`, `--no-session` (unless `--no-ephemeral`) |

### Reviewer Read-Only Isolation Guarantees & Runtime Guards

TRIAD does not conflate CLI flags with OS-level filesystem sandboxing. Exact guarantees per Reviewer engine:

| Engine | Enforcement Level | Verified Limitation / Guard |
| :--- | :--- | :--- |
| `codex` | **OS-level read-only sandbox** (`-s read-only`, Windows `unelevated`) + `--ignore-user-config` | Strongest default isolation; on Windows, tempdirs inside tests may require host-side `triad diff-guard --run-verifier` or `--verifier-tempdir`. |
| `agy` | **Sandbox + explicit deny rules** (`--mode plan --sandbox`, ephemeral deny JSON) | Denies `write_file(*)`, `mcp(*)`, `read_url(*)`, `execute_url(*)` (+ `command(*)` on Pass 1). |
| `claude` | **CLI plan mode + tool denylist** (`--safe-mode --permission-mode plan`, `Write`/`Edit` disallowed) | Pass 2 `Bash` is CLI-gated, not OS-sandboxed; TRIAD enforces a post-run workspace mutation guard. |
| `omp` | **Strict tool allow-list (`read,grep,glob`)** — **no `bash` by default** | Verified on `omp v19.8.14`: `omp bash` has **no OS-level read-only filesystem sandbox** and can write to the workspace. Run `triad diff-guard --run-verifier` on the host instead, or pass `--omp-allow-reviewer-bash` only on a read-only mount/disposable copy; TRIAD emits an explicit warning and fails the run if any workspace file changes. |

**Universal Runtime Reliability Guards (All 4 Engines):**
- **Runtime Single-Writer Lock:** `triad builder` and `triad reviewer` acquire an atomic workspace lock outside the Git working tree (`$TRIAD_LOCK_DIR` or `<tempdir>/triad-locks`, keyed by canonical Git root with stale-PID recovery) so two Builders cannot collide and Reviewer cannot audit mid-write artifacts (`rc = 3`, `status = "blocked_lock"` when locked).
- **Normalized Nonzero Exit Codes, Graceful Timeouts & Run Identity:** Every run generates a unique `run_id`, writes isolated artifacts under `<out_dir>/runs/<run_name>_<run_id>/` + `run_meta.json`, binds verdicts to `artifact_identity` (`git_head`, `git_branch`, `git_dirty`, `watched_hashes`), removes stale top-level outputs before launching, enforces a per-stage wall-clock timeout (`--timeout`, defaulting to `1800s` Builder / `900s` Reviewer with graceful `terminate()` → grace window → `kill()` preserving partial logs and exiting `124`), and returns a nonzero exit code (`rc != 0`, preserving original `raw_rc`) whenever the CLI fails, parses `is_error`, hits quota/content-filter, mutates the workspace during review, or produces an empty review. Execution success (`rc == 0`, `status = "completed"`, `review_acceptance = "inspect_verdict"`) never implies automatic approval of Builder output.
- **Persistent Workflow State (`--state-file` & `triad status`):** Passing `--state-file <path>` to `triad builder` / `triad reviewer` atomically checkpoints per-stage status, `run_id`, `blocked` reason, and audited `artifact_identity`. Running `triad status --state-file <path> --workdir <repo>` recovers session context after disconnects and flags artifact drift (`rc = 2`) if files changed after the last valid Reviewer verdict.
- **Codex WSL & Parallel Builder Scope:** Configure the Windows Codex bridge with `codex_wsl_distro` / `TRIAD_CODEX_WSL_DISTRO` (profiles requiring native Windows MCP servers can opt out explicitly via `"codex_wsl_distro": false` or `--codex-wsl-distro ""`); timeout cleanup targets only WSL processes tagged with the run's `TRIAD_RUN_ID` (across both Codex and `agy` WSL engines). `triad parallel-builders` requires disjoint `owned_files`, holds one parent workspace lock, and audits post-run mutations against the **union** of `owned_files` in the shared working tree (catching writes outside the union while skipping standard ignored cache/dependency dirs unless explicitly watched; use isolated `git worktree`s when hard per-worker cross-shard write isolation is required).
- **Hardened `core/diff_guard.py`:** Parses Git with NUL-delimited `-z` output (handling spaces, quotes, Unicode, and both source & target paths on renames/copies), re-snapshots the workspace **after** `verifier.command` runs to catch verifier mutations, distinguishes check states (`passed | failed | skipped | unconfigured | incomplete`), and separates informational `watch_hashes` from strict `required_hashes` / `--require-hash` / `--require-verifier`.

- **No artificial USD hard caps:** Never pass `--max-budget-usd` that could terminate a Builder session mid-save.
- **Claude Builder user-hook isolation (`--disable-user-hooks` / `--setting-sources project,local`):** Because `--strict-mcp-config` strips user MCP servers, user-level pre-tool hooks in `~/.claude/settings.json` that redirect tool calls to stripped MCP tools can trigger repeated denials and turn-count bloat. Set `builder.disable_user_hooks: true` (or pass `--disable-user-hooks` / `--setting-sources project,local`) to skip user-level hooks while preserving OAuth auth and repo-level settings.
- **Session persistence opt-in (`--no-ephemeral`):** Ephemeral mode keeps Reviewer runs strictly isolated and avoids cluttering local session stores. Pass `--no-ephemeral` when you intentionally want session-based local usage trackers to record Codex, Claude, or OMP sessions.
- **Prerequisites for `--engine agy` / `--engine omp`:** `--engine agy` requires the Antigravity CLI (`agy`) on `PATH`, in `~/.gemini/bin/agy(.exe)` / `~/.local/bin/agy(.exe)`, pointed to by `TRIAD_AGY_EXE`, or on Windows inside WSL via `agy_wsl_distro` / `TRIAD_AGY_WSL_DISTRO` (e.g., `Debian`). `--engine omp` requires Oh-My-Pi (`omp`) on `PATH` (or `TRIAD_OMP_EXE`); on Windows, OMP's `antigravity-cli/*` provider also requires `nc` (e.g., MSYS2 `openbsd-netcat`) on `PATH` for its tool bridge.
- **WSL Toolchain Diagnostics:** Run `triad doctor --wsl <distro>` to check the Codex WSL toolchain; `--strict` includes that check in its success requirement.
- **Hard image guards on all engines:** Pass 1 enforces `1 <= images <= max_images` (`<= 8` default); Pass 2 forbids images (`0`).

---

## Rule 5 — Anti-Loop & Adaptive Usage Discipline

LLM CLI cost scales **quadratically `O(N²)`** with session length when screenshots and long tool outputs accumulate across 200+ turns.

1. **Short Scoped Sessions:** Limit each Builder session to `<= 2–3` focused targets (~20–60 turns). Split mixed cosmetic + heavy engineering scopes into separate fresh-context sessions.
2. **Adaptive Effort (`--tier auto`, `low | medium | high | xhigh | max`) + Escalation Ladder:**
   - **Builder defaults (`low` / `medium` / `high`):** Supports both English and Indonesian (plus mixed ID–EN) workload signals, strips prohibition/negation clauses (e.g., *"Do NOT modify auth/schema"*, *"Jangan ubah migrasi"*) so Hard Boundaries do not falsely escalate cosmetic briefs, and uses a safe `medium` fallback (`ambiguous: true`) when a non-trivial brief matches zero known signals instead of silently dropping to `low`. Explicit `low` handles cosmetic polish, copy, spacing, micro-fixes, and zero-taste mechanical edits; `medium` handles heavy 3D/math/geometry, refactors, migrations, concurrency; `high` handles full-system redesigns, zero-downtime full migrations, or explicit escalation (`--escalated-from medium`). Explicit `--effort xhigh` / `--effort max` (and 3-level profile ranges such as `["high", "max"]` mapping `low → high`, `medium → xhigh`, `high → max`) are supported for engines/models that expose those reasoning tiers. Both Builder and Reviewer support `models_by_tier` objects (`{"model": "...", "effort": "..."}`) for hybrid cross-model effort remapping (e.g., Sonnet `low–high` + Opus `low–medium`), and Reviewer profiles support per-pass specialization via `reviewer.passes.visual` / `reviewer.passes.binary` with declarative `fallback` blocks (`--use-fallback`).
   - **Reviewer adaptive range (`effort_range` / `effort_ranges`) & hybrid tier routing (`models_by_tier`):** To protect 5-hour subscription quota buckets while preserving deep QA, `core/orchestrator.py` defaults Codex Reviewer to **`medium` ↔ `high`** (`medium` for routine/delta & follow-up verification, `high` for initial full milestone / P0 audits or explicit escalation; `--effort xhigh` remains opt-in via CLI or profile override). Any profile can customize `effort_range`, `effort_ranges[engine]`, or cross-engine-safe `models_by_tier[engine][effort]` (`effort_models` is also accepted as a backward-compatible alias — e.g., routing routine/delta `low`/`medium` reviews to `claude-sonnet-5-6` and automatically escalating `high`/P0/milestone reviews to `claude-opus-5-6`, with explicit `--model` always taking precedence).
3. **Strict Single-Writer Mechanical Routing (`effort = low` Mandatory):** Keep the Orchestrator strictly non-mutating on project deliverables (backups, hash checks, and read-only discovery stay on the Orchestrator). Route **all** project-mutating zero-taste/mechanical edits (renaming, deleting duplicates or unused items, moving/reparenting files or assets, bumping single constants, formatting/typo cleanups) through the **Builder** with **mandatory `effort = low` regardless of engine or model** (`claude | codex | agy | omp`). Under `--tier auto`, `core/orchestrator.py` enforces `low` automatically for purely mechanical briefs—even bypassing higher `builder.effort_range` floors or OMP auto-thinking—unless an explicit override (`--effort` / `--escalated-from`) is supplied.
4. **Bounded 1× Builder Sanity Check Before Save:** Builder owns saving work cleanly plus at most **1 quick sanity check before save** adapted to the project stack (e.g., targeted compile/typecheck/smoke test, or at most 1 final capture per changed view). Do not run repeated mid-loop self-QA or full multi-angle audits inside Builder; full verification belongs to Orchestrator + Independent Reviewer.
5. **1-Turn Contact Sheets:** Orchestrator verifies capture framing via 1 `contact_sheet.jpg` read instead of reading N individual screenshots sequentially.
6. **Mechanical Anti-Loop Cap (Visual & Technical) + Delta Follow-Up:** Cap **both** visual and technical Reviewer iterations at **max 2 passes per role** (`--max-passes 2`, `--max-reviewer-tokens 250000`, enforced mechanically by `core/orchestrator.py` via `--ledger`). Pass 1 runs the full audit; Pass 2 automatically switches to `--scope delta` (verifying ONLY prior findings + changed diff at the range floor, `<= 12` shell commands, no moving goalposts). Once P0s and core spec bugs are closed, surface remaining minor P1/P2 trade-offs or subjective polish directly to the human Owner — never pass `--allow-extra-pass` without explicit user approval. Also keep audit prompts free of raw exploit/stream syntax (e.g., NTFS ADS `::$DATA`) to avoid upstream `content_filter` aborts mid-run.
7. **Orchestrator Session Hygiene:** Even when TRIAD cuts Orchestrator turns by `36–44%`, keeping the Orchestrator inside one marathon thread causes cumulative `cache_read_tokens` per turn to grow linearly (`2–3×+`), offsetting turn-count savings on raw tokens. Compact (`/compact`) or start a fresh Orchestrator chat with a concise handoff every 1–2 cycles to keep context under `~150k–200k` tokens/turn.
8. **Transparent Cross-Cycle Telemetry & Read-Only Evaluation (`--cycle-id`, `triad cycle`, `triad eval`):**
   - Pass `--ledger <path> --cycle-id <id>` (or export `TRIAD_CYCLE_ID` / inherit automatically from `--state-file`; plus optional `--task-id`, `--project-type`, `--task-type`, `--complexity`, `--harness`, `--billing-mode`) to `triad builder` and `triad reviewer` so every Builder attempt, retry, escalation, Pass 1 Visual review, and Pass 2 Technical review is traceable end-to-end under one shared `cycle_id` (and reviewer `--max-passes` / `--max-reviewer-tokens` caps scope cleanly to that cycle in multi-cycle ledgers).
   - After inspecting neutral captures and raw Reviewer verdicts, append the explicit outcome with `triad cycle record --ledger <path> --cycle-id <id> --pass1-verdict ... --pass2-verdict ... --acceptance accepted|incomplete|failed|blocked_*` (optionally recording `--actual-billed-usd` or per-provider `--quota-provider/--quota-window/--quota-delta-pct`). Never treat Reviewer `rc == 0` as automatic acceptance; cycles without an explicit `accepted` outcome remain `incomplete`.
   - Run `triad eval --ledger <path> --format markdown|json` locally to compare **effective end-to-end cost, tokens, and duration per accepted task** (resolved total ÷ accepted count, pricing in retries, escalations, and wasted failed-cycle spend) **strictly stratified by `(project_type, task_type, complexity, harness)`**. Cross-model raw token counts are never treated as unit-cost equivalent when USD billing is incomplete.
   - **Accounting & Uncertainty Guardrails:** `api_equivalent_cost_usd` (CLI list-rate estimate) is never equated with `actual_billed_usd` or subscription quota deltas (which are never converted from tokens/USD or summed across providers/windows). Recommendations are strictly **read-only (`advisory_only: true`, `auto_apply: false`)** — they never mutate `profile.json`, gate on minimum resolved sample counts (`--min-samples`, default `5`), report `insufficient_data` instead of overconfident winners, and strip local filesystem paths and raw prompts to protect project privacy.
