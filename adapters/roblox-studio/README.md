# Roblox Studio Adapter (Production-Verified)

**Status:** Verified in production across multi-pass 5×5 km 3D world-building (`84 MB` local `.rbxl` place).

## Why This Adapter Exists

Roblox Studio workflows expose **50+ MCP tools** (asset generators, cloud deploy, playtest controls, plugin GUI hooks) and require strict single-writer safety on local `.rbxl` places. Without isolation:
- Loading 45 unused Studio tools + 100+ user slash commands/skills bloats every Builder turn,
- Calling Studio MCP concurrently from Orchestrator or Reviewer corrupts viewport state or drops connections,
- Rewriting `.rbxl` binary parsers from scratch inside an ephemeral Codex Pass 2 wastes 10–15 minutes per run.

## What `profile.json` Enforces

1. **Strict Single-Writer Studio MCP (`studio_mcp.example.json`):** Only Builder attaches `Roblox_Studio`, trimmed down to **5 core Studio tools** (`execute_luau`, `screen_capture`, `save_place`, `get_studio_state`, `list_roblox_studios`) while explicitly blocking **45 unused/risky tools** (including `open_cloud_invoke`, `close_place`, `open_place`, `start_stop_play`).
2. **Physical Zero-Studio-MCP Reviewer:** Codex runs with `--ignore-user-config` + `-c windows.sandbox="unelevated"` + `-s read-only --ephemeral`, guaranteeing `Roblox_Studio` MCP is physically unavailable to the Reviewer while still allowing local `lune` and `python` inspection of saved `.rbxl` files.
3. **Adaptive 3D Workload Signals:** Distinguishes lightweight visual/foliage/color micro-fixes (`low`, `\$4` cap) from heavy 3D rail/turnout/spline/bridge/voxel geometry (`medium`, `\$12` cap) and full-district rebuilds (`high`, `\$20` cap).
4. **Local-Only Safety Guards:** Forbids tracking `*.rbxl` / `*.rbxlx` in Git and defers Play Solo FPS benchmarking to dedicated QA passes.

## Studio Viewport Tip

Roblox Studio pauses 3D frame rendering when minimized (producing blank grey screenshots). Keep Studio **Maximized** (covering it via `Alt+Tab` or moving it maximized to Windows Virtual Desktop 2 keeps rendering alive). After camera teleports across large worlds, wait ~3–4 seconds for Terrain LOD to settle before `screen_capture`.

## Usage

```bash
# 1. Copy studio_mcp.example.json -> studio_mcp.json (adjust mcp.bat path if needed)
# 2. Dry-run Builder with adaptive effort
python core/orchestrator.py builder \
  --prompt path/to/brief.md \
  --out-dir path/to/qa_run \
  --workdir /path/to/roblox/repo \
  --profile adapters/roblox-studio/profile.json \
  --ledger .triad-runs/ledger.jsonl \
  --dry-run

# 3. Pack neutral Studio captures into 1024-1280px JPEGs + 1-turn contact sheet
python core/make_contact_sheet.py \
  --inputs shot1.jpg=studio_01.jpg shot2.jpg=studio_02.jpg \
  --out-dir path/to/qa_run/neutral_views \
  --max-width 1280 --cols 4

# 4. Run Pass 1 Visual & Pass 2 Binary Reviewer (isolated, 0 Studio MCP)
python core/orchestrator.py reviewer \
  --prompt path/to/pass1_prompt.md \
  --out-dir path/to/qa_run \
  --pass visual \
  --workdir /path/to/roblox/repo \
  --profile adapters/roblox-studio/profile.json \
  --images path/to/qa_run/neutral_views/studio_01.jpg path/to/qa_run/neutral_views/studio_02.jpg \
  --ledger .triad-runs/ledger.jsonl
```

For Pass 2 on `.rbxl` places, pair `core/diff_guard.py` with a repo-owned read-only [Lune](https://lune-org.github.io/docs) verifier script (`lune run <your_rbxl_audit.luau> -- <current.rbxl> <backup.rbxl>`) so the Reviewer inspects the script once and executes it in seconds.
