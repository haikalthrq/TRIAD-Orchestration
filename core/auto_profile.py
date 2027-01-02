#!/usr/bin/env python3
"""Deterministic, zero-token repository stack scanner & adaptive TRIAD profile generator.

Inspects real files on disk (manifests, lockfiles, scripts, directory layout) inside
any repository — including stacks without a dedicated TRIAD adapter and multi-stack
monorepos — to synthesize a tailored `.triad/profile.json`.

Strict honesty guarantee:
  - Never invents test/build commands that are not backed by real manifests/scripts on disk.
  - Zero external dependencies (Python 3.10+ stdlib only) and zero LLM tokens.
"""
from __future__ import annotations

import json
import pathlib
import re
from typing import Any

try:
    from core import capabilities as _capabilities
except ImportError:
    import capabilities as _capabilities  # type: ignore[no-redef]

TRIAD_ROOT = pathlib.Path(__file__).resolve().parent.parent

SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "out",
        "target",
        ".next",
        ".nuxt",
        ".vite",
        ".svelte-kit",
        ".triad-runs",
        ".ecc",
        "vendor",
        "Library",
        "Temp",
        "Obj",
        "Logs",
        "bin",
        "obj",
        "_backups",
    }
)

BASE_FORBIDDEN_GLOBS = [
    "*.env",
    ".env",
    "*/.env",
    ".env.local",
    "*/.env.local",
    ".env.production",
    "*/.env.production",
    ".env.production.local",
    "*/.env.production.local",
    ".env.development.local",
    "*/.env.development.local",
    ".env.staging",
    "*/.env.staging",
    "*.key",
    "*.pem",
]

DEFAULT_ALLOWED_TOOLS = ["Read", "Write", "Edit", "Bash", "Glob", "Grep"]
DEFAULT_CODE_DISALLOWED_TOOLS = ["WebFetch", "WebSearch", "NotebookEdit"]

FRONTEND_DEPS = frozenset(
    {
        "react",
        "react-dom",
        "vue",
        "svelte",
        "next",
        "nuxt",
        "astro",
        "vite",
        "@angular/core",
        "solid-js",
        "preact",
        "tailwindcss",
        "@sveltejs/kit",
        "@remix-run/react",
        "gatsby",
    }
)

PYTHON_UI_TOKENS = ("streamlit", "gradio", "nicegui", "reflex", "flet")
RUST_UI_TOKENS = ("tauri", "egui", "eframe", "bevy", "dioxus", "leptos", "iced", "slint")
STATIC_WEB_DIR_NAMES = frozenset({"web", "static", "public", "templates", "www", "frontend", "ui", "client"})


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _read_text_safe(path: pathlib.Path, max_bytes: int = 128_000) -> str:
    try:
        raw = path.read_bytes()[:max_bytes]
        return raw.decode("utf-8", errors="ignore")
    except OSError:
        return ""


def _read_json_safe(path: pathlib.Path) -> dict[str, Any] | None:
    try:
        data = json.loads(_read_text_safe(path))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _rel(repo: pathlib.Path, path: pathlib.Path) -> str:
    rel = path.relative_to(repo).as_posix()
    return "" if rel == "." else rel


def _iter_scan_dirs(repo: pathlib.Path, max_depth: int = 2) -> list[pathlib.Path]:
    """Return repo root and non-ignored subdirectories up to max_depth."""
    dirs: list[pathlib.Path] = [repo]
    queue: list[tuple[pathlib.Path, int]] = [(repo, 0)]
    while queue:
        cur, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        try:
            children = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for ch in children:
            if not ch.is_dir():
                continue
            if ch.name in SKIP_DIRS or ch.name.startswith("."):
                continue
            dirs.append(ch)
            queue.append((ch, depth + 1))
    return dirs


def _load_builtin_adapter(name: str) -> dict[str, Any] | None:
    cand = TRIAD_ROOT / "adapters" / name / "profile.json"
    if cand.is_file():
        return _read_json_safe(cand)
    return None


