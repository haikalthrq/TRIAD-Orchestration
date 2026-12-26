#!/usr/bin/env python3
"""Deterministic, zero-dependency SVG chart generator for TRIAD-Orchestration README.

Generates crisp Light & Dark mode vector SVGs under `docs/assets/` directly from
verified 7-day production telemetry (5,535 logged turns across 3 CLI engines).
Zero external dependencies (Python 3.10+ stdlib only).
"""
from __future__ import annotations

import html
import pathlib
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "docs" / "assets"

FONT_SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Roboto, Helvetica, Arial, sans-serif"
FONT_MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace"

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0d1117",
        "card_border": "#30363d",
        "panel": "#161b22",
        "panel_border": "#262c36",
        "text": "#f0f6fc",
        "muted": "#8b949e",
        "subtle": "#6e7681",
        "grid": "#21262d",
        "track": "#21262d",
        "before_bar": "#484f58",
        "emerald": "#3fb950",
        "emerald_bg": "#12261e",
        "emerald_border": "#238636",
        "blue": "#58a6ff",
        "blue_bg": "#121d2f",
        "blue_border": "#1f6feb",
        "violet": "#a371f7",
        "amber": "#e3b341",
        "amber_bg": "#272115",
        "amber_border": "#9e6a03",
        "coral": "#f85149",
        "coral_bg": "#2c1618",
        "coral_border": "#da3633",
        "eyebrow_bg": "#161b22",
        "eyebrow_text": "#58a6ff",
        "eyebrow_border": "#30363d",
    },
    "light": {
        "bg": "#ffffff",
        "card_border": "#d0d7de",
        "panel": "#f6f8fa",
        "panel_border": "#d8dee4",
        "text": "#1f2328",
        "muted": "#59636e",
        "subtle": "#6e7781",
        "grid": "#eaeef2",
        "track": "#eaeef2",
        "before_bar": "#8c959f",
        "emerald": "#1a7f37",
        "emerald_bg": "#dafbe1",
        "emerald_border": "#4ac26b",
        "blue": "#0969da",
        "blue_bg": "#ddf4ff",
        "blue_border": "#54aeff",
        "violet": "#8250df",
        "amber": "#bf8700",
        "amber_bg": "#fff8c5",
        "amber_border": "#d4a72c",
        "coral": "#cf222e",
        "coral_bg": "#ffebe9",
        "coral_border": "#ff8182",
        "eyebrow_bg": "#ddf4ff",
        "eyebrow_text": "#0969da",
        "eyebrow_border": "#54aeff",
    },
}


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def svg_wrap(width: int, height: int, body: str, t: dict[str, str], title: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{esc(title)}">\n'
        f"  <title>{esc(title)}</title>\n"
        f"  <style>\n"
        f"    .sans {{ font-family: {FONT_SANS}; }}\n"
        f"    .mono {{ font-family: {FONT_MONO}; }}\n"
        f"  </style>\n"
        f'  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="14" '
        f'fill="{t["bg"]}" stroke="{t["card_border"]}"/>\n'
        f"{body}\n"
        f"</svg>\n"
    )


def header_block(
    eyebrow: str,
    title: str,
    subtitle: str,
    t: dict[str, str],
    eyebrow_w: int = 230,
) -> str:
    return "\n".join(
        [
            f'  <rect x="28" y="22" width="{eyebrow_w}" height="22" rx="11" '
            f'fill="{t["eyebrow_bg"]}" stroke="{t["eyebrow_border"]}"/>',
            f'  <text x="{28 + eyebrow_w / 2:.1f}" y="36.5" text-anchor="middle" class="mono" '
            f'font-size="10.5" font-weight="600" letter-spacing="0.5" fill="{t["eyebrow_text"]}">{esc(eyebrow)}</text>',
            f'  <text x="28" y="69" class="sans" font-size="20" font-weight="700" fill="{t["text"]}">{esc(title)}</text>',
            f'  <text x="28" y="89" class="sans" font-size="12.5" fill="{t["muted"]}">{esc(subtitle)}</text>',
        ]
    )


