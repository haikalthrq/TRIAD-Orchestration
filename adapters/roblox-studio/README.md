# Roblox Studio Adapter (Production-Verified)

**Status:** Verified in production across multi-pass 5×5 km 3D world-building (`84 MB` local `.rbxl` place).

## Why This Adapter Exists

Roblox Studio workflows expose **50+ MCP tools** (asset generators, cloud deploy, playtest controls, plugin GUI hooks) and require strict single-writer safety on local `.rbxl` places. Without isolation:
- Loading 45 unused Studio tools + 100+ user slash commands/skills bloats every Builder turn,
- Calling Studio MCP concurrently from Orchestrator or Reviewer corrupts viewport state or drops connections,
- Rewriting `.rbxl` binary parsers from scratch inside an ephemeral Codex Pass 2 wastes 10–15 minutes per run.

## What `profile.json` Enforces

1. **Strict Single-Writer Studio MCP (`studio_mcp.example.json`):** Only Builder attaches `Roblox_Studio`, trimmed down to **5 core Studio tools** (`execute_luau`, `screen_capture`, `save_place`, `get_studio_state`, `list_roblox_studios`) while explicitly blocking **45 unused/risky tools** (including `open_cloud_invoke`, `close_place`, `open_place`, `start_stop_play`).
2. **Per-Pass Isolated Reviewer + Declarative Fallback (Zero Studio MCP):**
   - **Pass 1 Visual (`--pass visual`):** Codex CLI (`gpt-6.3-astra`, adaptive `medium`–`high`) runs with `--ignore-user-config` + `-c windows.sandbox="unelevated"` + `-s read-only --ephemeral`, guaranteeing `Roblox_Studio` MCP is physically unavailable (with declarative `--use-fallback` → `claude-opus-5-6` if Codex hits quota).
   - **Pass 2 Binary (`--pass binary`):** Claude CLI (`claude-sonnet-5-6`, adaptive `low`–`high`) runs in `--safe-mode --permission-mode plan --strict-mcp-config` with `Write/Edit` disallowed and TRIAD post-run workspace mutation checks (with declarative `--use-fallback` → `gpt-6.3-astra`), saving cross-vendor Codex quota while retaining full `.rbxl` forensics.
3. **Adaptive 3D Workload Signals & Execution Modes (`--mode playtest`):** Distinguishes lightweight visual/foliage/color micro-fixes (`low`) from heavy 3D rail/turnout/spline/bridge/voxel geometry (`medium`) and full-district rebuilds (`high`) on flagship 3D Builder models (`claude-opus-5-6`; empirical 3D builds showed smaller models fail multi-system spatial layout despite passing binary checks). For Play Solo QA, walkability, and FPS benchmarking — still inside the Executor role of TRIAD (no 4th agent role!) — pass `--mode playtest` to switch automatically to a cost-efficient model (`claude-sonnet-5-6`, adaptive `low`–`high`), enable `start_stop_play`, `character_navigation`, and `get_console_output`, and **physically block `save_place` and `Edit`** so playtesters cannot overwrite `.rbxl`.
4. **Local-Only Safety Guards & Mirrored-CFrame P0 Gate:** Forbids tracking `*.rbxl` / `*.rbxlx` in Git, defers Play Solo FPS benchmarking to dedicated `--mode playtest` QA passes, and catches negative-determinant / NaN `BasePart` CFrames (`det < 0`, which corrupt Roblox Client quaternion replication and create invisible collisions in Play Solo) in `rbxl_streaming_audit.py`.

## Studio Viewport & Low-RAM Pass 2 Tips

