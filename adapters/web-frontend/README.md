# Web Frontend Adapter (React / TypeScript / Vite)

**Status:** Based on real multi-pass web application workflows (React + TypeScript + Vite SPAs with unit tests, static prerender/bundle builds, and isolated browser visual QA).

## Why This Adapter Exists

Frontend changes fail in two distinct ways that single-pass checks routinely miss:
1. **Visual & conditional-state regressions** — layout clipping on narrow mobile viewports, broken focus/hover contrast, chart overflow, or conditional UI elements (such as error-recovery links) appearing prematurely on initial render instead of only after a user triggers the error state.
2. **Build, type, and contract regressions** — unit tests passing in jsdom/Vitest while `vite build` / TypeScript compilation or static prerendering fails, or frontend API types drifting from backend OpenAPI/JSON payloads.

Separating **Builder** (code + unit tests + build) from **Orchestrator** (neutral browser capture) and **Independent Reviewer** (Pass 1 pure visual diff, Pass 2 read-only technical & build audit) prevents Builder self-reports from hiding UI defects while keeping browser tooling and deployment credentials physically out of the Builder and Reviewer CLIs.

---

## Isolation Boundaries Enforced by `profile.json`

1. **Lean Single-Writer Builder (`mcp_config: null`, `strict_mcp: true`, `no_chrome: true`, `disable_slash_commands: true`):**
   - Grants only local filesystem and shell tools (`Read`, `Write`, `Edit`, `Bash`, `Glob`, `Grep`) so the Builder edits components/tests and runs `npm test` + `npm run build` locally.
   - Mechanically excludes browser automation MCPs, cloud/CDN deployment MCPs, `WebFetch`, `WebSearch`, and user slash commands/skills.
2. **Orchestrator-Owned Isolated Browser Capture (Between Builder and Pass 1):**
   - Only the Orchestrator drives a browser to capture neutral screenshots — **only when UI/frontend files actually changed** (skip browser launch for backend-only, API-only, or docs-only work).
   - Prefer native Chrome DevTools browser automation when a local GUI/DevTools session is available; on headless Linux hosts without a GUI, fall back to an isolated headless CLI browser session (e.g., `agent-browser --session <unique-run-id> --idle-timeout 5m ...`) and **always close that session explicitly** (`agent-browser --session <unique-run-id> close`) once captures complete.
   - Always check browser console errors and failed network requests (`4xx`/`5xx`) alongside screenshots.
3. **Physical Zero-MCP Independent Reviewer (`--ignore-user-config`, `-s read-only --ephemeral`):**
   - **Pass 1 (`--pass visual`, `max_images: 6`):** Receives only resized neutral captures (desktop + mobile + key interactive states) with neutral state labels (`view_01_desktop_initial.jpg`, `view_02_mobile_initial.jpg`, `view_03_desktop_error_state.jpg`) — zero Builder self-reports or test logs.
   - **Pass 2 (`--pass binary`, `0` images):** Runs `core/diff_guard.py` and/or `adapters/web-frontend/verifier.py`, audits connected components/API client types/a11y semantics, and verifies zero forbidden artifacts (`.env*`, `dist/`, `node_modules/`) are tracked in Git.
4. **Adaptive Web Effort Signals (`--tier auto`):**
   - `low` (`$4` cap): CSS tweaks, copy/text/i18n/translation fixes, spacing/padding/margin, contrast, icons, tooltips, badges, placeholders, hover polish.
   - `medium` (`$12` cap): responsive layouts, state management, API client/OpenAPI alignment, accessibility (`a11y`) & keyboard navigation, form validation, auth/OAuth flows, SSE/streaming UI, charts, modals, routing, hydration/prerender/bundle fixes.
   - `high` (`$20` cap): full-app redesigns, design system overhauls, framework or SSR migrations, or explicit escalation (`--escalated-from medium`).

---

## Real Workflow (End-to-End)

### 1. Run Builder with adaptive effort (dry-run shown)
```bash
python core/orchestrator.py builder \
  --prompt path/to/brief.md \
  --out-dir .triad-runs/web_pass \
  --workdir /path/to/your-web-repo \
  --profile adapters/web-frontend/profile.json \
  --ledger .triad-runs/ledger.jsonl \
  --dry-run
```