def render_triad_savings(theme_name: str) -> str:
    t = THEMES[theme_name]
    w, h = 920, 488

    rows: list[dict[str, Any]] = [
        {
            "label": "Builder Cost / Pass",
            "sub": "Claude CLI · 228–281 → 34 turns · 45 unused MCPs stripped",
            "before_ratio": 1.0,
            "after_ratio": 0.08,
            "before_val": "$15.45–$20.95",
            "after_val": "$1.29",
            "delta": "-92% cost",
        },
        {
            "label": "Reviewer Pass 1 (Visual)",
            "sub": "Codex CLI · --ignore-user-config · 4 → 0 hooks & MCPs",
            "before_ratio": 1.0,
            "after_ratio": 8815 / 40530,
            "before_val": "40,530 tok (3m 09s)",
            "after_val": "8,815 tok (25.7s)",
            "delta": "-78% tokens",
        },
        {
            "label": "Reviewer Pass 2 (Technical)",
            "sub": "Codex CLI · transparent repo verifier + delta scope",
            "before_ratio": 1.0,
            "after_ratio": 29281 / 108691,
            "before_val": "108,691 tok (14m 02s)",
            "after_val": "29,281 tok (8m 10s)",
            "delta": "-73% tokens",
        },
        {
            "label": "Orchestrator Image Reads",
            "sub": "2.45 MB raw captures → 336 KB (-86%) 1-turn contact sheet",
            "before_ratio": 1.0,
            "after_ratio": 1 / 9.5,
            "before_val": "9–10 sequential reads",
            "after_val": "1 contact sheet",
            "delta": "-89% reads",
        },
        {
            "label": "Orchestrator Cycle Turns",
            "sub": "Fresh input -49% to -84% (pair w/ Rule 5 <200k ctx)",
            "before_ratio": 1.0,
            "after_ratio": 25 / 42.0,
            "before_val": "39–45 turns",
            "after_val": "25 turns",
            "delta": "-40% turns",
        },
    ]

    parts = [
        header_block(
            "SINGLE-CYCLE MEASURED DELTA",
            "Before vs. After TRIAD Optimization",
            "Measured on an 84 MB 3D/codebase repository · Same model families · Zero quality regression",
            t,
            eyebrow_w=228,
        ),
        # Legend (top-right)
        f'  <rect x="668" y="66" width="12" height="12" rx="3" fill="{t["before_bar"]}"/>',
        f'  <text x="686" y="76" class="sans" font-size="11.5" fill="{t["muted"]}">Before TRIAD</text>',
        f'  <rect x="786" y="66" width="12" height="12" rx="3" fill="{t["emerald"]}"/>',
        f'  <text x="804" y="76" class="sans" font-size="11.5" font-weight="600" fill="{t["text"]}">With TRIAD</text>',
        f'  <line x1="28" y1="106" x2="{w - 28}" y2="106" stroke="{t["grid"]}"/>',
    ]

    bar_x = 320
    max_bar_w = 290
    y0 = 122
    row_h = 66

    for idx, r in enumerate(rows):
        ry = y0 + idx * row_h
        if idx > 0:
            parts.append(f'  <line x1="28" y1="{ry - 9}" x2="{w - 28}" y2="{ry - 9}" stroke="{t["grid"]}"/>')
        bw_before = int(round(max_bar_w * r["before_ratio"]))
        bw_after = max(14, int(round(max_bar_w * r["after_ratio"])))

        # Left label
        parts.append(
            f'  <text x="28" y="{ry + 16}" class="sans" font-size="13.5" font-weight="600" fill="{t["text"]}">{esc(r["label"])}</text>'
        )
        parts.append(
            f'  <text x="28" y="{ry + 35}" class="sans" font-size="10.8" fill="{t["muted"]}">{esc(r["sub"])}</text>'
        )

        # Before bar
        parts.append(
            f'  <rect x="{bar_x}" y="{ry + 3}" width="{bw_before}" height="15" rx="4" fill="{t["before_bar"]}"/>'
        )
        parts.append(
            f'  <text x="{bar_x + bw_before + 9}" y="{ry + 14.5}" class="mono" font-size="11" fill="{t["muted"]}">{esc(r["before_val"])}</text>'
        )

        # After bar
        parts.append(
            f'  <rect x="{bar_x}" y="{ry + 24}" width="{bw_after}" height="15" rx="4" fill="{t["emerald"]}"/>'
        )
        parts.append(
            f'  <text x="{bar_x + bw_after + 9}" y="{ry + 35.5}" class="mono" font-size="11.5" font-weight="700" fill="{t["emerald"]}">{esc(r["after_val"])}</text>'
        )

        # Right delta pill
        px, pw = 782, 110
        parts.append(
            f'  <rect x="{px}" y="{ry + 8}" width="{pw}" height="28" rx="14" '
            f'fill="{t["emerald_bg"]}" stroke="{t["emerald_border"]}"/>'
        )
        parts.append(
            f'  <text x="{px + pw / 2:.1f}" y="{ry + 26}" text-anchor="middle" class="mono" '
            f'font-size="11.5" font-weight="700" fill="{t["emerald"]}">{esc(r["delta"])}</text>'
        )

    # Footer
    parts.append(f'  <line x1="28" y1="{h - 38}" x2="{w - 28}" y2="{h - 38}" stroke="{t["grid"]}"/>')
    parts.append(
        f'  <text x="28" y="{h - 17}" class="sans" font-size="11" fill="{t["subtle"]}">'
        "Source: production CLI stream logs &amp; JSONL telemetry ledgers (plan-equivalent USD; $0.00 direct API billed). Bar widths normalized per metric.</text>"
    )

    return svg_wrap(w, h, "\n".join(parts), t, "Before vs After TRIAD Optimization")


