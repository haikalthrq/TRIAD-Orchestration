# TRIAD-Orchestration

A **model-agnostic, anti-bias, usage-optimized Tri-Agent orchestration framework** for running an **Orchestrator + Autonomous Builder CLI + Isolated Independent Reviewer CLI** across software, 3D, and multi-file engineering repositories.

Built from real production multi-agent runs where unchecked 250-turn sessions, leaked MCP tool schemas, and Stop hooks inflated costs 5–10× while biased prompts muted reviewer critique.

---

## Architecture

```mermaid
flowchart LR
    O["Orchestrator\n(Any Host Agent)\n• Scopes short sessions\n• Factual Context Index\n• 1-turn Contact Sheet\n• Zero-taste mechanical fixes"]
    B["Builder CLI\n(Claude Code CLI — any model)\n• Single-writer access\n• --strict-mcp-config\n• --disable-slash-commands\n• Adaptive effort (low/med/high)"]
    R1["Reviewer Pass 1\n(Codex CLI — any model)\n• Pure Visual / UX Diff\n• --ignore-user-config\n• 0 MCPs / 0 Stop hooks"]
    R2["Reviewer Pass 2\n(Codex CLI — any model)\n• Read-only Technical Audit\n• Transparent repo verifier\n• Delta or full scope"]

    O -->|"Lean 1-page brief + facts"| B
    B -->|"Saved artifacts"| O
    O -->|"Neutral captures (<=8)"| R1
    O -->|"Repo + diff_guard/verifier"| R2
    R1 -->|"Raw unfiltered verdict"| O
    R2 -->|"Raw unfiltered verdict"| O
```

---

## Verified Production Savings

Measured directly before and after adopting TRIAD rules on a large 84 MB 3D/codebase repository (same model family, zero reduction in final deliverable quality):

| Role | Before TRIAD Optimization | With TRIAD Optimization | Measured Delta |
| :--- | :--- | :--- | :--- |
| **Builder (Claude CLI)** | `$15.45–$20.95` (`228–281` turns, `116` slash cmds + `84` skills loaded per turn) | **`$1.29`** (`34` turns, `0` slash cmds, `0` skills, `45` unused MCP tools stripped) | **`-92%` cost** |
| **Reviewer Pass 1 (Visual)** | `40,530` tokens (`3m 09s`, `4` Stop hooks, `4` MCP calls) | **`8,815` tokens** (`25.7s`, `0` Stop hooks, `0` MCP calls via `--ignore-user-config`) | **`-78%` tokens** |
| **Reviewer Pass 2 (Technical)** | `108,691` tokens (`14m 02s`, rewrote binary parser from scratch every `--ephemeral` run) | **`29,281` tokens** (`8m 10s`, transparent repo verifier + delta checks, `0` hooks/MCPs) | **`-73%` tokens** |
| **Orchestrator Inspection** | `2.45 MB` raw captures & ~16 sequential read turns | **`336 KB` (`-86%`)** resized JPEGs + **1 labeled contact sheet (`1` read turn)** | **`~85%` fewer turns** |

---

## Key Capabilities