### 2. Capture neutral multi-viewport & multi-state screenshots (Orchestrator)
Capture both initial and post-interaction states (for example, desktop `1280x800`, mobile `390x844`, and any error/modal state changed by the brief) against a local dev/preview server (`http://localhost:5173`) or public non-PII staging route using an isolated browser session, then close the session and pack the captures:

```bash
python core/make_contact_sheet.py \
  --inputs raw_desktop_init.png=view_01_desktop_initial.jpg \
           raw_mobile_init.png=view_02_mobile_initial.jpg \
           raw_desktop_error.png=view_03_desktop_error.jpg \
  --out-dir .triad-runs/web_pass/neutral_views \
  --max-width 1280 --cols 3
```

Inspect `.triad-runs/web_pass/neutral_views/contact_sheet.jpg` in **1 Orchestrator turn** to confirm framing before invoking Pass 1.

### 3. Run Pass 1 Visual / UX Review (`<= 6` neutral images, 0 MCPs)
```bash
python core/orchestrator.py reviewer \
  --prompt templates/reviewer_pass1_visual.md \
  --out-dir .triad-runs/web_pass \
  --pass visual \
  --workdir /path/to/your-web-repo \
  --profile adapters/web-frontend/profile.json \
  --images .triad-runs/web_pass/neutral_views/view_01_desktop_initial.jpg \
           .triad-runs/web_pass/neutral_views/view_02_mobile_initial.jpg \
           .triad-runs/web_pass/neutral_views/view_03_desktop_error.jpg \
  --ledger .triad-runs/ledger.jsonl
```

### 4. Run Pass 2 Technical, Build & Guard Audit (0 images, read-only)
Run the transparent verifiers directly or let Pass 2 invoke them:

```bash
# Git hygiene + forbidden tracked globs + protected paths + npm test && npm run build
python core/diff_guard.py \
  --repo /path/to/your-web-repo \
  --profile adapters/web-frontend/profile.json \
  --run-verifier

# Optional standalone read-only frontend package/script/env verifier (for monorepo subdirs like web/)
python adapters/web-frontend/verifier.py \
  --web-dir /path/to/your-web-repo/web \
  --run-tests --run-build
```

Then run Pass 2 Reviewer:
```bash
python core/orchestrator.py reviewer \
  --prompt templates/reviewer_pass2_technical.md \
  --out-dir .triad-runs/web_pass \
  --pass binary \
  --workdir /path/to/your-web-repo \
  --profile adapters/web-frontend/profile.json \
  --ledger .triad-runs/ledger.jsonl
```

---

## Observed Caveats & Operational Notes

- **Headless Linux hosts without Chrome GUI:** If a native Chrome DevTools browser harness is unavailable, an isolated headless CLI session (`agent-browser --session <unique-name> --idle-timeout 5m`) works reliably, but **must be explicitly closed** afterward so Chromium processes do not stay resident in memory.
- **Unit tests do not prove bundle/prerender health:** Always require both unit tests (`npm test`) and a full production build (`npm run build`, including `tsc` and any static prerender script). Re-verify rendered DOM after container/asset rebuilds so stale `dist/` output is never mistaken for deployed code.
- **Test conditional UI states explicitly:** Capturing only initial page load misses state-gated defects (such as validation/recovery prompts showing too early or failing to appear after a rejected submission). Capture both the clean initial state and the triggered state.
- **Skip browser launches when UI is untouched:** Backend-only, schema-only, or documentation-only changes do not need Pass 1 visual captures; run Pass 2 technical verification only.
- **Zero PII or credentials in captures/logs:** Never screenshot authenticated production screens containing real user data, cookies, or tokens, and never commit `.triad-runs/` captures or `.env*` files.
- **Monorepo note (`web/` subdirectory):** When the frontend lives in a subdirectory (e.g., `web/`), set `verifier.command` in your project copy of `profile.json` to `cd web && npm test && npm run build` (or run `adapters/web-frontend/verifier.py --web-dir web --run-tests --run-build`).
- **Telemetry:** Track actual cost/token efficiency on your own repository via `--ledger .triad-runs/ledger.jsonl` and `python core/orchestrator.py ledger --ledger .triad-runs/ledger.jsonl`.