def render_context_depth_cliff(theme_name: str) -> str:
    t = THEMES[theme_name]
    w, h = 920, 500

    buckets = [
        {"label": "<100k", "pct": 3.6, "usd_t": "$0.066/t", "turns": "234 turns", "color": t["emerald"]},
        {"label": "100k–200k", "pct": 10.0, "usd_t": "$0.087/t", "turns": "490 turns", "color": t["emerald"]},
        {"label": "200k–350k", "pct": 26.7, "usd_t": "$0.142/t", "turns": "800 turns", "color": t["amber"]},
        {"label": "350k–500k", "pct": 55.6, "usd_t": "$0.211/t", "turns": "1,120 turns", "color": t["coral"]},
        {"label": ">=500k", "pct": 4.2, "usd_t": "$0.244/t", "turns": "73 turns", "color": t["coral"]},
    ]

    parts = [
        header_block(
            "7-DAY ORCHESTRATOR TELEMETRY · 2,717 TURNS · 821.5M TOKENS",
            "The 86.5% Context-Depth Cliff",
            "Share of total plan-equivalent spend & cost/turn across conversation depth buckets",
            t,
            eyebrow_w=432,
        ),
    ]

    # 3 KPI callout cards
    kpis = [
        ("86.5%", 92, "of spend > 200k tok/turn", "$367.81 of $425.70 burned in deep threads", t["coral"], t["coral_bg"], t["coral_border"]),
        ("3.2×", 74, "cost/turn jump in deep chats", "$0.066/t (<100k) → $0.211/t (350k–500k)", t["amber"], t["amber_bg"], t["amber_border"]),
        ("33.2%", 92, "from 6.5% cache-miss turns", "176 turns (>=50k uncached) = $141.34 (10× rate)", t["coral"], t["coral_bg"], t["coral_border"]),
    ]
    for i, (big, lbl_dx, lbl, sub, col, bg, bdr) in enumerate(kpis):
        kx = 28 + i * 294
        kw = 276
        ky = 106
        parts.extend(
            [
                f'  <rect x="{kx}" y="{ky}" width="{kw}" height="64" rx="10" fill="{bg}" stroke="{bdr}"/>',
                f'  <text x="{kx + 14}" y="{ky + 29}" class="mono" font-size="21" font-weight="700" fill="{col}">{esc(big)}</text>',
                f'  <text x="{kx + lbl_dx}" y="{ky + 26}" class="sans" font-size="11.5" font-weight="600" fill="{t["text"]}">{esc(lbl)}</text>',
                f'  <text x="{kx + 14}" y="{ky + 50}" class="sans" font-size="10.5" fill="{t["muted"]}">{esc(sub)}</text>',
            ]
        )

    # Plot area
    px0, px1 = 74, 884
    py_top, py_bot = 212, 412
    plot_h = py_bot - py_top
    max_pct = 60.0

    # Gridlines 0..60%
    for tick in (0, 15, 30, 45, 60):
        gy = py_bot - (tick / max_pct) * plot_h
        dash = "" if tick == 0 else ' stroke-dasharray="3 4"'
        parts.append(f'  <line x1="{px0}" y1="{gy:.1f}" x2="{px1}" y2="{gy:.1f}" stroke="{t["grid"]}"{dash}/>')
        parts.append(
            f'  <text x="{px0 - 10}" y="{gy + 4:.1f}" text-anchor="end" class="mono" font-size="10.5" fill="{t["subtle"]}">{tick}%</text>'
        )

    # Bars
    col_w = (px1 - px0) / len(buckets)
    bar_w = 88
    for i, b in enumerate(buckets):
        cx = px0 + col_w * (i + 0.5)
        bh = max(6.0, (b["pct"] / max_pct) * plot_h)
        bx = cx - bar_w / 2
        by = py_bot - bh
        parts.append(f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w}" height="{bh:.1f}" rx="6" fill="{b["color"]}"/>')
        # Pct + cost/turn above bar
        parts.append(
            f'  <text x="{cx:.1f}" y="{by - 20:.1f}" text-anchor="middle" class="mono" font-size="13" font-weight="700" fill="{t["text"]}">{b["pct"]:.1f}%</text>'
        )
        parts.append(
            f'  <text x="{cx:.1f}" y="{by - 6:.1f}" text-anchor="middle" class="mono" font-size="10.8" fill="{b["color"]}">{esc(b["usd_t"])}</text>'
        )
        # X-axis labels
        parts.append(
            f'  <text x="{cx:.1f}" y="{py_bot + 20}" text-anchor="middle" class="sans" font-size="12" font-weight="600" fill="{t["text"]}">{esc(b["label"])}</text>'
        )
        parts.append(
            f'  <text x="{cx:.1f}" y="{py_bot + 36}" text-anchor="middle" class="mono" font-size="10.2" fill="{t["muted"]}">{esc(b["turns"])}</text>'
        )

    # Vertical threshold line between bucket 1 (100k-200k) and bucket 2 (200k-350k)
    thresh_x = px0 + col_w * 2.0
    parts.extend(
        [
            f'  <line x1="{thresh_x:.1f}" y1="{py_top - 10}" x2="{thresh_x:.1f}" y2="{py_bot}" '
            f'stroke="{t["emerald"]}" stroke-width="1.8" stroke-dasharray="5 4"/>',
            f'  <rect x="{thresh_x - 132:.1f}" y="{py_top - 30}" width="264" height="22" rx="11" '
            f'fill="{t["emerald_bg"]}" stroke="{t["emerald_border"]}"/>',
            f'  <text x="{thresh_x:.1f}" y="{py_top - 15.5}" text-anchor="middle" class="sans" '
            f'font-size="11" font-weight="700" fill="{t["emerald"]}">Rule 5 Target: Compact / Handoff &lt;= 200k</text>',
        ]
    )

    # Footer honesty note
    parts.append(f'  <line x1="28" y1="{h - 38}" x2="{w - 28}" y2="{h - 38}" stroke="{t["grid"]}"/>')
    parts.append(
        f'  <text x="28" y="{h - 17}" class="sans" font-size="11" fill="{t["subtle"]}">'
        "Honesty note: -44% fewer turns inside a 352k-token thread kept raw USD flat ($2.70 → $2.78); resetting threads &lt;150k–200k unlocks ~45%+ real savings.</text>"
    )

    return svg_wrap(w, h, "\n".join(parts), t, "The 86.5% Context-Depth Cliff")