def _detect_node_pm(pkg_dir: pathlib.Path, repo: pathlib.Path) -> str:
    for d in (pkg_dir, repo):
        if (d / "pnpm-lock.yaml").is_file():
            return "pnpm"
        if (d / "yarn.lock").is_file():
            return "yarn"
        if (d / "bun.lockb").is_file() or (d / "bun.lock").is_file():
            return "bun"
        if (d / "package-lock.json").is_file():
            return "npm"
    return "npm"


def _format_node_cmd(pm: str, rel_dir: str, script: str) -> str:
    is_test = script == "test"
    if not rel_dir:
        if pm == "npm":
            return "npm test" if is_test else f"npm run {script}"
        if pm == "pnpm":
            return "pnpm test" if is_test else f"pnpm run {script}"
        if pm == "yarn":
            return "yarn test" if is_test else f"yarn {script}"
        return "bun test" if is_test else f"bun run {script}"
    if pm == "npm":
        return f"npm --prefix {rel_dir} test" if is_test else f"npm --prefix {rel_dir} run {script}"
    if pm == "pnpm":
        return f"pnpm --dir {rel_dir} test" if is_test else f"pnpm --dir {rel_dir} run {script}"
    if pm == "yarn":
        return f"yarn --cwd {rel_dir} test" if is_test else f"yarn --cwd {rel_dir} {script}"
    return f"bun --cwd {rel_dir} test" if is_test else f"bun --cwd {rel_dir} run {script}"


def _is_real_npm_script(val: str) -> bool:
    s = val.strip().lower()
    if not s:
        return False
    if "no test specified" in s and "exit 1" in s:
        return False
    return True


