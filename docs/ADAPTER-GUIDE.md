# TRIAD Adapter Guide

An **adapter** adapts TRIAD's domain-agnostic `core/` engine to a specific stack or tool environment (e.g., Roblox Studio, Next.js/Playwright web apps, Rust/Python backend services, Unity/Godot) via declarative configuration and a transparent read-only verifier.

> **Using TRIAD on an unadapted project right now?** You do not need to author a full adapter first. Run `python core/orchestrator.py init --repo /path/to/project` (or pass `--profile auto`) to synthesize a tailored `.triad/profile.json` directly from the project's manifests on disk (`$0` tokens). Promote that config into `adapters/<name>/` only after validating it in real workflow passes.

---

## Honest-Adapter Rule

Only contribute adapters backed by **real, observed workflow execution** — never speculative configs invented without running them. Every adapter under `adapters/<name>/` should document:

1. **What was actually tested** (real commands, tool lists, and failure modes observed),
2. **Exact isolation boundaries** (which MCP servers/tools the Builder needs vs strips),
3. **Exact Pass 1 & Pass 2 verification workflow** (how neutral captures are produced if visual, and what transparent read-only verifier script Pass 2 runs).

---

## Adapter Directory Structure

```text
adapters/<adapter-name>/
├── README.md                  # Real setup, verification workflow, observed caveats & metrics
├── profile.json               # Declarative TRIAD profile consumed by core/orchestrator.py & core/diff_guard.py
├── mcp.example.json           # Optional minimal Builder-only MCP config (zero secrets!)
└── verifier.<py|sh|luau>      # Optional transparent read-only Pass 2 domain verifier
```

---

## `profile.json` Schema Reference

```json
{
  "name": "my-stack-adapter",
  "description": "Short description of target workflow",
  "builder": {
    "engine": "claude",
    "default_model": "claude-opus-5-6",
    "guidance_mode": "autonomous",
    "models": {
      "claude": "claude-opus-5-6",
      "codex": "gpt-6.3-astra",
      "agy": "gemini-4-neon-high",
      "omp": "antigravity-cli/gemini-helium"
    },
    "mcp_config": "mcp.example.json",
    "strict_mcp": true,
    "no_chrome": true,
    "disable_slash_commands": true,
    "allowed_tools": ["Read", "Write", "Edit", "Bash", "Glob", "Grep"],
    "disallowed_tools": []
  },
  "reviewer": {
    "engine": "codex",
    "default_model": "gpt-6.3-astra",
    "models": {
      "codex": "gpt-6.3-astra",
      "claude": "claude-opus-5-6",
      "agy": "gemini-4-neon-high",
      "omp": "antigravity-cli/gemini-helium"
    },
    "effort_ranges": {
      "codex": ["medium", "high"]
    },
    "max_passes": 2,
    "max_ledger_tokens": 250000,
    "models_by_tier": {
      "claude": {
        "low": "claude-sonnet-5-6",
        "medium": "claude-sonnet-5-6",
        "high": "claude-opus-5-6"
      }
    },
    "max_images": 6,
    "ephemeral": true
  },
  "workflow": {
    "visual_pass_applicable": false,
    "recommended_passes": ["binary"]
  },
  "effort_signals": {
    "low": ["\\bcss\\b", "\\bspacing\\b", "\\bcopy\\b"],
    "medium": ["\\bstate management\\b", "\\bapi contract\\b", "\\bmigration\\b"],
    "high": ["\\barchitecture rewrite\\b", "\\bmulti-tenant auth\\b"]
  },
  "guards": {
    "forbidden_tracked_globs": ["*.env", "*.secret", "working/*.bin"],
    "protected_paths": ["migrations/locked/*", "config/prod/*"],
    "watch_hashes": ["package-lock.json"]
  },
  "verifier": {
    "command": "python -m unittest discover -s tests"
  }
}
```

> **Tip on `effort_signals`:** `core/orchestrator.py` automatically strips URLs, file paths, and dotted hierarchy paths before matching signals so directory names never cause false `medium`/`high` triggers. Prefer specific domain regexes (`\bword\b`).

> **Tip on role-swapping, `max` effort, `directed` guidance, `models_by_tier` effort remapping, and per-pass Reviewer overrides:** When overriding `--engine` without `--model`, `core/orchestrator.py` checks `models_by_tier[engine][effort]` (or legacy alias `effort_models`), then `models[engine]`, and falls back to `DEFAULT_ENGINE_MODELS[engine]` so a model slug from one engine never leaks into another. Each `models_by_tier` value may be a model string (`"claude-opus-5-6"`) **or** an object `{"model": "claude-opus-5-6", "effort": "medium"}` to remap the CLI `--effort` when switching models on a tier (explicit CLI `--model`/`--effort` overrides still win, and `mechanical_low` never escalates above `low`). Reviewer profiles also support per-pass overrides via `reviewer.passes.visual` / `reviewer.passes.binary` (merging `engine`, `default_model`, `effort_range`, `models_by_tier`, etc.) plus declarative `fallback` blocks activated via `--use-fallback` (and surfaced as `recommended_fallback` on `blocked_quota`). Both `builder` and `reviewer` support `effort_range` / `effort_ranges[engine]` across `low | medium | high | xhigh | max` (for example, `["high", "max"]` adaptively maps `low → high`, `medium → xhigh`, `high → max`). For lower-autonomy Builder models that loop when given open-ended briefs, set `"guidance_mode": "directed"` (plus optional `"directed_max_sanity_checks"`, `"directed_max_retries"`, and `"timeout_sec"`) to prepend TRIAD's anti-loop execution guard and tighten the default timeout to `900s`. Using `--engine agy` requires the Antigravity CLI (`agy`) on `PATH`, in `~/.gemini/bin/agy(.exe)` / `~/.local/bin/agy(.exe)`, or inside WSL via `agy_wsl_distro` / `TRIAD_AGY_WSL_DISTRO`; `--engine omp` requires Oh-My-Pi (`omp`) on `PATH` (or `TRIAD_OMP_EXE`), and sets strict `--no-tools --tools ...` allow-lists automatically. Pass `--no-ephemeral` when you want local session-based telemetry tools to persist Codex, Claude, or OMP session records.

---

## Contributing a New Adapter (e.g., `web-frontend`)

1. Branch from `main`: `git checkout -b feat/adapter-<name>`
2. Create `adapters/<name>/` with `README.md`, `profile.json`, and any generic read-only verifier script (strictly **zero** private repo paths, API keys, credentials, or proprietary assets).
3. Add at least one automated test in `tests/test_triad.py` validating:
   - `profile.json` parses cleanly and passes `core/orchestrator.py` dry-runs for its target engines,
   - `classify_effort` routes representative `low`, `medium`, and `high` prompts for your domain accurately,
   - `diff_guard.py` handles your `guards` cleanly on a temporary Git repo.
4. Run `python -m unittest discover -s tests -v` and confirm `0` failures before opening a PR.
