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
    "default_model": "claude-opus-5-6",
    "mcp_config": "mcp.example.json",
    "strict_mcp": true,
    "no_chrome": true,
    "disable_slash_commands": true,
    "allowed_tools": ["Read", "Write", "Edit", "Bash", "Glob", "Grep"],
    "disallowed_tools": []
  },
  "reviewer": {
    "default_model": "gpt-6.3-astra",
    "max_images": 6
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

---

## Contributing a New Adapter (e.g., `web-frontend`)

1. Branch from `main`: `git checkout -b feat/adapter-<name>`
2. Create `adapters/<name>/` with `README.md`, `profile.json`, and any generic read-only verifier script (strictly **zero** private repo paths, API keys, credentials, or proprietary assets).
3. Add at least one automated test in `tests/test_triad.py` validating:
   - `profile.json` parses cleanly and passes `build_claude_command` / `build_codex_command` dry-runs,
   - `classify_effort` routes representative `low`, `medium`, and `high` prompts for your domain accurately,
   - `diff_guard.py` handles your `guards` cleanly on a temporary Git repo.
4. Run `python -m unittest discover -s tests -v` and confirm `0` failures before opening a PR.