def _detect_roblox(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> dict[str, Any] | None:
    evidence: list[str] = []
    markers = ("default.project.json", "wally.toml", "rokit.toml", "selene.toml", "aftman.toml")
    for d in scan_dirs:
        for m in markers:
            p = d / m
            if p.is_file():
                evidence.append(_rel(repo, p))
    # Also check shallow .rbxl/.rbxlx (root + depth 1 such as working/)
    for pat in ("*.rbxl", "*.rbxlx"):
        for p in sorted(repo.glob(pat))[:3]:
            if p.is_file():
                evidence.append(_rel(repo, p))
        for p in sorted(repo.glob(f"*/{pat}"))[:3]:
            if p.is_file() and not any(part in SKIP_DIRS for part in p.parts):
                evidence.append(_rel(repo, p))
    evidence = _dedupe(evidence)
    if not evidence:
        return None
    watch = [e for e in evidence if e.endswith((".json", ".toml"))]
    return {
        "stack": "roblox-studio",
        "adapter": "roblox-studio",
        "visual": True,
        "evidence": evidence,
        "commands": [],
        "forbidden_globs": ["*.rbxl", "*.rbxlx", "working/*.rbxl", "working/*.rbxlx"],
        "watch_hashes": watch,
        "effort_signals": {
            "low": [r"\bconifer\b", r"\btree\b", r"\bfoliage\b", r"\breparent\b"],
            "medium": [r"\bturnout\b", r"\bsmoothgrid\b", r"\bviaduct\b", r"\btrackbed\b", r"\blune\b"],
            "high": [r"\bfull[- ]world rebuild\b", r"\bterrain regeneration\b"],
        },
        "notes": [
            "Roblox Studio detected: copy adapters/roblox-studio/studio_mcp.example.json and attach a read-only Lune or streaming Python .rbxl verifier."
        ],
    }


def _detect_node_packages(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for d in scan_dirs:
        pkg_file = d / "package.json"
        if not pkg_file.is_file():
            continue
        pkg = _read_json_safe(pkg_file)
        if not pkg:
            continue
        rel_dir = _rel(repo, d)
        prefix = f"{rel_dir}/" if rel_dir else ""
        deps = set()
        for key in ("dependencies", "devDependencies", "peerDependencies"):
            val = pkg.get(key)
            if isinstance(val, dict):
                deps.update(str(k).lower() for k in val.keys())
        scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}

        has_ui_dep = bool(deps & FRONTEND_DEPS)
        has_html_entry = (d / "index.html").is_file() and (d / "src").is_dir()
        is_frontend = has_ui_dep or has_html_entry

        pm = _detect_node_pm(d, repo)
        cmds: list[str] = []
        for sc in ("test", "typecheck", "build"):
            if sc in scripts and isinstance(scripts[sc], str) and _is_real_npm_script(scripts[sc]):
                cmds.append(_format_node_cmd(pm, rel_dir, sc))

        watch = [f"{prefix}package.json"]
        for cand in ("tsconfig.json", "vite.config.ts", "vite.config.js", "next.config.mjs", "next.config.ts", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"):
            if (d / cand).is_file():
                watch.append(f"{prefix}{cand}")

        if is_frontend:
            results.append(
                {
                    "stack": "web-frontend",
                    "adapter": "web-frontend",
                    "visual": True,
                    "evidence": [f"{prefix}package.json"],
                    "commands": cmds,
                    "forbidden_globs": [
                        "dist/*",
                        "*/dist/*",
                        "build/*",
                        "*/build/*",
                        ".vite/*",
                        "*/.vite/*",
                        ".next/*",
                        "*/.next/*",
                        "node_modules/*",
                        "*/node_modules/*",
                    ],
                    "watch_hashes": watch,
                    "effort_signals": {
                        "low": [r"\bcss\b", r"\bcopy\b", r"\bmargin\b", r"\bcontrast\b", r"\bicon\b", r"\btooltip\b", r"\bi18n\b", r"\bhover\b"],
                        "medium": [r"\bresponsive\b", r"\bstate management\b", r"\bapi client\b", r"\ba11y\b", r"\baccessibility\b", r"\bform validation\b", r"\brouting\b", r"\bhydration\b", r"\bbundle\b"],
                        "high": [r"\bdesign system overhaul\b", r"\bframework migration\b", r"\bfull[- ]app redesign\b", r"\bfrontend rewrite\b"],
                    },
                    "notes": [],
                }
            )
        else:
            results.append(
                {
                    "stack": "node-backend",
                    "adapter": None,
                    "visual": False,
                    "evidence": [f"{prefix}package.json"],
                    "commands": cmds,
                    "forbidden_globs": ["dist/*", "*/dist/*", "build/*", "*/build/*", "node_modules/*", "*/node_modules/*"],
                    "watch_hashes": watch,
                    "effort_signals": {
                        "low": [r"\blogging\b", r"\bdocs?\b", r"\bmessage\b"],
                        "medium": [r"\bapi\b", r"\bendpoint\b", r"\bmiddleware\b", r"\bdatabase\b", r"\bqueue\b", r"\bauth\b"],
                        "high": [r"\bservice rewrite\b", r"\bdatabase engine migration\b"],
                    },
                    "notes": [],
                }
            )
    return results


def _detect_python(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> dict[str, Any] | None:
    evidence: list[str] = []
    watch: list[str] = []
    cmds: list[str] = []
    visual = False
    markers = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "pytest.ini", "Pipfile")

    for d in scan_dirs:
        rel_dir = _rel(repo, d)
        prefix = f"{rel_dir}/" if rel_dir else ""
        dir_hits = [m for m in markers if (d / m).is_file()]
        tests_dir = d / "tests"
        has_py_tests = tests_dir.is_dir() and any(tests_dir.glob("test_*.py"))
        if not dir_hits and not (d == repo and has_py_tests):
            continue

        for m in dir_hits:
            evidence.append(f"{prefix}{m}")
            if m in ("pyproject.toml", "requirements.txt", "setup.cfg"):
                watch.append(f"{prefix}{m}")
        if has_py_tests and not dir_hits:
            first_test = sorted(tests_dir.glob("test_*.py"))[0]
            evidence.append(_rel(repo, first_test))
        for lock in ("uv.lock", "poetry.lock", "Pipfile.lock"):
            if (d / lock).is_file():
                watch.append(f"{prefix}{lock}")

        joined_txt = "\n".join(_read_text_safe(d / m).lower() for m in dir_hits)
        if any(tok in joined_txt for tok in PYTHON_UI_TOKENS):
            visual = True
        if ("django" in joined_txt or "flask" in joined_txt) and (d / "templates").is_dir():
            visual = True

        uses_pytest = (d / "pytest.ini").is_file() or ("pytest" in joined_txt)
        if uses_pytest and (has_py_tests or (d / "test").is_dir()):
            cmds.append(f"pytest {rel_dir}" if rel_dir else "pytest")
        elif has_py_tests:
            tpath = f"{prefix}tests"
            cmds.append(f"python -m unittest discover -s {tpath}")

    evidence = _dedupe(evidence)
    if not evidence:
        return None
    return {
        "stack": "python",
        "adapter": None,
        "visual": visual,
        "evidence": evidence,
        "commands": _dedupe(cmds),
        "forbidden_globs": [
            ".venv/*",
            "*/.venv/*",
            "venv/*",
            "*/venv/*",
            "__pycache__/*",
            "*/__pycache__/*",
            "*.pyc",
            "*.egg-info/*",
        ],
        "watch_hashes": _dedupe(watch),
        "effort_signals": {
            "low": [r"\bdocstring\b", r"\btyping\b", r"\bformat(?:ting)?\b", r"\bcli help\b"],
            "medium": [r"\basync\b", r"\bpipeline\b", r"\bapi\b", r"\bschema\b", r"\bdatabase\b", r"\bparser\b", r"\bperformance\b"],
            "high": [r"\barchitecture rewrite\b", r"\bstorage engine migration\b"],
        },
        "notes": [],
    }


def _detect_rust(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> dict[str, Any] | None:
    evidence: list[str] = []
    watch: list[str] = []
    cmds: list[str] = []
    visual = False
    for d in scan_dirs:
        cargo = d / "Cargo.toml"
        if not cargo.is_file():
            continue
        rel_dir = _rel(repo, d)
        prefix = f"{rel_dir}/" if rel_dir else ""
        # Skip workspace member crates if root Cargo.toml already exists
        if rel_dir and (repo / "Cargo.toml").is_file():
            continue
        evidence.append(f"{prefix}Cargo.toml")
        watch.append(f"{prefix}Cargo.toml")
        if (d / "Cargo.lock").is_file():
            watch.append(f"{prefix}Cargo.lock")
        txt = _read_text_safe(cargo).lower()
        if any(tok in txt for tok in RUST_UI_TOKENS):
            visual = True
        cmds.append(f"cargo test --manifest-path {prefix}Cargo.toml" if rel_dir else "cargo test")
    if not evidence:
        return None
    return {
        "stack": "rust",
        "adapter": None,
        "visual": visual,
        "evidence": evidence,
        "commands": cmds,
        "forbidden_globs": ["target/*", "*/target/*"],
        "watch_hashes": _dedupe(watch),
        "effort_signals": {
            "low": [r"\bclippy\b", r"\brustdoc\b", r"\berror message\b"],
            "medium": [r"\blifetime\b", r"\bunsafe\b", r"\basync\b", r"\btrait\b", r"\bserialization\b", r"\bconcurrency\b"],
            "high": [r"\bengine rewrite\b", r"\bmemory model overhaul\b"],
        },
        "notes": [],
    }


def _detect_go(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> dict[str, Any] | None:
    evidence: list[str] = []
    watch: list[str] = []
    cmds: list[str] = []
    for d in scan_dirs:
        gomod = d / "go.mod"
        if not gomod.is_file():
            continue
        rel_dir = _rel(repo, d)
        prefix = f"{rel_dir}/" if rel_dir else ""
        evidence.append(f"{prefix}go.mod")
        watch.append(f"{prefix}go.mod")
        if (d / "go.sum").is_file():
            watch.append(f"{prefix}go.sum")
        cmds.append(f"go test -C {rel_dir} ./..." if rel_dir else "go test ./...")
    if not evidence:
        return None
    return {
        "stack": "go",
        "adapter": None,
        "visual": False,
        "evidence": evidence,
        "commands": cmds,
        "forbidden_globs": ["bin/*", "*/bin/*"],
        "watch_hashes": _dedupe(watch),
        "effort_signals": {
            "low": [r"\bgodoc\b", r"\blint\b", r"\blogging\b"],
            "medium": [r"\bgoroutine\b", r"\bchannel\b", r"\bgrpc\b", r"\bhttp handler\b", r"\bdatabase\b", r"\bconcurrency\b"],
            "high": [r"\bservice rewrite\b", r"\bdistributed consensus\b"],
        },
        "notes": [],
    }


def _detect_flutter_dart(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> dict[str, Any] | None:
    evidence: list[str] = []
    watch: list[str] = []
    cmds: list[str] = []
    visual = False
    for d in scan_dirs:
        pub = d / "pubspec.yaml"
        if not pub.is_file():
            continue
        rel_dir = _rel(repo, d)
        prefix = f"{rel_dir}/" if rel_dir else ""
        evidence.append(f"{prefix}pubspec.yaml")
        watch.append(f"{prefix}pubspec.yaml")
        if (d / "pubspec.lock").is_file():
            watch.append(f"{prefix}pubspec.lock")
        txt = _read_text_safe(pub).lower()
        is_flutter = "flutter:" in txt or "sdk: flutter" in txt
        if is_flutter:
            visual = True
        if (d / "test").is_dir() and not rel_dir:
            cmds.append("flutter test" if is_flutter else "dart test")
    if not evidence:
        return None
    return {
        "stack": "flutter" if visual else "dart",
        "adapter": None,
        "visual": visual,
        "evidence": evidence,
        "commands": cmds,
        "forbidden_globs": ["build/*", ".dart_tool/*", "*/.dart_tool/*"],
        "watch_hashes": _dedupe(watch),
        "effort_signals": {
            "low": [r"\btheme\b", r"\bpadding\b", r"\bcopy\b", r"\bicon\b"],
            "medium": [r"\bwidget\b", r"\bstate management\b", r"\bnavigation\b", r"\bplatform channel\b", r"\banimation\b"],
            "high": [r"\bapp rewrite\b", r"\barchitecture overhaul\b"],
        },
        "notes": [],
    }


def _detect_dotnet_or_unity(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> dict[str, Any] | None:
    if (repo / "ProjectSettings" / "ProjectVersion.txt").is_file() and (repo / "Assets").is_dir():
        return {
            "stack": "unity",
            "adapter": None,
            "visual": True,
            "evidence": ["ProjectSettings/ProjectVersion.txt", "Assets/"],
            "commands": [],
            "forbidden_globs": ["Library/*", "Temp/*", "Obj/*", "Build/*", "Logs/*"],
            "watch_hashes": ["ProjectSettings/ProjectVersion.txt"],
            "effort_signals": {
                "low": [r"\bmaterial\b", r"\bui text\b", r"\bprefab tweak\b"],
                "medium": [r"\bshader\b", r"\bphysics\b", r"\bnavmesh\b", r"\bscene\b", r"\bserialization\b"],
                "high": [r"\brender pipeline migration\b", r"\bfull scene rebuild\b"],
            },
            "notes": ["Unity project detected: configure Unity EditMode/PlayMode test CLI in verifier.command if desired."],
        }
    slns = sorted(repo.glob("*.sln"))
    csprojs = [p for d in scan_dirs for p in sorted(d.glob("*.csproj"))]
    if not slns and not csprojs:
        return None
    evidence = [_rel(repo, p) for p in (slns[:2] + csprojs[:4])]
    has_tests = bool(slns) or any("test" in p.name.lower() for p in csprojs)
    return {
        "stack": "dotnet",
        "adapter": None,
        "visual": False,
        "evidence": evidence,
        "commands": ["dotnet test"] if has_tests else [],
        "forbidden_globs": ["bin/*", "*/bin/*", "obj/*", "*/obj/*"],
        "watch_hashes": [_rel(repo, p) for p in csprojs[:3]],
        "effort_signals": {
            "low": [r"\bxml doc\b", r"\bformat\b", r"\blogging\b"],
            "medium": [r"\bdi\b", r"\bef core\b", r"\bmigration\b", r"\bendpoint\b", r"\bconcurrency\b"],
            "high": [r"\bframework upgrade\b", r"\bmonolith split\b"],
        },
        "notes": [],
    }


def _detect_php_or_jvm(repo: pathlib.Path, scan_dirs: list[pathlib.Path]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    comp = repo / "composer.json"
    if comp.is_file():
        data = _read_json_safe(comp) or {}
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        cmds: list[str] = []
        if "test" in scripts:
            cmds.append("composer test")
        elif (repo / "phpunit.xml").is_file() or (repo / "phpunit.xml.dist").is_file():
            cmds.append("vendor/bin/phpunit")
        visual = (repo / "resources" / "views").is_dir()
        found.append(
            {
                "stack": "php",
                "adapter": None,
                "visual": visual,
                "evidence": ["composer.json"],
                "commands": cmds,
                "forbidden_globs": ["vendor/*", "*/vendor/*"],
                "watch_hashes": [f for f in ("composer.json", "composer.lock") if (repo / f).is_file()],
                "effort_signals": {
                    "low": [r"\bblade\b", r"\bcopy\b", r"\btranslation\b"],
                    "medium": [r"\bmigration\b", r"\bcontroller\b", r"\bqueue\b", r"\bauth\b"],
                    "high": [r"\bframework upgrade\b", r"\bfull rewrite\b"],
                },
                "notes": [],
            }
        )

    if (repo / "pom.xml").is_file():
        mvn = "./mvnw test" if (repo / "mvnw").is_file() else "mvn test"
        found.append(
            {
                "stack": "jvm-maven",
                "adapter": None,
                "visual": False,
                "evidence": ["pom.xml"],
                "commands": [mvn],
                "forbidden_globs": ["target/*", "*/target/*"],
                "watch_hashes": ["pom.xml"],
                "effort_signals": {
                    "low": [r"\bjavadoc\b", r"\blogging\b"],
                    "medium": [r"\bspring\b", r"\btransaction\b", r"\bschema\b", r"\bconcurrency\b"],
                    "high": [r"\bmajor version migration\b", r"\bservice rewrite\b"],
                },
                "notes": [],
            }
        )
    elif (repo / "build.gradle").is_file() or (repo / "build.gradle.kts").is_file():
        gfile = "build.gradle.kts" if (repo / "build.gradle.kts").is_file() else "build.gradle"
        cmd = "./gradlew test" if (repo / "gradlew").is_file() else "gradle test"
        found.append(
            {
                "stack": "jvm-gradle",
                "adapter": None,
                "visual": False,
                "evidence": [gfile],
                "commands": [cmd],
                "forbidden_globs": ["build/*", "*/build/*", ".gradle/*"],
                "watch_hashes": [gfile],
                "effort_signals": {
                    "low": [r"\bjavadoc\b", r"\blogging\b"],
                    "medium": [r"\btransaction\b", r"\bschema\b", r"\bconcurrency\b", r"\bapi\b"],
                    "high": [r"\bmajor version migration\b", r"\bservice rewrite\b"],
                },
                "notes": [],
            }
        )
    return found


def _detect_static_web(
    repo: pathlib.Path,
    scan_dirs: list[pathlib.Path],
    existing_detections: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Detect zero-build vanilla HTML + CSS/JS web UIs when no package.json web-frontend exists."""
    if any(d.get("stack") == "web-frontend" for d in existing_detections):
        return None

    evidence: list[str] = []
    for d in scan_dirs:
        if d != repo and d.name.lower() not in STATIC_WEB_DIR_NAMES:
            continue
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        html_files = [p for p in entries if p.is_file() and p.suffix.lower() in (".html", ".htm")]
        if not html_files:
            continue
        asset_files = [p for p in entries if p.is_file() and p.suffix.lower() in (".css", ".js", ".mjs")]
        if not asset_files:
            for sub in entries:
                if sub.is_dir() and sub.name not in SKIP_DIRS and not sub.name.startswith("."):
                    try:
                        sub_entries = sorted(sub.iterdir(), key=lambda p: p.name.lower())
                    except OSError:
                        continue
                    asset_files.extend(
                        p for p in sub_entries if p.is_file() and p.suffix.lower() in (".css", ".js", ".mjs")
                    )
                    if asset_files:
                        break
        if asset_files:
            evidence.append(_rel(repo, html_files[0]))
            evidence.append(_rel(repo, asset_files[0]))

    evidence = _dedupe(evidence)
    if not evidence:
        return None
    return {
        "stack": "web-static",
        "adapter": None,
        "visual": True,
        "evidence": evidence,
        "commands": [],
        "forbidden_globs": [],
        "watch_hashes": [],
        "effort_signals": {
            "low": [r"\bcss\b", r"\bcopy\b", r"\bmargin\b", r"\bcontrast\b", r"\bicon\b", r"\btooltip\b", r"\bbadge\b", r"\bhover\b"],
            "medium": [r"\bresponsive\b", r"\ba11y\b", r"\baccessibility\b", r"\bform validation\b", r"\bchart\b", r"\bmodal\b", r"\btable\b", r"\bpalette\b", r"\btypography\b"],
            "high": [r"\bdesign system overhaul\b", r"\bvisual redesign\b", r"\bfull[- ]app redesign\b", r"\bfrontend rewrite\b"],
        },
        "notes": [],
    }


def _detect_makefile_test(repo: pathlib.Path) -> str | None:
    mk = repo / "Makefile"
    if not mk.is_file():
        return None
    txt = _read_text_safe(mk)
    if re.search(r"^test\s*:", txt, flags=re.MULTILINE):
        return "make test"
    return None


def discover_profile(repo_path: str | pathlib.Path) -> dict[str, Any]:
    """Scan any repository and synthesize an honest, evidence-backed TRIAD profile."""
    repo = pathlib.Path(repo_path).resolve()
    if not repo.exists() or not repo.is_dir():
        raise FileNotFoundError(f"Repository directory not found: {repo}")

    scan_dirs = _iter_scan_dirs(repo, max_depth=2)
    detections: list[dict[str, Any]] = []

    rbx = _detect_roblox(repo, scan_dirs)
    if rbx:
        detections.append(rbx)
    detections.extend(_detect_node_packages(repo, scan_dirs))
    py = _detect_python(repo, scan_dirs)
    if py:
        detections.append(py)
    rs = _detect_rust(repo, scan_dirs)
    if rs:
        detections.append(rs)
    go = _detect_go(repo, scan_dirs)
    if go:
        detections.append(go)
    fl = _detect_flutter_dart(repo, scan_dirs)
    if fl:
        detections.append(fl)
    dn = _detect_dotnet_or_unity(repo, scan_dirs)
    if dn:
        detections.append(dn)
    detections.extend(_detect_php_or_jvm(repo, scan_dirs))
    sw = _detect_static_web(repo, scan_dirs, detections)
    if sw:
        detections.append(sw)

    stacks = _dedupe([d["stack"] for d in detections])
    adapters = _dedupe([d["adapter"] for d in detections if d.get("adapter")])
    matched_adapter = adapters[0] if (len(stacks) == 1 and len(adapters) == 1) else None

    # Base builder/reviewer defaults (inherit verified adapter when single-stack match)
    default_models = _capabilities.build_default_engine_models()
    reviewer_effort_ranges = _capabilities.build_default_reviewer_engine_effort_ranges()
    codex_reviewer_range = list(reviewer_effort_ranges["codex"])
    builder_cfg: dict[str, Any] = {
        "engine": "claude",
        "default_model": default_models["claude"],
        "mcp_config": None,
        "strict_mcp": True,
        "no_chrome": True,
        "disable_slash_commands": True,
        "allowed_tools": list(DEFAULT_ALLOWED_TOOLS),
        "disallowed_tools": list(DEFAULT_CODE_DISALLOWED_TOOLS),
    }
    reviewer_cfg: dict[str, Any] = {
        "engine": "codex",
        "default_model": default_models["codex"],
        "effort_ranges": {"codex": list(codex_reviewer_range)},
        "max_passes": 2,
        "max_ledger_tokens": 250000,
        "max_images": 6,
    }
    if matched_adapter:
        base_adapter = _load_builtin_adapter(matched_adapter)
        if base_adapter:
            builder_cfg = dict(base_adapter.get("builder", builder_cfg))
            reviewer_cfg = dict(base_adapter.get("reviewer", reviewer_cfg))
    elif "roblox-studio" in stacks:
        rbx_adapter = _load_builtin_adapter("roblox-studio")
        if rbx_adapter:
            builder_cfg = dict(rbx_adapter.get("builder", builder_cfg))
            reviewer_cfg = dict(rbx_adapter.get("reviewer", reviewer_cfg))
    builder_cfg.setdefault("engine", "claude")
    reviewer_cfg.setdefault("engine", "codex")
    reviewer_cfg.setdefault("effort_ranges", {"codex": list(codex_reviewer_range)})
    reviewer_cfg.setdefault("max_passes", 2)
    reviewer_cfg.setdefault("max_ledger_tokens", 250000)

    all_evidence = _dedupe([e for d in detections for e in d["evidence"]])
    all_cmds = _dedupe([c for d in detections for c in d["commands"]])
    all_globs = _dedupe(BASE_FORBIDDEN_GLOBS + [g for d in detections for g in d["forbidden_globs"]])
    all_watch = _dedupe([w for d in detections for w in d["watch_hashes"]])
    all_notes = _dedupe([n for d in detections for n in d["notes"]])

    low_sig = _dedupe([s for d in detections for s in d["effort_signals"].get("low", [])])
    med_sig = _dedupe([s for d in detections for s in d["effort_signals"].get("medium", [])])
    high_sig = _dedupe([s for d in detections for s in d["effort_signals"].get("high", [])])

    if not all_cmds:
        mk_test = _detect_makefile_test(repo)
        if mk_test:
            all_cmds.append(mk_test)
            all_evidence = _dedupe(all_evidence + ["Makefile"])

    visual_applicable = any(d["visual"] for d in detections)
    if not stacks:
        stacks = ["generic"]
        all_notes.append(
            "No known language/framework manifest detected; generated safe generic profile. "
            "Set verifier.command and guards.protected_paths as needed."
        )
    elif not all_cmds:
        all_notes.append(
            "No automated test/build script detected on disk; verifier.command left null rather than guessing."
        )

    profile_name = repo.name.lower().replace(" ", "-")
    stack_label = " + ".join(stacks)
    return {
        "name": profile_name,
        "description": f"Auto-discovered TRIAD profile for {repo.name} ({stack_label}).",
        "builder": builder_cfg,
        "reviewer": reviewer_cfg,
        "workflow": {
            "visual_pass_applicable": visual_applicable,
            "recommended_passes": ["visual", "binary"] if visual_applicable else ["binary"],
        },
        "effort_signals": {
            "low": low_sig,
            "medium": med_sig,
            "high": high_sig,
        },
        "guards": {
            "forbidden_tracked_globs": all_globs,
            "protected_paths": [],
            "watch_hashes": all_watch,
        },
        "verifier": {
            "command": " && ".join(all_cmds) if all_cmds else None,
            "commands": all_cmds,
        },
        "discovery": {
            "detected_stacks": stacks,
            "matched_adapter": matched_adapter,
            "evidence": all_evidence,
            "notes": all_notes,
        },
    }


def write_discovered_profile(
    repo_path: str | pathlib.Path,
    *,
    out_path: str | pathlib.Path | None = None,
    force: bool = False,
) -> tuple[pathlib.Path, dict[str, Any]]:
    repo = pathlib.Path(repo_path).resolve()
    profile = discover_profile(repo)
    target = pathlib.Path(out_path) if out_path else (repo / ".triad" / "profile.json")
    if target.exists() and not force:
        raise FileExistsError(f"Profile already exists: {target} (pass --force to overwrite)")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    return target, profile