def render_quota_and_economics(theme_name: str) -> str:
    t = THEMES[theme_name]
    w, h = 920, 440

    parts = [
        header_block(
            "7-DAY MULTI-AGENT TELEMETRY · 5,535 TURNS · 3 CLI ENGINES",
            "Subscription Quota Offload & Asymmetric Engine Economics",
            "Why 3 quota pools prevent 5h/weekly lockouts & why Codex Reviewer runs high ↔ xhigh for pennies",
            t,
            eyebrow_w=424,
        ),
    ]

    # Left panel: Quota Offload
    lx, ly, lw, lh = 28, 108, 424, 286
    parts.extend(
        [
            f'  <rect x="{lx}" y="{ly}" width="{lw}" height="{lh}" rx="12" fill="{t["panel"]}" stroke="{t["panel_border"]}"/>',
            f'  <text x="{lx + 20}" y="{ly + 28}" class="sans" font-size="14.5" font-weight="700" fill="{t["text"]}">Daily Orchestrator Quota Load</text>',
            f'  <text x="{lx + 20}" y="{ly + 46}" class="sans" font-size="11.2" fill="{t["muted"]}">Solo flagship vs. TRIAD 3-pool offload (7-day workload)</text>',
            # Solo row
            f'  <text x="{lx + 20}" y="{ly + 80}" class="sans" font-size="12" font-weight="600" fill="{t["text"]}">Orchestrator Solo (Day 2)</text>',
            f'  <text x="{lx + lw - 20}" y="{ly + 80}" text-anchor="end" class="mono" font-size="11.5" font-weight="700" fill="{t["coral"]}">144.8M tok · 438 turns/day</text>',
            f'  <rect x="{lx + 20}" y="{ly + 89}" width="{lw - 40}" height="20" rx="5" fill="{t["track"]}"/>',
            f'  <rect x="{lx + 20}" y="{ly + 89}" width="{lw - 40}" height="20" rx="5" fill="{t["coral"]}"/>',
            # TRIAD row
            f'  <text x="{lx + 20}" y="{ly + 138}" class="sans" font-size="12" font-weight="600" fill="{t["text"]}">TRIAD Orchestrator (5-day avg)</text>',
            f'  <text x="{lx + lw - 20}" y="{ly + 138}" text-anchor="end" class="mono" font-size="11.5" font-weight="700" fill="{t["emerald"]}">57.9M tok · 194 turns/day</text>',
            f'  <rect x="{lx + 20}" y="{ly + 147}" width="{lw - 40}" height="20" rx="5" fill="{t["track"]}"/>',
            f'  <rect x="{lx + 20}" y="{ly + 147}" width="{int(round((lw - 40) * (57.9 / 144.8)))}" height="20" rx="5" fill="{t["emerald"]}"/>',
            # Badge
            f'  <rect x="{lx + 188}" y="{ly + 146}" width="132" height="22" rx="11" fill="{t["emerald_bg"]}" stroke="{t["emerald_border"]}"/>',
            f'  <text x="{lx + 254}" y="{ly + 160.5}" text-anchor="middle" class="mono" font-size="10.8" font-weight="700" fill="{t["emerald"]}">2.5× less quota</text>',
            # Takeaway box
            f'  <rect x="{lx + 20}" y="{ly + 186}" width="{lw - 40}" height="86" rx="8" fill="{t["bg"]}" stroke="{t["panel_border"]}"/>',
            f'  <text x="{lx + 32}" y="{ly + 207}" class="sans" font-size="11.2" font-weight="600" fill="{t["text"]}">Why 3 pools beat Solo on flat subscriptions:</text>',
            f'  <text x="{lx + 32}" y="{ly + 226}" class="sans" font-size="10.8" fill="{t["muted"]}">• Builder absorbed 2,422 heavy turns (436.8M tok)</text>',
            f'  <text x="{lx + 32}" y="{ly + 243}" class="sans" font-size="10.8" fill="{t["muted"]}">• Reviewer ran isolated QA on a 3rd quota pool</text>',
            f'  <text x="{lx + 32}" y="{ly + 261}" class="sans" font-size="10.8" fill="{t["emerald"]}">→ 2.5–3.5× slower 5h burst &amp; weekly exhaustion</text>',
        ]
    )

    # Right panel: Asymmetric Engine Economics
    rx, ry, rw, rh = 468, 108, 424, 286
    max_rate = 3.36
    bar_w_max = rw - 40
    engines = [
        ("Flagship Builder (claude)", "$3.36 / 1M", "$0.616/turn", 3.36, t["violet"]),
        ("Orchestrator (agy)", "$0.52 / 1M", "$0.157/turn", 0.52, t["blue"]),
        ("Independent Reviewer (codex)", "$0.30 / 1M", "$0.035/turn", 0.30, t["emerald"]),
    ]
    parts.extend(
        [
            f'  <rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" rx="12" fill="{t["panel"]}" stroke="{t["panel_border"]}"/>',
            f'  <text x="{rx + 20}" y="{ry + 28}" class="sans" font-size="14.5" font-weight="700" fill="{t["text"]}">Effective Cost per 1M Tokens</text>',
            f'  <text x="{rx + 20}" y="{ry + 46}" class="sans" font-size="11.2" fill="{t["muted"]}">7-day plan-equivalent unit economics across 3 engines</text>',
        ]
    )
    for i, (name, rate_lbl, turn_lbl, val, col) in enumerate(engines):
        ey = ry + 76 + i * 44
        bw = max(24, int(round(bar_w_max * (val / max_rate))))
        parts.extend(
            [
                f'  <text x="{rx + 20}" y="{ey}" class="sans" font-size="11.8" font-weight="600" fill="{t["text"]}">{esc(name)}</text>',
                f'  <text x="{rx + rw - 20}" y="{ey}" text-anchor="end" class="mono" font-size="11.2" font-weight="700" fill="{col}">{esc(rate_lbl)} ({esc(turn_lbl)})</text>',
                f'  <rect x="{rx + 20}" y="{ey + 7}" width="{bar_w_max}" height="14" rx="4" fill="{t["track"]}"/>',
                f'  <rect x="{rx + 20}" y="{ey + 7}" width="{bw}" height="14" rx="4" fill="{col}"/>',
            ]
        )
        if i == 2:
            parts.extend(
                [
                    f'  <rect x="{rx + 20 + bw + 12}" y="{ey + 3}" width="106" height="22" rx="11" fill="{t["emerald_bg"]}" stroke="{t["emerald_border"]}"/>',
                    f'  <text x="{rx + 20 + bw + 65}" y="{ey + 17.5}" text-anchor="middle" class="mono" font-size="10.5" font-weight="700" fill="{t["emerald"]}">11× cheaper</text>',
                ]
            )

    parts.extend(
        [
            f'  <rect x="{rx + 20}" y="{ry + 200}" width="{rw - 40}" height="72" rx="8" fill="{t["bg"]}" stroke="{t["panel_border"]}"/>',
            f'  <text x="{rx + 32}" y="{ry + 221}" class="sans" font-size="11.2" font-weight="600" fill="{t["text"]}">High-leverage QA economics:</text>',
            f'  <text x="{rx + 32}" y="{ry + 240}" class="sans" font-size="10.8" fill="{t["muted"]}">Codex Reviewer defaults to adaptive high ↔ xhigh</text>',
            f'  <text x="{rx + 32}" y="{ry + 258}" class="sans" font-size="10.8" fill="{t["emerald"]}">→ pennies/audit (~$0.03–$0.15) to prevent rework</text>',
        ]
    )

    # Footer
    parts.append(f'  <line x1="28" y1="{h - 38}" x2="{w - 28}" y2="{h - 38}" stroke="{t["grid"]}"/>')
    parts.append(
        f'  <text x="28" y="{h - 17}" class="sans" font-size="11" fill="{t["subtle"]}">'
        "Source: 5,535 logged turns (plan-equivalent rates, billing_mode=plan, $0.00 direct API billed). Reviewer isolation removes 73–78% token bloat.</text>"
    )

    return svg_wrap(w, h, "\n".join(parts), t, "Subscription Quota Offload and Asymmetric Engine Economics")


def generate_all(out_dir: pathlib.Path = ASSETS_DIR) -> list[pathlib.Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    charts = {
        "triad_savings": render_triad_savings,
        "context_depth_cliff": render_context_depth_cliff,
        "quota_and_economics": render_quota_and_economics,
    }
    written: list[pathlib.Path] = []
    for base, fn in charts.items():
        for theme in ("dark", "light"):
            target = out_dir / f"{base}_{theme}.svg"
            target.write_text(fn(theme), encoding="utf-8")
            written.append(target)
    return written


if __name__ == "__main__":
    paths = generate_all()
    for p in paths:
        print(f"WROTE {p} ({p.stat().st_size} bytes)")