- **Viewport Rendering:** Roblox Studio pauses 3D frame rendering when minimized (producing blank grey screenshots). Keep Studio **Maximized** (covering it via `Alt+Tab` or moving it maximized to Windows Virtual Desktop 2 keeps rendering alive). After camera teleports across large worlds, settle `workspace.CurrentCamera` for **10–12 seconds** (`task.wait(1)` loop) so Terrain LOD streams to full detail before `screen_capture` (preventing false-positive coarse-LOD grass/road-cut artifacts).
- **Low-RAM Pass 2 Binary Audits (16 GB hosts):** Never deserialize two `80+ MB` `.rbxl` files simultaneously in one Lune process (`3–5 GB` RAM spike), and run Pass 1 and Pass 2 **sequentially**. Use `adapters/roblox-studio/rbxl_streaming_audit.py` to cache immutable backups once into `< 30 KB` JSON manifests (`manifest` subcommand) and audit the active `.rbxl` against that manifest (`audit` subcommand, ~4×–7× lower RAM, full `O(1)`-RAM `SmoothGrid` custom-slot scanning, 1-indexed binary CFrame orientation decoding, `MirroredCF = 0` P0 detection for `det < 0` / NaN matrices, and explicit `geometry_fp` vs `full_fp` color-only separation).

## Usage

```bash
# 1. Copy studio_mcp.example.json -> studio_mcp.json (adjust mcp.bat path if needed)
# 2. Dry-run Builder (Opus 5.6, adaptive low..high) & Play Solo QA (Sonnet 5.6, save_place blocked)
triad builder \
  --prompt path/to/brief.md \
  --out-dir path/to/qa_run \
  --workdir /path/to/roblox/repo \
  --profile adapters/roblox-studio/profile.json \
  --ledger .triad-runs/ledger.jsonl \
  --dry-run

triad builder --mode playtest \
  --prompt path/to/playtest_brief.md \
  --out-dir path/to/qa_run \
  --workdir /path/to/roblox/repo \
  --profile adapters/roblox-studio/profile.json \
  --ledger .triad-runs/ledger.jsonl \
  --dry-run

# 3. Pack neutral Studio captures into 1024-1280px JPEGs + 1-turn contact sheet
triad contact-sheet \
  --inputs shot1.jpg=studio_01.jpg shot2.jpg=studio_02.jpg \
  --out-dir path/to/qa_run/neutral_views \
  --max-width 1280 --cols 4

# 4. Run Pass 1 Visual (Codex medium..high) & Pass 2 Binary (Claude Sonnet low..high, zero MCP)
#    Add --use-fallback if either vendor hits quota; follow-up passes auto-switch to --scope delta!
triad reviewer --pass visual \
  --prompt path/to/pass1_prompt.md \
  --out-dir path/to/qa_run \
  --workdir /path/to/roblox/repo \
  --profile adapters/roblox-studio/profile.json \
  --images path/to/qa_run/neutral_views/studio_01.jpg path/to/qa_run/neutral_views/studio_02.jpg \
  --ledger .triad-runs/ledger.jsonl

triad reviewer --pass binary \
  --prompt path/to/pass2_prompt.md \
  --out-dir path/to/qa_run \
  --workdir /path/to/roblox/repo \
  --profile adapters/roblox-studio/profile.json \
  --ledger .triad-runs/ledger.jsonl
```

For Pass 2 on `.rbxl` places, pair `core/diff_guard.py` with `adapters/roblox-studio/rbxl_streaming_audit.py` (using cached `< 30 KB` JSON baseline manifests for immutable backups so Pass 2 streams only the active `.rbxl` file):

```bash
# Cache an immutable backup once (< 30 KB JSON manifest)
python adapters/roblox-studio/rbxl_streaming_audit.py manifest backups/pre_edit.rbxl \
  --protected-subtrees Plaza=Workspace.Town.Plaza,Roundabout=Workspace.Town.Roundabout \
  --out backups/pre_edit.manifest.json

# Audit active .rbxl against the cached manifest (optional --allow-color-only for approved recolors)
python adapters/roblox-studio/rbxl_streaming_audit.py audit place.rbxl \
  --baseline backups/pre_edit.manifest.json \
  --protected-subtrees Plaza=Workspace.Town.Plaza,Roundabout=Workspace.Town.Roundabout \
  --allow-color-only Plaza
```

Use [Lune](https://lune-org.github.io/docs) (strictly 1 `.rbxl` per short-lived subprocess) only when Luau-specific inspection is needed beyond the streaming binary audit.