- **Zero-Token Adaptive Repo Bootstrap (`core/auto_profile.py` & `triad init`):** Point `python core/orchestrator.py init --repo /path/to/any-project` (or pass `--profile auto`) at any repository — even stacks without a dedicated adapter or multi-stack monorepos (Python, Rust, Go, Node/TS, Flutter/Dart, Unity/.NET, PHP, JVM, or custom). Inspects real files on disk to synthesize `.triad/profile.json` with verified `verifier.command`s, stack-specific forbidden globs & watched hashes, `visual_pass_applicable`, and tailored effort signals — never guessing scripts that do not exist.
- **Model-Agnostic CLI Wrappers (`core/orchestrator.py` & `core/invoke_agents.ps1`):** Works with any Claude Code model (`--model`) and any Codex CLI model (`-m`), enforcing isolation flags mechanically instead of relying on prose reminders.
- **Deterministic Adaptive Effort (`--tier auto`):** Zero-token local classifier chooses `low`, `medium`, or `high` from brief signals (with no artificial USD hard cap that could interrupt saves mid-session) while stripping file/instance paths so folder names never trigger false escalations. Emits `MIXED_SCOPE_WARNING` when a single brief mixes cosmetic and heavy engineering tasks, and supports explicit escalation (`--escalated-from low|medium`).
- **Physical Reviewer Isolation:** Passes `--ignore-user-config` (plus `-c windows.sandbox="unelevated"` on Windows) to Codex CLI so **zero user MCP servers, zero plugins, and zero Stop hooks** load during read-only reviews.
- **1-Turn Visual Contact Sheets (`core/make_contact_sheet.py`):** Resizes captures to `1024–1280px` JPEG for Reviewer Pass 1 and composes one labeled grid image for the Orchestrator.
- **Universal Pass 2 Verifier (`core/diff_guard.py`):** Transparent read-only check for Git HEAD/status hygiene, forbidden tracked file globs, protected-path diffs, file SHA-256 manifests, and optional project verifier commands.
- **JSONL Usage Ledger (`core/orchestrator.py ledger`):** Automatically tracks `model`, `effort`, `turns`, `tokens`, `cost_usd`, `stop_hooks`, and `duration_sec` across every run.
- **Portable Agent Skill (`skills/triad-orchestrator/SKILL.md`):** Drop directly into Antigravity, Claude Code, Codex, or Cursor workspaces.

---

## Quickstart

### Prerequisites
- Python 3.10+ (standard library for core; `pip install pillow` for `make_contact_sheet.py`)
- Optional CLIs for live agent execution: [Claude Code CLI](https://docs.anthropic.com) (`claude`) and [Codex CLI](https://github.com/openai/codex) (`codex`)

### 0. Auto-bootstrap ANY repository (`$0` tokens, no adapter required)
```bash
# Generates <repo>/.triad/profile.json from real files on disk (or pass --stdout to preview)
python core/orchestrator.py init --repo /path/to/any-project
```
Once `.triad/profile.json` exists, `builder`, `reviewer`, `classify`, and `diff_guard.py` auto-load it automatically (or pass `--profile auto` for in-memory on-the-fly discovery without writing any file).

### 1. Classify a brief's adaptive effort (`$0`, local)
```bash
python core/orchestrator.py classify \
  --prompt templates/builder_brief.md \
  --profile examples/generic-code-repo/profile.json
```

### 2. Dry-run Builder & Reviewer commands (any model)
```bash
# Builder (Claude CLI — any model)
python core/orchestrator.py builder \
  --prompt templates/builder_brief.md \
  --out-dir .triad-runs/demo \
  --profile examples/generic-code-repo/profile.json \
  --model claude-opus-5-6 \
  --tier auto --dry-run

# Reviewer Pass 2 (Codex CLI — any model, read-only, 0 MCPs/hooks)
python core/orchestrator.py reviewer \
  --prompt templates/reviewer_pass2_technical.md \
  --out-dir .triad-runs/demo \
  --pass binary \
  --profile examples/generic-code-repo/profile.json \
  --model gpt-6.3-astra \
  --tier auto --dry-run
```

### 3. Run universal Pass 2 Git/protected-path/hash verification
```bash
python core/diff_guard.py \
  --repo /path/to/your/repo \
  --profile examples/generic-code-repo/profile.json \
  --run-verifier
```

### 4. Build resized neutral views + 1-turn Orchestrator contact sheet
```bash
python core/make_contact_sheet.py \
  --inputs raw_1.png=view_01.jpg raw_2.png=view_02.jpg \
  --out-dir .triad-runs/demo/neutral_views \
  --max-width 1280 --cols 4
```

### 5. Run the test suite
```bash
python -m unittest discover -s tests -v
```

---

## Repository Layout

| Path | Status | Purpose |
| :--- | :--- | :--- |
| `core/` | Tested | Cross-platform Python engine, zero-token `auto_profile.py` (`init`), contact-sheet tool, `diff_guard.py`, Windows PS1 shim |
| `docs/` | Canonical | `PROTOCOL.md` (5 rules) and `ADAPTER-GUIDE.md` (how to contribute verified adapters) |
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
