"""Comprehensive test suite for TRIAD-Orchestration."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core import auto_profile, benchmark, diff_guard, install_global, make_contact_sheet, orchestrator


class TestAdaptiveEffortClassifier(unittest.TestCase):
    def setUp(self) -> None:
        self.roblox_profile = orchestrator.load_profile(REPO_ROOT / "adapters/roblox-studio/profile.json")
        self.generic_profile = orchestrator.load_profile(REPO_ROOT / "examples/generic-code-repo/profile.json")

    def test_low_cosmetic_microfix(self) -> None:
        dec = orchestrator.classify_effort(
            "Micro-fix: raise buried conifer trees, close grass slit along wing wall, tweak color.",
            role="builder",
            profile=self.roblox_profile,
        )
        self.assertEqual(dec.effort, "low")
        self.assertFalse(dec.mixed_warning)

    def test_path_stripping_prevents_false_medium_on_dotted_paths(self) -> None:
        brief = (
            "Micro-fix only: reseat conifers and close grass slit at "
            "Workspace.01_Infrastructure.Railway_1676mm.Tunnel_Portals.Portal_T2 "
            "and D:\\Projects\\App\\collision\\trackbed\\README.md."
        )
        dec = orchestrator.classify_effort(brief, role="builder", profile=self.roblox_profile)
        self.assertEqual(dec.effort, "low", f"Expected low after stripping paths, got {dec}")

    def test_medium_engineering_signals(self) -> None:
        dec = orchestrator.classify_effort(
            "Regrade turnout geometry and smooth collision trackbed near bridge abutment.",
            role="builder",
            profile=self.roblox_profile,
        )
        self.assertEqual(dec.effort, "medium")

    def test_mixed_scope_warning(self) -> None:
        dec = orchestrator.classify_effort(
            "Regrade turnout ballast mound plus polish foliage conifer color, curb marking, and wing wall.",
            role="builder",
            profile=self.roblox_profile,
        )
        self.assertEqual(dec.effort, "medium")
        self.assertTrue(dec.mixed_warning)

    def test_high_redesign_signals(self) -> None:
        dec = orchestrator.classify_effort(
            "Full-district masterplan redesign from scratch for eastern corridor.",
            role="builder",
            profile=self.roblox_profile,
        )
        self.assertEqual(dec.effort, "high")

    def test_escalation_ladder(self) -> None:
        d1 = orchestrator.classify_effort("Typo and docs polish.", role="builder", escalated_from="low", profile=self.generic_profile)
        self.assertEqual(d1.effort, "medium")
        d2 = orchestrator.classify_effort("Refactor API concurrency layer.", role="builder", escalated_from="medium", profile=self.generic_profile)
        self.assertEqual(d2.effort, "high")

    def test_reviewer_adaptive_tiers(self) -> None:
        v_low = orchestrator.classify_effort("Targeted check on portal wing wall.", role="reviewer-visual")
        self.assertEqual(v_low.effort, "low")
        v_med = orchestrator.classify_effort("Full visual adversarial diff against reference photos.", role="reviewer-visual")
        self.assertEqual(v_med.effort, "medium")
        b_low = orchestrator.classify_effort("Delta binary audit via diff_guard.", role="reviewer-binary")
        self.assertEqual(b_low.effort, "low")
        b_med = orchestrator.classify_effort("Full-map milestone audit covering all 9 gates and SmoothGrid.", role="reviewer-binary")
        self.assertEqual(b_med.effort, "medium")

    def test_mechanical_zero_taste_enforces_low_across_all_engines_and_models(self) -> None:
        floor_profile = {
            "builder": {
                "effort_range": ["medium", "high"],
                "effort_ranges": {
                    "claude": ["medium", "high"],
                    "codex": ["medium", "xhigh"],
                    "agy": ["medium", "high"],
                    "omp": ["medium", "high"],
                },
                "omp_thinking": "auto",
            }
        }
        briefs = [
            "Zero-taste mechanical cleanup: rename legacy helper files and remove unused imports.",
            "Delete duplicate asset entries and bump constant timeout limit.",
            "Reparent orphan nodes and fix typos in config keys.",
            "Dead code removal and formatting only on src/utils.py.",
        ]
        for brief in briefs:
            for eng in orchestrator.SUPPORTED_ENGINES:
                dec = orchestrator.classify_effort(
                    brief,
                    role="builder",
                    profile=floor_profile,
                    engine=eng,
                )
                self.assertEqual(dec.effort, "low", f"Expected mandatory low for {eng} on {brief!r}, got {dec}")
                self.assertTrue(dec.mechanical_low)
                self.assertGreaterEqual(dec.signals["mechanical"], 1)

        # Mixed mechanical + heavy engineering brief does not lock mechanical_low and raises mixed_warning
        mixed_eng = orchestrator.classify_effort(
            "Refactor auth middleware concurrency and rename legacy files, delete duplicates, bump constant.",
            role="builder",
            profile=self.generic_profile,
            engine="claude",
        )
        self.assertEqual(mixed_eng.effort, "medium")
        self.assertFalse(mixed_eng.mechanical_low)
        self.assertTrue(mixed_eng.mixed_warning)

        # Same mixed brief respects builder.effort_range (2-item medium..high maps base medium -> high)
        mixed_floor = orchestrator.classify_effort(
            "Refactor auth middleware concurrency and rename legacy files, delete duplicates, bump constant.",
            role="builder",
            profile=floor_profile,
            engine="claude",
        )
        self.assertEqual(mixed_floor.effort, "high")
        self.assertFalse(mixed_floor.mechanical_low)
        self.assertTrue(mixed_floor.mixed_warning)

        # Explicit escalation still works if low hits a verified blocker
        esc = orchestrator.classify_effort(
            "Rename legacy modules and remove unused exports.",
            role="builder",
            escalated_from="low",
            profile=self.generic_profile,
            engine="claude",
        )
        self.assertEqual(esc.effort, "medium")
        self.assertFalse(esc.mechanical_low)

        # Dry-run CLI verification across all 4 engines + arbitrary models overrides builder floor & omp auto thinking
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            prompt_p = tdp / "mech_brief.md"
            prompt_p.write_text(
                "# Mechanical Cleanup\nDelete duplicate entries, remove unused helpers, and bump version constant.\n",
                encoding="utf-8",
            )
            prof_p = tdp / "floor.profile.json"
            prof_p.write_text(json.dumps(floor_profile), encoding="utf-8")

            cases = [
                ("claude", "claude-opus-5-6"),
                ("codex", "gpt-6.3-astra"),
                ("agy", "gemini-4-neon-high"),
                ("omp", "custom-provider/heavy-model"),
            ]
            for eng, mdl in cases:
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "core/orchestrator.py"),
                        "builder",
                        "--engine",
                        eng,
                        "--model",
                        mdl,
                        "--profile",
                        str(prof_p),
                        "--prompt",
                        str(prompt_p),
                        "--workdir",
                        str(tdp),
                        "--out-dir",
                        str(tdp / "out"),
                        "--dry-run",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    check=True,
                )
                plan = json.loads(proc.stdout)
                self.assertEqual(plan["effort"], "low", f"{eng}/{mdl} failed mandatory low: {plan}")
                self.assertTrue(plan["mechanical_low"])
                self.assertEqual(plan["model"], mdl)
                cmd = plan["command"]
                if eng in ("claude", "codex", "agy"):
                    idx = cmd.index("--effort")
                    self.assertEqual(cmd[idx + 1], "low")
                else:
                    idx = cmd.index("--thinking")
                    self.assertEqual(cmd[idx + 1], "low")
                    self.assertEqual(plan["omp_thinking"], "low")
                    self.assertIn("--no-judge", cmd)


class TestModelAgnosticCommandBuilders(unittest.TestCase):
    def test_claude_command_enforces_isolation_for_any_model(self) -> None:
        prof = orchestrator.load_profile(REPO_ROOT / "adapters/roblox-studio/profile.json")
        bcfg = prof["builder"]
        for model in ("claude-opus-5-6", "claude-sonnet-4-6", "any-future-claude"):
            cmd = orchestrator.build_claude_command(
                model=model,
                effort="low",
                mcp_config="studio_mcp.example.json",
                allowed_tools=bcfg["allowed_tools"],
                disallowed_tools=bcfg["disallowed_tools"],
                claude_exe="claude",
            )
            self.assertIn("--strict-mcp-config", cmd)
            self.assertIn("--no-chrome", cmd)
            self.assertIn("--disable-slash-commands", cmd)
            self.assertNotIn("--max-budget-usd", cmd)
            self.assertIn(model, cmd)
            self.assertEqual(len(bcfg["disallowed_tools"]), 45)

    def test_codex_command_enforces_isolation_and_guards(self) -> None:
        cmd_win = orchestrator.build_codex_command(
            model="any-codex-model",
            effort="low",
            workdir="/tmp/repo",
            out_md="/tmp/out.md",
            pass_kind="binary",
            is_windows=True,
            codex_exe="codex",
        )
        self.assertIn("--ignore-user-config", cmd_win)
        self.assertIn('windows.sandbox="unelevated"', cmd_win)
        self.assertIn("read-only", cmd_win)
        self.assertIn("--ephemeral", cmd_win)

        cmd_linux = orchestrator.build_codex_command(
            model="gpt-6.3-astra",
            effort="medium",
            workdir="/tmp/repo",
            out_md="/tmp/out.md",
            pass_kind="visual",
            images=["a.jpg", "b.jpg"],
            is_windows=False,
            codex_exe="codex",
        )
        self.assertNotIn('windows.sandbox="unelevated"', cmd_linux)
        self.assertEqual(cmd_linux.count("-i"), 2)

        with self.assertRaises(ValueError):
            orchestrator.build_codex_command(
                model="gpt-6.3-astra", effort="low", workdir=".", out_md="o.md",
                pass_kind="visual", images=[f"{i}.jpg" for i in range(9)], max_images=8,
            )
        with self.assertRaises(ValueError):
            orchestrator.build_codex_command(
                model="gpt-6.3-astra", effort="low", workdir=".", out_md="o.md",
                pass_kind="binary", images=["a.jpg"],
            )


class TestLogParsersAndLedger(unittest.TestCase):
    def test_claude_utf16_stream_parser(self) -> None:
        lines = [
            json.dumps({"type": "system", "subtype": "init", "model": "claude-opus-5-6", "tools": ["Read"], "slash_commands": [], "skills": [], "mcp_servers": []}),
            json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__Roblox_Studio__save_place", "input": {}}]}}),
            json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 12, "total_cost_usd": 1.29, "result": "DONE"}),
        ]
        raw_utf16 = ("\n".join(lines)).encode("utf-16-le")
        parsed = orchestrator.parse_claude_stream(raw_utf16)
        self.assertEqual(parsed["init"]["slash_commands"], 0)
        self.assertEqual(parsed["init"]["skills"], 0)
        self.assertEqual(parsed["tool_calls"], 1)
        self.assertEqual(parsed["save_calls"], 1)
        self.assertEqual(parsed["result"]["cost_usd"], 1.29)
        self.assertEqual(parsed["result"]["result"], "DONE")

    def test_codex_parser_prefers_out_md_when_zero_stop_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_md = pathlib.Path(td) / "out.md"
            out_md.write_text("VERIFIED PASS 95/100", encoding="utf-8")
            raw = "user\ncheck\n\ncodex\nI will check the files carefully right now.\n\ncodex\nVERIFIED PASS 95/100\ntokens used\n8,815\n".encode("utf-8")
            p = orchestrator.parse_codex_log(raw, out_md)
            self.assertEqual(p["tokens"], 8815)
            self.assertEqual(p["stop_hooks"], 0)
            self.assertEqual(p["mcp_calls"], 0)
            self.assertEqual(p["final_text"], "VERIFIED PASS 95/100")

            # When Stop hook overwrote out_md, fall back to longest codex block
            out_md.write_text("short hook overwrite", encoding="utf-8")
            raw_hook = "user\ncheck\n\ncodex\nFULL LONG AUDIT REPORT BODY HERE\n\nhook: Stop\ntokens used\n40,530\n".encode("utf-16-le")
            p2 = orchestrator.parse_codex_log(raw_hook, out_md)
            self.assertEqual(p2["stop_hooks"], 1)
            self.assertEqual(p2["final_text"], "FULL LONG AUDIT REPORT BODY HERE")

    def test_jsonl_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            orchestrator.append_ledger(lp, {"role": "builder", "cost_usd": 1.29, "duration_sec": 300})
            orchestrator.append_ledger(lp, {"role": "reviewer-visual", "tokens": 8815, "duration_sec": 25.7})
            orchestrator.append_ledger(lp, {"role": "reviewer-binary", "tokens": 29281, "duration_sec": 490.5})
            s = orchestrator.summarize_ledger(lp)
            self.assertEqual(s["runs"], 3)
            self.assertAlmostEqual(s["total_cost_usd"], 1.29)
            self.assertEqual(s["total_codex_tokens"], 38096)


class TestContactSheet(unittest.TestCase):
    def test_resize_and_contact_sheet(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            raw_paths = []
            for i, col in enumerate(((200, 60, 60), (60, 180, 75), (60, 110, 210)), 1):
                p = tdp / f"raw_{i}.png"
                Image.new("RGB", (1920, 1080), col).save(p, format="PNG")
                raw_paths.append(f"{p}=view_0{i}.jpg")
            out_dir = tdp / "neutral"
            rc = make_contact_sheet.main(["--inputs", *raw_paths, "--out-dir", str(out_dir), "--max-width", "1024", "--cols", "3"])
            self.assertEqual(rc, 0)
            sheet = out_dir / "contact_sheet.jpg"
            self.assertTrue(sheet.exists())
            with Image.open(out_dir / "view_01.jpg") as im:
                self.assertEqual(im.size[0], 1024)


class TestDiffGuardIntegration(unittest.TestCase):
    def _git(self, cwd: pathlib.Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(cwd), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_diff_guard_clean_forbidden_and_protected(self) -> None:
        prof = orchestrator.load_profile(REPO_ROOT / "examples/generic-code-repo/profile.json")
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            self._git(repo, "init")
            self._git(repo, "config", "user.email", "test@example.com")
            self._git(repo, "config", "user.name", "Test")
            (repo / "locked").mkdir()
            (repo / "locked/keep.txt").write_text("v1\n", encoding="utf-8")
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "init")

            # 1. Clean repo + custom verifier passes
            res = diff_guard.run_diff_guard(repo, profile=prof, run_custom_verifier=True)
            self.assertEqual(res["verdict"], "PASS")
            self.assertEqual(res["custom_verifier"]["rc"], 0)

            # 2. Protected path edit caught
            (repo / "locked/keep.txt").write_text("v2\n", encoding="utf-8")
            res2 = diff_guard.run_diff_guard(repo, profile=prof)
            self.assertEqual(res2["verdict"], "FAIL")
            self.assertIn("locked/keep.txt", res2["protected_path_violations"])

            # 3. Forbidden tracked glob caught
            (repo / "secret.env").write_text("DUMMY=1\n", encoding="utf-8")
            self._git(repo, "add", "secret.env")
            res3 = diff_guard.run_diff_guard(repo, profile=prof)
            self.assertEqual(res3["verdict"], "FAIL")
            self.assertIn("secret.env", res3["forbidden_tracked_violations"])


class TestWebFrontendAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self.profile_path = REPO_ROOT / "adapters/web-frontend/profile.json"
        self.profile = orchestrator.load_profile(self.profile_path)

    def test_profile_schema_and_isolation_defaults(self) -> None:
        self.assertEqual(self.profile["name"], "web-frontend")
        bcfg = self.profile["builder"]
        self.assertIsNone(bcfg["mcp_config"])
        self.assertTrue(bcfg["strict_mcp"])
        self.assertTrue(bcfg["no_chrome"])
        self.assertTrue(bcfg["disable_slash_commands"])
        self.assertIn("Bash", bcfg["allowed_tools"])
        self.assertIn("WebFetch", bcfg["disallowed_tools"])
        self.assertEqual(self.profile["reviewer"]["max_images"], 6)
        self.assertNotIn("budgets_usd", self.profile)
        self.assertEqual(self.profile["verifier"]["command"], "npm test && npm run build")

    def test_effort_classification_low_medium_high_and_path_stripping(self) -> None:
        low = orchestrator.classify_effort(
            "Micro-fix: improve button contrast, hover margin, and i18n copy placeholder.",
            role="builder",
            profile=self.profile,
        )
        self.assertEqual(low.effort, "low")
        self.assertFalse(low.mixed_warning)

        # Paths containing medium-signal folder names must not cause false medium escalation.
        path_low = orchestrator.classify_effort(
            "Cosmetic icon spacing and CSS tooltip copy polish in "
            "/repo/src/components/auth/chart/routing/Button.tsx.",
            role="builder",
            profile=self.profile,
        )
        self.assertEqual(path_low.effort, "low", f"Expected low after stripping paths, got {path_low}")

        med = orchestrator.classify_effort(
            "Add responsive form validation, keyboard navigation a11y, and SSE streaming API client state.",
            role="builder",
            profile=self.profile,
        )
        self.assertEqual(med.effort, "medium")

        mixed = orchestrator.classify_effort(
            "Implement responsive modal routing plus tweak CSS contrast, badge copy, tooltip icon, and margin.",
            role="builder",
            profile=self.profile,
        )
        self.assertEqual(mixed.effort, "medium")
        self.assertTrue(mixed.mixed_warning)

        high = orchestrator.classify_effort(
            "Full-app redesign and design system overhaul with framework migration.",
            role="builder",
            profile=self.profile,
        )
        self.assertEqual(high.effort, "high")

    def test_cli_dry_run_builder_and_reviewer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            brief = tdp / "brief.md"
            brief.write_text(
                "Implement responsive chart panel and keyboard navigation a11y.",
                encoding="utf-8",
            )
            out_dir = tdp / "run"

            proc_b = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "builder",
                    "--prompt",
                    str(brief),
                    "--out-dir",
                    str(out_dir),
                    "--profile",
                    str(self.profile_path),
                    "--tier",
                    "auto",
                    "--dry-run",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            plan_b = json.loads(proc_b.stdout)
            self.assertEqual(plan_b["effort"], "medium")
            self.assertNotIn("max_budget_usd", plan_b)
            self.assertNotIn("--max-budget-usd", plan_b["command"])
            self.assertIn("--strict-mcp-config", plan_b["command"])
            self.assertIn("--no-chrome", plan_b["command"])
            self.assertIn("--disable-slash-commands", plan_b["command"])
            self.assertIn("--disallowedTools", plan_b["command"])

            proc_r1 = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer",
                    "--prompt",
                    str(brief),
                    "--out-dir",
                    str(out_dir),
                    "--pass",
                    "visual",
                    "--profile",
                    str(self.profile_path),
                    "--images",
                    "view_01_desktop.jpg",
                    "view_02_mobile.jpg",
                    "--dry-run",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            plan_r1 = json.loads(proc_r1.stdout)
            self.assertTrue(plan_r1["ignore_user_config"])
            self.assertEqual(plan_r1["image_count"], 2)
            self.assertIn("--ignore-user-config", plan_r1["command"])

            # Profile caps visual pass at 6 images.
            with self.assertRaises(ValueError):
                orchestrator.build_codex_command(
                    model="gpt-6.3-astra",
                    effort="low",
                    workdir=".",
                    out_md="out.md",
                    pass_kind="visual",
                    images=[f"view_0{i}.jpg" for i in range(1, 8)],
                    max_images=self.profile["reviewer"]["max_images"],
                )

            proc_r2 = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer",
                    "--prompt",
                    str(brief),
                    "--out-dir",
                    str(out_dir),
                    "--pass",
                    "binary",
                    "--profile",
                    str(self.profile_path),
                    "--dry-run",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            plan_r2 = json.loads(proc_r2.stdout)
            self.assertEqual(plan_r2["pass"], "binary")
            self.assertEqual(plan_r2["image_count"], 0)
            self.assertIn("read-only", plan_r2["command"])

    def test_diff_guard_and_readonly_verifier(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "web_frontend_verifier", REPO_ROOT / "adapters/web-frontend/verifier.py"
        )
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verifier)

        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            subprocess.run(["git", "-C", str(repo), "init"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)

            (repo / "package.json").write_text(
                json.dumps({"name": "demo-web", "scripts": {"test": "vitest run", "build": "vite build"}}),
                encoding="utf-8",
            )
            (repo / "tsconfig.json").write_text(json.dumps({"compilerOptions": {"strict": True}}), encoding="utf-8")
            (repo / ".env.example").write_text("VITE_API_BASE=/api\n", encoding="utf-8")
            (repo / "config/prod").mkdir(parents=True)
            (repo / "config/prod/deploy.yml").write_text("replicas: 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, stdout=subprocess.PIPE)

            # 1. Clean repo passes diff_guard + hashes package.json/tsconfig.json
            g_clean = diff_guard.run_diff_guard(repo, profile=self.profile)
            self.assertEqual(g_clean["verdict"], "PASS")
            self.assertIn("sha256", g_clean["watched_hashes"]["package.json"])
            self.assertIn("sha256", g_clean["watched_hashes"]["tsconfig.json"])

            # 2. Standalone read-only verifier passes on clean web dir (.env.example allowed)
            v_clean = verifier.verify_web_frontend(repo)
            self.assertEqual(v_clean["verdict"], "PASS")
            self.assertEqual(v_clean["package_name"], "demo-web")
            self.assertEqual(v_clean["env_files_found"], [])

            # 3. Local .env.local and *.env flagged by verifier; --allow-env-files warns & passes
            (repo / ".env.local").write_text("API_KEY=dummy\n", encoding="utf-8")
            (repo / "prod.env").write_text("SECRET=dummy\n", encoding="utf-8")
            v_env = verifier.verify_web_frontend(repo)
            self.assertEqual(v_env["verdict"], "FAIL")
            self.assertIn(".env.local", v_env["env_files_found"])
            self.assertIn("prod.env", v_env["env_files_found"])

            proc_allow = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "adapters/web-frontend/verifier.py"),
                    "--web-dir",
                    str(repo),
                    "--allow-env-files",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc_allow.returncode, 0, proc_allow.stdout + proc_allow.stderr)
            v_allow = json.loads(proc_allow.stdout)
            self.assertEqual(v_allow["verdict"], "PASS")
            self.assertEqual(v_allow["errors"], [])
            self.assertTrue(v_allow["warnings"])
            self.assertIn(".env.local", v_allow["env_files_found"])
            self.assertIn("prod.env", v_allow["env_files_found"])

            # 4. Missing requested npm script (lint absent from package.json -> rc == 2, FAIL)
            v_missing = verifier.verify_web_frontend(repo, run_lint=True, fail_on_env_files=False)
            self.assertEqual(v_missing["verdict"], "FAIL")
            self.assertEqual(v_missing["checks"]["lint"]["rc"], 2)

            # 5. Tracked forbidden files at root + monorepo subdir + protected config caught by diff_guard
            (repo / "dist").mkdir()
            (repo / "dist/app.js").write_text("console.log('built')\n", encoding="utf-8")
            (repo / "web/dist").mkdir(parents=True)
            (repo / "web/.env.local").write_text("API_KEY=dummy\n", encoding="utf-8")
            (repo / "web/.env.example").write_text("VITE_API_BASE=/api\n", encoding="utf-8")
            (repo / "web/dist/app.js").write_text("console.log('monorepo')\n", encoding="utf-8")
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "add",
                    ".env.local",
                    "prod.env",
                    "dist/app.js",
                    "web/.env.local",
                    "web/.env.example",
                    "web/dist/app.js",
                ],
                check=True,
            )
            (repo / "config/prod/deploy.yml").write_text("replicas: 2\n", encoding="utf-8")
            g_fail = diff_guard.run_diff_guard(repo, profile=self.profile)
            self.assertEqual(g_fail["verdict"], "FAIL")
            self.assertIn(".env.local", g_fail["forbidden_tracked_violations"])
            self.assertIn("prod.env", g_fail["forbidden_tracked_violations"])
            self.assertIn("dist/app.js", g_fail["forbidden_tracked_violations"])
            self.assertIn("web/.env.local", g_fail["forbidden_tracked_violations"])
            self.assertIn("web/dist/app.js", g_fail["forbidden_tracked_violations"])
            self.assertNotIn(".env.example", g_fail["forbidden_tracked_violations"])
            self.assertNotIn("web/.env.example", g_fail["forbidden_tracked_violations"])
            self.assertIn("config/prod/deploy.yml", g_fail["protected_path_violations"])


class TestRobloxStreamingAudit(unittest.TestCase):
    """End-to-end tests for adapters/roblox-studio/rbxl_streaming_audit.py on synthetic binary .rbxl files."""

    @staticmethod
    def _interleave_u32(vals: list[int]) -> bytes:
        n = len(vals)
        out = bytearray(n * 4)
        for i, v in enumerate(vals):
            out[i] = (v >> 24) & 0xFF
            out[n + i] = (v >> 16) & 0xFF
            out[2 * n + i] = (v >> 8) & 0xFF
            out[3 * n + i] = v & 0xFF
        return bytes(out)

    @classmethod
    def _interleave_refs(cls, refs: list[int]) -> bytes:
        deltas = []
        prev = 0
        for r in refs:
            d = r - prev
            prev = r
            deltas.append(((d << 1) ^ (d >> 31)) & 0xFFFFFFFF)
        return cls._interleave_u32(deltas)

    @classmethod
    def _interleave_f32(cls, vals: list[float]) -> bytes:
        u = []
        for f in vals:
            bits = struct.unpack("<I", struct.pack("<f", f))[0]
            u.append(((bits << 1) | (bits >> 31)) & 0xFFFFFFFF)
        return cls._interleave_u32(u)

    @staticmethod
    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        return ctype + struct.pack("<III", 0, len(payload), 0) + payload

    @classmethod
    def _build_synthetic_rbxl(
        cls,
        *,
        part_pos: tuple[float, float, float] = (10.0, 5.0, -20.0),
        part_rot: tuple[float, ...] | None = None,
        part_rgb: tuple[int, int, int] = (86, 85, 83),
        script_src: str = "return 42",
        slot42_count: int = 12,
        include_archive_attr: bool = True,
    ) -> bytes:
        import struct as _st

        def s_str(s: str) -> bytes:
            b = s.encode("utf-8")
            return _st.pack("<I", len(b)) + b

        # Instance referents:
        # 0: Workspace, 1: ServerStorage, 2: Folder(Plaza), 3: Part(RoadPad),
        # 4: Script(Main), 5: Terrain, 6: Folder(Archive_Test), 7: Part(ArchivedItem)
        chunks = []
        inst_defs = [
            (0, "Workspace", 1, [0]),
            (1, "ServerStorage", 1, [1]),
            (2, "Folder", 0, [2, 6]),
            (3, "Part", 0, [3, 7]),
            (4, "Script", 0, [4]),
            (5, "Terrain", 0, [5]),
        ]
        for cid, cname, svc, refs in inst_defs:
            p = _st.pack("<I", cid) + s_str(cname) + bytes([svc]) + _st.pack("<I", len(refs)) + cls._interleave_refs(refs)
            if svc:
                p += bytes([1] * len(refs))
            chunks.append(cls._chunk(b"INST", p))

        def prop_str(cid: int, pname: str, vals: list[bytes]) -> bytes:
            return cls._chunk(b"PROP", _st.pack("<I", cid) + s_str(pname) + bytes([0x01]) + b"".join(_st.pack("<I", len(v)) + v for v in vals))

        chunks.append(prop_str(0, "Name", [b"Workspace"]))
        chunks.append(prop_str(1, "Name", [b"ServerStorage"]))
        chunks.append(prop_str(2, "Name", [b"Plaza", b"Archive_Test"]))
        chunks.append(prop_str(3, "Name", [b"RoadPad", b"ArchivedItem"]))
        chunks.append(prop_str(4, "Name", [b"Main"]))
        chunks.append(prop_str(5, "Name", [b"Terrain"]))
        chunks.append(prop_str(4, "Source", [script_src.encode("utf-8")]))

        # AttributesSerialize on Part refs [3, 7]
        if include_archive_attr:
            k = b"ArchivedFrom"
            v = b"Workspace.Plaza"
            attr7 = _st.pack("<II", 1, len(k)) + k + bytes([0x02]) + _st.pack("<I", len(v)) + v
        else:
            attr7 = b""
        chunks.append(prop_str(3, "AttributesSerialize", [b"", attr7]))

        # Part CFrame, size, planar Color3uint8, Anchored
        if part_rot is not None:
            rot_bytes = bytes([0x00]) + _st.pack("<9f", *part_rot) + bytes([0x02])
        else:
            rot_bytes = bytes([0x02, 0x02])
        cf_body = (
            rot_bytes
            + cls._interleave_f32([part_pos[0], 0.0])
            + cls._interleave_f32([part_pos[1], 0.0])
            + cls._interleave_f32([part_pos[2], 0.0])
        )
        chunks.append(cls._chunk(b"PROP", _st.pack("<I", 3) + s_str("CFrame") + bytes([0x10]) + cf_body))
        sz_body = cls._interleave_f32([4.0, 2.0]) + cls._interleave_f32([1.0, 2.0]) + cls._interleave_f32([8.0, 2.0])
        chunks.append(cls._chunk(b"PROP", _st.pack("<I", 3) + s_str("size") + bytes([0x0E]) + sz_body))
        col_body = bytes([part_rgb[0], 100, part_rgb[1], 100, part_rgb[2], 100])  # planar R[2], G[2], B[2]
        chunks.append(cls._chunk(b"PROP", _st.pack("<I", 3) + s_str("Color3uint8") + bytes([0x1A]) + col_body))
        chunks.append(cls._chunk(b"PROP", _st.pack("<I", 3) + s_str("Anchored") + bytes([0x02, 1, 1])))

        # SmoothGrid with 1 chunk (32768 cells): slot42_count solid cells + 1 shoreline cell + remainder air
        rem = 32768 - slot42_count - 1
        sg = bytearray([1, 5]) + bytearray(12)  # header + chunk (0,0,0)
        if slot42_count > 0:
            sg += bytes([42 | 128, slot42_count - 1])
        sg += bytes([2 | 64 | 128, 128, 0, 99])  # shoreline cell (run=0 + water byte=99 -> count=1)
        while rem > 0:
            run = min(256, rem)
            if run == 1:
                sg += bytes([0])
            else:
                sg += bytes([0 | 128, run - 1])
            rem -= run
        chunks.append(prop_str(5, "SmoothGrid", [bytes(sg)]))

        # PRNT: 0->-1, 1->-1, 2->0, 3->2, 4->1, 5->0, 6->1, 7->6
        prnt = bytes([0]) + _st.pack("<I", 8) + cls._interleave_refs([0, 1, 2, 3, 4, 5, 6, 7]) + cls._interleave_refs([-1, -1, 0, 2, 1, 0, 1, 6])
        chunks.append(cls._chunk(b"PRNT", prnt))
        chunks.append(b"END\x00" + _st.pack("<III", 0, 0, 0))

        header = b"<roblox!\x89\xff\x0d\x0a\x1a\x0a\x00\x00" + _st.pack("<IIQ", 6, 8, 0)
        return header + b"".join(chunks)

    def test_manifest_and_audit_invariants(self) -> None:
        mod_path = REPO_ROOT / "adapters" / "roblox-studio" / "rbxl_streaming_audit.py"
        spec = importlib.util.spec_from_file_location("rbxl_streaming_audit", mod_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        subtrees = mod.parse_subtree_specs("Plaza=Workspace.Plaza")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            f_base = td / "base.rbxl"
            f_base.write_bytes(self._build_synthetic_rbxl())
            base_man = mod.extract_manifest(f_base, protected_subtrees=subtrees)
            self.assertEqual(base_man["smoothgrid"]["chunks"], 1)
            self.assertEqual(base_man["smoothgrid"]["tracked_slots"]["42"], 12)
            self.assertEqual(base_man["scripts"]["count"], 1)

            # 1. Color-only recolor -> FAIL unless explicitly permitted
            f_col = td / "recolor.rbxl"
            f_col.write_bytes(self._build_synthetic_rbxl(part_rgb=(110, 114, 120)))
            col_man = mod.extract_manifest(f_col, protected_subtrees=subtrees)
            rep_strict = mod.compare_manifests(col_man, base_man)
            self.assertEqual(rep_strict["verdict"], "FAIL")
            self.assertEqual(rep_strict["protected_subtrees"]["Plaza"]["status"], "COLOR_ONLY_UNAUTHORIZED")
            rep_allow = mod.compare_manifests(col_man, base_man, allow_color_only={"Plaza"})
            self.assertEqual(rep_allow["verdict"], "PASS")
            self.assertEqual(rep_allow["protected_subtrees"]["Plaza"]["status"], "COLOR_ONLY_PERMITTED")

            # 2. Geometry move -> P0 FAIL even with allow_color_only
            f_move = td / "moved.rbxl"
            f_move.write_bytes(self._build_synthetic_rbxl(part_pos=(10.5, 5.0, -20.0)))
            rep_move = mod.compare_manifests(mod.extract_manifest(f_move, protected_subtrees=subtrees), base_man, allow_color_only={"Plaza"})
            self.assertEqual(rep_move["verdict"], "FAIL")
            self.assertEqual(rep_move["protected_subtrees"]["Plaza"]["status"], "GEOMETRY_DRIFT")

            # 3. Script edit & custom SmoothGrid slot drop -> P0 FAIL
            f_bad = td / "bad.rbxl"
            f_bad.write_bytes(self._build_synthetic_rbxl(script_src="return 99", slot42_count=8))
            rep_bad = mod.compare_manifests(mod.extract_manifest(f_bad, protected_subtrees=subtrees), base_man)
            self.assertEqual(rep_bad["verdict"], "FAIL")
            self.assertTrue(any("scripts changed" in x for x in rep_bad["p0_issues"]))
            self.assertTrue(any("Terrain slot 42 dropped" in x for x in rep_bad["p0_issues"]))

            # 4. 1-indexed _ORIENT_TABLE[2] MUST decode to identity (0x02 in Roblox binary CFrames)
            self.assertEqual(mod._ORIENT_TABLE[2], (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0))

            # 5. Mirrored CFrame (det = -1) & NaN rotation matrix in Workspace -> P0 FAIL
            f_mir = td / "mirrored.rbxl"
            f_mir.write_bytes(self._build_synthetic_rbxl(part_rot=(-1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)))
            rep_mir = mod.compare_manifests(mod.extract_manifest(f_mir, protected_subtrees=subtrees), base_man)
            self.assertEqual(rep_mir["verdict"], "FAIL")
            self.assertEqual(rep_mir["mirrored_cframes_workspace"], 1)
            self.assertTrue(any("mirrored/non-finite CFrames" in x for x in rep_mir["p0_issues"]))

            f_nan = td / "nan_cf.rbxl"
            f_nan.write_bytes(self._build_synthetic_rbxl(part_rot=(float("nan"), 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)))
            rep_nan = mod.compare_manifests(mod.extract_manifest(f_nan, protected_subtrees=subtrees), base_man)
            self.assertEqual(rep_nan["verdict"], "FAIL")
            self.assertEqual(rep_nan["mirrored_cframes_workspace"], 1)


class TestAutoProfileAndInit(unittest.TestCase):
    def test_detects_python_backend_and_skips_visual_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            (repo / "pyproject.toml").write_text(
                '[project]\nname = "billing-api"\ndependencies = ["fastapi", "pytest"]\n',
                encoding="utf-8",
            )
            (repo / "tests").mkdir()
            (repo / "tests/test_api.py").write_text("def test_ok(): assert True\n", encoding="utf-8")

            prof = auto_profile.discover_profile(repo)
            self.assertEqual(prof["discovery"]["detected_stacks"], ["python"])
            self.assertIsNone(prof["discovery"]["matched_adapter"])
            self.assertFalse(prof["workflow"]["visual_pass_applicable"])
            self.assertEqual(prof["workflow"]["recommended_passes"], ["binary"])
            self.assertEqual(prof["verifier"]["command"], "pytest")
            self.assertIn(".venv/*", prof["guards"]["forbidden_tracked_globs"])
            self.assertIn("pyproject.toml", prof["guards"]["watch_hashes"])

    def test_detects_rust_and_go_unadapted_stacks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rust_repo = pathlib.Path(td) / "rust_cli"
            rust_repo.mkdir()
            (rust_repo / "Cargo.toml").write_text('[package]\nname = "fast-cli"\n', encoding="utf-8")
            (rust_repo / "Cargo.lock").write_text("# lock\n", encoding="utf-8")
            rprof = auto_profile.discover_profile(rust_repo)
            self.assertEqual(rprof["discovery"]["detected_stacks"], ["rust"])
            self.assertFalse(rprof["workflow"]["visual_pass_applicable"])
            self.assertEqual(rprof["verifier"]["command"], "cargo test")
            self.assertIn("target/*", rprof["guards"]["forbidden_tracked_globs"])
            self.assertIn("Cargo.lock", rprof["guards"]["watch_hashes"])

            go_repo = pathlib.Path(td) / "go_svc"
            go_repo.mkdir()
            (go_repo / "go.mod").write_text("module example.com/svc\ngo 1.23\n", encoding="utf-8")
            gprof = auto_profile.discover_profile(go_repo)
            self.assertEqual(gprof["discovery"]["detected_stacks"], ["go"])
            self.assertFalse(gprof["workflow"]["visual_pass_applicable"])
            self.assertEqual(gprof["verifier"]["command"], "go test ./...")

    def test_detects_multistack_monorepo_with_pnpm_and_python(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            (repo / "web").mkdir()
            (repo / "web/pnpm-lock.yaml").write_text("lockfileVersion: 9.0\n", encoding="utf-8")
            (repo / "web/package.json").write_text(
                json.dumps(
                    {
                        "name": "app-web",
                        "dependencies": {"react": "^19.0.0", "vite": "^6.0.0"},
                        "scripts": {"test": "vitest run", "build": "vite build"},
                    }
                ),
                encoding="utf-8",
            )
            (repo / "api/tests").mkdir(parents=True)
            (repo / "api/pyproject.toml").write_text('[project]\nname="api"\n[tool.pytest.ini_options]\n', encoding="utf-8")
            (repo / "api/tests/test_health.py").write_text("def test_h(): assert True\n", encoding="utf-8")

            prof = auto_profile.discover_profile(repo)
            self.assertEqual(set(prof["discovery"]["detected_stacks"]), {"web-frontend", "python"})
            self.assertIsNone(prof["discovery"]["matched_adapter"])
            self.assertTrue(prof["workflow"]["visual_pass_applicable"])
            self.assertIn("pnpm --dir web test", prof["verifier"]["commands"])
            self.assertIn("pnpm --dir web run build", prof["verifier"]["commands"])
            self.assertIn("pytest api", prof["verifier"]["commands"])
            self.assertIn("web/package.json", prof["guards"]["watch_hashes"])
            self.assertIn("api/pyproject.toml", prof["guards"]["watch_hashes"])

    def test_matches_builtin_adapters_and_skips_stub_npm_test(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rbx = pathlib.Path(td) / "rbx_game"
            rbx.mkdir()
            (rbx / "default.project.json").write_text('{"name":"demo"}', encoding="utf-8")
            (rbx / "wally.toml").write_text('[package]\nname="demo"\n', encoding="utf-8")
            p_rbx = auto_profile.discover_profile(rbx)
            self.assertEqual(p_rbx["discovery"]["matched_adapter"], "roblox-studio")
            self.assertEqual(len(p_rbx["builder"]["disallowed_tools"]), 45)
            self.assertTrue(p_rbx["workflow"]["visual_pass_applicable"])

            web = pathlib.Path(td) / "stub_web"
            web.mkdir()
            (web / "package.json").write_text(
                json.dumps(
                    {
                        "name": "stub-web",
                        "dependencies": {"react": "^19.0.0"},
                        "scripts": {"test": 'echo "Error: no test specified" && exit 1', "build": "vite build"},
                    }
                ),
                encoding="utf-8",
            )
            p_web = auto_profile.discover_profile(web)
            self.assertEqual(p_web["discovery"]["matched_adapter"], "web-frontend")
            self.assertEqual(p_web["verifier"]["command"], "npm run build")

    def test_unknown_stack_fallback_never_invents_commands(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            (repo / "README.md").write_text("# Custom DSL project\n", encoding="utf-8")
            prof = auto_profile.discover_profile(repo)
            self.assertEqual(prof["discovery"]["detected_stacks"], ["generic"])
            self.assertIsNone(prof["verifier"]["command"])
            self.assertFalse(prof["workflow"]["visual_pass_applicable"])
            self.assertIn(".env.local", prof["guards"]["forbidden_tracked_globs"])

            # If a Makefile genuinely defines `test:`, it is discovered honestly
            (repo / "Makefile").write_text("build:\n\techo build\ntest:\n\techo ok\n", encoding="utf-8")
            prof2 = auto_profile.discover_profile(repo)
            self.assertEqual(prof2["verifier"]["command"], "make test")

    def test_cli_init_dot_triad_autoload_and_profile_auto_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            subprocess.run(["git", "-C", str(repo), "init"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
            (repo / "pyproject.toml").write_text('[project]\nname="svc"\n', encoding="utf-8")
            (repo / "tests").mkdir()
            (repo / "tests/test_sample.py").write_text("import unittest\nclass T(unittest.TestCase):\n def test_x(self): self.assertTrue(True)\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, stdout=subprocess.PIPE)

            brief = repo / "brief.md"
            brief.write_text("Refactor async parser pipeline for better performance.", encoding="utf-8")
            out_dir = repo / "qa_out"

            # 1. --profile auto resolves on the fly without writing .triad/profile.json
            p_auto = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "builder",
                    "--prompt", str(brief),
                    "--out-dir", str(out_dir),
                    "--workdir", str(repo),
                    "--profile", "auto",
                    "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_auto = json.loads(p_auto.stdout)
            self.assertEqual(plan_auto["profile_source"], "auto-discovered")
            self.assertEqual(plan_auto["effort"], "medium")
            self.assertFalse((repo / ".triad/profile.json").exists())

            # 2. `triad init` writes .triad/profile.json and refuses overwrite without --force
            p_init = subprocess.run(
                [sys.executable, str(REPO_ROOT / "core/orchestrator.py"), "init", "--repo", str(repo)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            init_summary = json.loads(p_init.stdout)
            self.assertEqual(init_summary["detected_stacks"], ["python"])
            self.assertEqual(init_summary["verifier_command"], "python -m unittest discover -s tests")
            self.assertTrue((repo / ".triad/profile.json").is_file())

            p_dup = subprocess.run(
                [sys.executable, str(REPO_ROOT / "core/orchestrator.py"), "init", "--repo", str(repo)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
            )
            self.assertNotEqual(p_dup.returncode, 0)

            # 3. Omitting --profile automatically loads <workdir>/.triad/profile.json
            p_dot = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "builder",
                    "--prompt", str(brief),
                    "--out-dir", str(out_dir),
                    "--workdir", str(repo),
                    "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            self.assertEqual(json.loads(p_dot.stdout)["profile_source"], "repo-dot-triad")

            # 4. diff_guard.py --profile auto runs the discovered verifier & passes
            p_dg = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/diff_guard.py"),
                    "--repo", str(repo),
                    "--profile", "auto",
                    "--run-verifier",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            dg_res = json.loads(p_dg.stdout)
            self.assertEqual(dg_res["verdict"], "PASS")
            self.assertEqual(dg_res["custom_verifier"]["rc"], 0)

    def test_dogfood_discovers_triad_repo_itself(self) -> None:
        prof = auto_profile.discover_profile(REPO_ROOT)
        self.assertEqual(prof["discovery"]["detected_stacks"], ["python"])
        self.assertEqual(prof["verifier"]["command"], "python -m unittest discover -s tests")
        self.assertFalse(prof["workflow"]["visual_pass_applicable"])
        self.assertIn("tests/test_triad.py", prof["discovery"]["evidence"])


class TestMultiEngineRoleSwapping(unittest.TestCase):
    def test_resolve_engine_model_prevents_cross_engine_leak(self) -> None:
        cfg_claude_default = {"default_model": "claude-opus-5-6"}
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_claude_default, "claude", default_engine="claude"),
            "claude-opus-5-6",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_claude_default, "codex", default_engine="claude"),
            "gpt-6.3-astra",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_claude_default, "agy", default_engine="claude"),
            "gemini-4-neon-high",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_claude_default, "omp", default_engine="claude"),
            "antigravity-cli/gemini-helium",
        )

        cfg_with_map = {
            "engine": "codex",
            "default_model": "gpt-6.2-sol",
            "models": {"codex": "gpt-6.3-astra", "claude": "claude-sonnet-4-6", "agy": "gemini-4-carbon-high"},
        }
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_with_map, "claude", default_engine="claude"),
            "claude-sonnet-4-6",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model("custom-model", cfg_with_map, "agy", default_engine="claude"),
            "custom-model",
        )

        # Hybrid tier-aware model routing via effort_models (e.g. Sonnet for low/medium, Opus for high)
        cfg_hybrid = {
            "engine": "claude",
            "default_model": "claude-sonnet-5-6",
            "effort_models": {
                "claude": {
                    "low": "claude-sonnet-5-6",
                    "medium": "claude-sonnet-5-6",
                    "high": "claude-opus-5-6",
                }
            },
        }
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_hybrid, "claude", default_engine="codex", effort="low"),
            "claude-sonnet-5-6",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_hybrid, "claude", default_engine="codex", effort="high"),
            "claude-opus-5-6",
        )
        # Explicit --model always overrides effort_models, and switching engines never leaks claude models
        self.assertEqual(
            orchestrator.resolve_engine_model("claude-opus-5-6", cfg_hybrid, "claude", default_engine="codex", effort="medium"),
            "claude-opus-5-6",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_hybrid, "codex", default_engine="codex", effort="high"),
            "gpt-6.3-astra",
        )
        # Canonical models_by_tier takes precedence when both models_by_tier and effort_models are set
        cfg_both = {
            **cfg_hybrid,
            "models_by_tier": {"claude": {"low": "claude-haiku-5-0"}},
        }
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_both, "claude", default_engine="codex", effort="low"),
            "claude-haiku-5-0",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model(None, cfg_both, "claude", default_engine="codex", effort="high"),
            "claude-opus-5-6",
        )

    def test_claude_reviewer_isolation_and_image_guards(self) -> None:
        cmd_vis = orchestrator.build_claude_reviewer_command(
            model="claude-opus-5-6",
            effort="low",
            pass_kind="visual",
            images=["v1.jpg", "v2.jpg"],
            max_images=6,
            ephemeral=True,
            claude_exe="claude",
        )
        self.assertIn("--safe-mode", cmd_vis)
        self.assertIn("--strict-mcp-config", cmd_vis)
        self.assertIn("--permission-mode", cmd_vis)
        self.assertEqual(cmd_vis[cmd_vis.index("--permission-mode") + 1], "plan")
        self.assertIn("--permission-prompts", cmd_vis)
        self.assertEqual(cmd_vis[cmd_vis.index("--permission-prompts") + 1], "none")
        self.assertIn("--no-session-persistence", cmd_vis)
        self.assertNotIn("Bash", cmd_vis[cmd_vis.index("--allowedTools") + 1].split(","))
        self.assertIn("Bash", cmd_vis[cmd_vis.index("--disallowedTools") + 1].split(","))
        self.assertIn("Edit", cmd_vis[cmd_vis.index("--disallowedTools") + 1].split(","))
        self.assertIn("Write", cmd_vis[cmd_vis.index("--disallowedTools") + 1].split(","))

        cmd_bin = orchestrator.build_claude_reviewer_command(
            model="claude-opus-5-6",
            effort="medium",
            pass_kind="binary",
            images=[],
            ephemeral=False,
            claude_exe="claude",
        )
        self.assertNotIn("--no-session-persistence", cmd_bin)
        self.assertIn("Bash", cmd_bin[cmd_bin.index("--allowedTools") + 1].split(","))
        self.assertIn("Write", cmd_bin[cmd_bin.index("--disallowedTools") + 1].split(","))

        with self.assertRaises(ValueError):
            orchestrator.build_claude_reviewer_command(
                model="claude-opus-5-6", effort="low", pass_kind="visual",
                images=[f"{i}.jpg" for i in range(7)], max_images=6,
            )
        with self.assertRaises(ValueError):
            orchestrator.build_claude_reviewer_command(
                model="claude-opus-5-6", effort="low", pass_kind="binary", images=["v1.jpg"],
            )

    def test_codex_builder_and_ephemeral_toggle(self) -> None:
        cmd_eph = orchestrator.build_codex_builder_command(
            model="gpt-6.3-astra",
            effort="medium",
            workdir="/tmp/repo",
            out_md="/tmp/out.md",
            ignore_user_config=True,
            ephemeral=True,
            is_windows=True,
            codex_exe="codex",
        )
        self.assertIn("--ignore-user-config", cmd_eph)
        self.assertIn('approval_policy="never"', cmd_eph)
        self.assertIn('windows.sandbox="unelevated"', cmd_eph)
        self.assertIn("workspace-write", cmd_eph)
        self.assertIn("--ephemeral", cmd_eph)

        cmd_persist = orchestrator.build_codex_builder_command(
            model="gpt-6.3-astra",
            effort="low",
            workdir="/tmp/repo",
            out_md="/tmp/out.md",
            ignore_user_config=False,
            ephemeral=False,
            is_windows=False,
            codex_exe="codex",
        )
        self.assertNotIn("--ignore-user-config", cmd_persist)
        self.assertNotIn('windows.sandbox="unelevated"', cmd_persist)
        self.assertNotIn("--ephemeral", cmd_persist)

    def test_agy_builder_and_reviewer_commands(self) -> None:
        cmd_b = orchestrator.build_agy_command(
            model="gemini-4-neon-high",
            effort="medium",
            mode="accept-edits",
            sandbox=True,
            disable_slash_commands=True,
            no_server=True,
            agy_exe="agy",
        )
        self.assertNotIn("-p", cmd_b)
        self.assertEqual(cmd_b[cmd_b.index("--input-format") + 1], "stream-json")
        self.assertEqual(cmd_b[cmd_b.index("--output-format") + 1], "stream-json")
        self.assertEqual(cmd_b[cmd_b.index("--mode") + 1], "accept-edits")
        self.assertIn("--disable-slash-commands", cmd_b)
        self.assertIn("--no-server", cmd_b)
        self.assertIn("--sandbox", cmd_b)
        self.assertNotIn("--dangerously-skip-permissions", cmd_b)

        cmd_r = orchestrator.build_agy_reviewer_command(
            model="gemini-4-neon-high",
            effort="low",
            pass_kind="visual",
            settings_path="/tmp/ro.settings.json",
            images=["a.jpg"],
            max_images=6,
            agy_exe="agy",
        )
        self.assertEqual(cmd_r[cmd_r.index("--mode") + 1], "plan")
        self.assertEqual(cmd_r[cmd_r.index("--settings") + 1], "/tmp/ro.settings.json")
        self.assertNotIn("--dangerously-skip-permissions", cmd_r)

        vis_settings = orchestrator.build_agy_readonly_settings("visual")
        bin_settings = orchestrator.build_agy_readonly_settings("binary")
        vis_deny = vis_settings["permissions"]["deny"]
        bin_deny = bin_settings["permissions"]["deny"]
        self.assertIn("write_file(*)", vis_deny)
        self.assertIn("mcp(*)", vis_deny)
        self.assertIn("command(*)", vis_deny)
        self.assertNotIn("command(*)", vis_settings["permissions"].get("allow", []))
        self.assertIn("write_file(*)", bin_deny)
        self.assertNotIn("command(*)", bin_deny)
        self.assertEqual(bin_settings["permissions"].get("allow"), ["command(*)"])

        with self.assertRaises(ValueError):
            orchestrator.build_agy_reviewer_command(
                model="gemini-4-neon-high", effort="low", pass_kind="binary",
                settings_path="ro.json", images=["a.jpg"],
            )

        # Windows -> WSL bridge for --engine agy (translates drive paths & preserves argv quoting)
        self.assertEqual(orchestrator.windows_to_wsl_path(r"D:\Games\My Mod"), "/mnt/d/Games/My Mod")
        self.assertEqual(orchestrator.windows_to_wsl_path("/already/posix"), "/already/posix")
        cmd_wsl = orchestrator.build_agy_command(
            model="gemini-helium",
            effort="medium",
            mode="accept-edits",
            sandbox=True,
            settings_path=r"D:\Games\ro.settings.json",
            skip_permissions=True,
            wsl_distro="Debian",
            wsl_cwd=r"D:\Games\My Mod",
            agy_exe="agy",
        )
        self.assertEqual(cmd_wsl[:6], ["wsl", "-d", "Debian", "--cd", "/mnt/d/Games/My Mod", "-e"])
        self.assertIn("agy", cmd_wsl)
        self.assertIn("$HOME/.gemini/bin:$HOME/.local/bin:$PATH", " ".join(cmd_wsl))
        self.assertEqual(cmd_wsl[cmd_wsl.index("--settings") + 1], "/mnt/d/Games/ro.settings.json")
        self.assertIn("--dangerously-skip-permissions", cmd_wsl)

        # WSL image appendix translates Windows drive paths to /mnt/<drive>/... for Pass 1 visual review
        from unittest import mock
        with mock.patch.object(orchestrator.pathlib.Path, "resolve", return_value=r"D:\Games\shots\view_01.jpg"):
            appendix_wsl = orchestrator.format_image_read_appendix(["view_01.jpg"], "read_file", wsl_translate=True)
            appendix_win = orchestrator.format_image_read_appendix(["view_01.jpg"], "read_file", wsl_translate=False)
        self.assertIn("- /mnt/d/Games/shots/view_01.jpg", appendix_wsl)
        self.assertNotIn("D:\\Games", appendix_wsl)
        self.assertIn(r"- D:\Games\shots\view_01.jpg", appendix_win)

    def test_parse_agy_stream_success_and_error(self) -> None:
        lines = [
            json.dumps({"event": "init", "conversation_id": "cid-1", "init": {"cwd": "/repo", "tools": ["read_file", "run_command"], "permission_mode": "request-review", "model": "gemini-4-neon-high"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE", "tool_name": "read_file"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "ACTIVE", "tool_name": "save_place"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE", "tool_name": "save_place"}}),
            json.dumps({"event": "result", "result": {"conversation_id": "cid-1", "status": "SUCCESS", "response": "AUDIT OK", "num_turns": 2, "duration_seconds": 4.2, "usage": {"input_tokens": 1200, "output_tokens": 300, "thinking_tokens": 100, "cache_read_tokens": 500, "total_tokens": 1500}}}),
        ]
        parsed = orchestrator.parse_agy_stream("\n".join(lines).encode("utf-8"))
        self.assertEqual(parsed["init"]["tools"], 2)
        self.assertEqual(parsed["tool_calls"], 2)
        self.assertEqual(parsed["save_calls"], 1)
        self.assertEqual(parsed["tokens"], 1500)
        self.assertFalse(parsed["result"]["is_error"])
        self.assertEqual(parsed["result"]["result"], "AUDIT OK")

        err_raw = json.dumps({"event": "result", "result": {"status": "ERROR", "response": "", "error": "invalid model"}}).encode("utf-8")
        err_parsed = orchestrator.parse_agy_stream(err_raw)
        self.assertTrue(err_parsed["result"]["is_error"])
        self.assertEqual(err_parsed["result"]["error"], "invalid model")

    def test_omp_builder_and_reviewer_commands(self) -> None:
        cmd_b = orchestrator.build_omp_command(
            model="antigravity-cli/gemini-helium",
            effort="medium",
            tools=orchestrator._normalize_omp_tools(["Read", "Write", "Edit", "Bash", "Glob", "Grep", "mcp__foo__bar"]),
            strict_tools=True,
            ephemeral=True,
            omp_exe="omp",
        )
        self.assertIn("-p", cmd_b)
        self.assertEqual(cmd_b[cmd_b.index("--mode") + 1], "json")
        self.assertEqual(cmd_b[cmd_b.index("--model") + 1], "antigravity-cli/gemini-helium")
        self.assertEqual(cmd_b[cmd_b.index("--thinking") + 1], "medium")
        for flag in (
            "--no-session",
            "--no-extensions",
            "--no-skills",
            "--no-rules",
            "--no-context-files",
            "--no-lsp",
            "--no-title",
            "--no-judge",
            "--no-spotlight",
            "--no-tools",
        ):
            self.assertIn(flag, cmd_b)
        tools_val = cmd_b[cmd_b.index("--tools") + 1].split(",")
        self.assertEqual(tools_val, ["read", "write", "edit", "bash", "glob", "grep"])
        self.assertNotIn("mcp__foo__bar", tools_val)

        cmd_rv = orchestrator.build_omp_reviewer_command(
            model="antigravity-cli/gemini-helium",
            effort="low",
            pass_kind="visual",
            images=["v1.jpg"],
            max_images=6,
            ephemeral=True,
            omp_exe="omp",
        )
        rv_tools = cmd_rv[cmd_rv.index("--tools") + 1].split(",")
        self.assertEqual(rv_tools, ["read", "grep", "glob"])
        self.assertNotIn("bash", rv_tools)
        self.assertNotIn("write", rv_tools)
        self.assertNotIn("edit", rv_tools)

        cmd_rb = orchestrator.build_omp_reviewer_command(
            model="antigravity-cli/gemini-helium",
            effort="high",
            pass_kind="binary",
            images=[],
            ephemeral=False,
            omp_exe="omp",
        )
        self.assertNotIn("--no-session", cmd_rb)
        rb_tools = cmd_rb[cmd_rb.index("--tools") + 1].split(",")
        # Default OMP binary reviewer omits bash because OMP has no OS-level read-only sandbox
        self.assertEqual(rb_tools, ["read", "grep", "glob"])
        self.assertNotIn("bash", rb_tools)
        self.assertNotIn("write", rb_tools)
        self.assertNotIn("edit", rb_tools)

        cmd_rb_optin = orchestrator.build_omp_reviewer_command(
            model="antigravity-cli/gemini-helium",
            effort="high",
            pass_kind="binary",
            images=[],
            ephemeral=True,
            allow_bash=True,
            omp_exe="omp",
        )
        rb_optin_tools = cmd_rb_optin[cmd_rb_optin.index("--tools") + 1].split(",")
        self.assertEqual(rb_optin_tools, ["read", "grep", "glob", "bash"])
        self.assertNotIn("write", rb_optin_tools)
        self.assertNotIn("edit", rb_optin_tools)

        # Visual pass NEVER includes bash even if allow_bash=True is passed
        cmd_rv_optin = orchestrator.build_omp_reviewer_command(
            model="antigravity-cli/gemini-helium",
            effort="low",
            pass_kind="visual",
            images=["v1.jpg"],
            allow_bash=True,
            omp_exe="omp",
        )
        self.assertNotIn("bash", cmd_rv_optin[cmd_rv_optin.index("--tools") + 1].split(","))

        with self.assertRaises(ValueError):
            orchestrator.build_omp_reviewer_command(
                model="antigravity-cli/gemini-helium",
                effort="low",
                pass_kind="binary",
                images=["v1.jpg"],
            )
        with self.assertRaises(ValueError):
            orchestrator.build_omp_reviewer_command(
                model="antigravity-cli/gemini-helium",
                effort="low",
                pass_kind="visual",
                images=[f"{i}.jpg" for i in range(7)],
                max_images=6,
            )

    def test_parse_omp_stream_success_and_error(self) -> None:
        lines = [
            json.dumps({"type": "session", "version": 3, "id": "sess-1", "cwd": "/repo"}),
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "tool_execution_end", "toolName": "read", "isError": False}),
            json.dumps({"type": "tool_execution_end", "toolName": "save_artifact", "isError": False}),
            json.dumps({
                "type": "turn_end",
                "message": {
                    "role": "assistant",
                    "provider": "antigravity-cli",
                    "model": "gemini-helium",
                    "content": [{"type": "toolCall", "name": "read"}],
                    "usage": {"input": 2950, "output": 44, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 2994, "cost": {"total": 0.000643}},
                    "stopReason": "toolUse",
                },
            }),
            json.dumps({
                "type": "turn_end",
                "message": {
                    "role": "assistant",
                    "provider": "antigravity-cli",
                    "model": "gemini-helium",
                    "content": [{"type": "text", "text": "OMP BUILD OK"}],
                    "usage": {"input": 60, "output": 10, "cacheRead": 2900, "cacheWrite": 0, "totalTokens": 2970, "cost": {"total": 0.00008}},
                    "stopReason": "stop",
                },
            }),
            json.dumps({"type": "agent_end", "messages": [], "isTerminal": True}),
        ]
        parsed = orchestrator.parse_omp_stream(("\n".join(lines)).encode("utf-16-le"))
        self.assertEqual(parsed["init"]["session_id"], "sess-1")
        self.assertEqual(parsed["init"]["model"], "gemini-helium")
        self.assertEqual(parsed["init"]["provider"], "antigravity-cli")
        self.assertEqual(parsed["result"]["turns"], 2)
        self.assertEqual(parsed["tool_calls"], 2)
        self.assertEqual(parsed["save_calls"], 1)
        self.assertEqual(parsed["tokens"], 5964)
        self.assertAlmostEqual(parsed["result"]["cost_usd"], 0.000723, places=6)
        self.assertFalse(parsed["result"]["is_error"])
        self.assertEqual(parsed["result"]["result"], "OMP BUILD OK")

        err_line = json.dumps({
            "type": "turn_end",
            "message": {
                "role": "assistant",
                "model": "gemini-helium",
                "content": [],
                "usage": {"input": 0, "output": 0, "totalTokens": 0, "cost": {"total": 0}},
                "stopReason": "error",
                "errorMessage": "ResourceExhausted (HTTP 429)",
            },
        }).encode("utf-8")
        err_parsed = orchestrator.parse_omp_stream(err_line)
        self.assertTrue(err_parsed["result"]["is_error"])
        self.assertEqual(err_parsed["result"]["error"], "ResourceExhausted (HTTP 429)")

    def test_all_six_role_engine_cli_dry_runs(self) -> None:
        prof_path = REPO_ROOT / "examples/generic-code-repo/profile.json"
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            brief = tdp / "brief.md"
            brief.write_text("Micro-fix typo in README docs.", encoding="utf-8")
            out_dir = tdp / "runs"

            # Builder x (claude, codex, agy, omp)
            for eng, expected_model, expected_flag in (
                ("claude", "claude-opus-5-6", "--strict-mcp-config"),
                ("codex", "gpt-6.3-astra", "workspace-write"),
                ("agy", "gemini-4-neon-high", "accept-edits"),
                ("omp", "antigravity-cli/gemini-helium", "--no-tools"),
            ):
                p = subprocess.run(
                    [
                        sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                        "builder", "--prompt", str(brief), "--out-dir", str(out_dir),
                        "--profile", str(prof_path), "--engine", eng, "--dry-run",
                    ],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
                )
                plan = json.loads(p.stdout)
                self.assertEqual(plan["engine"], eng)
                self.assertEqual(plan["model"], expected_model)
                self.assertIn(expected_flag, plan["command"])

            # Reviewer x (codex, claude, agy, omp) for visual & binary
            for eng, expected_model in (
                ("codex", "gpt-6.3-astra"),
                ("claude", "claude-opus-5-6"),
                ("agy", "gemini-4-neon-high"),
                ("omp", "antigravity-cli/gemini-helium"),
            ):
                pv = subprocess.run(
                    [
                        sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                        "reviewer", "--prompt", str(brief), "--out-dir", str(out_dir),
                        "--pass", "visual", "--images", "view_01.jpg",
                        "--profile", str(prof_path), "--engine", eng, "--dry-run",
                    ],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
                )
                plan_v = json.loads(pv.stdout)
                self.assertEqual(plan_v["engine"], eng)
                self.assertEqual(plan_v["model"], expected_model)
                self.assertEqual(plan_v["image_count"], 1)
                if eng in ("claude", "agy", "omp"):
                    self.assertEqual(plan_v["image_delivery"], "prompt_read_tool")

                pb = subprocess.run(
                    [
                        sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                        "reviewer", "--prompt", str(brief), "--out-dir", str(out_dir),
                        "--pass", "binary",
                        "--profile", str(prof_path), "--engine", eng, "--dry-run",
                    ],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
                )
                plan_b = json.loads(pb.stdout)
                self.assertEqual(plan_b["engine"], eng)
                self.assertEqual(plan_b["image_count"], 0)

            # --no-ephemeral disables --ephemeral on codex reviewer
            p_ne = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--prompt", str(brief), "--out-dir", str(out_dir),
                    "--pass", "binary", "--profile", str(prof_path),
                    "--engine", "codex", "--no-ephemeral", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_ne = json.loads(p_ne.stdout)
            self.assertFalse(plan_ne["ephemeral"])
            self.assertNotIn("--ephemeral", plan_ne["command"])

    def test_codex_reviewer_medium_high_range_and_overrides(self) -> None:
        # Codex Reviewer defaults to subscription-safe adaptive medium <-> high range
        v_target = orchestrator.classify_effort(
            "Targeted check on portal wing wall.", role="reviewer-visual", engine="codex"
        )
        self.assertEqual(v_target.effort, "medium")
        v_full = orchestrator.classify_effort(
            "Full visual adversarial diff against reference photos.", role="reviewer-visual", engine="codex"
        )
        self.assertEqual(v_full.effort, "high")
        b_delta = orchestrator.classify_effort(
            "Delta binary audit via diff_guard.", role="reviewer-binary", engine="codex"
        )
        self.assertEqual(b_delta.effort, "medium")
        b_full = orchestrator.classify_effort(
            "Full-map milestone audit covering all 9 gates and SmoothGrid.", role="reviewer-binary", engine="codex"
        )
        self.assertEqual(b_full.effort, "high")
        b_esc = orchestrator.classify_effort(
            "Delta binary audit via diff_guard.",
            role="reviewer-binary",
            escalated_from="medium",
            engine="codex",
        )
        self.assertEqual(b_esc.effort, "high")

        # Claude Reviewer keeps standard low/medium/high unless profile sets effort_range
        c_delta = orchestrator.classify_effort(
            "Delta binary audit via diff_guard.", role="reviewer-binary", engine="claude"
        )
        self.assertEqual(c_delta.effort, "low")

        # Profile effort_range / effort_ranges custom override (including opt-in high..xhigh)
        custom_prof = {"reviewer": {"effort_ranges": {"codex": ["high", "xhigh"], "claude": ["medium", "xhigh"]}}}
        self.assertEqual(
            orchestrator.classify_effort("Targeted check.", role="reviewer-visual", profile=custom_prof, engine="codex").effort,
            "high",
        )
        self.assertEqual(
            orchestrator.classify_effort("Full visual adversarial diff.", role="reviewer-visual", profile=custom_prof, engine="codex").effort,
            "xhigh",
        )
        self.assertEqual(
            orchestrator.classify_effort("Full visual adversarial diff.", role="reviewer-visual", profile=custom_prof, engine="claude").effort,
            "high",
        )
        self.assertEqual(
            orchestrator.classify_effort("Disputed P0 redesign from scratch.", role="reviewer-visual", profile=custom_prof, engine="claude").effort,
            "xhigh",
        )

        # CLI dry-run verifies codex reviewer picks medium/high automatically and --effort xhigh works explicitly
        prof_path = REPO_ROOT / "examples/generic-code-repo/profile.json"
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            b_micro = tdp / "micro.md"
            b_micro.write_text("Delta check on header spacing.", encoding="utf-8")
            b_full_p = tdp / "full.md"
            b_full_p.write_text("Full visual adversarial diff against reference photos.", encoding="utf-8")
            out_dir = tdp / "runs"

            p_med = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--prompt", str(b_micro), "--out-dir", str(out_dir),
                    "--pass", "visual", "--images", "v1.jpg",
                    "--profile", str(prof_path), "--engine", "codex", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_med = json.loads(p_med.stdout)
            self.assertEqual(plan_med["effort"], "medium")
            self.assertEqual(plan_med["effort_range"], ["medium", "high"])
            self.assertEqual(plan_med["command"][plan_med["command"].index("--effort") + 1], "medium")

            p_hi = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--prompt", str(b_full_p), "--out-dir", str(out_dir),
                    "--pass", "visual", "--images", "v1.jpg",
                    "--profile", str(prof_path), "--engine", "codex", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_hi = json.loads(p_hi.stdout)
            self.assertEqual(plan_hi["effort"], "high")
            self.assertEqual(plan_hi["command"][plan_hi["command"].index("--effort") + 1], "high")

            p_xhi = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--prompt", str(b_full_p), "--out-dir", str(out_dir),
                    "--pass", "visual", "--images", "v1.jpg",
                    "--profile", str(prof_path), "--engine", "codex", "--effort", "xhigh", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_xhi = json.loads(p_xhi.stdout)
            self.assertEqual(plan_xhi["effort"], "xhigh")
            self.assertEqual(plan_xhi["command"][plan_xhi["command"].index("--effort") + 1], "xhigh")

            p_cls = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "classify", "--prompt", str(b_full_p), "--role", "reviewer-visual", "--engine", "codex",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            self.assertEqual(json.loads(p_cls.stdout)["effort"], "high")

            p_b_xhi = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(b_micro), "--out-dir", str(out_dir),
                    "--profile", str(prof_path), "--effort", "xhigh", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            self.assertEqual(json.loads(p_b_xhi.stdout)["effort"], "xhigh")

    def test_reviewer_mechanical_pass_cap_token_budget_delta_scope_and_content_filter(self) -> None:
        # 1. Content filter detection (OpenAI cybersecurity false-positive guard)
        cf = orchestrator.detect_content_filter_error(
            "ERROR: This content was flagged for possible cybersecurity risk. If this seems wrong..."
        )
        self.assertEqual(cf["error_kind"], "content_filter")
        self.assertIn("rephrase", cf["retry_hint"])
        self.assertEqual(orchestrator.detect_content_filter_error("VERDICT: PASS (0 P0, 0 P1)"), {})

        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            prompt_p = tdp / "audit.md"
            # Intentionally contains heavy signals ("architectural overhaul", "database migration", "P0")
            # to verify Pass 2 auto-delta still clamps Codex effort to medium!
            prompt_p.write_text(
                "Verify prior P0 database migration and architectural overhaul fixes.\n",
                encoding="utf-8",
            )
            out_dir = tdp / "runs"
            ledger = tdp / "ledger.jsonl"

            # Pass 1 (empty ledger): scope=full, effort=high, allowed
            p1 = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--prompt", str(prompt_p), "--out-dir", str(out_dir),
                    "--pass", "binary", "--engine", "codex", "--ledger", str(ledger), "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan1 = json.loads(p1.stdout)
            self.assertEqual(plan1["scope"], "full")
            self.assertEqual(plan1["effort"], "high")
            self.assertFalse(plan1["budget_guard"]["would_block"])

            # Seed ledger with 1 completed pass + 1 zero-token startup crash (should only count as 1 pass)
            orchestrator.append_ledger(ledger, {"role": "reviewer-binary", "rc": 0, "tokens": 90000})
            orchestrator.append_ledger(ledger, {"role": "reviewer-binary", "rc": 1, "tokens": 0})

            # Pass 2 (--scope auto): automatically switches to delta and clamps effort to medium floor!
            p2 = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--prompt", str(prompt_p), "--out-dir", str(out_dir),
                    "--pass", "binary", "--engine", "codex", "--ledger", str(ledger), "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan2 = json.loads(p2.stdout)
            self.assertEqual(plan2["scope"], "delta")
            self.assertEqual(plan2["effort"], "medium")
            self.assertEqual(plan2["budget_guard"]["prior_role_passes"], 1)
            self.assertFalse(plan2["budget_guard"]["would_block"])

            # Seed 2nd pass (even a mid-run content_filter burn with tokens > 0 counts!)
            orchestrator.append_ledger(
                ledger,
                {"role": "reviewer-binary", "rc": 1, "tokens": 95000, "error_kind": "content_filter"},
            )

            # Pass 3 without --allow-extra-pass MUST be mechanically refused (exit code 2) BEFORE spawning CLI
            captured_stdin: list[bytes] = []
            prof_arg = str(REPO_ROOT / "examples/generic-code-repo/profile.json")

            def _fake_run(cmd, input=None, **kwargs):
                captured_stdin.append(input or b"")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"codex\nPASS\ntokens used\n12,345\n")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_fake_run):
                rc_block = orchestrator.main(
                    [
                        "reviewer", "--prompt", str(prompt_p), "--out-dir", str(out_dir),
                        "--pass", "binary", "--engine", "codex", "--profile", prof_arg, "--ledger", str(ledger),
                    ]
                )
                self.assertEqual(rc_block, 2)
                self.assertEqual(len(captured_stdin), 0, "Blocked reviewer pass must never spawn CLI")

                # Explicit --allow-extra-pass runs and injects DELTA VERIFICATION MODE guard
                rc_ok = orchestrator.main(
                    [
                        "reviewer", "--prompt", str(prompt_p), "--out-dir", str(out_dir),
                        "--pass", "binary", "--engine", "codex", "--profile", prof_arg, "--ledger", str(ledger),
                        "--allow-extra-pass",
                    ]
                )
                self.assertEqual(rc_ok, 0)
                self.assertEqual(len(captured_stdin), 1)
                self.assertIn(b"DELTA VERIFICATION MODE", captured_stdin[0])

            # Token budget cap check (even with 1 pass, >=250k cumulative reviewer tokens blocks)
            ledger_tok = tdp / "ledger_tok.jsonl"
            orchestrator.append_ledger(ledger_tok, {"role": "reviewer-binary", "rc": 0, "tokens": 260000})
            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_fake_run):
                rc_tok_block = orchestrator.main(
                    [
                        "reviewer", "--prompt", str(prompt_p), "--out-dir", str(out_dir),
                        "--pass", "binary", "--engine", "codex", "--profile", prof_arg, "--ledger", str(ledger_tok),
                    ]
                )
                self.assertEqual(rc_tok_block, 2)


class TestModelsByTierAndPlaytestMode(unittest.TestCase):
    """Verify `builder.models_by_tier` and `--mode playtest` stay inside TRIAD's 3-role architecture."""

    def test_models_by_tier_and_cross_engine_safety(self) -> None:
        role_cfg = {
            "engine": "claude",
            "default_model": "claude-opus-5-6",
            "models_by_tier": {
                "low": "claude-sonnet-5-6",
                "medium": "claude-opus-5-6",
                "high": "claude-opus-5-6",
            },
        }
        self.assertEqual(
            orchestrator.resolve_engine_model(None, role_cfg, "claude", "claude", effort="low"),
            "claude-sonnet-5-6",
        )
        self.assertEqual(
            orchestrator.resolve_engine_model(None, role_cfg, "claude", "claude", effort="medium"),
            "claude-opus-5-6",
        )
        # Explicit --model wins over models_by_tier
        self.assertEqual(
            orchestrator.resolve_engine_model("custom-model", role_cfg, "claude", "claude", effort="low"),
            "custom-model",
        )
        # Cross-engine isolation: flat claude models_by_tier must NEVER leak into codex engine!
        self.assertEqual(
            orchestrator.resolve_engine_model(None, role_cfg, "codex", "claude", effort="low"),
            orchestrator.DEFAULT_ENGINE_MODELS["codex"],
        )

    def test_roblox_playtest_mode_blocks_save_place_and_uses_sonnet(self) -> None:
        profile_path = REPO_ROOT / "adapters/roblox-studio/profile.json"
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            brief = td / "playtest_brief.md"
            brief.write_text("Run Play Solo 8-point FPS benchmark and walkability check.\n", encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "builder",
                    "--prompt", str(brief),
                    "--out-dir", str(td / "out"),
                    "--workdir", str(REPO_ROOT),
                    "--profile", str(profile_path),
                    "--mode", "playtest",
                    "--dry-run",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            plan = json.loads(proc.stdout)
            self.assertEqual(plan["role"], "builder")
            self.assertEqual(plan["mode"], "playtest")
            self.assertEqual(plan["model"], "claude-sonnet-5-6")
            self.assertIn(plan["effort"], ("medium", "high"))
            cmd_str = " ".join(plan["command"])
            self.assertIn("mcp__Roblox_Studio__start_stop_play", cmd_str)
            self.assertIn("mcp__Roblox_Studio__character_navigation", cmd_str)
            # save_place MUST be in --disallowedTools and NOT in --allowedTools
            allowed_idx = plan["command"].index("--allowedTools") + 1
            disallowed_idx = plan["command"].index("--disallowedTools") + 1
            self.assertNotIn("mcp__Roblox_Studio__save_place", plan["command"][allowed_idx])
            self.assertIn("mcp__Roblox_Studio__save_place", plan["command"][disallowed_idx])

    def test_roblox_per_pass_reviewer_and_fallback(self) -> None:
        profile_path = REPO_ROOT / "adapters/roblox-studio/profile.json"
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            brief = td / "rev_brief.md"
            brief.write_text("Audit corridor geometry, turnout gauge, and visual fidelity.\n", encoding="utf-8")
            img = td / "view.jpg"
            img.write_bytes(b"\xff\xd8\xff\xd9")

            def _run_rev(extra: list[str]) -> dict:
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "core/orchestrator.py"),
                        "reviewer",
                        "--prompt", str(brief),
                        "--out-dir", str(td / "out"),
                        "--workdir", str(REPO_ROOT),
                        "--profile", str(profile_path),
                        "--dry-run",
                        *extra,
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return json.loads(proc.stdout)

            p1 = _run_rev(["--pass", "visual", "--images", str(img)])
            self.assertEqual(p1["engine"], "codex")
            self.assertEqual(p1["model"], "gpt-6.3-astra")
            self.assertEqual(p1["effort_range"], ["medium", "high"])
            self.assertIn(p1["effort"], ("medium", "high"))

            p1_fb = _run_rev(["--pass", "visual", "--use-fallback", "--images", str(img)])
            self.assertEqual(p1_fb["engine"], "claude")
            self.assertEqual(p1_fb["model"], "claude-opus-5-6")
            self.assertTrue(p1_fb["using_fallback"])

            p2 = _run_rev(["--pass", "binary"])
            self.assertEqual(p2["engine"], "claude")
            self.assertEqual(p2["model"], "claude-sonnet-5-6")
            self.assertEqual(p2["effort_range"], ["low", "high"])
            self.assertTrue(p2["zero_user_mcp"])

            p2_fb = _run_rev(["--pass", "binary", "--use-fallback"])
            self.assertEqual(p2_fb["engine"], "codex")
            self.assertEqual(p2_fb["model"], "gpt-6.3-astra")
            self.assertTrue(p2_fb["using_fallback"])


class TestHookIsolationVanillaWebAndSandboxGuards(unittest.TestCase):
    def test_claude_builder_hook_isolation_setting_sources(self) -> None:
        cmd = orchestrator.build_claude_command(
            model="claude-sonnet-5-6",
            effort="medium",
            setting_sources="project,local",
            claude_exe="claude",
        )
        self.assertIn("--setting-sources", cmd)
        idx = cmd.index("--setting-sources")
        self.assertEqual(cmd[idx + 1], "project,local")

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            brief = root / "brief.md"
            brief.write_text("Fix CSS button contrast.\n", encoding="utf-8")
            prof = root / "profile.json"
            prof.write_text(
                json.dumps(
                    {
                        "name": "hook-test",
                        "builder": {
                            "engine": "claude",
                            "default_model": "claude-sonnet-5-6",
                            "disable_user_hooks": True,
                            "strict_mcp": True,
                        },
                    }
                ),
                encoding="utf-8",
            )
            p1 = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(brief), "--out-dir", str(root / "out"),
                    "--profile", str(prof), "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan1 = json.loads(p1.stdout)
            self.assertEqual(plan1["setting_sources"], "project,local")
            self.assertIn("--setting-sources", plan1["command"])

            p2 = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(brief), "--out-dir", str(root / "out"),
                    "--profile", "auto", "--workdir", str(REPO_ROOT),
                    "--disable-user-hooks", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan2 = json.loads(p2.stdout)
            self.assertEqual(plan2["setting_sources"], "project,local")
            self.assertIn("--setting-sources", plan2["command"])

    def test_resolve_executable_finds_gemini_bin_agy(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td)
            win_agy = fake_home / ".gemini" / "bin" / "agy.exe"
            win_agy.parent.mkdir(parents=True)
            win_agy.write_text("", encoding="utf-8")
            with (
                mock.patch.object(orchestrator.shutil, "which", return_value=None),
                mock.patch.object(orchestrator.platform, "system", return_value="Windows"),
                mock.patch.object(orchestrator.pathlib.Path, "home", return_value=fake_home),
            ):
                self.assertEqual(orchestrator.resolve_executable("agy"), str(win_agy))

            posix_agy = fake_home / ".gemini" / "bin" / "agy"
            posix_agy.write_text("", encoding="utf-8")
            with (
                mock.patch.object(orchestrator.shutil, "which", return_value=None),
                mock.patch.object(orchestrator.platform, "system", return_value="Linux"),
                mock.patch.object(orchestrator.pathlib.Path, "home", return_value=fake_home),
            ):
                self.assertEqual(orchestrator.resolve_executable("agy"), str(posix_agy))

    def test_detects_zero_build_python_and_vanilla_web_static(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "py_web_app"
            (repo / "web").mkdir(parents=True)
            (repo / "tests").mkdir(parents=True)
            (repo / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
            (repo / "tests" / "test_app.py").write_text("import unittest\n", encoding="utf-8")
            (repo / "web" / "index.html").write_text("<!doctype html><h1>Demo</h1>\n", encoding="utf-8")
            (repo / "web" / "styles.css").write_text("body { margin: 0; }\n", encoding="utf-8")
            (repo / "web" / "app.js").write_text("console.log('ok');\n", encoding="utf-8")

            prof = auto_profile.discover_profile(repo)
            self.assertEqual(prof["discovery"]["detected_stacks"], ["python", "web-static"])
            self.assertTrue(prof["workflow"]["visual_pass_applicable"])
            self.assertEqual(prof["workflow"]["recommended_passes"], ["visual", "binary"])
            self.assertEqual(prof["verifier"]["command"], "python -m unittest discover -s tests")
            self.assertIn(r"\bcss\b", prof["effort_signals"]["low"])
            self.assertIn(r"\bvisual redesign\b", prof["effort_signals"]["high"])

        # Negative checks: stray .html without CSS/JS, and generic assets/ dir on Roblox repo should NOT trigger web-static
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "py_docs_only"
            (repo / "docs").mkdir(parents=True)
            (repo / "pyproject.toml").write_text("[project]\nname = 'docs'\n", encoding="utf-8")
            (repo / "docs" / "report.html").write_text("<html></html>\n", encoding="utf-8")
            prof = auto_profile.discover_profile(repo)
            self.assertEqual(prof["discovery"]["detected_stacks"], ["python"])
            self.assertFalse(prof["workflow"]["visual_pass_applicable"])

            rbx = pathlib.Path(td) / "rbx_assets"
            (rbx / "assets").mkdir(parents=True)
            (rbx / "default.project.json").write_text('{"name":"demo"}', encoding="utf-8")
            (rbx / "assets" / "report.html").write_text("<html></html>\n", encoding="utf-8")
            (rbx / "assets" / "viewer.js").write_text("console.log(1);\n", encoding="utf-8")
            rprof = auto_profile.discover_profile(rbx)
            self.assertEqual(rprof["discovery"]["detected_stacks"], ["roblox-studio"])
            self.assertEqual(rprof["discovery"]["matched_adapter"], "roblox-studio")

    def test_diff_guard_verifier_tempdir_and_sandbox_env_hint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            custom_tmp = pathlib.Path(td) / "writable_tmp"
            repo.mkdir()
            custom_tmp.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.name", "CI"], cwd=str(repo), check=True)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

            # 1. --verifier-tempdir forwards TMP/TEMP/TMPDIR to custom verifier
            prof_ok = {
                "verifier": {
                    "command": f'"{sys.executable}" -c "import os, pathlib; assert pathlib.Path(os.environ[\'TMP\']).resolve() == pathlib.Path(r\'{custom_tmp}\').resolve()"'
                }
            }
            res_ok = diff_guard.run_diff_guard(
                repo, profile=prof_ok, run_custom_verifier=True, verifier_tempdir=custom_tmp
            )
            self.assertEqual(res_ok["verdict"], "PASS")
            self.assertEqual(res_ok["custom_verifier"]["rc"], 0)

            # 2. Read-only sandbox TemporaryDirectory PermissionError emits sandbox_env_hint while staying FAIL (Windows & POSIX)
            prof_perm = {
                "verifier": {
                    "command": f'"{sys.executable}" -c "import sys; print(\'PermissionError: [WinError 5] Access is denied in tempfile.TemporaryDirectory\'); sys.exit(1)"'
                }
            }
            res_fail = diff_guard.run_diff_guard(repo, profile=prof_perm, run_custom_verifier=True)
            self.assertEqual(res_fail["verdict"], "FAIL")
            self.assertIn("sandbox_env_hint", res_fail["custom_verifier"])

            prof_posix = {
                "verifier": {
                    "command": f'"{sys.executable}" -c "import sys; print(\'OSError: [Errno 30] Read-only file system: \\x27/tmp/test_dir\\x27\'); sys.exit(1)"'
                }
            }
            res_posix = diff_guard.run_diff_guard(repo, profile=prof_posix, run_custom_verifier=True)
            self.assertEqual(res_posix["verdict"], "FAIL")
            self.assertIn("sandbox_env_hint", res_posix["custom_verifier"])


class TestQuotaDetectionAndComparisonSheet(unittest.TestCase):
    def test_detect_quota_error_across_cli_engines(self) -> None:
        codex_log = (
            b"codex\nChecked hashes.\n"
            b"ERROR: You\xe2\x80\x99ve hit your usage limit. Upgrade to Pro, or try again at 5:43 PM.\n"
            b"tokens used\n101,580\n"
        )
        q_codex = orchestrator.detect_quota_error(codex_log)
        self.assertEqual(q_codex.get("error_kind"), "quota_exceeded")
        self.assertIn("5:43 PM", q_codex.get("retry_hint", ""))

        agy_log = "HTTP 429 RESOURCE_EXHAUSTED: Quota exceeded. Retry after 45s."
        q_agy = orchestrator.detect_quota_error(agy_log)
        self.assertEqual(q_agy.get("error_kind"), "quota_exceeded")
        self.assertIn("45s", q_agy.get("retry_hint", ""))

        claude_log = "Error: Your credit balance is too low to access the API."
        q_claude = orchestrator.detect_quota_error(claude_log)
        self.assertEqual(q_claude.get("error_kind"), "quota_exceeded")

        # Claude NDJSON subscription limit (without the word "usage") must stop retry_hint before JSON delimiters
        claude_ndjson = json.dumps(
            {"type": "result", "is_error": True, "result": "You've hit your limit · resets 5pm (UTC)"}
        )
        q_sub = orchestrator.detect_quota_error(claude_ndjson)
        self.assertEqual(q_sub.get("error_kind"), "quota_exceeded")
        self.assertEqual(q_sub.get("retry_hint"), "resets 5pm (UTC)")
        self.assertNotIn('"', q_sub.get("retry_hint", ""))
        self.assertNotIn("}", q_sub.get("retry_hint", ""))

        normal_review = "Pass 2 verdict: PASS. Addressed rate limiting in middleware/api.py."
        self.assertEqual(orchestrator.detect_quota_error(normal_review), {})

    def test_reviewer_quota_failure_records_error_kind_and_retry_hint_in_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "prompt.md"
            prompt.write_text("Audit binary invariants cleanly.", encoding="utf-8")
            out_dir = root / "out"
            ledger = root / "ledger.jsonl"

            fake_proc = subprocess.CompletedProcess(
                args=["codex"],
                returncode=1,
                stdout=(
                    b"codex\nPartial audit note.\n"
                    b"ERROR: You've hit your usage limit. Upgrade to Pro or try again at 5:43 PM.\n"
                    b"tokens used\n42,100\n"
                ),
            )
            with mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), mock.patch.object(
                orchestrator.subprocess, "run", return_value=fake_proc
            ):
                rc = orchestrator.main(
                    [
                        "reviewer",
                        "--engine", "codex",
                        "--pass", "binary",
                        "--effort", "high",
                        "--prompt", str(prompt),
                        "--out-dir", str(out_dir),
                        "--workdir", str(root),
                        "--profile", str(REPO_ROOT / "examples/generic-code-repo/profile.json"),
                        "--ledger", str(ledger),
                        "--run-name", "quota_test",
                    ]
                )
            self.assertEqual(rc, 1)
            entries = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["error_kind"], "quota_exceeded")
            self.assertIn("5:43 PM", entries[0]["retry_hint"])
            self.assertTrue(entries[0]["is_error"])
            self.assertEqual(entries[0]["tokens"], 42100)

    def test_make_contact_sheet_pair_mode_standalone_and_combined(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            ref1 = root / "ref_front.png"
            cand1 = root / "cand_front.png"
            extra = root / "view_01.png"
            Image.new("RGB", (800, 600), (200, 50, 50)).save(ref1)
            Image.new("RGB", (960, 540), (50, 120, 210)).save(cand1)
            Image.new("RGB", (1400, 788), (80, 180, 90)).save(extra)

            # Standalone --pair without --inputs
            out_pair_only = root / "out_pair"
            rc = make_contact_sheet.main(
                ["--pair", str(ref1), str(cand1), "--out-dir", str(out_pair_only), "--pair-width", "320"]
            )
            self.assertEqual(rc, 0)
            cmp_img = out_pair_only / "compare_pair.jpg"
            self.assertTrue(cmp_img.is_file())
            with Image.open(cmp_img) as im:
                self.assertEqual(im.size[0], 2 * 320 + 3 * 12)
                self.assertGreater(im.size[1], 200)

            # Combined --inputs and --pair (including long filename label truncation without leaking handles)
            long_ref = root / ("ref_" + "long_scene_name_" * 5 + ".png")
            Image.new("RGB", (800, 600), (180, 70, 60)).save(long_ref)
            out_both = root / "out_both"
            rc2 = make_contact_sheet.main(
                [
                    "--inputs", str(extra),
                    "--pair", str(long_ref), str(cand1),
                    "--out-dir", str(out_both),
                    "--pair-out", str(out_both / "h2h.jpg"),
                ]
            )
            self.assertEqual(rc2, 0)
            self.assertTrue((out_both / "contact_sheet.jpg").is_file())
            self.assertTrue((out_both / "h2h.jpg").is_file())


class TestGlobalCliAndInstaller(unittest.TestCase):
    def test_profile_resolution_precedence_and_git_root_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            fake_home = tdp / "home"
            repo = tdp / "repo"
            nested = repo / "packages" / "api"
            nested.mkdir(parents=True)
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)

            env_clean = {
                k: v
                for k, v in os.environ.items()
                if k not in ("TRIAD_PROFILE", "TRIAD_DEFAULT_PROFILE")
            }

            with mock.patch.dict(os.environ, env_clean, clear=True):
                # 1. Core defaults when nothing exists
                prof, src, base = orchestrator.resolve_profile(None, nested, home=fake_home)
                self.assertEqual((prof, src, base), ({}, "core-defaults", None))

                # 2. Global default profile (~/.config/triad/default.profile.json)
                gprof = fake_home / ".config" / "triad" / "default.profile.json"
                gprof.parent.mkdir(parents=True)
                gprof.write_text(json.dumps({"name": "global-fallback"}), encoding="utf-8")
                prof, src, base = orchestrator.resolve_profile(None, nested, home=fake_home)
                self.assertEqual(src, "global-default")
                self.assertEqual(prof["name"], "global-fallback")
                self.assertEqual(base, gprof.parent.resolve())

                # 3. Repo .triad/profile.json overrides global default (even from nested subdir)
                dot_triad = repo / ".triad" / "profile.json"
                dot_triad.parent.mkdir(parents=True)
                dot_triad.write_text(json.dumps({"name": "repo-dot"}), encoding="utf-8")
                prof, src, _ = orchestrator.resolve_profile(None, nested, home=fake_home)
                self.assertEqual(src, "repo-dot-triad")
                self.assertEqual(prof["name"], "repo-dot")

                # 4. Unique repo .runtime/triad*.profile.json overrides .triad/profile.json
                rt_prof = repo / ".runtime" / "triad-demo.profile.json"
                rt_prof.parent.mkdir(parents=True)
                rt_prof.write_text(json.dumps({"name": "repo-rt"}), encoding="utf-8")
                prof, src, _ = orchestrator.resolve_profile(None, nested, home=fake_home)
                self.assertEqual(src, "repo-runtime")
                self.assertEqual(prof["name"], "repo-rt")

                # 5. Multiple .runtime/triad*.profile.json files are ambiguous -> fall through to .triad
                (repo / ".runtime" / "triad-other.profile.json").write_text(
                    json.dumps({"name": "repo-rt-2"}), encoding="utf-8"
                )
                prof, src, _ = orchestrator.resolve_profile(None, nested, home=fake_home)
                self.assertEqual(src, "repo-dot-triad")
                self.assertEqual(prof["name"], "repo-dot")

                # 6. Explicit --profile always wins over env and repo
                explicit = tdp / "explicit.profile.json"
                explicit.write_text(json.dumps({"name": "explicit-prof"}), encoding="utf-8")
                os.environ["TRIAD_PROFILE"] = str(rt_prof)
                prof_env, src_env, _ = orchestrator.resolve_profile(None, nested, home=fake_home)
                self.assertEqual((src_env, prof_env["name"]), ("env", "repo-rt"))

                prof_exp, src_exp, _ = orchestrator.resolve_profile(explicit, nested, home=fake_home)
                self.assertEqual((src_exp, prof_exp["name"]), ("explicit", "explicit-prof"))

    def test_install_global_dry_run_apply_preserve_rules_and_windows_shim(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td) / "home"
            fake_home.mkdir()

            # 1. Dry-run writes nothing
            dry = install_global.install_global(
                home=fake_home,
                with_rules=True,
                dry_run=True,
                is_windows=True,
                python_exe="python",
            )
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertEqual(list(fake_home.iterdir()), [])

            # 2. Apply installs 4 physical copies, POSIX + Windows shims, default profile, and rules
            applied = install_global.install_global(
                home=fake_home,
                with_rules=True,
                dry_run=False,
                is_windows=True,
                python_exe="python",
            )
            self.assertTrue(applied["ok"])
            src_hash = install_global._sha256_bytes(
                (REPO_ROOT / "skills/triad-orchestrator/SKILL.md").read_bytes()
            )
            for target, rel in install_global.SKILL_TARGETS.items():
                dst_md = fake_home / rel / "SKILL.md"
                self.assertTrue(dst_md.is_file(), f"Missing physical skill for {target}")
                self.assertFalse(dst_md.is_symlink())
                self.assertFalse(dst_md.parent.is_symlink())
                self.assertEqual(install_global._sha256_bytes(dst_md.read_bytes()), src_hash)

            self.assertTrue((fake_home / ".local/bin/triad").is_file())
            cmd_shim = fake_home / ".local/bin/triad.cmd"
            self.assertTrue(cmd_shim.is_file())
            self.assertIn("core\\orchestrator.py", cmd_shim.read_text(encoding="utf-8"))

            prof_path = fake_home / ".config/triad/default.profile.json"
            self.assertTrue(prof_path.is_file())
            json.loads(prof_path.read_text(encoding="utf-8"))

            # 3. Customize default profile & rules, then re-run: profile preserved & rules idempotent
            prof_path.write_text('{"name":"custom-user-default"}\n', encoding="utf-8")
            gemini_md = fake_home / ".gemini/GEMINI.md"
            before_rule = gemini_md.read_text(encoding="utf-8")
            self.assertIn("# TRIAD orchestration", before_rule)

            rerun = install_global.install_global(
                home=fake_home,
                with_rules=True,
                dry_run=False,
                is_windows=False,
            )
            self.assertEqual(rerun["default_profile"]["status"], "preserved-existing")
            self.assertEqual(json.loads(prof_path.read_text(encoding="utf-8"))["name"], "custom-user-default")
            self.assertEqual(rerun["rules"]["gemini"]["status"], "unchanged")
            self.assertEqual(gemini_md.read_text(encoding="utf-8"), before_rule)

            # 4. --force-profile overwrites explicitly
            forced = install_global.install_global(
                home=fake_home,
                force_profile=True,
                dry_run=False,
            )
            self.assertEqual(forced["default_profile"]["status"], "written")
            self.assertEqual(json.loads(prof_path.read_text(encoding="utf-8"))["name"], "global-default-triad")

            # 5. CRLF preservation on merge_triad_rule
            crlf_doc = "# Existing\r\n\r\nHello world.\r\n"
            merged, changed = install_global.merge_triad_rule(crlf_doc, level="#")
            self.assertTrue(changed)
            self.assertNotIn("\n", merged.replace("\r\n", ""))
            merged_again, changed_again = install_global.merge_triad_rule(merged, level="#")
            self.assertFalse(changed_again)
            self.assertEqual(merged_again, merged)

    def test_install_global_rejects_symlink_destination(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            fake_home = tdp / "home"
            outside = tdp / "outside"
            fake_home.mkdir()
            outside.mkdir()
            skill_root = fake_home / ".gemini/config/skills"
            skill_root.mkdir(parents=True)
            linked = skill_root / "triad-orchestrator"
            try:
                linked.symlink_to(outside, target_is_directory=True)
            except OSError:
                # Windows without Developer Mode / symlink privileges: simulate reparse detection
                with mock.patch.object(
                    install_global,
                    "_is_link_or_reparse",
                    side_effect=lambda p: pathlib.Path(p) == linked,
                ):
                    with self.assertRaises(ValueError):
                        install_global.install_global(home=fake_home, targets=["gemini"])
                return

            with self.assertRaises(ValueError):
                install_global.install_global(home=fake_home, targets=["gemini"])
            self.assertEqual(list(outside.iterdir()), [])

    def test_cli_doctor_diff_guard_and_contact_sheet_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            fake_home = tdp / "home"
            repo = tdp / "repo"
            fake_home.mkdir()
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "ci@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "CI"], check=True)
            (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            # 1. install-global via orchestrator CLI
            p_inst = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "install-global",
                    "--home",
                    str(fake_home),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            self.assertTrue(json.loads(p_inst.stdout)["ok"])

            # 2. doctor --strict succeeds after install-global and resolves global-default
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("TRIAD_PROFILE", "TRIAD_DEFAULT_PROFILE")
            }
            p_doc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "doctor",
                    "--workdir",
                    str(repo),
                    "--home",
                    str(fake_home),
                    "--strict",
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            doc = json.loads(p_doc.stdout)
            self.assertEqual(doc["resolved_profile_source"], "global-default")
            self.assertTrue(doc["default_profile_exists"])
            self.assertTrue(all(v["exists"] and not v["is_symlink"] for v in doc["skills"].values()))

            # 3. diff-guard subcommand forwards flags and returns PASS
            p_dg = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "diff-guard",
                    "--repo",
                    str(repo),
                ],
                env={**env, "TRIAD_DEFAULT_PROFILE": str(fake_home / ".config/triad/default.profile.json")},
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(p_dg.stdout)["verdict"], "PASS")

            # 4. contact-sheet subcommand forwards --help cleanly
            p_cs = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "core/orchestrator.py"),
                    "contact-sheet",
                    "--help",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            self.assertIn("--inputs", p_cs.stdout)

    def test_doctor_uses_engine_fallback_and_safe_path_matching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = pathlib.Path(td) / "home"
            bin_dir = fake_home / ".local" / "bin"
            bin_dir.mkdir(parents=True)
            agy_name = "agy.exe" if os.name == "nt" else "agy"
            agy_bin = fake_home / ".gemini" / "bin" / agy_name
            agy_bin.parent.mkdir(parents=True)
            agy_bin.write_text("", encoding="utf-8")

            # Quoted PATH entries & nonexistent segments must not raise OSError
            noisy_path = os.pathsep.join([f'"{bin_dir}"', str(fake_home / "missing_dir_xyz")])
            with mock.patch.dict(os.environ, {"PATH": noisy_path}, clear=False):
                self.assertTrue(install_global._is_dir_on_path(bin_dir))

            # doctor_report discovers fallback agy binary even when shutil.which returns None
            with (
                mock.patch.object(orchestrator.shutil, "which", return_value=None),
                mock.patch.object(install_global.shutil, "which", return_value=None),
                mock.patch.object(orchestrator.pathlib.Path, "home", return_value=fake_home),
            ):
                rep = install_global.doctor_report(workdir=fake_home, home=fake_home)
            self.assertEqual(rep["binaries"]["agy"], str(agy_bin))

            # Default global profile aligns with auto_profile engine/effort defaults
            dprof = install_global.default_global_profile_dict()
            self.assertEqual(dprof["builder"]["engine"], "claude")
            self.assertEqual(dprof["reviewer"]["engine"], "codex")
            self.assertEqual(dprof["reviewer"]["effort_ranges"]["codex"], ["medium", "high"])
            self.assertEqual(dprof["reviewer"]["max_passes"], 2)
            self.assertEqual(dprof["reviewer"]["max_ledger_tokens"], 250000)


class TestP1AuditReliabilityDiffGuardAndLocks(unittest.TestCase):
    def _git(self, cwd: pathlib.Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(cwd), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def _init_repo(self, repo: pathlib.Path) -> None:
        self._git(repo, "init")
        self._git(repo, "config", "user.email", "ci@example.com")
        self._git(repo, "config", "user.name", "CI")

    def test_normalized_nonzero_exit_on_rc0_agent_errors_all_engines(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "prompt.md"
            prompt.write_text("Check invariants carefully.", encoding="utf-8")
            prof = str(REPO_ROOT / "examples/generic-code-repo/profile.json")
            lock_dir = root / "locks"

            omp_429_bytes = (
                json.dumps({
                    "type": "turn_end",
                    "message": {
                        "role": "assistant",
                        "content": [],
                        "stopReason": "error",
                        "errorMessage": "HTTP 429 Too Many Requests: try again in 10 minutes",
                    },
                })
                + "\n"
            ).encode("utf-8")
            claude_err_bytes = (
                json.dumps({
                    "type": "result",
                    "subtype": "error_during_execution",
                    "is_error": True,
                    "num_turns": 1,
                    "total_cost_usd": 0.01,
                    "result": "You've hit your limit - resets 5pm (UTC)",
                })
                + "\n"
            ).encode("utf-8")
            agy_err_bytes = (
                json.dumps({
                    "event": "result",
                    "result": {"status": "ERROR", "response": "", "error": "upstream failure"},
                })
                + "\n"
            ).encode("utf-8")
            codex_empty_bytes = b"tokens used\n120\n"

            with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False):
                # 1. OMP Builder & Reviewer with CLI exit 0 + stopReason=error + 429
                for subcmd, extra in (
                    ("builder", ["--engine", "omp"]),
                    ("reviewer", ["--engine", "omp", "--pass", "binary"]),
                ):
                    ledger = root / f"omp_{subcmd}.jsonl"
                    fake = subprocess.CompletedProcess(args=["omp"], returncode=0, stdout=omp_429_bytes)
                    with mock.patch.object(orchestrator, "resolve_executable", return_value="omp"), mock.patch.object(
                        orchestrator.subprocess, "run", return_value=fake
                    ):
                        rc = orchestrator.main([
                            subcmd, *extra, "--effort", "low",
                            "--prompt", str(prompt), "--out-dir", str(root / f"out_omp_{subcmd}"),
                            "--workdir", str(root), "--profile", prof, "--ledger", str(ledger),
                            "--run-name", f"omp_{subcmd}",
                        ])
                    self.assertNotEqual(rc, 0, f"OMP {subcmd} must return nonzero on rc=0 error")
                    rec = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
                    self.assertEqual(rec["raw_rc"], 0)
                    self.assertEqual(rec["rc"], 1)
                    self.assertTrue(rec["is_error"])
                    self.assertEqual(rec["error_kind"], "quota_exceeded")
                    self.assertEqual(rec["status"], "blocked_quota")
                    if subcmd == "reviewer":
                        self.assertFalse(rec["verdict_valid"])
                        self.assertEqual(rec["review_acceptance"], "invalid_run")
                        self.assertEqual(rec["full_len"], 0)

                # 2. Claude Builder & Reviewer with CLI exit 0 + is_error=true
                for subcmd, extra in (
                    ("builder", ["--engine", "claude"]),
                    ("reviewer", ["--engine", "claude", "--pass", "binary"]),
                ):
                    ledger = root / f"claude_{subcmd}.jsonl"
                    fake = subprocess.CompletedProcess(args=["claude"], returncode=0, stdout=claude_err_bytes)
                    with mock.patch.object(orchestrator, "resolve_executable", return_value="claude"), mock.patch.object(
                        orchestrator.subprocess, "run", return_value=fake
                    ):
                        rc = orchestrator.main([
                            subcmd, *extra, "--effort", "low",
                            "--prompt", str(prompt), "--out-dir", str(root / f"out_cl_{subcmd}"),
                            "--workdir", str(root), "--profile", prof, "--ledger", str(ledger),
                            "--run-name", f"cl_{subcmd}",
                        ])
                    self.assertNotEqual(rc, 0)
                    rec = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
                    self.assertEqual(rec["raw_rc"], 0)
                    self.assertEqual(rec["rc"], 1)
                    self.assertTrue(rec["is_error"])
                    self.assertEqual(rec["error_kind"], "quota_exceeded")
                    self.assertEqual(rec["status"], "blocked_quota")

                # 3. AGY Reviewer with CLI exit 0 + status=ERROR
                ledger_agy = root / "agy_rev.jsonl"
                fake_agy = subprocess.CompletedProcess(args=["agy"], returncode=0, stdout=agy_err_bytes)
                with mock.patch.object(orchestrator, "resolve_executable", return_value="agy"), mock.patch.object(
                    orchestrator.subprocess, "run", return_value=fake_agy
                ):
                    rc_agy = orchestrator.main([
                        "reviewer", "--engine", "agy", "--pass", "binary", "--effort", "low",
                        "--prompt", str(prompt), "--out-dir", str(root / "out_agy"),
                        "--workdir", str(root), "--profile", prof, "--ledger", str(ledger_agy),
                        "--run-name", "agy_rev",
                    ])
                self.assertEqual(rc_agy, 1)
                rec_agy = json.loads(ledger_agy.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual(rec_agy["raw_rc"], 0)
                self.assertEqual(rec_agy["status"], "failed")
                self.assertFalse(rec_agy["verdict_valid"])

                # 4. Codex Reviewer with CLI exit 0 + empty output
                ledger_cx = root / "codex_empty.jsonl"
                fake_cx = subprocess.CompletedProcess(args=["codex"], returncode=0, stdout=codex_empty_bytes)
                with mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), mock.patch.object(
                    orchestrator.subprocess, "run", return_value=fake_cx
                ):
                    rc_cx = orchestrator.main([
                        "reviewer", "--engine", "codex", "--pass", "binary", "--effort", "medium",
                        "--prompt", str(prompt), "--out-dir", str(root / "out_cx"),
                        "--workdir", str(root), "--profile", prof, "--ledger", str(ledger_cx),
                        "--run-name", "cx_empty",
                    ])
                self.assertEqual(rc_cx, 1)
                rec_cx = json.loads(ledger_cx.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual(rec_cx["error_kind"], "empty_reviewer_output")
                self.assertFalse(rec_cx["verdict_valid"])

    def test_codex_stale_output_never_reused_on_failed_retry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            stale_out = root / "stale_out.md"
            stale_out.write_text("VERIFIED PASS 100/100 FROM OLD RUN", encoding="utf-8")

            # Direct parser regression: quota failure log must ignore stale out_md
            quota_raw = (
                b"codex\nStarting review...\n"
                b"ERROR: You've hit your usage limit. Try again at 5:43 PM.\n"
                b"tokens used\n9,200\n"
            )
            parsed = orchestrator.parse_codex_log(quota_raw, stale_out)
            self.assertTrue(parsed["is_error"])
            self.assertEqual(parsed["final_text"], "")

            # Direct parser regression: run_failed=True or empty raw must ignore stale out_md
            self.assertEqual(orchestrator.parse_codex_log(b"", stale_out)["final_text"], "")
            self.assertEqual(
                orchestrator.parse_codex_log(b"codex\nPartial\ntokens used\n10\n", stale_out, run_failed=True)["final_text"],
                "",
            )

            # End-to-end retry with the same --run-name: run 1 succeeds, run 2 hits quota with rc=0
            out_dir = root / "out"
            prompt = root / "prompt.md"
            prompt.write_text("Audit binary invariants.", encoding="utf-8")
            ledger = root / "ledger.jsonl"
            prof = str(REPO_ROOT / "examples/generic-code-repo/profile.json")
            lock_dir = root / "locks"

            with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False):
                ok_proc = subprocess.CompletedProcess(
                    args=["codex"],
                    returncode=0,
                    stdout=b"user\naudit\n\ncodex\nVERDICT: REJECT - P1 bug found in parser.\ntokens used\n1,500\n",
                )
                with mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), mock.patch.object(
                    orchestrator.subprocess, "run", return_value=ok_proc
                ):
                    rc1 = orchestrator.main([
                        "reviewer", "--engine", "codex", "--pass", "binary", "--effort", "medium",
                        "--prompt", str(prompt), "--out-dir", str(out_dir), "--workdir", str(root),
                        "--profile", prof, "--ledger", str(ledger), "--run-name", "same_name",
                        "--run-id", "run-pass-1",
                    ])
                self.assertEqual(rc1, 0)
                self.assertTrue((out_dir / "same_name_full.md").exists())
                self.assertTrue((out_dir / "runs" / "same_name_run-pass-1" / "same_name_full.md").exists())

                fail_proc = subprocess.CompletedProcess(args=["codex"], returncode=0, stdout=quota_raw)
                with mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), mock.patch.object(
                    orchestrator.subprocess, "run", return_value=fail_proc
                ):
                    rc2 = orchestrator.main([
                        "reviewer", "--engine", "codex", "--pass", "binary", "--effort", "medium",
                        "--prompt", str(prompt), "--out-dir", str(out_dir), "--workdir", str(root),
                        "--profile", prof, "--ledger", str(ledger), "--run-name", "same_name",
                        "--run-id", "run-fail-2", "--allow-extra-pass",
                    ])
                self.assertEqual(rc2, 1)
                # Top-level stale verdict must NOT exist after failed retry
                self.assertFalse((out_dir / "same_name_full.md").exists())
                # Prior run's isolated archive remains preserved and bound to its run_id
                self.assertTrue((out_dir / "runs" / "same_name_run-pass-1" / "same_name_full.md").exists())
                entries = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines() if l.strip()]
                self.assertEqual(len(entries), 2)
                self.assertEqual(entries[0]["run_id"], "run-pass-1")
                self.assertTrue(entries[0]["verdict_valid"])
                self.assertEqual(entries[0]["review_acceptance"], "inspect_verdict")
                self.assertEqual(entries[1]["run_id"], "run-fail-2")
                self.assertFalse(entries[1]["verdict_valid"])
                self.assertEqual(entries[1]["full_len"], 0)
                self.assertEqual(entries[1]["status"], "blocked_quota")

    def test_diff_guard_renames_spaces_unicode_verifier_mutation_and_statuses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td)
            self._init_repo(repo)
            (repo / "locked").mkdir()
            (repo / "locked/keep.txt").write_text("v1\n", encoding="utf-8")
            (repo / "settings.json").write_text('{"env":"prod"}\n', encoding="utf-8")
            (repo / "protected dir").mkdir()
            (repo / "protected dir/my config.json").write_text("{}\n", encoding="utf-8")
            (repo / "safe.txt").write_text("ok\n", encoding="utf-8")
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "init")
            base_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            prof = {
                "guards": {
                    "forbidden_tracked_globs": ["*.env"],
                    "protected_paths": ["settings.json", "locked/*", "protected dir/*"],
                    "watch_hashes": ["app.py"],
                },
                "verifier": {"command": None},
            }

            # 1. Allowed rename stays PASS
            self._git(repo, "mv", "safe.txt", "safe_renamed.txt")
            r_allow = diff_guard.run_diff_guard(repo, profile=prof)
            self.assertEqual(r_allow["verdict"], "PASS")
            self.assertEqual(r_allow["protected_path_violations"], [])
            self.assertEqual(r_allow["renamed_files"], [{"status": "R", "from": "safe.txt", "to": "safe_renamed.txt"}])
            self._git(repo, "mv", "safe_renamed.txt", "safe.txt")

            # 2. Protected file renamed OUT (working tree) -> FAIL
            self._git(repo, "mv", "settings.json", "new.json")
            r_mv_wt = diff_guard.run_diff_guard(repo, profile=prof)
            self.assertEqual(r_mv_wt["verdict"], "FAIL")
            self.assertIn("settings.json", r_mv_wt["protected_path_violations"])
            self.assertIn("settings.json", r_mv_wt["changed_files"])
            self.assertIn("new.json", r_mv_wt["changed_files"])

            # 3. Protected file renamed OUT (committed, checked via --base-ref) -> FAIL
            self._git(repo, "commit", "-m", "rename protected")
            r_mv_base = diff_guard.run_diff_guard(repo, profile=prof, base_ref=base_sha)
            self.assertEqual(r_mv_base["verdict"], "FAIL")
            self.assertIn("settings.json", r_mv_base["protected_path_violations"])
            self._git(repo, "reset", "--hard", base_sha)

            # 4. File moved INTO protected path -> FAIL
            self._git(repo, "mv", "safe.txt", "locked/safe.txt")
            r_mv_in = diff_guard.run_diff_guard(repo, profile=prof)
            self.assertEqual(r_mv_in["verdict"], "FAIL")
            self.assertIn("locked/safe.txt", r_mv_in["protected_path_violations"])
            self._git(repo, "reset", "--hard", base_sha)

            # 5. Protected path with spaces modified -> FAIL
            (repo / "protected dir/my config.json").write_text('{"changed":true}\n', encoding="utf-8")
            r_space = diff_guard.run_diff_guard(repo, profile=prof)
            self.assertEqual(r_space["verdict"], "FAIL")
            self.assertIn("protected dir/my config.json", r_space["protected_path_violations"])
            self._git(repo, "checkout", "--", "protected dir/my config.json")

            # 6. Forbidden tracked file with Unicode -> FAIL
            (repo / "café.env").write_text("SECRET=1\n", encoding="utf-8")
            self._git(repo, "add", "café.env")
            r_uni = diff_guard.run_diff_guard(repo, profile=prof)
            self.assertEqual(r_uni["verdict"], "FAIL")
            self.assertIn("café.env", r_uni["forbidden_tracked_violations"])
            self._git(repo, "rm", "-f", "café.env")

            # 7. Custom verifier mutates a protected file and exits 0 -> FAIL
            prof_mut = {
                **prof,
                "verifier": {
                    "command": [
                        sys.executable,
                        "-c",
                        "open('locked/keep.txt', 'w', encoding='utf-8').write('tampered\\n')",
                    ]
                },
            }
            r_mut = diff_guard.run_diff_guard(repo, profile=prof_mut, run_custom_verifier=True)
            self.assertEqual(r_mut["verdict"], "FAIL")
            self.assertIn("locked/keep.txt", r_mut["verifier_mutated_files"])
            self.assertIn("locked/keep.txt", r_mut["protected_path_violations"])
            self.assertEqual(r_mut["checks"]["verifier_readonly"], "failed")
            self._git(repo, "checkout", "--", "locked/keep.txt")

            # 8. Unconfigured verifier & missing watched hash vs strict required_hashes
            prof_inc = {
                "guards": {
                    "forbidden_tracked_globs": ["*.env"],
                    "protected_paths": ["locked/*"],
                    "watch_hashes": ["missing_optional.bin"],
                },
                "verifier": {"command": None},
            }
            r_inc = diff_guard.run_diff_guard(repo, profile=prof_inc, run_custom_verifier=True)
            self.assertEqual(r_inc["verdict"], "PASS")
            self.assertEqual(r_inc["verdict_scope"], "git_only_incomplete")
            self.assertFalse(r_inc["technical_checks_complete"])
            self.assertEqual(r_inc["checks"]["custom_verifier"], "unconfigured")
            self.assertEqual(r_inc["checks"]["watched_hashes"], "incomplete")
            self.assertIn("custom_verifier", r_inc["incomplete_checks"])
            self.assertIn("watched_hashes", r_inc["incomplete_checks"])

            # Strict --require-verifier fails when unconfigured
            r_req_v = diff_guard.run_diff_guard(
                repo, profile=prof_inc, run_custom_verifier=True, require_verifier=True
            )
            self.assertEqual(r_req_v["verdict"], "FAIL")

            # Strict required_hashes fails on mismatch or missing file
            r_req_h = diff_guard.run_diff_guard(
                repo, profile=prof, required_hashes=["app.py=0000", "missing_required.bin"]
            )
            self.assertEqual(r_req_h["verdict"], "FAIL")
            self.assertEqual(r_req_h["checks"]["required_hashes"], "failed")
            self.assertEqual(len(r_req_h["required_hash_violations"]), 2)

    def test_workspace_lock_blocks_concurrent_runs_and_reclaims_stale(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            self._init_repo(repo)
            (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "init")

            lock_dir = pathlib.Path(td) / "locks"
            prompt = pathlib.Path(td) / "prompt.md"
            prompt.write_text("Micro-fix typo in README.", encoding="utf-8")
            prof = str(REPO_ROOT / "examples/generic-code-repo/profile.json")

            # 1. Active lock held by current live PID blocks both builder and reviewer with rc=3
            active_lock = orchestrator.WorkspaceLock(repo, role="builder", engine="claude", run_id="holder-1", lock_dir=lock_dir)
            active_lock.acquire()
            try:
                # Lock file must NOT pollute git status in repo
                st = subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"], text=True)
                self.assertEqual(st.strip(), "")

                with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False):
                    rc_b = orchestrator.main([
                        "builder", "--engine", "claude", "--prompt", str(prompt),
                        "--out-dir", str(pathlib.Path(td) / "out_b"), "--workdir", str(repo),
                        "--profile", prof,
                    ])
                    rc_r = orchestrator.main([
                        "reviewer", "--engine", "codex", "--pass", "binary", "--prompt", str(prompt),
                        "--out-dir", str(pathlib.Path(td) / "out_r"), "--workdir", str(repo),
                        "--profile", prof,
                    ])
                self.assertEqual(rc_b, 3)
                self.assertEqual(rc_r, 3)
            finally:
                active_lock.release()
            self.assertFalse(active_lock.lock_path.exists())

            # 2. Stale lock with dead PID is reclaimed automatically
            stale = orchestrator.WorkspaceLock(repo, role="builder", engine="claude", run_id="dead-1", lock_dir=lock_dir)
            stale.lock_path.parent.mkdir(parents=True, exist_ok=True)
            stale.lock_path.write_text(json.dumps({"pid": 99999999, "role": "builder", "run_id": "dead-1"}), encoding="utf-8")
            fresh = orchestrator.WorkspaceLock(repo, role="reviewer-binary", engine="codex", run_id="live-2", lock_dir=lock_dir)
            with mock.patch.object(orchestrator, "_pid_is_alive", return_value=False):
                payload = fresh.acquire()
            self.assertEqual(payload["run_id"], "live-2")
            fresh.release()
            self.assertFalse(fresh.lock_path.exists())

    def test_reviewer_post_run_mutation_guard_and_omp_isolation_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            self._init_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "init")

            prompt = pathlib.Path(td) / "prompt.md"
            prompt.write_text("Audit app.py read-only.", encoding="utf-8")
            out_dir = pathlib.Path(td) / "out"
            ledger = pathlib.Path(td) / "ledger.jsonl"
            lock_dir = pathlib.Path(td) / "locks"
            prof = str(REPO_ROOT / "examples/generic-code-repo/profile.json")

            # 1. OMP dry-run default omits bash (no warning); opt-in adds bash + explicit warning
            p_def = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--engine", "omp", "--pass", "binary",
                    "--prompt", str(prompt), "--out-dir", str(out_dir), "--workdir", str(repo),
                    "--profile", prof, "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_def = json.loads(p_def.stdout)
            self.assertEqual(plan_def["omp_tools"], ["read", "grep", "glob"])
            self.assertIsNone(plan_def["isolation_guarantee"]["warning"])

            p_bash = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--engine", "omp", "--pass", "binary", "--omp-allow-reviewer-bash",
                    "--prompt", str(prompt), "--out-dir", str(out_dir), "--workdir", str(repo),
                    "--profile", prof, "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_bash = json.loads(p_bash.stdout)
            self.assertEqual(plan_bash["omp_tools"], ["read", "grep", "glob", "bash"])
            self.assertIsNotNone(plan_bash["isolation_guarantee"]["warning"])
            self.assertIn("NO OS-level read-only", p_bash.stderr)

            # 2. Simulated Reviewer mutating a file inside repo fails post-run mutation guard even on rc=0
            real_run = subprocess.run

            def _mutating_reviewer_run(cmd, *a, **kw):
                if isinstance(cmd, list) and cmd and cmd[0] == "omp":
                    (repo / "app.py").write_text("x = 999  # reviewer tampered\n", encoding="utf-8")
                    body = json.dumps({
                        "type": "turn_end",
                        "message": {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "VERDICT: PASS"}],
                            "stopReason": "stop",
                        },
                    }) + "\n"
                    return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=body.encode("utf-8"))
                return real_run(cmd, *a, **kw)

            with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False), mock.patch.object(
                orchestrator, "resolve_executable", return_value="omp"
            ), mock.patch.object(orchestrator.subprocess, "run", side_effect=_mutating_reviewer_run):
                rc = orchestrator.main([
                    "reviewer", "--engine", "omp", "--pass", "binary", "--omp-allow-reviewer-bash",
                    "--effort", "low", "--prompt", str(prompt), "--out-dir", str(out_dir),
                    "--workdir", str(repo), "--profile", prof, "--ledger", str(ledger),
                    "--run-name", "mut_test",
                ])
            self.assertEqual(rc, 1)
            rec = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
            self.assertTrue(rec["reviewer_mutated_workspace"])
            self.assertIn("app.py", rec["reviewer_mutated_files"])
            self.assertEqual(rec["error_kind"], "reviewer_workspace_mutation")
            self.assertFalse(rec["verdict_valid"])


class TestP2ClassifierTimeoutAndWorkflowState(unittest.TestCase):
    def _git(self, cwd: pathlib.Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(cwd), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def _init_repo(self, repo: pathlib.Path) -> None:
        self._git(repo, "init")
        self._git(repo, "config", "user.email", "ci@example.com")
        self._git(repo, "config", "user.name", "CI")

    def test_bilingual_id_en_negation_and_ambiguous_classifier(self) -> None:
        # 1. Exact Indonesian high-risk examples from Issue #8 audit
        d_mig = orchestrator.classify_effort(
            "Ubah skema basis data dan migrasikan seluruh data pengguna tanpa downtime.",
            role="builder",
        )
        self.assertEqual(d_mig.effort, "high", f"Expected high for ID zero-downtime migration, got {d_mig}")
        self.assertFalse(d_mig.ambiguous)

        d_redesign = orchestrator.classify_effort(
            "Rancang ulang seluruh jaringan rel dan jembatan peta 3D.",
            role="builder",
        )
        self.assertEqual(d_redesign.effort, "high", f"Expected high for ID full redesign, got {d_redesign}")

        # Control: Indonesian typo stays low
        d_typo = orchestrator.classify_effort("Perbaiki typo di README.", role="builder")
        self.assertEqual(d_typo.effort, "low")
        self.assertFalse(d_typo.ambiguous)

        # Indonesian medium engineering & mechanical low
        d_id_med = orchestrator.classify_effort(
            "Refaktor sistem autentikasi dan sinkronisasi antrean transaksi.",
            role="builder",
        )
        self.assertEqual(d_id_med.effort, "medium")

        d_id_mech = orchestrator.classify_effort(
            "Ganti nama file helper lama dan hapus kode tidak terpakai.",
            role="builder",
            profile={"builder": {"effort_range": ["medium", "high"]}},
        )
        self.assertEqual(d_id_mech.effort, "low")
        self.assertTrue(d_id_mech.mechanical_low)

        # 2. Prohibition / negation clauses in Hard Boundaries must NOT trigger false medium/high
        d_neg_id = orchestrator.classify_effort(
            "Perbaiki warna dan jarak tombol saja. Jangan ubah auth, schema, atau concurrency.",
            role="builder",
        )
        self.assertEqual(d_neg_id.effort, "low", f"Negated ID boundary caused false escalation: {d_neg_id}")
        self.assertGreaterEqual(d_neg_id.signals["negated_clauses"], 1)

        d_neg_en = orchestrator.classify_effort(
            "Micro-fix button copy without modifying database migration or auth. Do NOT refactor concurrency.",
            role="builder",
        )
        self.assertEqual(d_neg_en.effort, "low", f"Negated EN boundary caused false escalation: {d_neg_en}")
        self.assertGreaterEqual(d_neg_en.signals["negated_clauses"], 2)

        d_neg_comma = orchestrator.classify_effort(
            "Jangan ubah auth, cukup perbaiki warna tombol.",
            role="builder",
        )
        self.assertEqual(d_neg_comma.effort, "low")

        # Negated cosmetic followed by affirmative heavy engineering MUST stay high
        d_neg_flip = orchestrator.classify_effort(
            "Ini bukan sekadar perbaikan kosmetik, rombak sistem autentikasi.",
            role="builder",
        )
        self.assertEqual(d_neg_flip.effort, "high", f"Expected high after negated cosmetic + rombak: {d_neg_flip}")

        # 3. Ambiguous unrecognized non-trivial brief defaults safely to medium (never silently low)
        d_ambig_en = orchestrator.classify_effort(
            "Handle settlement reconciliation across partner accounts cleanly.",
            role="builder",
        )
        self.assertEqual(d_ambig_en.effort, "medium")
        self.assertTrue(d_ambig_en.ambiguous)

        d_ambig_id = orchestrator.classify_effort(
            "Ini bukan sekadar perbaikan kosmetik atau typo; tangani penyelesaian pembayaran lintas rekening mitra.",
            role="builder",
        )
        self.assertEqual(d_ambig_id.effort, "medium")
        self.assertTrue(d_ambig_id.ambiguous)

    def test_stage_timeout_graceful_shutdown_partial_logs_and_lock_release(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)

            # 1. Real live subprocess timeout captures partial output and exits 124
            raw_rc, out_bytes, timed_out = orchestrator._run_cli_subprocess(
                [
                    sys.executable,
                    "-c",
                    "import sys, time; print('partial_before_timeout', flush=True); time.sleep(30)",
                ],
                input_bytes=b"",
                cwd=root,
                timeout_sec=1,
                grace_sec=1,
            )
            self.assertTrue(timed_out)
            self.assertEqual(raw_rc, 124)
            self.assertIn(b"partial_before_timeout", out_bytes)

            # 2. End-to-end builder & reviewer timeout records status=timed_out, rc=124, saves partial log, releases lock
            prompt = root / "prompt.md"
            prompt.write_text("Micro-fix typo in README.", encoding="utf-8")
            prof = str(REPO_ROOT / "examples/generic-code-repo/profile.json")
            lock_dir = root / "locks"
            state_file = root / "workflow_state.json"

            partial_claude = (
                json.dumps({"type": "system", "subtype": "init", "model": "claude-opus-5-6", "tools": ["Read"], "slash_commands": [], "skills": [], "mcp_servers": []})
                + "\n"
                + json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {}}]}})
                + "\n"
            ).encode("utf-8")

            with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False):
                # Builder timeout
                ledger_b = root / "b_timeout.jsonl"
                with mock.patch.object(orchestrator, "resolve_executable", return_value="claude"), mock.patch.object(
                    orchestrator.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired(cmd=["claude"], timeout=5, output=partial_claude),
                ):
                    rc_b = orchestrator.main([
                        "builder", "--engine", "claude", "--effort", "low", "--timeout", "5",
                        "--prompt", str(prompt), "--out-dir", str(root / "out_b"), "--workdir", str(root),
                        "--profile", prof, "--ledger", str(ledger_b), "--state-file", str(state_file),
                        "--run-name", "b_hang",
                    ])
                self.assertEqual(rc_b, 124)
                rec_b = json.loads(ledger_b.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual(rec_b["status"], "timed_out")
                self.assertTrue(rec_b["timed_out"])
                self.assertEqual(rec_b["error_kind"], "timeout")
                self.assertEqual(rec_b["tool_calls"], 1)
                self.assertFalse((root / "out_b" / "b_hang_final.md").exists())
                self.assertIn("tool_use", (root / "out_b" / "b_hang_stream.log").read_text(encoding="utf-8"))

                # Lock MUST have been released after builder timeout so reviewer can run immediately
                ledger_r = root / "r_timeout.jsonl"
                with mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), mock.patch.object(
                    orchestrator.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired(cmd=["codex"], timeout=5, output=b"codex\nHalfway...\n"),
                ):
                    rc_r = orchestrator.main([
                        "reviewer", "--engine", "codex", "--pass", "binary", "--effort", "medium", "--timeout", "5",
                        "--prompt", str(prompt), "--out-dir", str(root / "out_r"), "--workdir", str(root),
                        "--profile", prof, "--ledger", str(ledger_r), "--state-file", str(state_file),
                        "--run-name", "r_hang",
                    ])
                self.assertEqual(rc_r, 124)
                rec_r = json.loads(ledger_r.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual(rec_r["status"], "timed_out")
                self.assertFalse(rec_r["verdict_valid"])
                self.assertFalse((root / "out_r" / "r_hang_full.md").exists())
                self.assertIn("Halfway", (root / "out_r" / "r_hang_raw.log").read_text(encoding="utf-8"))

                # Persistent state file recorded timeout blocker
                st = orchestrator.inspect_workflow_state(state_file, workdir=root)
                self.assertEqual(st["blocked"]["error_kind"], "timeout")
                self.assertEqual(st["recommended_next_action"], "resolve_blocker:timeout")

    def test_persistent_workflow_state_and_triad_status_drift_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            self._init_repo(repo)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "init")

            prompt = pathlib.Path(td) / "prompt.md"
            prompt.write_text("Micro-fix typo in app.py.", encoding="utf-8")
            prof = str(REPO_ROOT / "examples/generic-code-repo/profile.json")
            lock_dir = pathlib.Path(td) / "locks"
            state_file = pathlib.Path(td) / "state.json"

            claude_ok = (
                json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "total_cost_usd": 0.12, "result": "Saved edit cleanly."})
                + "\n"
            ).encode("utf-8")
            codex_ok = b"user\naudit\n\ncodex\nVERDICT: PASS - verified clean.\ntokens used\n1,200\n"

            with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False):
                # 1. Builder completes -> status recommends run_reviewer (rc=0)
                with mock.patch.object(orchestrator, "resolve_executable", return_value="claude"), mock.patch.object(
                    orchestrator.subprocess, "run", return_value=subprocess.CompletedProcess(["claude"], 0, stdout=claude_ok)
                ):
                    rc_b = orchestrator.main([
                        "builder", "--engine", "claude", "--effort", "low",
                        "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out_b"),
                        "--workdir", str(repo), "--profile", prof, "--state-file", str(state_file),
                    ])
                self.assertEqual(rc_b, 0)
                s1 = orchestrator.inspect_workflow_state(state_file, workdir=repo)
                self.assertIsNone(s1["blocked"])
                self.assertEqual(s1["recommended_next_action"], "run_reviewer")

                # 2. Reviewer completes -> status confirms verdict matches current artifact (rc=0)
                with mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), mock.patch.object(
                    orchestrator.subprocess, "run", return_value=subprocess.CompletedProcess(["codex"], 0, stdout=codex_ok)
                ):
                    rc_r = orchestrator.main([
                        "reviewer", "--engine", "codex", "--pass", "binary", "--effort", "medium",
                        "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out_r"),
                        "--workdir", str(repo), "--profile", prof, "--state-file", str(state_file),
                    ])
                self.assertEqual(rc_r, 0)
                p_ok = subprocess.run(
                    [sys.executable, str(REPO_ROOT / "core/orchestrator.py"), "status", "--state-file", str(state_file), "--workdir", str(repo), "--profile", prof],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
                )
                self.assertEqual(p_ok.returncode, 0)
                s2 = json.loads(p_ok.stdout)
                self.assertFalse(s2["artifact_drift_detected"])
                self.assertTrue(s2["verdict_matches_current_artifact"])
                self.assertEqual(s2["recommended_next_action"], "inspect_valid_verdict")

                # 3. Workspace changes AFTER review -> `triad status` flags drift (rc=2)
                (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
                p_drift = subprocess.run(
                    [sys.executable, str(REPO_ROOT / "core/orchestrator.py"), "status", "--state-file", str(state_file), "--workdir", str(repo), "--profile", prof],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
                )
                self.assertEqual(p_drift.returncode, 2)
                s3 = json.loads(p_drift.stdout)
                self.assertTrue(s3["artifact_drift_detected"])
                self.assertFalse(s3["verdict_matches_current_artifact"])
                self.assertEqual(s3["recommended_next_action"], "re_review_artifact_drifted")


class TestMaxEffortAndDirectedBuilderMode(unittest.TestCase):
    def test_max_effort_range_mapping_escalation_and_cli_dry_run(self) -> None:
        self.assertEqual(orchestrator.EFFORT_ORDER, ("low", "medium", "high", "xhigh", "max"))

        prof = {"builder": {"engine": "codex", "effort_ranges": {"codex": ["high", "max"]}}}
        # 3-tier span ["high", "max"] maps low->high, medium->xhigh, high->max
        dec_low = orchestrator.classify_effort("Polish tooltip wording and spacing", role="builder", profile=prof, engine="codex")
        self.assertEqual(dec_low.effort, "high")
        self.assertFalse(dec_low.mechanical_low)

        dec_med = orchestrator.classify_effort("Refactor state management and add regression tests", role="builder", profile=prof, engine="codex")
        self.assertEqual(dec_med.effort, "xhigh")

        dec_hi = orchestrator.classify_effort("Full architectural overhaul with database migration", role="builder", profile=prof, engine="codex")
        self.assertEqual(dec_hi.effort, "max")

        # Pure zero-taste mechanical edits still enforce low even under high..max range
        dec_mech = orchestrator.classify_effort("Rename variable foo to bar and remove unused imports", role="builder", profile=prof, engine="codex")
        self.assertEqual(dec_mech.effort, "low")
        self.assertTrue(dec_mech.mechanical_low)

        # Escalating from xhigh promotes cleanly to max
        dec_esc = orchestrator.classify_effort(
            "Polish tooltip wording", role="builder", escalated_from="xhigh", profile=prof, engine="codex"
        )
        self.assertEqual(dec_esc.effort, "max")

        with tempfile.TemporaryDirectory() as td:
            prompt = pathlib.Path(td) / "brief.md"
            prompt.write_text("Refactor multi-file API module with regression tests.", encoding="utf-8")
            prof_path = pathlib.Path(td) / "profile.json"
            prof_path.write_text(json.dumps(prof), encoding="utf-8")

            p_auto = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out"),
                    "--profile", str(prof_path), "--engine", "codex", "--tier", "auto", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_auto = json.loads(p_auto.stdout)
            self.assertEqual(plan_auto["effort"], "xhigh")
            self.assertEqual(plan_auto["effort_range"], ["high", "max"])
            self.assertEqual(plan_auto["guidance_mode"], "autonomous")
            self.assertEqual(plan_auto["timeout_sec"], 1800)

            p_max = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out"),
                    "--profile", str(prof_path), "--engine", "codex", "--effort", "max", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_max = json.loads(p_max.stdout)
            self.assertEqual(plan_max["effort"], "max")
            self.assertEqual(plan_max["command"][plan_max["command"].index("--effort") + 1], "max")

            p_rev_max = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--pass", "binary", "--prompt", str(prompt),
                    "--out-dir", str(pathlib.Path(td) / "out_r"),
                    "--profile", str(prof_path), "--engine", "codex", "--effort", "max", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan_rev_max = json.loads(p_rev_max.stdout)
            self.assertEqual(plan_rev_max["effort"], "max")
            self.assertEqual(plan_rev_max["command"][plan_rev_max["command"].index("--effort") + 1], "max")

    def test_directed_builder_guidance_mode_injects_guard_and_tightens_timeout_across_engines(self) -> None:
        self.assertEqual(orchestrator.resolve_builder_guidance_mode(None, {}), "autonomous")
        self.assertEqual(orchestrator.resolve_builder_guidance_mode(None, {"guidance_mode": "directed"}), "directed")
        self.assertEqual(orchestrator.resolve_builder_guidance_mode("autonomous", {"guidance_mode": "directed"}), "autonomous")
        with self.assertRaises(ValueError):
            orchestrator.resolve_builder_guidance_mode("invalid_mode", {})

        with tempfile.TemporaryDirectory() as td:
            prompt_text = "Blueprint: update foo.py step 1 then step 2."
            prompt = pathlib.Path(td) / "brief.md"
            prompt.write_text(prompt_text, encoding="utf-8")
            lock_dir = pathlib.Path(td) / "locks"

            directed_prof = {
                "builder": {
                    "engine": "codex",
                    "guidance_mode": "directed",
                    "directed_max_sanity_checks": 1,
                    "directed_max_retries": 2,
                }
            }
            prof_path = pathlib.Path(td) / "directed.profile.json"
            prof_path.write_text(json.dumps(directed_prof), encoding="utf-8")

            # Dry-run checks default directed timeout (900s) and explicit --timeout override
            p_dry = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out"),
                    "--profile", str(prof_path), "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            dry_plan = json.loads(p_dry.stdout)
            self.assertEqual(dry_plan["guidance_mode"], "directed")
            self.assertEqual(dry_plan["timeout_sec"], 900)

            p_override = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out"),
                    "--profile", str(prof_path), "--timeout", "1200", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            self.assertEqual(json.loads(p_override.stdout)["timeout_sec"], 1200)

            # Verify stdin guard injection across all 4 engines in directed mode and non-injection in autonomous mode
            engine_payloads = {
                "claude": json.dumps({"type": "result", "is_error": False, "num_turns": 1, "total_cost_usd": 0.05, "result": "ok"}).encode(),
                "codex": b"tokens used\n1200\nok\n",
                "agy": json.dumps({"event": "result", "result": {"status": "SUCCESS", "num_turns": 1, "response": "ok", "usage": {"total_tokens": 500}}}).encode(),
                "omp": json.dumps({"type": "turn_end", "message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": "ok"}], "usage": {"totalTokens": 500}}}).encode(),
            }
            for eng, fake_stdout in engine_payloads.items():
                captured_stdin: list[bytes] = []

                def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
                    captured_stdin.append(kwargs.get("input") or b"")
                    return subprocess.CompletedProcess(cmd, 0, stdout=fake_stdout)

                with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False), \
                     mock.patch.object(orchestrator, "resolve_executable", return_value=eng), \
                     mock.patch.object(orchestrator.subprocess, "run", side_effect=fake_run):
                    rc = orchestrator.main([
                        "builder", "--engine", eng, "--effort", "high",
                        "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / f"out_{eng}"),
                        "--workdir", td, "--profile", str(prof_path),
                    ])
                self.assertEqual(rc, 0, f"Engine {eng} failed in directed mode")
                sent = captured_stdin[0].decode("utf-8")
                if eng == "agy":
                    sent = json.loads(sent)["message"]["content"]
                self.assertIn("DIRECTED EXECUTION MODE (anti-loop)", sent, f"Guard missing for {eng}")
                self.assertIn("at most 2 focused repair attempt(s)", sent, f"Retry count missing for {eng}")
                self.assertTrue(sent.endswith(prompt_text), f"Original brief altered for {eng}")

            # Autonomous mode leaves stdin untouched byte-for-byte
            captured_auto: list[bytes] = []

            def fake_run_auto(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
                captured_auto.append(kwargs.get("input") or b"")
                return subprocess.CompletedProcess(cmd, 0, stdout=engine_payloads["codex"])

            with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False), \
                 mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), \
                 mock.patch.object(orchestrator.subprocess, "run", side_effect=fake_run_auto):
                rc_auto = orchestrator.main([
                    "builder", "--engine", "codex", "--effort", "medium",
                    "--guidance-mode", "autonomous",
                    "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out_auto"),
                    "--workdir", td, "--profile", str(prof_path),
                ])
            self.assertEqual(rc_auto, 0)
            self.assertEqual(captured_auto[0].decode("utf-8"), prompt_text)

        ps1_text = (REPO_ROOT / "core/invoke_agents.ps1").read_text(encoding="utf-8")
        self.assertIn("'max'", ps1_text)
        self.assertIn("--guidance-mode", ps1_text)
        self.assertIn("--use-fallback", ps1_text)


class TestPerPassReviewerAndTierEffortRouting(unittest.TestCase):
    def test_models_by_tier_object_effort_remapping_and_cli_precedence(self) -> None:
        role_cfg = {
            "engine": "claude",
            "default_model": "claude-sonnet-5-6[1m]",
            "effort_ranges": {"claude": ["low", "max"]},
            "models_by_tier": {
                "claude": {
                    "low": {"model": "claude-sonnet-5-6[1m]", "effort": "low"},
                    "medium": {"model": "claude-sonnet-5-6[1m]", "effort": "medium"},
                    "high": {"model": "claude-sonnet-5-6[1m]", "effort": "high"},
                    "xhigh": {"model": "claude-opus-5-6", "effort": "low"},
                    "max": {"model": "claude-opus-5-6", "effort": "medium"},
                }
            },
        }
        # Escalated xhigh -> Opus @ low, max -> Opus @ medium
        m_xh, e_xh, rem_xh = orchestrator.resolve_tier_routing(
            None, None, role_cfg, "claude", "claude", "xhigh", "auto"
        )
        self.assertEqual((m_xh, e_xh, rem_xh), ("claude-opus-5-6", "low", True))

        m_max, e_max, rem_max = orchestrator.resolve_tier_routing(
            None, None, role_cfg, "claude", "claude", "max", "auto"
        )
        self.assertEqual((m_max, e_max, rem_max), ("claude-opus-5-6", "medium", True))

        # Explicit CLI --effort override beats tier remapping while keeping tier model
        m_ov, e_ov, rem_ov = orchestrator.resolve_tier_routing(
            None, "high", role_cfg, "claude", "claude", "xhigh", "auto"
        )
        self.assertEqual((m_ov, e_ov, rem_ov), ("claude-opus-5-6", "high", False))

        # Explicit CLI --model override never silently remaps effort
        m_mov, e_mov, rem_mov = orchestrator.resolve_tier_routing(
            "claude-sonnet-5-6[1m]", None, role_cfg, "claude", "claude", "xhigh", "auto"
        )
        self.assertEqual((m_mov, e_mov, rem_mov), ("claude-sonnet-5-6[1m]", "xhigh", False))

        # mechanical_low never escalates above low even if low tier object requests medium
        mech_cfg = {
            "engine": "claude",
            "models_by_tier": {"claude": {"low": {"model": "claude-sonnet-5-6[1m]", "effort": "medium"}}},
        }
        m_mech, e_mech, rem_mech = orchestrator.resolve_tier_routing(
            None, None, mech_cfg, "claude", "claude", "low", "auto", mechanical_low=True
        )
        self.assertEqual((m_mech, e_mech, rem_mech), ("claude-sonnet-5-6[1m]", "low", False))

        # Backward-compatible flat object map applies only to configured engine
        flat_cfg = {
            "engine": "claude",
            "models_by_tier": {"high": {"model": "claude-opus-5-6", "effort": "low"}},
        }
        self.assertEqual(
            orchestrator.resolve_tier_routing(None, None, flat_cfg, "claude", "claude", "high", "auto"),
            ("claude-opus-5-6", "low", True),
        )
        self.assertEqual(
            orchestrator.resolve_tier_routing(None, None, flat_cfg, "codex", "claude", "high", "auto"),
            (orchestrator.DEFAULT_ENGINE_MODELS["codex"], "high", False),
        )

        # Invalid remapped effort raises ValueError
        bad_cfg = {"engine": "claude", "models_by_tier": {"claude": {"high": {"model": "claude-opus-5-6", "effort": "insane"}}}}
        with self.assertRaises(ValueError):
            orchestrator.resolve_tier_routing(None, None, bad_cfg, "claude", "claude", "high", "auto")

        # Dry-run CLI records routing_tier alongside remapped effort
        with tempfile.TemporaryDirectory() as td:
            prompt = pathlib.Path(td) / "brief.md"
            prompt.write_text("Full architectural overhaul with database migration.", encoding="utf-8")
            prof_path = pathlib.Path(td) / "hybrid.profile.json"
            prof_path.write_text(
                json.dumps({
                    "builder": {
                        "engine": "claude",
                        "effort_ranges": {"claude": ["low", "max"]},
                        "models_by_tier": {
                            "claude": {
                                "low": {"model": "claude-sonnet-5-6[1m]", "effort": "low"},
                                "medium": {"model": "claude-sonnet-5-6[1m]", "effort": "medium"},
                                "high": {"model": "claude-opus-5-6", "effort": "low"},
                            }
                        },
                    }
                }),
                encoding="utf-8",
            )
            p_dry = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "builder", "--prompt", str(prompt), "--out-dir", str(pathlib.Path(td) / "out"),
                    "--profile", str(prof_path), "--tier", "auto", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            plan = json.loads(p_dry.stdout)
            self.assertEqual(plan["model"], "claude-opus-5-6")
            self.assertEqual(plan["effort"], "low")
            self.assertEqual(plan["routing_tier"], "high")
            self.assertEqual(plan["command"][plan["command"].index("--effort") + 1], "low")

    def test_reviewer_per_pass_overrides_and_fallback_quota_hint(self) -> None:
        prof = {
            "reviewer": {
                "max_images": 6,
                "ephemeral": True,
                "passes": {
                    "visual": {
                        "engine": "codex",
                        "default_model": "gpt-6.3-astra",
                        "effort_range": ["medium", "high"],
                        "fallback": {
                            "engine": "claude",
                            "default_model": "claude-opus-5-6",
                            "effort_range": ["medium", "high"],
                        },
                    },
                    "binary": {
                        "engine": "claude",
                        "default_model": "claude-sonnet-5-6[1m]",
                        "effort_range": ["medium", "high"],
                        "fallback": {
                            "engine": "codex",
                            "default_model": "gpt-6.3-astra",
                            "effort_range": ["low", "medium"],
                        },
                    },
                },
            }
        }
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prof_path = root / "passes.profile.json"
            prof_path.write_text(json.dumps(prof), encoding="utf-8")
            img = root / "view.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")
            prompt_low = root / "low.md"
            prompt_low.write_text("Micro-fix spacing and contrast.", encoding="utf-8")
            prompt_med = root / "med.md"
            prompt_med.write_text(
                "Full visual adversarial diff against reference photo; milestone refactor of state management, security, and concurrency.",
                encoding="utf-8",
            )

            # 1. Visual primary -> codex gpt-6.3-astra [medium, high]
            p_v1 = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--pass", "visual", "--images", str(img),
                    "--prompt", str(prompt_low), "--out-dir", str(root / "out_v1"),
                    "--profile", str(prof_path), "--tier", "auto", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            pv1 = json.loads(p_v1.stdout)
            self.assertEqual(pv1["engine"], "codex")
            self.assertEqual(pv1["model"], "gpt-6.3-astra")
            self.assertEqual(pv1["effort"], "medium")
            self.assertEqual(pv1["effort_range"], ["medium", "high"])
            self.assertTrue(pv1["pass_override_applied"])
            self.assertTrue(pv1["fallback_configured"])
            self.assertFalse(pv1["using_fallback"])

            # 2. Visual --use-fallback -> claude claude-opus-5-6 [medium, high]
            p_vfb = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--pass", "visual", "--use-fallback", "--images", str(img),
                    "--prompt", str(prompt_med), "--out-dir", str(root / "out_vfb"),
                    "--profile", str(prof_path), "--tier", "auto", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            pvfb = json.loads(p_vfb.stdout)
            self.assertEqual(pvfb["engine"], "claude")
            self.assertEqual(pvfb["model"], "claude-opus-5-6")
            self.assertEqual(pvfb["effort"], "high")
            self.assertEqual(pvfb["effort_range"], ["medium", "high"])
            self.assertTrue(pvfb["using_fallback"])

            # 3. Binary primary -> claude claude-sonnet-5-6[1m] [medium, high]
            p_b1 = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--pass", "binary",
                    "--prompt", str(prompt_med), "--out-dir", str(root / "out_b1"),
                    "--profile", str(prof_path), "--tier", "auto", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            pb1 = json.loads(p_b1.stdout)
            self.assertEqual(pb1["engine"], "claude")
            self.assertEqual(pb1["model"], "claude-sonnet-5-6[1m]")
            self.assertEqual(pb1["effort"], "high")
            self.assertEqual(pb1["effort_range"], ["medium", "high"])

            # 4. Binary --use-fallback -> codex gpt-6.3-astra [low, medium]
            p_bfb = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "reviewer", "--pass", "binary", "--use-fallback",
                    "--prompt", str(prompt_low), "--out-dir", str(root / "out_bfb"),
                    "--profile", str(prof_path), "--tier", "auto", "--dry-run",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            pbfb = json.loads(p_bfb.stdout)
            self.assertEqual(pbfb["engine"], "codex")
            self.assertEqual(pbfb["model"], "gpt-6.3-astra")
            self.assertEqual(pbfb["effort"], "low")
            self.assertEqual(pbfb["effort_range"], ["low", "medium"])
            self.assertTrue(pbfb["using_fallback"])

            # 5. `triad classify` respects passes + --use-fallback
            p_cls = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "core/orchestrator.py"),
                    "classify", "--role", "reviewer-binary", "--use-fallback",
                    "--prompt", str(prompt_low), "--profile", str(prof_path),
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
            )
            self.assertEqual(json.loads(p_cls.stdout)["effort"], "low")

            # 6. Quota error on primary surfaces recommended_fallback in summary & ledger
            lock_dir = root / "locks"
            ledger = root / "quota.jsonl"
            quota_bytes = b"ERROR: You've hit your usage limit. Try again later.\n"
            with mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False), \
                 mock.patch.object(orchestrator, "resolve_executable", return_value="codex"), \
                 mock.patch.object(
                     orchestrator.subprocess,
                     "run",
                     return_value=subprocess.CompletedProcess(["codex"], 1, stdout=quota_bytes),
                 ):
                rc_q = orchestrator.main([
                    "reviewer", "--pass", "visual", "--images", str(img),
                    "--prompt", str(prompt_low), "--out-dir", str(root / "out_q"),
                    "--workdir", str(root), "--profile", str(prof_path),
                    "--ledger", str(ledger), "--run-name", "vis_quota",
                ])
            self.assertEqual(rc_q, 1)
            rec = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(rec["status"], "blocked_quota")
            self.assertEqual(rec["recommended_fallback"]["engine"], "claude")
            self.assertEqual(rec["recommended_fallback"]["model"], "claude-opus-5-6")
            self.assertEqual(rec["recommended_fallback"]["effort_range"], ["medium", "high"])

            # 7. --use-fallback when none is configured raises ValueError
            with self.assertRaises(ValueError):
                orchestrator.merge_reviewer_pass({"engine": "codex"}, "binary", use_fallback=True)

    def test_implicit_default_reviewer_engine_does_not_leak_model_on_override_or_fallback(self) -> None:
        # Profiles that omit explicit `reviewer.engine` default to `codex`.
        # Switching engine in `passes.<kind>` or `fallback` without setting `default_model`
        # must clear stale codex model/range/tier keys instead of leaking them.
        rcfg = {
            "default_model": "gpt-6.3-astra",
            "effort_range": ["low", "medium"],
            "models_by_tier": {"low": "gpt-6.3-astra"},
            "passes": {
                "visual": {"engine": "agy"},
            },
            "fallback": {"engine": "claude"},
        }

        vis_merged, vis_meta = orchestrator.merge_reviewer_pass(rcfg, "visual", use_fallback=False)
        self.assertEqual(vis_merged["engine"], "agy")
        self.assertNotIn("default_model", vis_merged)
        self.assertNotIn("effort_range", vis_merged)
        self.assertNotIn("models_by_tier", vis_merged)
        vis_model, _, _ = orchestrator.resolve_tier_routing(
            None, None, vis_merged, "agy", "codex", "medium", "auto",
        )
        self.assertEqual(vis_model, orchestrator.DEFAULT_ENGINE_MODELS["agy"])
        self.assertEqual(vis_meta["fallback_preview"]["engine"], "claude")
        self.assertEqual(vis_meta["fallback_preview"]["model"], orchestrator.DEFAULT_ENGINE_MODELS["claude"])
        self.assertIsNone(vis_meta["fallback_preview"]["effort_range"])

        fb_merged, fb_meta = orchestrator.merge_reviewer_pass(rcfg, "binary", use_fallback=True)
        self.assertEqual(fb_merged["engine"], "claude")
        self.assertNotIn("default_model", fb_merged)
        self.assertNotIn("effort_range", fb_merged)
        self.assertNotIn("models_by_tier", fb_merged)
        self.assertEqual(fb_meta["fallback_preview"]["model"], orchestrator.DEFAULT_ENGINE_MODELS["claude"])
        fb_model, _, _ = orchestrator.resolve_tier_routing(
            None, None, fb_merged, "claude", "codex", "medium", "auto",
        )
        self.assertEqual(fb_model, orchestrator.DEFAULT_ENGINE_MODELS["claude"])

    def test_resolve_executable_prefers_windows_native_codex_exe(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            npm_dir = pathlib.Path(td) / "npm"
            codex_cmd = npm_dir / "codex.cmd"
            native_exe = (
                npm_dir
                / "node_modules"
                / "@openai"
                / "codex"
                / "node_modules"
                / "@openai"
                / "codex-win32-x64"
                / "vendor"
                / "x86_64-pc-windows-msvc"
                / "bin"
                / "codex.exe"
            )
            native_exe.parent.mkdir(parents=True)
            codex_cmd.write_text("@echo off\n", encoding="utf-8")
            native_exe.write_text("", encoding="utf-8")

            with (
                mock.patch.dict(os.environ, {"APPDATA": td}, clear=False),
                mock.patch.object(orchestrator.platform, "system", return_value="Windows"),
                mock.patch.object(orchestrator.platform, "machine", return_value="AMD64"),
                mock.patch.object(orchestrator.shutil, "which", return_value=str(codex_cmd)),
            ):
                self.assertEqual(orchestrator.resolve_executable("codex"), str(native_exe))

            with (
                mock.patch.dict(os.environ, {"APPDATA": td}, clear=False),
                mock.patch.object(orchestrator.platform, "system", return_value="Windows"),
                mock.patch.object(orchestrator.platform, "machine", return_value="AMD64"),
                mock.patch.object(orchestrator.shutil, "which", return_value=None),
            ):
                self.assertEqual(orchestrator.resolve_executable("codex"), str(native_exe))

            native_exe.unlink()
            with (
                mock.patch.dict(os.environ, {"APPDATA": td}, clear=False),
                mock.patch.object(orchestrator.platform, "system", return_value="Windows"),
                mock.patch.object(orchestrator.shutil, "which", return_value=str(codex_cmd)),
            ):
                self.assertEqual(orchestrator.resolve_executable("codex"), str(codex_cmd))

    def test_codex_builder_inline_mcp_overrides_and_approval_mode(self) -> None:
        import io
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            mcp_json = root / "studio_mcp.json"
            mcp_json.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "Demo_Studio": {
                                "command": "cmd.exe",
                                "args": ["/c", "echo studio"],
                                "cwd": str(root),
                                "env": {"DEMO_FLAG": "1"},
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            cmd = orchestrator.build_codex_builder_command(
                model="gpt-6.3-astra",
                effort="high",
                workdir=str(root),
                out_md=str(root / "out.md"),
                ignore_user_config=True,
                ephemeral=True,
                is_windows=True,
                codex_exe="codex.exe",
                mcp_config=str(mcp_json),
                allowed_tools=[
                    "Read",
                    "mcp__Demo_Studio__execute_luau",
                    "mcp__Demo_Studio__save_place",
                    "mcp__Demo_Studio__blocked_tool",
                ],
                disallowed_tools=["mcp__Demo_Studio__blocked_tool"],
                auto_approve_mcp_tools=True,
            )
            self.assertIn("--ignore-user-config", cmd)
            self.assertIn('mcp_servers.Demo_Studio.command="cmd.exe"', cmd)
            self.assertIn('mcp_servers.Demo_Studio.args=["/c", "echo studio"]', cmd)
            self.assertIn('mcp_servers.Demo_Studio.env.DEMO_FLAG="1"', cmd)
            self.assertIn('mcp_servers.Demo_Studio.enabled_tools=["execute_luau", "save_place"]', cmd)
            self.assertIn('mcp_servers.Demo_Studio.tools.execute_luau.approval_mode="approve"', cmd)
            self.assertIn('mcp_servers.Demo_Studio.tools.save_place.approval_mode="approve"', cmd)
            self.assertFalse(any("blocked_tool" in item for item in cmd))

            # Verify dry-run builder keeps --ignore-user-config ON when inline MCP is injected
            prof_path = root / "profile.json"
            prof_path.write_text(
                json.dumps(
                    {
                        "name": "codex-mcp-test",
                        "builder": {
                            "engine": "codex",
                            "default_model": "gpt-6.3-astra",
                            "effort_range": ["medium", "high"],
                            "strict_mcp": True,
                            "mcp_config": "studio_mcp.json",
                            "allowed_tools": ["mcp__Demo_Studio__execute_luau"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            prompt_path = root / "brief.md"
            prompt_path.write_text("Fix geometry in Demo_Studio.", encoding="utf-8")
            with mock.patch.object(orchestrator, "resolve_executable", return_value="codex.exe"):
                buf = io.StringIO()
                with mock.patch("sys.stdout", buf):
                    rc = orchestrator.main(
                        [
                            "builder",
                            "--profile",
                            str(prof_path),
                            "--workdir",
                            str(root),
                            "--prompt",
                            str(prompt_path),
                            "--out-dir",
                            str(root / "out"),
                            "--dry-run",
                        ]
                    )
            self.assertEqual(rc, 0)
            plan = json.loads(buf.getvalue())
            self.assertTrue(plan["ignore_user_config"])
            self.assertTrue(plan["codex_mcp_inline"])
            self.assertIn('mcp_servers.Demo_Studio.tools.execute_luau.approval_mode="approve"', plan["command"])


class TestCrossCycleTelemetryAndEvalReport(unittest.TestCase):
    def test_claude_stream_parser_extracts_optional_usage_tokens(self) -> None:
        lines_with_usage = [
            json.dumps({"type": "system", "subtype": "init", "model": "claude-sonnet-5-6", "tools": ["Read"]}),
            json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "num_turns": 4,
                    "total_cost_usd": 0.42,
                    "usage": {
                        "input_tokens": 1000,
                        "cache_creation_input_tokens": 2000,
                        "cache_read_input_tokens": 5000,
                        "output_tokens": 500,
                    },
                    "result": "VERIFIED",
                }
            ),
        ]
        parsed = orchestrator.parse_claude_stream(("\n".join(lines_with_usage)).encode("utf-8"))
        self.assertEqual(parsed["tokens"], 8500)
        self.assertEqual(parsed["usage"]["output_tokens"], 500)

        lines_no_usage = [
            json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "total_cost_usd": 0.1, "result": "OK"})
        ]
        parsed2 = orchestrator.parse_claude_stream(("\n".join(lines_no_usage)).encode("utf-8"))
        self.assertIsNone(parsed2["tokens"])
        self.assertEqual(parsed2["usage"], {})

    def test_end_to_end_cycle_linkage_scoping_and_privacy(self) -> None:
        import hashlib
        import io
        from unittest import mock

        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prof_path = root / ".triad" / "profile.json"
            prof_path.parent.mkdir(parents=True, exist_ok=True)
            prof_bytes = json.dumps(
                {
                    "name": "demo-backend",
                    "builder": {
                        "engine": "claude",
                        "default_model": "claude-sonnet-5-6",
                        "effort_range": ["low", "high"],
                    },
                    "reviewer": {
                        "engine": "codex",
                        "default_model": "gpt-6.3-astra",
                        "effort_range": ["medium", "high"],
                        "passes": {
                            "binary": {
                                "engine": "claude",
                                "model": "claude-sonnet-5-6",
                                "effort_range": ["low", "high"],
                            }
                        },
                    },
                },
                indent=2,
            )
            prof_path.write_text(prof_bytes, encoding="utf-8")
            prof_before_sha = hashlib.sha256(prof_path.read_bytes()).hexdigest()

            brief = root / "brief.md"
            brief.write_text("Fix pagination bug in API endpoint without touching migrations.\n", encoding="utf-8")
            rev_brief = root / "rev.md"
            rev_brief.write_text("Audit pagination bugfix diff and unit tests.\n", encoding="utf-8")
            img = root / "view_01.jpg"
            img.write_bytes(b"\xff\xd8\xff\xd9")
            ledger = root / "triad_ledger.jsonl"
            lock_dir = root / "locks"

            claude_ok = (
                json.dumps(
                    {
                        "type": "result",
                        "subtype": "success",
                        "is_error": False,
                        "num_turns": 6,
                        "total_cost_usd": 0.35,
                        "usage": {"input_tokens": 2000, "output_tokens": 800, "cache_read_input_tokens": 4000},
                        "result": "VERDICT: PASS — all invariants checked.",
                    }
                )
                + "\n"
            ).encode("utf-8")
            codex_ok = b"codex\nVISUAL PASS\ntokens used\n12,400\n"

            # 1. Cycle A: Builder attempt 1 (low) + Builder retry/escalation (medium) + Pass 1 Visual (codex) + Pass 2 Binary (claude)
            with (
                mock.patch.dict(os.environ, {"TRIAD_LOCK_DIR": str(lock_dir)}, clear=False),
                mock.patch.object(orchestrator, "resolve_executable", side_effect=lambda name, env="": name),
            ):
                with mock.patch.object(
                    orchestrator.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(["claude"], 0, stdout=claude_ok),
                ):
                    rc_b1 = orchestrator.main(
                        [
                            "builder", "--workdir", str(root), "--profile", str(prof_path),
                            "--prompt", str(brief), "--out-dir", str(root / "out_b1"),
                            "--effort", "low", "--cycle-id", "cyc_A", "--task-id", "task_42",
                            "--task-type", "bugfix", "--complexity", "medium",
                            "--billing-mode", "subscription", "--ledger", str(ledger), "--run-name", "b1",
                        ]
                    )
                    rc_b2 = orchestrator.main(
                        [
                            "builder", "--workdir", str(root), "--profile", str(prof_path),
                            "--prompt", str(brief), "--out-dir", str(root / "out_b2"),
                            "--escalated-from", "low", "--cycle-id", "cyc_A", "--task-id", "task_42",
                            "--task-type", "bugfix", "--complexity", "medium",
                            "--billing-mode", "subscription", "--ledger", str(ledger), "--run-name", "b2",
                        ]
                    )
                self.assertEqual(rc_b1, 0)
                self.assertEqual(rc_b2, 0)

                with mock.patch.object(
                    orchestrator.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(["codex"], 0, stdout=codex_ok),
                ):
                    rc_p1 = orchestrator.main(
                        [
                            "reviewer", "--workdir", str(root), "--profile", str(prof_path),
                            "--pass", "visual", "--images", str(img),
                            "--prompt", str(rev_brief), "--out-dir", str(root / "out_p1"),
                            "--cycle-id", "cyc_A", "--task-id", "task_42", "--task-type", "bugfix",
                            "--complexity", "medium", "--ledger", str(ledger), "--run-name", "p1",
                        ]
                    )
                self.assertEqual(rc_p1, 0)

                with mock.patch.object(
                    orchestrator.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(["claude"], 0, stdout=claude_ok),
                ):
                    # Run 2 binary passes on cyc_A (reaching max_passes=2 for cyc_A)
                    rc_p2_1 = orchestrator.main(
                        [
                            "reviewer", "--workdir", str(root), "--profile", str(prof_path),
                            "--pass", "binary", "--prompt", str(rev_brief), "--out-dir", str(root / "out_p2a"),
                            "--cycle-id", "cyc_A", "--task-id", "task_42", "--task-type", "bugfix",
                            "--complexity", "medium", "--ledger", str(ledger), "--run-name", "p2a",
                        ]
                    )
                    rc_p2_2 = orchestrator.main(
                        [
                            "reviewer", "--workdir", str(root), "--profile", str(prof_path),
                            "--pass", "binary", "--prompt", str(rev_brief), "--out-dir", str(root / "out_p2b"),
                            "--cycle-id", "cyc_A", "--task-id", "task_42", "--task-type", "bugfix",
                            "--complexity", "medium", "--ledger", str(ledger), "--run-name", "p2b",
                        ]
                    )
                self.assertEqual(rc_p2_1, 0)
                self.assertEqual(rc_p2_2, 0)

                # Before explicit `cycle record`, cyc_A MUST be classified as `incomplete` (Rule 2: rc==0 != accepted)
                rep_before = eval_report.build_evaluation_report([ledger], min_samples=1)
                self.assertEqual(rep_before["summary"]["outcome_counts"]["incomplete"], 1)
                self.assertEqual(rep_before["summary"]["outcome_counts"]["succeeded"], 0)
                self.assertEqual(rep_before["cycles"][0]["pass2_verdict"], "pending_inspection")

                # Pass 3 on cyc_A MUST still be blocked by max_passes=2
                rc_p2_3 = orchestrator.main(
                    [
                        "reviewer", "--workdir", str(root), "--profile", str(prof_path),
                        "--pass", "binary", "--prompt", str(rev_brief), "--out-dir", str(root / "out_p2c"),
                        "--cycle-id", "cyc_A", "--ledger", str(ledger), "--run-name", "p2c",
                    ]
                )
                self.assertEqual(rc_p2_3, 2)

                # Pass 1 on a DIFFERENT cycle (`cyc_B`) sharing the SAME ledger MUST NOT be blocked by cyc_A
                buf_b = io.StringIO()
                with mock.patch("sys.stdout", buf_b):
                    rc_b_dry = orchestrator.main(
                        [
                            "reviewer", "--workdir", str(root), "--profile", str(prof_path),
                            "--pass", "binary", "--prompt", str(rev_brief), "--out-dir", str(root / "out_cycb"),
                            "--cycle-id", "cyc_B", "--ledger", str(ledger), "--dry-run",
                        ]
                    )
                self.assertEqual(rc_b_dry, 0)
                plan_b = json.loads(buf_b.getvalue())
                self.assertEqual(plan_b["budget_guard"]["prior_role_passes"], 0)
                self.assertFalse(plan_b["budget_guard"]["would_block"])
                self.assertEqual(plan_b["scope"], "full")

            # Record explicit outcome twice (incomplete -> accepted) to ensure no double-counting on actual_billed/quota
            rc_rec1 = orchestrator.main(
                [
                    "cycle", "record", "--ledger", str(ledger), "--cycle-id", "cyc_A",
                    "--pass1-verdict", "pass", "--pass2-verdict", "fail", "--acceptance", "incomplete",
                    "--billing-mode", "subscription", "--actual-billed-usd", "0.0",
                    "--quota-provider", "claude", "--quota-window", "5h", "--quota-delta-pct", "2.0",
                ]
            )
            rc_rec2 = orchestrator.main(
                [
                    "cycle", "record", "--ledger", str(ledger), "--cycle-id", "cyc_A",
                    "--pass1-verdict", "pass", "--pass2-verdict", "pass", "--acceptance", "accepted",
                    "--billing-mode", "subscription", "--actual-billed-usd", "0.0",
                    "--quota-provider", "claude", "--quota-window", "5h", "--quota-delta-pct", "3.5",
                    "--notes", "Verified end-to-end",
                ]
            )
            self.assertEqual(rc_rec1, 0)
            self.assertEqual(rc_rec2, 0)

            # Inject a duplicate of the first ledger line to verify anti-double-counting by run_id
            existing_lines = ledger.read_text(encoding="utf-8").splitlines()
            with ledger.open("a", encoding="utf-8") as fh:
                fh.write(existing_lines[0] + "\n")

            # Run `triad eval --format json` and `--format markdown` via CLI
            out_md = root / "eval_report.md"
            buf_eval = io.StringIO()
            with mock.patch("sys.stdout", buf_eval):
                rc_ev_json = orchestrator.main(["eval", "--ledger", str(ledger), "--format", "json", "--min-samples", "5"])
            self.assertEqual(rc_ev_json, 0)
            rep = json.loads(buf_eval.getvalue())

            self.assertTrue(rep["advisory_only"])
            self.assertFalse(rep["auto_apply"])
            self.assertEqual(rep["summary"]["total_cycles"], 1)
            self.assertEqual(rep["summary"]["outcome_counts"]["succeeded"], 1)
            self.assertEqual(rep["data_quality"]["duplicate_run_ids_skipped"], 1)

            cyc = rep["cycles"][0]
            self.assertEqual(cyc["cycle_id"], "cyc_A")
            self.assertEqual(cyc["project_type"], "demo-backend")
            self.assertEqual(cyc["task_type"], "bugfix")
            self.assertEqual(cyc["complexity"], "medium")
            self.assertEqual(cyc["harness"], "triad")
            self.assertEqual(cyc["builder_retries"], 1)
            self.assertEqual(cyc["escalations"], 1)
            self.assertEqual(cyc["initial_builder"]["effort"], "low")
            self.assertEqual(cyc["final_builder"]["effort"], "medium")
            self.assertEqual(cyc["runs"]["total"], 5)
            # 4 Claude runs * 6800 tokens + 1 Codex run * 12400 tokens = 39600
            self.assertEqual(cyc["tokens"]["total"], 39600)
            # 4 Claude runs * $0.35 = $1.40 API-equivalent (partial 4/5 coverage since Codex has no USD)
            self.assertAlmostEqual(cyc["cost_accounting"]["api_equivalent_cost_usd"], 1.40, places=4)
            self.assertFalse(cyc["cost_accounting"]["api_equivalent_complete_coverage"])
            # Actual billed USD & subscription quota stayed strictly separate and not double-counted
            self.assertEqual(cyc["cost_accounting"]["actual_billed_usd"], 0.0)
            self.assertEqual(cyc["cost_accounting"]["subscription_quota_by_provider_window"]["claude:5h"]["total_delta_pct"], 3.5)

            # Insufficient data gate: n=1 < min_samples=5 MUST NOT emit a recommendation
            st_rec = rep["strata"][0]["recommendation"]
            self.assertEqual(st_rec["status"], "insufficient_data")
            self.assertEqual(st_rec["confidence"], "insufficient")
            self.assertIsNone(st_rec["recommended_config"])

            # Privacy & read-only checks: no local paths in JSON/Markdown and profile.json untouched
            rc_ev_md = orchestrator.main(
                ["eval", "--ledger", str(ledger), "--format", "markdown", "--out", str(out_md)]
            )
            self.assertEqual(rc_ev_md, 0)
            md_txt = out_md.read_text(encoding="utf-8")
            self.assertIn("Cost & Quota Accounting Separation", md_txt)
            self.assertIn("insufficient_data", md_txt)
            self.assertNotIn(str(root), buf_eval.getvalue())
            self.assertNotIn(str(root), md_txt)
            self.assertEqual(hashlib.sha256(prof_path.read_bytes()).hexdigest(), prof_before_sha)

            # `triad ledger` still works cleanly with cycle_outcome records present
            l_sum = orchestrator.summarize_ledger(ledger)
            self.assertEqual(l_sum["cycles_linked"], 1)
            self.assertEqual(l_sum["cycle_outcomes_recorded"], 2)
            self.assertIn("cost_basis_note", l_sum)

    def test_stratified_outcomes_blocked_categories_and_recommendation_quality_gate(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            ledger = pathlib.Path(td) / "multi.jsonl"

            def _add(rec: dict) -> None:
                with ledger.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec) + "\n")

            # Legacy unlinked run (no cycle_id)
            _add({"role": "builder", "engine": "claude", "model": "claude-sonnet-5-6", "effort": "low", "rc": 0, "duration_sec": 12.0})

            # Stratum 1: web-frontend / bugfix / medium / triad
            # Config A (claude/claude-opus-5-6@medium): 5/5 accepted, slower & pricier ($1.20, 120s)
            for i in range(5):
                cid = f"wf_opus_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid}_b", "cycle_id": cid, "role": "builder",
                    "engine": "claude", "model": "claude-opus-5-6", "effort": "medium",
                    "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 100.0, "tokens": 40000, "cost_usd": 1.10,
                })
                _add({
                    "record_type": "run", "run_id": f"r_{cid}_r", "cycle_id": cid, "role": "reviewer-binary",
                    "engine": "claude", "model": "claude-sonnet-5-6", "effort": "low",
                    "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "verdict_valid": True, "duration_sec": 20.0, "tokens": 5000, "cost_usd": 0.10,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                    subscription_quota_deltas=[{"provider": "claude", "window": "5h", "delta_pct": 2.5, "measured": True}],
                ))

            # Config B (claude/claude-sonnet-5-6@medium): 5/5 accepted, faster & cheaper ($0.35, 50s) -> should win!
            for i in range(5):
                cid = f"wf_son_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid}_b", "cycle_id": cid, "role": "builder",
                    "engine": "claude", "model": "claude-sonnet-5-6", "effort": "medium",
                    "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 40.0, "tokens": 18000, "cost_usd": 0.25,
                })
                _add({
                    "record_type": "run", "run_id": f"r_{cid}_r", "cycle_id": cid, "role": "reviewer-binary",
                    "engine": "claude", "model": "claude-sonnet-5-6", "effort": "low",
                    "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "verdict_valid": True, "duration_sec": 10.0, "tokens": 4000, "cost_usd": 0.10,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                    subscription_quota_deltas=[{"provider": "codex", "window": "weekly", "delta_pct": None, "measured": False, "note": "reset"}],
                ))

            # Config C (claude/claude-haiku@low): 3/5 accepted (60% < 90% floor) — cheaper but MUST lose quality gate!
            for i in range(5):
                cid = f"wf_hai_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid}_b", "cycle_id": cid, "role": "builder",
                    "engine": "claude", "model": "claude-haiku-5", "effort": "low",
                    "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 15.0, "tokens": 5000, "cost_usd": 0.05,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid, pass1_verdict="not_applicable", pass2_verdict=("pass" if i < 3 else "fail"),
                    acceptance=("accepted" if i < 3 else "failed"),
                ))

            # Blocked & incomplete cycles in the same stratum: quota, tool, timeout, and incomplete
            _add({
                "record_type": "run", "run_id": "r_blk_q", "cycle_id": "wf_blk_quota", "role": "builder",
                "engine": "claude", "model": "claude-sonnet-5-6", "effort": "medium",
                "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                "rc": 1, "status": "blocked_quota", "error_kind": "quota_exceeded", "duration_sec": 3.0,
            })
            _add({
                "record_type": "run", "run_id": "r_blk_t", "cycle_id": "wf_blk_tool", "role": "builder",
                "engine": "claude", "model": "claude-sonnet-5-6", "effort": "medium",
                "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                "rc": 1, "status": "blocked_tool", "error_kind": "mcp_error", "duration_sec": 2.0,
            })
            _add({
                "record_type": "run", "run_id": "r_blk_to", "cycle_id": "wf_blk_timeout", "role": "builder",
                "engine": "claude", "model": "claude-sonnet-5-6", "effort": "medium",
                "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                "rc": 124, "status": "timed_out", "timed_out": True, "duration_sec": 900.0,
            })

            # Stratum 2: different harness (`solo`) -> MUST NOT mix into `triad` stratum!
            for i in range(2):
                cid = f"solo_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid}", "cycle_id": cid, "role": "builder",
                    "engine": "claude", "model": "claude-sonnet-5-6", "effort": "medium",
                    "project_type": "web-frontend", "task_type": "bugfix", "complexity": "medium", "harness": "solo",
                    "rc": 0, "status": "completed", "duration_sec": 80.0, "tokens": 30000, "cost_usd": 0.60,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                ))

            # Stratum 3: all configs fail (>50% failed) -> no_reliable_candidate
            for i in range(5):
                cid = f"bad_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid}", "cycle_id": cid, "role": "builder",
                    "engine": "codex", "model": "gpt-6.3-astra", "effort": "low",
                    "project_type": "roblox-studio", "task_type": "geometry", "complexity": "high", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 60.0, "tokens": 20000,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid, pass1_verdict="fail", pass2_verdict="fail",
                    acceptance=("accepted" if i == 0 else "failed"),
                ))

            rep = eval_report.build_evaluation_report([ledger], min_samples=5, max_quality_drop=0.10)
            self.assertEqual(rep["data_quality"]["unlinked_runs_count"], 1)
            self.assertEqual(rep["summary"]["outcome_counts"]["succeeded"], 16)
            self.assertEqual(rep["summary"]["outcome_counts"]["failed"], 6)
            self.assertEqual(rep["summary"]["outcome_counts"]["blocked"], 3)
            self.assertEqual(
                rep["summary"]["blocked_breakdown"],
                {"blocked_quota": 1, "blocked_tool": 1, "timed_out": 1},
            )
            # Subscription quotas kept strictly separate per provider:window; unmeasured reset stays None (not 0.0)
            q_glob = rep["cost_accounting"]["subscription_quota_by_provider_window"]
            self.assertEqual(q_glob["claude:5h"]["total_delta_pct"], 12.5)
            self.assertIsNone(q_glob["codex:weekly"]["total_delta_pct"])
            self.assertEqual(q_glob["codex:weekly"]["unmeasured_cycles"], 5)
            # Actual billed USD remains None (never conflated with API-equivalent USD)
            self.assertIsNone(rep["cost_accounting"]["actual_billed_usd_total"])
            self.assertGreater(rep["cost_accounting"]["api_equivalent_cost_usd_total"], 0.0)

            strata_by_key = {st["stratum"]["key"]: st for st in rep["strata"]}
            self.assertEqual(len(strata_by_key), 3)

            # Stratum 1: Sonnet@medium beats Opus@medium on efficiency while Haiku@low is blocked by quality gate
            s1 = strata_by_key["web-frontend | bugfix | medium | triad"]
            self.assertEqual(s1["recommendation"]["status"], "advisory_candidate")
            self.assertEqual(s1["recommendation"]["confidence"], "preliminary")
            self.assertEqual(s1["recommendation"]["recommended_config"]["config_id"], "claude/claude-sonnet-5-6@medium")
            self.assertEqual(s1["recommendation"]["recommended_config"]["median_accepted_api_equivalent_cost_usd"], 0.35)

            # Stratum 2 (`solo`): n=2 < 5 -> insufficient_data
            s2 = strata_by_key["web-frontend | bugfix | medium | solo"]
            self.assertEqual(s2["recommendation"]["status"], "insufficient_data")
            self.assertIsNone(s2["recommendation"]["recommended_config"])

            # Stratum 3 (20% acceptance): no_reliable_candidate
            s3 = strata_by_key["roblox-studio | geometry | high | triad"]
            self.assertEqual(s3["recommendation"]["status"], "no_reliable_candidate")
            self.assertIsNone(s3["recommendation"]["recommended_config"])

    def test_effective_per_accepted_ranking_cross_model_guard_and_cycle_inheritance(self) -> None:
        import io
        from unittest import mock

        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            ledger = root / "opt.jsonl"

            def _add(rec: dict) -> None:
                with ledger.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec) + "\n")

            # Case 1: Adaptive cheap policy (1/5 escalated, total $0.45/accepted, 45s) MUST beat
            # zero-escalation expensive policy ($3.50/accepted, 180s) at identical 100% acceptance!
            for i in range(5):
                cid_adapt = f"adapt_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid_adapt}_1", "cycle_id": cid_adapt, "role": "builder",
                    "engine": "claude", "model": "claude-sonnet-5-6", "effort": "low",
                    "project_type": "backend-api", "task_type": "feature", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 35.0, "tokens": 12000, "cost_usd": 0.35,
                })
                if i == 0:
                    _add({
                        "record_type": "run", "run_id": f"r_{cid_adapt}_2", "cycle_id": cid_adapt, "role": "builder",
                        "engine": "claude", "model": "claude-sonnet-5-6", "effort": "medium", "escalated_from": "low",
                        "project_type": "backend-api", "task_type": "feature", "complexity": "medium", "harness": "triad",
                        "rc": 0, "status": "completed", "duration_sec": 50.0, "tokens": 20000, "cost_usd": 0.50,
                    })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid_adapt, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                ))

                cid_exp = f"exp_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid_exp}_1", "cycle_id": cid_exp, "role": "builder",
                    "engine": "claude", "model": "claude-opus-5-6", "effort": "high",
                    "project_type": "backend-api", "task_type": "feature", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 180.0, "tokens": 50000, "cost_usd": 3.50,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid_exp, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                ))

            # Case 2: Failed-cycle waste MUST be priced into effective cost per accepted task:
            # Model A: $0.50/cycle, 4/5 accepted -> $2.50 / 4 = $0.625 effective/accepted (within 10% drop of 80% vs 100%? use 9/10 vs 10/10 -> 10% drop!)
            for i in range(10):
                cid_flaky = f"flaky_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid_flaky}", "cycle_id": cid_flaky, "role": "builder",
                    "engine": "claude", "model": "claude-sonnet-5-6", "effort": "low",
                    "project_type": "backend-api", "task_type": "refactor", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 50.0, "tokens": 15000, "cost_usd": 0.50,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid_flaky, pass1_verdict="not_applicable",
                    pass2_verdict=("pass" if i < 9 else "fail"),
                    acceptance=("accepted" if i < 9 else "failed"),
                ))

                cid_steady = f"steady_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid_steady}", "cycle_id": cid_steady, "role": "builder",
                    "engine": "claude", "model": "claude-sonnet-5-6", "effort": "medium",
                    "project_type": "backend-api", "task_type": "refactor", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 52.0, "tokens": 15500, "cost_usd": 0.52,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid_steady, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                ))

            # Case 3: Cross-model where Codex has no USD and higher raw tokens (40k, 40s) vs Claude (20k, $1.20, 120s)
            # Raw tokens MUST NOT be treated as unit-cost equivalent across different models!
            for i in range(5):
                cid_cx = f"xm_cx_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid_cx}", "cycle_id": cid_cx, "role": "builder",
                    "engine": "codex", "model": "gpt-6.3-astra", "effort": "medium",
                    "project_type": "cli-tool", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 40.0, "tokens": 40000,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid_cx, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                ))

                cid_cl = f"xm_cl_{i}"
                _add({
                    "record_type": "run", "run_id": f"r_{cid_cl}", "cycle_id": cid_cl, "role": "builder",
                    "engine": "claude", "model": "claude-opus-5-6", "effort": "medium",
                    "project_type": "cli-tool", "task_type": "bugfix", "complexity": "medium", "harness": "triad",
                    "rc": 0, "status": "completed", "duration_sec": 120.0, "tokens": 20000, "cost_usd": 1.20,
                })
                _add(eval_report.build_cycle_outcome_record(
                    cycle_id=cid_cl, pass1_verdict="not_applicable", pass2_verdict="pass", acceptance="accepted",
                ))

            rep = eval_report.build_evaluation_report([ledger], min_samples=5, max_quality_drop=0.10)
            by_key = {st["stratum"]["key"]: st for st in rep["strata"]}

            # Verify Case 1: adaptive sonnet@low ($0.45 effective) beats opus@high ($3.50) despite 0.2 escalations
            st1 = by_key["backend-api | feature | medium | triad"]
            self.assertEqual(st1["recommendation"]["recommended_config"]["config_id"], "claude/claude-sonnet-5-6@low")
            self.assertAlmostEqual(
                st1["recommendation"]["recommended_config"]["effective_api_equivalent_cost_usd_per_accepted"],
                0.45,
                places=4,
            )

            # Verify Case 2: steady sonnet@medium ($0.5200/accepted) beats flaky sonnet@low ($5.00/9 = $0.5556/accepted)
            st2 = by_key["backend-api | refactor | medium | triad"]
            self.assertEqual(st2["recommendation"]["recommended_config"]["config_id"], "claude/claude-sonnet-5-6@medium")
            cfgs2 = {c["config_id"]: c for c in st2["configs"]}
            self.assertAlmostEqual(cfgs2["claude/claude-sonnet-5-6@low"]["effective_api_equivalent_cost_usd_per_accepted"], 5.0 / 9.0, places=4)
            self.assertAlmostEqual(cfgs2["claude/claude-sonnet-5-6@medium"]["effective_api_equivalent_cost_usd_per_accepted"], 0.52, places=4)

            # Verify Case 3: cross-model raw tokens skipped from ranking -> faster Codex wins on duration + limitation emitted
            st3 = by_key["cli-tool | bugfix | medium | triad"]
            self.assertTrue(st3["recommendation"]["cross_model_token_comparison_skipped"])
            self.assertEqual(st3["recommendation"]["recommended_config"]["config_id"], "codex/gpt-6.3-astra@medium")
            self.assertTrue(any("unit-cost equivalent" in x for x in st3["recommendation"]["limitations"]))

            # Verify Case 4a: single-pass summarize_ledger tolerates malformed lines & deduplicates run_id
            with ledger.open("a", encoding="utf-8") as fh:
                fh.write("{malformed json line\n")
                fh.write(json.dumps({
                    "record_type": "run", "run_id": "r_exp_0_1", "cycle_id": "exp_0", "role": "builder",
                    "engine": "claude", "model": "claude-opus-5-6", "effort": "high",
                    "rc": 0, "status": "completed", "duration_sec": 180.0, "tokens": 50000, "cost_usd": 3.50,
                }) + "\n")
            s_fast = orchestrator.summarize_ledger(ledger)
            self.assertEqual(s_fast["duplicate_run_ids_skipped"], 1)
            self.assertEqual(s_fast["cycles_linked"], 40)

            # Verify Case 4b: cycle_id inheritance via --state-file and TRIAD_CYCLE_ID env var
            state_path = root / "state.json"
            orchestrator.record_workflow_state(
                state_path,
                {"role": "builder", "engine": "claude", "run_id": "r_st1", "cycle_id": "cyc_state_42", "status": "completed", "rc": 0},
            )
            brief = root / "b.md"
            brief.write_text("Verify pagination diff.\n", encoding="utf-8")
            buf_st = io.StringIO()
            with mock.patch("sys.stdout", buf_st):
                rc_st = orchestrator.main([
                    "reviewer", "--pass", "binary", "--workdir", str(root),
                    "--profile", str(REPO_ROOT / "examples/generic-code-repo/profile.json"),
                    "--prompt", str(brief), "--out-dir", str(root / "o_st"),
                    "--state-file", str(state_path), "--dry-run",
                ])
            self.assertEqual(rc_st, 0)
            self.assertEqual(json.loads(buf_st.getvalue())["cycle_id"], "cyc_state_42")

            # `triad cycle record` inherits cycle_id from TRIAD_CYCLE_ID env when --cycle-id is omitted
            env_ledger = root / "env_ledger.jsonl"
            with mock.patch.dict(os.environ, {"TRIAD_CYCLE_ID": "cyc_env_99"}, clear=False):
                buf_env = io.StringIO()
                with mock.patch("sys.stdout", buf_env):
                    rc_env = orchestrator.main([
                        "cycle", "record", "--ledger", str(env_ledger),
                        "--pass2-verdict", "pass", "--acceptance", "accepted",
                    ])
            self.assertEqual(rc_env, 0)
            self.assertEqual(json.loads(buf_env.getvalue())["cycle_id"], "cyc_env_99")


class TestCodexWslAndParallelBuilders(unittest.TestCase):
    def _capture_main(self, argv: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = orchestrator.main(argv)
        return rc, json.loads(buf.getvalue())

    def test_build_codex_builder_command_wsl_bridge(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            cmd = orchestrator.build_codex_builder_command(
                model="test-model", effort="low", workdir="D:\\repo", out_md="C:\\out\\b.md",
                is_windows=True, wsl_distro="Debian", wsl_cwd="/mnt/d/repo",
                skip_git_repo_check=True, run_id="run-123",
            )
        self.assertEqual(cmd[:6], ["wsl", "-d", "Debian", "--cd", "/mnt/d/repo", "-e"])
        self.assertIn("-lc", cmd)
        wrapped = " ".join(cmd)
        self.assertIn("TRIAD_RUN_ID=run-123", wrapped)
        self.assertIn("/mnt/d/repo", wrapped)
        self.assertIn("/mnt/c/out/b.md", wrapped)
        self.assertIn("--skip-git-repo-check", wrapped)
        self.assertIn("codex", wrapped)
        self.assertNotIn("codex.exe", wrapped)
        self.assertNotIn('windows.sandbox="unelevated"', wrapped)

    def test_build_codex_reviewer_command_wsl_translates_images(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            cmd = orchestrator.build_codex_command(
                model="test-model", effort="low", workdir="D:\\repo", out_md="C:\\out\\r.md",
                pass_kind="visual", images=["D:\\shots\\one.png", "C:\\shots\\two.png"],
                is_windows=True, wsl_distro="Debian", wsl_cwd="/mnt/d/repo",
            )
        wrapped = " ".join(cmd)
        self.assertIn("/mnt/d/shots/one.png", wrapped)
        self.assertIn("/mnt/c/shots/two.png", wrapped)
        self.assertIn("-s read-only", wrapped)
        self.assertNotIn("windows.sandbox=\"unelevated\"", wrapped)

    def test_builder_cli_codex_wsl_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "brief.md"
            prompt.write_text("Make a small change.", encoding="utf-8")
            rc, plan = self._capture_main([
                "builder", "--engine", "codex", "--codex-wsl-distro", "Debian",
                "--codex-skip-git-repo-check", "--prompt", str(prompt), "--workdir", str(root),
                "--out-dir", str(root / "out"), "--dry-run",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(plan["wsl_distro"], "Debian")
        self.assertIn("wsl", " ".join(plan["command"]).lower())

    def test_builder_cli_codex_native_without_wsl_does_not_invoke_wsl(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"HOME": td, "USERPROFILE": td}, clear=True):
            root = pathlib.Path(td)
            prompt = root / "brief.md"
            prompt.write_text("Make a small change.", encoding="utf-8")
            rc, plan = self._capture_main([
                "builder", "--engine", "codex", "--prompt", str(prompt), "--workdir", str(root),
                "--out-dir", str(root / "out"), "--dry-run",
            ])
        self.assertEqual(rc, 0)
        self.assertNotIn("wsl_distro", plan)
        self.assertNotEqual(plan["command"][0], "wsl")
        self.assertNotIn("None", plan["command"])

    def test_codex_wsl_resolves_relative_paths_before_translation(self) -> None:
        builder = orchestrator.build_codex_builder_command(
            model="test-model", effort="low", workdir="sub/dir", out_md="rel/out.md",
            wsl_distro="Debian", is_windows=True,
        )
        reviewer = orchestrator.build_codex_command(
            model="test-model", effort="low", workdir="sub/dir", out_md="rel/r.md",
            pass_kind="visual", images=["rel/img.png"], wsl_distro="Debian", is_windows=True,
        )
        for command, expected_flags in ((builder, ("-C", "-o")), (reviewer, ("-C", "-o", "-i"))):
            wrapped = " ".join(command)
            for flag in expected_flags:
                match = __import__("re").search(rf"(?:^| ){flag} ([^ ]+)", wrapped)
                self.assertIsNotNone(match, wrapped)
                value = match.group(1)  # type: ignore[union-attr]
                self.assertTrue(value.startswith("/"), value)
                self.assertNotIn("\\", value)
            self.assertNotIn("\\", command[command.index("--cd") + 1])
            self.assertTrue(command[command.index("--cd") + 1].startswith("/"))

    def test_codex_wsl_ignores_windows_triad_codex_exe_env(self) -> None:
        with mock.patch.dict(os.environ, {"TRIAD_CODEX_EXE": r"C:\tools\codex.exe"}):
            command = orchestrator.build_codex_builder_command(
                model="test-model", effort="low", workdir="/repo", out_md="/out.md",
                wsl_distro="Debian", is_windows=True,
            )
        self.assertIn("codex", command)
        self.assertNotIn("codex.exe", command)

    def test_cleanup_wsl_run_processes_rejects_unsafe_run_id_and_parses_killed(self) -> None:
        unsafe = orchestrator.cleanup_wsl_run_processes("Debian", "x; touch nope")
        self.assertFalse(unsafe["ok"])
        with mock.patch.object(orchestrator.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="KILLED:1234\n", stderr="")):
            result = orchestrator.cleanup_wsl_run_processes("Debian", "run-123")
        self.assertTrue(result["ok"])
        self.assertIn(1234, result.get("killed", []))

    def test_run_cli_subprocess_timeout_triggers_wsl_cleanup(self) -> None:
        with mock.patch.object(orchestrator.subprocess, "run", side_effect=subprocess.TimeoutExpired("codex", 1)), \
             mock.patch.object(orchestrator, "cleanup_wsl_run_processes", return_value={"ok": True}) as cleanup:
            orchestrator._run_cli_subprocess(
                ["codex"], input_bytes=b"", cwd=".", timeout_sec=1, wsl_distro="Debian", wsl_run_id="run-123",
            )
        cleanup.assert_called_once_with("Debian", "run-123")

    def test_validate_parallel_shards_disjoint_and_overlap_and_protected(self) -> None:
        validate = orchestrator.validate_parallel_shards
        good = [{"name": "a", "prompt": "p.md", "owned_files": ["src/a.py"]}, {"name": "b", "prompt": "p.md", "owned_files": ["docs/b.md"]}]
        self.assertEqual(len(validate(good)), 2)
        invalid = [
            [{"name": "a", "prompt": "p.md", "owned_files": ["same"]}, {"name": "b", "prompt": "p.md", "owned_files": ["same"]}],
            [{"name": "a", "prompt": "p.md", "owned_files": ["src/"]}, {"name": "b", "prompt": "p.md", "owned_files": ["src/a.py"]}],
            [{"name": "a", "prompt": "p.md", "owned_files": ["src/*.py"]}, {"name": "b", "prompt": "p.md", "owned_files": ["src/foo.py"]}],
            [{"name": "a", "prompt": "p.md", "owned_files": ["../x"]}],
        ]
        for shards in invalid:
            with self.subTest(shards=shards), self.assertRaises(ValueError):
                validate(shards)
        with self.assertRaises(ValueError):
            validate([{"name": "a", "prompt": "p.md", "owned_files": ["config/secret.json"]}], protected_paths=["config/"])
        with self.subTest(reason="missing prompt"), self.assertRaises(ValueError):
            validate([{"name": "a", "owned_files": ["src/a.py"]}])

    def test_audit_parallel_mutations(self) -> None:
        audit = orchestrator.audit_parallel_mutations
        self.assertEqual(audit(["src/a.py", "src/b.py"], ["src/*.py"]), [])
        self.assertEqual(audit(["z.txt", "a.txt", "src/a.py"], ["src/**"]), ["a.txt", "z.txt"])

    def test_overlap_scope_audit_and_worker_name_edge_cases(self) -> None:
        overlap = orchestrator.patterns_overlap
        for left, right in [
            ("a/*.py", "**/x.py"), ("src/*/x.py", "src/a/"), ("src//a.py", "src/a.py"),
            ("src/./a.py", "src/a.py"), ("Src/a.py", "src/a.py"), ("lib", "lib/a b.py"),
        ]:
            with self.subTest(left=left, right=right):
                self.assertTrue(overlap(left, right))
        for left, right in (("src/*.py", "src/*.md"), ("src/a.py", "src/b.py")):
            with self.subTest(left=left, right=right):
                self.assertFalse(overlap(left, right))

        for pattern in (".", "C:foo", "../x", "/abs"):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                orchestrator.normalize_owned_pattern(pattern)
        audit = orchestrator.audit_parallel_mutations
        self.assertEqual(audit(["src/deep/x.py"], ["src/*.py"]), ["src/deep/x.py"])
        self.assertEqual(audit(["lib/a b.py"], ["lib"]), [])

        validate = orchestrator.validate_parallel_shards
        for name in (".", "..", ".hidden", "a."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate([{"name": name, "prompt": "p", "owned_files": ["src/a.py"]}])
        with self.assertRaises(ValueError):
            validate([
                {"name": "A", "prompt": "p", "owned_files": ["src/a.py"]},
                {"name": "a", "prompt": "p", "owned_files": ["src/b.py"]},
            ])
        accepted = validate([{"name": "file-prompt", "prompt_file": "prompt.md", "owned_files": ["src/a.py"]}])
        self.assertEqual(accepted[0]["prompt_file"], "prompt.md")

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"workers": [
                {"name": "one", "prompt": "p", "owned_files": ["src/a.py"]},
            ]}), encoding="utf-8")
            rc, report = self._capture_main([
                "parallel-builders", "--manifest", str(manifest), "--out-dir", str(root),
                "--workdir", str(root), "--dry-run",
            ])
        self.assertEqual(rc, 2)
        self.assertEqual(report["status"], "invalid_manifest")

    def test_parallel_builders_cli_dry_run_and_invalid_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"workers": [
                {"name": "one", "owned_files": ["src/one.py"], "prompt": "one"},
                {"name": "two", "owned_files": ["src/two.py"], "prompt": "two"},
            ]}), encoding="utf-8")
            rc, plan = self._capture_main(["parallel-builders", "--manifest", str(manifest), "--out-dir", str(root / "out"), "--workdir", str(root), "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertEqual(plan["role"], "parallel-builders")
            self.assertTrue(plan["dry_run"])
            self.assertEqual(len(plan["workers"]), 2)
            self.assertEqual(plan["owned_files_union"], ["src/one.py", "src/two.py"])
            manifest.write_text(json.dumps({"workers": [
                {"name": "one", "owned_files": ["src/"]}, {"name": "two", "owned_files": ["src/two.py"]},
            ]}), encoding="utf-8")
            rc, report = self._capture_main(["parallel-builders", "--manifest", str(manifest), "--out-dir", str(root / "out"), "--workdir", str(root), "--dry-run"])
        self.assertEqual(rc, 2)
        self.assertEqual(report["status"], "invalid_manifest")

    def test_parallel_builders_long_inline_prompt_over_255_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"workers": [
                {"name": "long-prompt", "owned_files": ["src/long.py"], "prompt": "x" * 600},
            ]}), encoding="utf-8")
            rc, plan = self._capture_main([
                "parallel-builders", "--manifest", str(manifest), "--out-dir", str(root / "out"),
                "--workdir", str(root), "--dry-run",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(plan["role"], "parallel-builders")
        self.assertEqual(len(plan["workers"]), 1)
        self.assertEqual(plan["workers"][0]["role"], "builder")
        self.assertNotIn("error_kind", plan["workers"][0])

    def test_parallel_builders_live_in_scope_and_scope_violation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            manifest = root / "manifest.json"
            out = root / "out"
            ledger = root / "ledger.jsonl"
            p1 = root / "p1.md"
            p2 = root / "p2.md"
            p1.write_text("update docs", encoding="utf-8")
            p2.write_text("update docs", encoding="utf-8")
            manifest.write_text(json.dumps({"workers": [
                {"name": "one", "engine": "codex", "owned_files": ["one.txt"], "prompt": str(p1)},
                {"name": "two", "engine": "codex", "owned_files": ["two.txt"], "prompt": str(p2)},
            ]}), encoding="utf-8")
            def edit_owned(cmd, **kwargs):
                out_path = pathlib.Path(cmd[cmd.index("-o") + 1])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text("done\n", encoding="utf-8")
                (root / ("one.txt" if "one" in str(cmd) else "two.txt")).write_text("ok", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n120\n", stderr=b"")
            with mock.patch.object(orchestrator.subprocess, "run", side_effect=edit_owned):
                rc, report = self._capture_main(["parallel-builders", "--manifest", str(manifest), "--out-dir", str(out), "--workdir", str(root), "--ledger", str(ledger)])
            self.assertEqual(rc, 0)
            self.assertEqual(report["status"], "completed")
            self.assertEqual(len(ledger.read_text(encoding="utf-8").splitlines()), 2)
            (root / "one.txt").unlink(missing_ok=True)
            (root / "two.txt").unlink(missing_ok=True)
            def edit_unowned(cmd, **kwargs):
                out_path = pathlib.Path(cmd[cmd.index("-o") + 1])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text("done\n", encoding="utf-8")
                (root / "unowned.txt").write_text("bad", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n120\n", stderr=b"")
            with mock.patch.object(orchestrator.subprocess, "run", side_effect=edit_unowned):
                rc, report = self._capture_main(["parallel-builders", "--manifest", str(manifest), "--out-dir", str(out), "--workdir", str(root)])
        self.assertEqual(rc, 4)
        self.assertEqual(report["status"], "scope_violation")
        self.assertIn("unowned.txt", report["out_of_scope_files"])

    def test_parallel_builders_worker_exception_still_emits_json_and_scope_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"workers": [
                {"name": "one", "engine": "codex", "owned_files": ["one.txt"], "prompt": "one"},
                {"name": "two", "engine": "codex", "owned_files": ["two.txt"], "prompt": "two"},
            ]}), encoding="utf-8")

            def mixed_result(cmd, **kwargs):
                if "one" in str(cmd):
                    out_path = pathlib.Path(cmd[cmd.index("-o") + 1])
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text("done\n", encoding="utf-8")
                    (root / "one.txt").write_text("owned\n", encoding="utf-8")
                    return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")
                raise OSError("boom")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=mixed_result):
                rc, report = self._capture_main([
                    "parallel-builders", "--manifest", str(manifest), "--out-dir", str(root / "out"),
                    "--workdir", str(root),
                ])
        self.assertEqual(rc, 1)
        self.assertEqual(report["status"], "partial_failure")
        self.assertEqual(len(report["workers"]), 2)
        self.assertEqual(sorted(worker["rc"] for worker in report["workers"]), [0, 1])

    def test_check_wsl_toolchain_and_doctor_wsl_strict(self) -> None:
        complete = install_global.check_wsl_toolchain("Debian", runner=lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="\n".join([f"TOOL:{t}:/usr/bin/{t}" for t in install_global.WSL_RECOMMENDED_TOOLS] + ["PERLIO:OK"]) + "\n", stderr=""))
        self.assertTrue(complete["ok"])
        missing = install_global.check_wsl_toolchain("Debian", runner=lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="\n".join([f"TOOL:{t}:MISSING" if t == "rg" else f"TOOL:{t}:/usr/bin/{t}" for t in install_global.WSL_RECOMMENDED_TOOLS] + ["PERLIO:MISSING"]) + "\n", stderr=""))
        self.assertFalse(missing["ok"])
        self.assertIn("rg", missing["missing"])
        self.assertTrue(any("PerlIO" in str(item) for item in missing["missing"]))
        self.assertIn("ripgrep", missing["install_hint"])
        self.assertIn("perl", missing["install_hint"])
        with mock.patch.object(install_global, "doctor_report", return_value={"triad_root_exists": True, "default_profile_exists": True, "skills": {}, "wsl": {"ok": True}}):
            self.assertEqual(orchestrator.main(["doctor", "--wsl", "Debian", "--strict"]), 0)
        with mock.patch.object(install_global, "doctor_report", return_value={"triad_root_exists": True, "default_profile_exists": True, "skills": {}, "wsl": {"ok": False}}):
            self.assertEqual(orchestrator.main(["doctor", "--wsl", "Debian", "--strict"]), 1)

    def test_check_wsl_toolchain_unavailable_distro_returns_empty_missing(self) -> None:
        unavailable = install_global.check_wsl_toolchain(
            "MissingDistro",
            runner=lambda *a, **k: subprocess.CompletedProcess(
                a, 1, stdout="", stderr="There is no distribution with the supplied name.",
            ),
        )
        self.assertFalse(unavailable["available"])
        self.assertFalse(unavailable["ok"])
        self.assertEqual(unavailable["missing"], [])
        self.assertIsNone(unavailable["install_hint"])
        launch_error = install_global.check_wsl_toolchain(
            "MissingDistro", runner=lambda *a, **k: (_ for _ in ()).throw(OSError("wsl missing")),
        )
        self.assertFalse(launch_error["available"])
        self.assertFalse(launch_error["ok"])
        self.assertEqual(launch_error["missing"], [])
        self.assertIsNone(launch_error["install_hint"])

    def test_pr19_review_fixes_wsl_opt_out_agy_run_id_globs_telemetry_and_cache_ignore(self) -> None:
        # 1. Glob fixes: char-class overlap & bare '**'
        self.assertTrue(orchestrator.patterns_overlap("file_[12].py", "file_[23].py"))
        self.assertFalse(orchestrator.patterns_overlap("file_[12].py", "file_[12].ts"))
        self.assertTrue(orchestrator._owned_pattern_matches_file("**", "src/a.py"))
        self.assertTrue(orchestrator._owned_pattern_matches_file("**", "root.txt"))

        # 2. agy WSL command builders propagate run_id into TRIAD_RUN_ID for timeout cleanup
        agy_b_cmd = orchestrator.build_agy_command(
            model="gemini-3-pro", effort="medium", wsl_distro="Debian", wsl_cwd="/mnt/d/repo", run_id="agy-b-1",
        )
        self.assertIn("TRIAD_RUN_ID=agy-b-1", " ".join(agy_b_cmd))
        agy_r_cmd = orchestrator.build_agy_reviewer_command(
            model="gemini-3-pro", effort="medium", pass_kind="binary", settings_path="/mnt/d/ro.json",
            wsl_distro="Debian", wsl_cwd="/mnt/d/repo", run_id="agy-r-2",
        )
        self.assertIn("TRIAD_RUN_ID=agy-r-2", " ".join(agy_r_cmd))

        # 3. cleanup_wsl_run_processes guards sleep with [ -n "$pids" ]
        captured_cleanup_cmd: list[list[str]] = []
        def _fake_cleanup(cmd, **kwargs):
            captured_cleanup_cmd.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")
        with mock.patch.object(orchestrator.subprocess, "run", side_effect=_fake_cleanup):
            orchestrator.cleanup_wsl_run_processes("Debian", "run-clean-1")
        self.assertIn('[ -n "$pids" ] && sleep', captured_cleanup_cmd[0][-1])

        # 4. doctor_report treats whitespace/empty --wsl "" as unset
        rep_empty_wsl = install_global.doctor_report(workdir=REPO_ROOT, wsl_distro="   ")
        self.assertNotIn("wsl", rep_empty_wsl)

        # 5. Profile codex_wsl_distro=false & CLI --codex-wsl-distro "" opt out of global TRIAD_CODEX_WSL_DISTRO
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            brief = root / "brief.md"
            brief.write_text("Fix local widget.\n", encoding="utf-8")
            mcp_json = root / "mcp.json"
            mcp_json.write_text(json.dumps({
                "mcpServers": {
                    "Demo": {"command": "python3", "args": ["-m", "demo"], "cwd": r"C:\DemoRepo\sub"}
                }
            }), encoding="utf-8")
            mcp_wsl_flags = orchestrator.build_codex_mcp_overrides(
                mcp_config=str(mcp_json), allowed_tools=["mcp__Demo__ping"], wsl_translate=True,
            )
            self.assertIn('mcp_servers.Demo.cwd="/mnt/c/DemoRepo/sub"', mcp_wsl_flags)

            opt_out_prof = root / "opt_out.json"
            opt_out_prof.write_text(json.dumps({
                "name": "native-win-mcp",
                "builder": {"engine": "codex", "default_model": "gpt-6.3-astra", "codex_wsl_distro": False},
            }), encoding="utf-8")
            with mock.patch.dict(os.environ, {"TRIAD_CODEX_WSL_DISTRO": "Debian"}, clear=False):
                rc1, plan1 = self._capture_main([
                    "builder", "--profile", str(opt_out_prof), "--workdir", str(root),
                    "--prompt", str(brief), "--out-dir", str(root / "o1"), "--dry-run",
                ])
                self.assertEqual(rc1, 0)
                self.assertNotIn("wsl_distro", plan1)
                self.assertNotEqual(plan1["command"][0], "wsl")

                # Explicit CLI --codex-wsl-distro "" also forces native Windows even with env var
                rc2, plan2 = self._capture_main([
                    "builder", "--engine", "codex", "--codex-wsl-distro", "",
                    "--profile", str(REPO_ROOT / "examples/generic-code-repo/profile.json"),
                    "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "o2"), "--dry-run",
                ])
                self.assertEqual(rc2, 0)
                self.assertNotIn("wsl_distro", plan2)
                self.assertNotEqual(plan2["command"][0], "wsl")

            # 6. parallel-builders forwards PR #18 cycle telemetry flags to all workers
            manifest = root / "par.json"
            manifest.write_text(json.dumps({"workers": [
                {"name": "w1", "engine": "codex", "owned_files": ["a.py"], "prompt": "edit a"},
                {"name": "w2", "engine": "codex", "owned_files": ["b.py"], "prompt": "edit b"},
            ]}), encoding="utf-8")
            rc_p, plan_p = self._capture_main([
                "parallel-builders", "--manifest", str(manifest), "--out-dir", str(root / "pout"),
                "--workdir", str(root), "--cycle-id", "cyc_par_7", "--task-type", "feature",
                "--complexity", "medium", "--dry-run",
            ])
            self.assertEqual(rc_p, 0)
            self.assertEqual(plan_p["cycle_id"], "cyc_par_7")
            for w in plan_p["workers"]:
                self.assertEqual(w["cycle_id"], "cyc_par_7")
                self.assertEqual(w["task_type"], "feature")
                self.assertEqual(w["complexity"], "medium")

            # 7. Real Git repo: ignored cache dirs (__pycache__, node_modules) do NOT false-positive,
            # while non-cache ignored secret files (.env) ARE still caught as scope_violation!
            git_repo = root / "git_par"
            git_repo.mkdir()
            subprocess.run(["git", "init"], cwd=git_repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=git_repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=git_repo, check=True, capture_output=True)
            (git_repo / ".gitignore").write_text("__pycache__/\nnode_modules/\n.env\n", encoding="utf-8")
            (git_repo / "owned.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=git_repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=git_repo, check=True, capture_output=True)

            g_manifest = root / "g_manifest.json"
            g_manifest.write_text(json.dumps({"workers": [
                {"name": "w1", "engine": "codex", "owned_files": ["owned.py"], "prompt": "update owned.py"},
            ]}), encoding="utf-8")

            def _edit_owned_plus_cache(cmd, **kwargs):
                out_path = pathlib.Path(cmd[cmd.index("-o") + 1])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text("done\n", encoding="utf-8")
                (git_repo / "owned.py").write_text("x = 2\n", encoding="utf-8")
                (git_repo / "__pycache__").mkdir(exist_ok=True)
                (git_repo / "__pycache__" / "owned.cpython-314.pyc").write_bytes(b"\x00\x01")
                (git_repo / "node_modules" / "pkg").mkdir(parents=True, exist_ok=True)
                (git_repo / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n100\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_edit_owned_plus_cache):
                rc_ok, rep_ok = self._capture_main([
                    "parallel-builders", "--manifest", str(g_manifest),
                    "--out-dir", str(root / "g_out_ok"), "--workdir", str(git_repo),
                ])
            self.assertEqual(rc_ok, 0)
            self.assertEqual(rep_ok["status"], "completed")
            self.assertEqual(rep_ok["out_of_scope_files"], [])
            self.assertEqual(rep_ok["scope_audit_mode"], "shared_workdir_union")

            def _edit_owned_plus_env(cmd, **kwargs):
                out_path = pathlib.Path(cmd[cmd.index("-o") + 1])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text("done\n", encoding="utf-8")
                (git_repo / "owned.py").write_text("x = 3\n", encoding="utf-8")
                (git_repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n100\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_edit_owned_plus_env):
                rc_env_bad, rep_env_bad = self._capture_main([
                    "parallel-builders", "--manifest", str(g_manifest),
                    "--out-dir", str(root / "g_out_bad"), "--workdir", str(git_repo),
                ])
            self.assertEqual(rc_env_bad, 4)
            self.assertEqual(rep_env_bad["status"], "scope_violation")
            self.assertIn(".env", rep_env_bad["out_of_scope_files"])


class TestInvestigatorRole(unittest.TestCase):
    def _capture_main(self, argv: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = orchestrator.main(argv)
        return rc, json.loads(buf.getvalue())

    def test_dry_run_all_engines_readonly_and_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            brief = root / "investigate.md"
            brief.write_text("Trace the root cause across multiple modules and logs.\n", encoding="utf-8")
            profile = REPO_ROOT / "templates/project-profile.example.json"

            # Claude default + --no-shell
            rc_c, plan_c = self._capture_main([
                "investigator", "--engine", "claude", "--profile", str(profile),
                "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "c"),
                "--no-shell", "--dry-run",
            ])
            self.assertEqual(rc_c, 0)
            self.assertEqual(plan_c["role"], "investigator")
            self.assertTrue(plan_c["dry_run"])
            self.assertIn("--safe-mode", plan_c["command"])
            self.assertIn("plan", plan_c["command"])
            self.assertIn("--disallowedTools", plan_c["command"])
            dis_idx = plan_c["command"].index("--disallowedTools")
            self.assertIn("Bash", plan_c["command"][dis_idx + 1])

            # Codex native read-only
            rc_x, plan_x = self._capture_main([
                "investigator", "--engine", "codex", "--profile", str(profile),
                "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "x"),
                "--codex-wsl-distro", "", "--dry-run",
            ])
            self.assertEqual(rc_x, 0)
            self.assertEqual(plan_x["role"], "investigator")
            self.assertIn("-s", plan_x["command"])
            self.assertEqual(plan_x["command"][plan_x["command"].index("-s") + 1], "read-only")

            # Codex WSL wrapping
            with mock.patch.dict(os.environ, {}, clear=True):
                rc_xw, plan_xw = self._capture_main([
                    "investigator", "--engine", "codex", "--profile", str(profile),
                    "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "xw"),
                    "--codex-wsl-distro", "Debian", "--dry-run",
                ])
            self.assertEqual(rc_xw, 0)
            self.assertEqual(plan_xw["wsl_distro"], "Debian")
            self.assertEqual(plan_xw["command"][:3], ["wsl", "-d", "Debian"])

            # AGY native + --no-shell denies command(*) in CLI dry-run output
            rc_a, plan_a = self._capture_main([
                "investigator", "--engine", "agy", "--profile", str(profile),
                "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "a"),
                "--agy-wsl-distro", "", "--no-shell", "--dry-run",
            ])
            self.assertEqual(rc_a, 0)
            self.assertIn("--mode", plan_a["command"])
            self.assertEqual(plan_a["command"][plan_a["command"].index("--mode") + 1], "plan")
            self.assertIn("--sandbox", plan_a["command"])
            self.assertIn("command(*)", plan_a["readonly_settings"]["permissions"]["deny"])

            # AGY WSL wrapping
            with mock.patch.dict(os.environ, {}, clear=True):
                rc_aw, plan_aw = self._capture_main([
                    "investigator", "--engine", "agy", "--profile", str(profile),
                    "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "aw"),
                    "--agy-wsl-distro", "Debian", "--dry-run",
                ])
            self.assertEqual(rc_aw, 0)
            self.assertEqual(plan_aw["wsl_distro"], "Debian")
            self.assertEqual(plan_aw["command"][:3], ["wsl", "-d", "Debian"])

            # OMP default: read,grep,glob (no bash)
            rc_o, plan_o = self._capture_main([
                "investigator", "--engine", "omp", "--profile", str(profile),
                "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "o"),
                "--dry-run",
            ])
            self.assertEqual(rc_o, 0)
            tools_idx = plan_o["command"].index("--tools")
            self.assertEqual(plan_o["command"][tools_idx + 1], "read,grep,glob")

            # OMP opt-in --omp-allow-investigator-bash
            rc_ob, plan_ob = self._capture_main([
                "investigator", "--engine", "omp", "--profile", str(profile),
                "--workdir", str(root), "--prompt", str(brief), "--out-dir", str(root / "ob"),
                "--omp-allow-investigator-bash", "--dry-run",
            ])
            self.assertEqual(rc_ob, 0)
            tools_idx_b = plan_ob["command"].index("--tools")
            self.assertIn("bash", plan_ob["command"][tools_idx_b + 1].split(","))

    def test_legacy_profile_without_investigator_backward_compatible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            legacy_prof = root / "legacy.profile.json"
            legacy_prof.write_text(json.dumps({
                "name": "legacy-repo",
                "builder": {"engine": "claude", "default_model": "claude-sonnet-4-6"},
                "reviewer": {
                    "engine": "codex",
                    "default_model": "custom-rev-model",
                    "codex_wsl_distro": "Debian",
                },
            }), encoding="utf-8")
            brief = root / "q.md"
            brief.write_text("Quick lookup of config path.\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                rc, plan = self._capture_main([
                    "investigator", "--profile", str(legacy_prof),
                    "--workdir", str(root), "--prompt", str(brief),
                    "--out-dir", str(root / "out"), "--dry-run",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(plan["role"], "investigator")
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["engine"], "codex")
            self.assertEqual(plan["model"], "custom-rev-model")
            self.assertEqual(plan["wsl_distro"], "Debian")

    def test_fallback_model_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prof = root / "fb.profile.json"
            prof.write_text(json.dumps({
                "name": "fb-repo",
                "investigator": {
                    "engine": "claude",
                    "default_model": "B",
                    "models": {"claude": "B"},
                    "fallback": {"engine": "claude", "default_model": "FB"},
                },
            }), encoding="utf-8")
            brief = root / "q.md"
            brief.write_text("Trace module initialization.\n", encoding="utf-8")
            rc, plan = self._capture_main([
                "investigator", "--profile", str(prof),
                "--workdir", str(root), "--prompt", str(brief),
                "--out-dir", str(root / "out"), "--use-fallback", "--dry-run",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(plan["engine"], "claude")
            self.assertEqual(plan["model"], "FB")

    def test_classify_effort_investigator(self) -> None:
        d_low = orchestrator.classify_effort(
            "Quick lookup: check where DEFAULT_TIMEOUT is defined.",
            role="investigator",
        )
        self.assertEqual(d_low.effort, "low")

        d_med = orchestrator.classify_effort(
            "Multi-file triage across API routes, cache layer, and worker queue logs.",
            role="investigator",
        )
        self.assertEqual(d_med.effort, "medium")

        d_high = orchestrator.classify_effort(
            "Deep root-cause investigation of intermittent deadlock and binary corruption across entire pipeline.",
            role="investigator",
        )
        self.assertEqual(d_high.effort, "high")

        d_esc = orchestrator.classify_effort(
            "Quick lookup: check where DEFAULT_TIMEOUT is defined.",
            role="investigator",
            escalated_from="low",
        )
        self.assertEqual(d_esc.effort, "medium")

    def test_workspace_mutation_guard_fails_with_rc_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            brief = repo / "inv.md"
            brief.write_text("Investigate app.py.\n", encoding="utf-8")
            out_dir = pathlib.Path(td) / "out"

            def _mutating_run(cmd, **kwargs):
                if isinstance(cmd, list) and "-o" in cmd:
                    out_path = pathlib.Path(cmd[cmd.index("-o") + 1])
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text("report\n", encoding="utf-8")
                (repo / "rogue_mutation.txt").write_text("should be caught\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n120\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_mutating_run):
                rc, res = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--workdir", str(repo), "--prompt", str(brief),
                    "--out-dir", str(out_dir), "--no-lock",
                ])
            self.assertEqual(rc, 2)
            self.assertTrue(res["is_error"])
            self.assertEqual(res["error_kind"], "investigator_workspace_mutation")
            self.assertIn("rogue_mutation.txt", res.get("mutated_files", []))

    def test_ledger_isolation_and_eval_report_tracking(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            orchestrator.append_ledger(lp, {
                "run_id": "bld_1",
                "record_type": "run",
                "role": "builder",
                "cycle_id": "cyc_1",
                "engine": "claude",
                "model": "claude-sonnet-4-6",
                "effort": "low",
                "complexity": "low",
                "tokens": 10000,
                "duration_sec": 30.0,
                "status": "completed",
                "rc": 0,
            })
            orchestrator.append_ledger(lp, {
                "run_id": "inv_1",
                "record_type": "investigator_run",
                "role": "investigator",
                "non_blocking": True,
                "cycle_id": "cyc_1",
                "engine": "codex",
                "model": "gpt-6.3-astra",
                "effort": "high",
                "escalated_from": "low",
                "using_fallback": True,
                "complexity": "high",
                "tokens": 4500,
                "duration_sec": 12.0,
                "status": "completed",
                "rc": 0,
            })
            orchestrator.append_ledger(lp, {
                "run_id": "rev_1",
                "record_type": "run",
                "role": "reviewer-binary",
                "cycle_id": "cyc_1",
                "engine": "codex",
                "model": "gpt-6.3-astra",
                "effort": "medium",
                "tokens": 9000,
                "duration_sec": 20.0,
                "status": "completed",
                "rc": 0,
            })
            eval_report.append_cycle_outcome(
                lp,
                eval_report.build_cycle_outcome_record(
                    cycle_id="cyc_1",
                    acceptance="accepted",
                    pass1_verdict="not_applicable",
                    pass2_verdict="pass",
                ),
            )

            budget = orchestrator.inspect_reviewer_ledger_budget(lp, role_key="reviewer-binary", cycle_id="cyc_1")
            self.assertEqual(budget["role_passes"], 1)
            self.assertEqual(budget["reviewer_tokens"], 9000)

            summary = eval_report.summarize_ledger_fast(lp)
            self.assertIn("investigator", summary.get("by_role", {}))
            self.assertEqual(summary["by_role"]["investigator"]["runs"], 1)
            self.assertEqual(summary["by_role"]["builder"]["runs"], 1)

            loaded = eval_report.load_ledger_records([lp])
            agg = eval_report.aggregate_cycles(loaded)
            cyc = next(c for c in agg["cycles"] if c["cycle_id"] == "cyc_1")
            self.assertTrue(cyc["first_pass_succeeded"])
            self.assertEqual(cyc["escalations"], 0)
            self.assertEqual(cyc["fallback_uses"], 0)
            self.assertEqual(cyc["complexity"], "low")
            self.assertEqual(cyc["runs"]["investigator"], 1)
            self.assertEqual(
                cyc["runs"]["builder"]
                + cyc["runs"]["pass1_visual"]
                + cyc["runs"]["pass2_binary"]
                + cyc["runs"]["investigator"],
                cyc["runs"]["total"],
            )
            self.assertEqual(cyc["tokens"]["investigator"], 4500)
            self.assertEqual(
                cyc["tokens"]["builder"]
                + cyc["tokens"]["reviewer"]
                + cyc["tokens"]["investigator"],
                cyc["tokens"]["total"],
            )
            self.assertAlmostEqual(
                cyc["duration_sec"]["builder"]
                + cyc["duration_sec"]["reviewer"]
                + cyc["duration_sec"]["investigator"],
                cyc["duration_sec"]["total"],
                places=2,
            )

            report = eval_report.build_evaluation_report([lp])
            md = eval_report.render_markdown_report(report)
            self.assertIn("investigator", md.lower())

    def test_invalid_out_dir_equal_or_parent_of_workdir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            parent = pathlib.Path(td)
            workdir = parent / "repo"
            workdir.mkdir()
            brief = workdir / "inv.md"
            brief.write_text("Investigate repo.\n", encoding="utf-8")

            for bad_out in (workdir, parent):
                rc, res = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--workdir", str(workdir), "--prompt", str(brief),
                    "--out-dir", str(bad_out), "--no-lock",
                ])
                self.assertEqual(rc, 2)
                self.assertEqual(res.get("error_kind"), "invalid_out_dir")

    def test_workflow_state_blocker_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            brief = repo / "inv.md"
            brief.write_text("Inspect app.py.\n", encoding="utf-8")
            out_dir = pathlib.Path(td) / "out"
            state_file = pathlib.Path(td) / "workflow_state.json"

            # 1) Existing blocker MUST be preserved on successful investigator run
            state_file.write_text(json.dumps({
                "blocked": {"error_kind": "quota_exceeded", "status": "blocked_quota"},
                "last_run": {"role": "builder", "run_id": "bld_prev", "status": "blocked_quota"},
                "stages": {"builder": {"run_id": "bld_prev", "status": "blocked_quota"}},
            }), encoding="utf-8")

            def _ok_run(cmd, **kwargs):
                if isinstance(cmd, list):
                    flag = "-o" if "-o" in cmd else ("--output-last-message" if "--output-last-message" in cmd else None)
                    if flag:
                        out_path = pathlib.Path(cmd[cmd.index(flag) + 1])
                        out_path.parent.mkdir(parents=True, exist_ok=True)
                        out_path.write_text("ok report\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n100\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_ok_run):
                rc1, _ = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--workdir", str(repo), "--prompt", str(brief),
                    "--out-dir", str(out_dir), "--state-file", str(state_file), "--no-lock",
                ])
            self.assertEqual(rc1, 0)
            after1 = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertTrue(bool(after1.get("blocked")))
            self.assertEqual(after1["blocked"]["error_kind"], "quota_exceeded")
            st1 = orchestrator.inspect_workflow_state(state_file)
            self.assertEqual(st1["recommended_next_action"], "resolve_blocker:quota_exceeded")

            # 2) Clean state MUST NOT be marked blocked on failing/mutating investigator run
            state_file.write_text(json.dumps({
                "blocked": None,
                "last_run": {"role": "builder", "run_id": "bld_ok", "status": "completed"},
                "stages": {"builder": {"run_id": "bld_ok", "status": "completed"}},
            }), encoding="utf-8")

            def _mut_run(cmd, **kwargs):
                if isinstance(cmd, list):
                    flag = "-o" if "-o" in cmd else ("--output-last-message" if "--output-last-message" in cmd else None)
                    if flag:
                        out_path = pathlib.Path(cmd[cmd.index(flag) + 1])
                        out_path.parent.mkdir(parents=True, exist_ok=True)
                        out_path.write_text("mut report\n", encoding="utf-8")
                (repo / "app.py").write_text("print('mutated')\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n100\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_mut_run):
                rc2, res2 = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--workdir", str(repo), "--prompt", str(brief),
                    "--out-dir", str(out_dir), "--state-file", str(state_file), "--no-lock",
                ])
            self.assertEqual(rc2, 2)
            self.assertEqual(res2.get("error_kind"), "investigator_workspace_mutation")
            after2 = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertFalse(bool(after2.get("blocked")))
            st2 = orchestrator.inspect_workflow_state(state_file)
            self.assertEqual(st2["recommended_next_action"], "run_reviewer")

    def test_prompt_collision_guard_and_full_md_archive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            workdir = root / "repo"
            workdir.mkdir()
            out_dir = root / "out"
            out_dir.mkdir()

            colliding_prompt = out_dir / "investigator_full.md"
            original_text = "KEEP THIS PROMPT UNTOUCHED\n"
            colliding_prompt.write_text(original_text, encoding="utf-8")

            rc_col, res_col = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--workdir", str(workdir), "--prompt", str(colliding_prompt),
                "--out-dir", str(out_dir), "--no-lock",
            ])
            self.assertEqual(rc_col, 2)
            self.assertEqual(res_col.get("error_kind"), "prompt_output_collision")
            self.assertEqual(colliding_prompt.read_text(encoding="utf-8"), original_text)

            brief = workdir / "q.md"
            brief.write_text("Check layout.\n", encoding="utf-8")

            def _ok_run(cmd, **kwargs):
                if isinstance(cmd, list):
                    flag = "-o" if "-o" in cmd else ("--output-last-message" if "--output-last-message" in cmd else None)
                    if flag:
                        out_path = pathlib.Path(cmd[cmd.index(flag) + 1])
                        out_path.parent.mkdir(parents=True, exist_ok=True)
                        out_path.write_text("archived findings\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n50\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_ok_run):
                rc_ok, res_ok = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--workdir", str(workdir), "--prompt", str(brief),
                    "--out-dir", str(out_dir), "--run-name", "invprobe", "--no-lock",
                ])
            self.assertEqual(rc_ok, 0)
            full_md = out_dir / "invprobe_full.md"
            self.assertTrue(full_md.exists())
            run_id = res_ok["run_id"]
            run_archive_dir = out_dir / "runs" / f"invprobe_{run_id}"
            self.assertTrue(run_archive_dir.is_dir())
            self.assertTrue(any(p.name.endswith("_full.md") or p.name == "invprobe_full.md" for p in run_archive_dir.iterdir()))

    def test_relative_out_dir_with_separate_workdir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            repo = base / "repo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
            (repo / "main.py").write_text("pass\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            brief = repo / "q.md"
            brief.write_text("Check main.py.\n", encoding="utf-8")
            captured_cmds: list[list[str]] = []

            def _codex_run(cmd, **kwargs):
                if isinstance(cmd, list):
                    captured_cmds.append(list(cmd))
                    flag = "-o" if "-o" in cmd else ("--output-last-message" if "--output-last-message" in cmd else None)
                    if flag:
                        out_path = pathlib.Path(cmd[cmd.index(flag) + 1])
                        out_path.parent.mkdir(parents=True, exist_ok=True)
                        out_path.write_text("ok codex\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n42\n", stderr=b"")

            def _agy_run(cmd, **kwargs):
                if isinstance(cmd, list):
                    captured_cmds.append(list(cmd))
                out_line = json.dumps({"event": "result", "result": {"status": "SUCCESS", "num_turns": 1, "response": "ok agy", "usage": {"total_tokens": 50}}}).encode("utf-8") + b"\n"
                return subprocess.CompletedProcess(cmd, 0, stdout=out_line, stderr=b"")

            old_cwd = os.getcwd()
            caller_dir = base / "caller"
            caller_dir.mkdir()
            try:
                os.chdir(caller_dir)
                with mock.patch.object(orchestrator.subprocess, "run", side_effect=_codex_run):
                    rc_x, res_x = self._capture_main([
                        "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                        "--workdir", str(repo), "--prompt", str(brief),
                        "--out-dir", "rel_out_x", "--no-lock",
                    ])
                self.assertEqual(rc_x, 0)
                self.assertFalse(res_x.get("is_error"))
                codex_cmd = next(c for c in captured_cmds if "-o" in c or "--output-last-message" in c)
                c_flag = "-o" if "-o" in codex_cmd else "--output-last-message"
                self.assertTrue(pathlib.Path(codex_cmd[codex_cmd.index(c_flag) + 1]).is_absolute())

                captured_cmds.clear()
                with mock.patch.object(orchestrator.subprocess, "run", side_effect=_agy_run):
                    rc_a, res_a = self._capture_main([
                        "investigator", "--engine", "agy", "--agy-wsl-distro", "",
                        "--workdir", str(repo), "--prompt", str(brief),
                        "--out-dir", "rel_out_a", "--no-lock",
                    ])
                self.assertEqual(rc_a, 0)
                self.assertFalse(res_a.get("is_error"))
                agy_cmd = next(c for c in captured_cmds if "--settings" in c)
                self.assertTrue(pathlib.Path(agy_cmd[agy_cmd.index("--settings") + 1]).is_absolute())
            finally:
                os.chdir(old_cwd)

    def test_tracked_and_gitignored_env_mutation_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
            (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            brief = repo / "inv.md"
            brief.write_text("Investigate repo.\n", encoding="utf-8")
            out_dir = pathlib.Path(td) / "out"

            def _mutate_tracked(cmd, **kwargs):
                if isinstance(cmd, list) and "-o" in cmd:
                    p = pathlib.Path(cmd[cmd.index("-o") + 1])
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("report\n", encoding="utf-8")
                (repo / "app.py").write_text("print('tampered')\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n50\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_mutate_tracked):
                rc_t, res_t = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--workdir", str(repo), "--prompt", str(brief),
                    "--out-dir", str(out_dir), "--no-lock",
                ])
            self.assertEqual(rc_t, 2)
            self.assertEqual(res_t.get("error_kind"), "investigator_workspace_mutation")
            self.assertIn("app.py", res_t.get("mutated_files", []))

            # Restore tracked file, then mutate gitignored .env
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")

            def _mutate_env(cmd, **kwargs):
                if isinstance(cmd, list) and "-o" in cmd:
                    p = pathlib.Path(cmd[cmd.index("-o") + 1])
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("report\n", encoding="utf-8")
                (repo / ".env").write_text("SECRET=leaked\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n50\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_mutate_env):
                rc_e, res_e = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--workdir", str(repo), "--prompt", str(brief),
                    "--out-dir", str(out_dir), "--no-lock",
                ])
            self.assertEqual(rc_e, 2)
            self.assertEqual(res_e.get("error_kind"), "investigator_workspace_mutation")
            self.assertIn(".env", res_e.get("mutated_files", []))

    def test_classify_cli_role_investigator(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            brief = pathlib.Path(td) / "q.md"
            brief.write_text("Multi-file triage across API routes and worker queue logs.\n", encoding="utf-8")
            rc, dec = self._capture_main([
                "classify", "--role", "investigator", "--prompt", str(brief),
            ])
            self.assertEqual(rc, 0)
            self.assertIsInstance(dec, dict)
            self.assertEqual(dec["effort"], "medium")
            self.assertTrue(dec.get("reason"))

            short_brief = pathlib.Path(td) / "q_low.md"
            short_brief.write_text("Check README docs typo.\n", encoding="utf-8")
            rc_low, dec_low = self._capture_main([
                "classify", "--role", "investigator", "--prompt", str(short_brief),
            ])
            self.assertEqual(rc_low, 0)
            self.assertIsInstance(dec_low, dict)
            self.assertEqual(dec_low["effort"], "low")
            self.assertTrue(dec_low.get("reason"))

    def test_investigator_directed_guidance_mode_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            repo = root / "repo"
            repo.mkdir()
            out_dir = root / "out"
            brief = repo / "q.md"
            orig_prompt = "Trace why config loading fails.\n"
            brief.write_text(orig_prompt, encoding="utf-8")
            profile = root / "profile.json"
            profile.write_text(json.dumps({
                "name": "inv-directed-test",
                "investigator": {"engine": "codex", "default_model": "gpt-6.3-astra"},
            }), encoding="utf-8")

            # Directed default timeout = 300.0
            rc_dir, plan_dir = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "d"),
                "--guidance-mode", "directed", "--dry-run",
            ])
            self.assertEqual(rc_dir, 0)
            self.assertEqual(plan_dir["guidance_mode"], "directed")
            self.assertEqual(plan_dir["timeout_sec"], 300.0)

            # Autonomous default timeout = 600.0
            rc_auto, plan_auto = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "a"),
                "--guidance-mode", "autonomous", "--dry-run",
            ])
            self.assertEqual(rc_auto, 0)
            self.assertEqual(plan_auto["guidance_mode"], "autonomous")
            self.assertEqual(plan_auto["timeout_sec"], 600.0)

            # Explicit --timeout 180 overrides directed default
            rc_ov, plan_ov = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "o"),
                "--guidance-mode", "directed", "--timeout", "180", "--dry-run",
            ])
            self.assertEqual(rc_ov, 0)
            self.assertEqual(plan_ov["guidance_mode"], "directed")
            self.assertEqual(plan_ov["timeout_sec"], 180.0)

            # Mocked execution prepends directed guard to stdin without modifying prompt file
            captured_inputs: list[str] = []

            def _capture_stdin(cmd, **kwargs):
                inp = kwargs.get("input")
                if isinstance(inp, bytes):
                    inp = inp.decode("utf-8", errors="replace")
                captured_inputs.append(inp or "")
                if isinstance(cmd, list) and "-o" in cmd:
                    p = pathlib.Path(cmd[cmd.index("-o") + 1])
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("report\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"tokens used\n50\n", stderr=b"")

            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_capture_stdin):
                rc_run, res_run = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--profile", str(profile), "--workdir", str(repo),
                    "--prompt", str(brief), "--out-dir", str(out_dir / "run"),
                    "--guidance-mode", "directed", "--no-lock",
                ])
            self.assertEqual(rc_run, 0)
            self.assertEqual(res_run.get("guidance_mode"), "directed")
            self.assertEqual(len(captured_inputs), 1)
            self.assertIn("DIRECTED INVESTIGATION MODE (anti-loop", captured_inputs[0])
            self.assertEqual(brief.read_text(encoding="utf-8"), orig_prompt)

            # Shipped template and default global profile resolve directed -> 300.0s, autonomous -> 600.0s
            from core import install_global

            shipped_profile = REPO_ROOT / "templates/project-profile.example.json"
            global_profile = root / "global_profile.json"
            global_profile.write_text(json.dumps(install_global.default_global_profile_dict()), encoding="utf-8")
            for prof_label, prof_path in (("shipped", shipped_profile), ("global", global_profile)):
                rc_pd, plan_pd = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--profile", str(prof_path), "--workdir", str(repo),
                    "--prompt", str(brief), "--out-dir", str(out_dir / f"{prof_label}_d"),
                    "--dry-run",
                ])
                self.assertEqual(rc_pd, 0, prof_label)
                self.assertEqual(plan_pd["guidance_mode"], "directed", prof_label)
                self.assertEqual(plan_pd["timeout_sec"], 300.0, prof_label)

                rc_pa, plan_pa = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--profile", str(prof_path), "--workdir", str(repo),
                    "--prompt", str(brief), "--out-dir", str(out_dir / f"{prof_label}_a"),
                    "--guidance-mode", "autonomous", "--dry-run",
                ])
                self.assertEqual(rc_pa, 0, prof_label)
                self.assertEqual(plan_pa["guidance_mode"], "autonomous", prof_label)
                self.assertEqual(plan_pa["timeout_sec"], 600.0, prof_label)

            # Omitted --guidance-mode with minimal/empty profile defaults to autonomous (600.0s)
            min_profile = root / "minimal.json"
            min_profile.write_text(json.dumps({"name": "minimal"}), encoding="utf-8")
            rc_min, plan_min = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(min_profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "min"),
                "--dry-run",
            ])
            self.assertEqual(rc_min, 0)
            self.assertEqual(plan_min["guidance_mode"], "autonomous")
            self.assertEqual(plan_min["timeout_sec"], 600.0)

            # Invalid CLI --guidance-mode and invalid profile guidance_mode both fail with rc == 2
            rc_bad_cli, res_bad_cli = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "bad_cli"),
                "--guidance-mode", "bogus", "--dry-run",
            ])
            self.assertEqual(rc_bad_cli, 2)
            self.assertEqual(res_bad_cli.get("error_kind"), "invalid_guidance_mode")

            bad_mode_profile = root / "bad_mode.json"
            bad_mode_profile.write_text(json.dumps({
                "name": "bad-mode",
                "investigator": {"engine": "codex", "guidance_mode": "bogus"},
            }), encoding="utf-8")
            rc_bad_prof, res_bad_prof = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(bad_mode_profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "bad_prof"),
                "--dry-run",
            ])
            self.assertEqual(rc_bad_prof, 2)
            self.assertEqual(res_bad_prof.get("error_kind"), "invalid_guidance_mode")

            # Malformed directed_max_queries fails early in --dry-run; None falls back to 3
            bad_mq_profile = root / "bad_mq.json"
            bad_mq_profile.write_text(json.dumps({
                "name": "bad-mq",
                "investigator": {
                    "engine": "codex",
                    "guidance_mode": "directed",
                    "directed_max_queries": "abc",
                },
            }), encoding="utf-8")
            rc_bad_mq, res_bad_mq = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(bad_mq_profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "bad_mq"),
                "--dry-run",
            ])
            self.assertEqual(rc_bad_mq, 2)
            self.assertEqual(res_bad_mq.get("error_kind"), "invalid_directed_max_queries")

            none_mq_profile = root / "none_mq.json"
            none_mq_profile.write_text(json.dumps({
                "name": "none-mq",
                "investigator": {
                    "engine": "codex",
                    "default_model": "gpt-6.3-astra",
                    "guidance_mode": "directed",
                    "directed_max_queries": None,
                },
            }), encoding="utf-8")
            captured_inputs.clear()
            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_capture_stdin):
                rc_none_mq, res_none_mq = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--profile", str(none_mq_profile), "--workdir", str(repo),
                    "--prompt", str(brief), "--out-dir", str(out_dir / "none_mq"),
                    "--no-lock",
                ])
            self.assertEqual(rc_none_mq, 0)
            self.assertEqual(res_none_mq.get("guidance_mode"), "directed")
            self.assertIn("3", captured_inputs[0].split("\n", 3)[0])

            # Profile-sourced guidance_mode, explicit profile timeout_sec precedence,
            # fallback inheritance, and persistence in both meta_json and ledger.jsonl
            prec_profile = root / "prec.json"
            prec_profile.write_text(json.dumps({
                "name": "prec-test",
                "investigator": {
                    "engine": "codex",
                    "default_model": "gpt-6.3-astra",
                    "guidance_mode": "directed",
                    "timeout_sec": 450,
                    "fallback": {
                        "engine": "codex",
                        "default_model": "gpt-6.3-astra",
                    },
                },
            }), encoding="utf-8")
            rc_prec, plan_prec = self._capture_main([
                "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                "--profile", str(prec_profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "prec"),
                "--dry-run",
            ])
            self.assertEqual(rc_prec, 0)
            self.assertEqual(plan_prec["guidance_mode"], "directed")
            self.assertEqual(plan_prec["timeout_sec"], 450.0)

            rc_fb, plan_fb = self._capture_main([
                "investigator", "--codex-wsl-distro", "",
                "--profile", str(prec_profile), "--workdir", str(repo),
                "--prompt", str(brief), "--out-dir", str(out_dir / "fb"),
                "--use-fallback", "--dry-run",
            ])
            self.assertEqual(rc_fb, 0)
            self.assertTrue(plan_fb["using_fallback"])
            self.assertEqual(plan_fb["guidance_mode"], "directed")
            self.assertEqual(plan_fb["timeout_sec"], 450.0)

            ledger_file = out_dir / "ledger.jsonl"
            captured_inputs.clear()
            with mock.patch.object(orchestrator.subprocess, "run", side_effect=_capture_stdin):
                rc_pers, res_pers = self._capture_main([
                    "investigator", "--engine", "codex", "--codex-wsl-distro", "",
                    "--profile", str(prec_profile), "--workdir", str(repo),
                    "--prompt", str(brief), "--out-dir", str(out_dir / "pers"),
                    "--ledger", str(ledger_file), "--no-lock",
                ])
            self.assertEqual(rc_pers, 0)
            self.assertEqual(res_pers["guidance_mode"], "directed")
            meta_data = json.loads(pathlib.Path(res_pers["meta_json"]).read_text(encoding="utf-8"))
            self.assertEqual(meta_data["guidance_mode"], "directed")
            ledger_rows = [json.loads(line) for line in ledger_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(ledger_rows), 1)
            self.assertEqual(ledger_rows[0]["guidance_mode"], "directed")

    def test_agy_readonly_settings_allow_command_headless(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            repo = root / "repo"
            repo.mkdir()
            brief = repo / "q.md"
            brief.write_text("Inspect logs.\n", encoding="utf-8")

            # Default AGY investigator (shell allowed)
            rc_sh, plan_sh = self._capture_main([
                "investigator", "--engine", "agy", "--agy-wsl-distro", "",
                "--workdir", str(repo), "--prompt", str(brief),
                "--out-dir", str(root / "sh"), "--dry-run",
            ])
            self.assertEqual(rc_sh, 0)
            perms_sh = plan_sh["readonly_settings"]["permissions"]
            self.assertEqual(perms_sh.get("allow"), ["command(*)"])
            self.assertIn("write_file(*)", perms_sh.get("deny", []))
            self.assertNotIn("command(*)", perms_sh.get("deny", []))

            # AGY investigator with --no-shell denies command(*)
            rc_ns, plan_ns = self._capture_main([
                "investigator", "--engine", "agy", "--agy-wsl-distro", "",
                "--workdir", str(repo), "--prompt", str(brief),
                "--out-dir", str(root / "ns"), "--no-shell", "--dry-run",
            ])
            self.assertEqual(rc_ns, 0)
            perms_ns = plan_ns["readonly_settings"]["permissions"]
            self.assertIn("command(*)", perms_ns.get("deny", []))
            self.assertNotIn("command(*)", perms_ns.get("allow", []))

    def test_investigator_only_failed_cycle_is_incomplete(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            orchestrator.append_ledger(lp, {
                "run_id": "inv_only_fail",
                "record_type": "investigator_run",
                "role": "investigator",
                "non_blocking": True,
                "cycle_id": "inv_only_1",
                "engine": "codex",
                "model": "gpt-6.3-astra",
                "effort": "low",
                "tokens": 1200,
                "duration_sec": 5.0,
                "status": "failed",
                "is_error": True,
                "rc": 2,
            })
            loaded = eval_report.load_ledger_records([lp])
            agg = eval_report.aggregate_cycles(loaded)
            cyc = next(c for c in agg["cycles"] if c["cycle_id"] == "inv_only_1")
            self.assertEqual(cyc["outcome_category"], "incomplete")

    def test_wrapper_and_template_sanity(self) -> None:
        ps1_text = (REPO_ROOT / "core/invoke_agents.ps1").read_text(encoding="utf-8")
        self.assertIn("function Invoke-TriadInvestigator", ps1_text)
        inv_section = ps1_text.split("function Invoke-TriadInvestigator", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("--codex-wsl-distro=", inv_section)
        self.assertIn("--agy-wsl-distro=", inv_section)
        self.assertIn("--guidance-mode", inv_section)
        for param_name in ("-StateFile", "-RunId", "-TimeoutGrace", "-CodexSkipGitRepoCheck", "-GuidanceMode"):
            self.assertIn(param_name.lstrip("-"), inv_section)
        tmpl = json.loads((REPO_ROOT / "templates/project-profile.example.json").read_text(encoding="utf-8"))
        self.assertIn("investigator", tmpl)
        self.assertIn("engine", tmpl["investigator"])


class TestIssue22Phase1TelemetryShadowAndAntiLoop(unittest.TestCase):
    def _run_cli_json(self, argv: list[str]) -> tuple[int, dict, str]:
        import contextlib

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            rc = orchestrator.main(argv)
        return rc, json.loads(stdout_buf.getvalue()), stderr_buf.getvalue()

    def test_constants_and_cli_flags_dry_run_and_omission(self) -> None:
        from core import eval_report

        self.assertEqual(
            orchestrator.MEASUREMENT_KINDS,
            ("measured", "estimated", "inferred", "unknown"),
        )
        self.assertEqual(eval_report.MEASUREMENT_KINDS, orchestrator.MEASUREMENT_KINDS)
        expected_reasons = (
            "impl_revision",
            "user_scope_change",
            "network_error",
            "tool_error",
            "quota_limit",
            "unknown",
        )
        self.assertEqual(orchestrator.RETRY_REASONS, expected_reasons)
        self.assertEqual(eval_report.RETRY_REASONS, expected_reasons)

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "prompt.txt"
            prompt.write_text("Fix typo in README label.", encoding="utf-8")
            out_dir = root / "out"
            ledger = root / "ledger.jsonl"
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "workers": [
                            {
                                "name": "shard_a",
                                "prompt": "Update alpha helper text.",
                                "owned_files": ["alpha.py"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            # Default dry-run omits unset optional Phase 1 keys for backward compatibility.
            rc_def, plan_def, _ = self._run_cli_json(
                [
                    "builder",
                    "--prompt", str(prompt),
                    "--out-dir", str(out_dir),
                    "--workdir", str(root),
                    "--engine", "claude",
                    "--dry-run",
                ]
            )
            self.assertEqual(rc_def, 0)
            for key in (
                "telemetry_source",
                "measurement_kind",
                "external_observer_id",
                "retry_reason",
                "resume_from_cycle_id",
                "paused_at",
                "resumed_at",
                "shadow_recommendation",
                "loop_signal",
            ):
                self.assertNotIn(key, plan_def)

            # Explicit flags persist on builder, reviewer, investigator, parallel-builders, and cycle record.
            common_flags = [
                "--cycle-id", "cyc_p1_2",
                "--telemetry-source", "external-observer",
                "--measurement-kind", "estimated",
                "--external-observer-id", "obs_42",
                "--retry-reason", "network_error",
                "--resume-from-cycle-id", "cyc_p1_1",
                "--paused-at", "2027-01-02T10:00:00Z",
                "--resumed-at", "2027-01-02T10:30:00Z",
            ]
            rc_b, plan_b, _ = self._run_cli_json(
                [
                    "builder",
                    "--prompt", str(prompt),
                    "--out-dir", str(out_dir),
                    "--workdir", str(root),
                    "--engine", "claude",
                    *common_flags,
                    "--dry-run",
                ]
            )
            self.assertEqual(rc_b, 0)
            self.assertEqual(plan_b["telemetry_source"], "external-observer")
            self.assertEqual(plan_b["measurement_kind"], "estimated")
            self.assertEqual(plan_b["external_observer_id"], "obs_42")
            self.assertEqual(plan_b["retry_reason"], "network_error")
            self.assertEqual(plan_b["resume_from_cycle_id"], "cyc_p1_1")
            self.assertEqual(plan_b["paused_at"], "2027-01-02T10:00:00Z")
            self.assertEqual(plan_b["resumed_at"], "2027-01-02T10:30:00Z")

            rc_r, plan_r, _ = self._run_cli_json(
                [
                    "reviewer",
                    "--prompt", str(prompt),
                    "--out-dir", str(out_dir),
                    "--workdir", str(root),
                    "--pass", "binary",
                    "--engine", "codex",
                    *common_flags,
                    "--dry-run",
                ]
            )
            self.assertEqual(rc_r, 0)
            self.assertEqual(plan_r["retry_reason"], "network_error")
            self.assertEqual(plan_r["resume_from_cycle_id"], "cyc_p1_1")

            rc_i, plan_i, _ = self._run_cli_json(
                [
                    "investigator",
                    "--prompt", str(prompt),
                    "--out-dir", str(out_dir),
                    "--workdir", str(root),
                    "--engine", "codex",
                    *common_flags,
                    "--dry-run",
                ]
            )
            self.assertEqual(rc_i, 0)
            self.assertEqual(plan_i["external_observer_id"], "obs_42")
            self.assertEqual(plan_i["paused_at"], "2027-01-02T10:00:00Z")

            rc_pb, plan_pb, _ = self._run_cli_json(
                [
                    "parallel-builders",
                    "--manifest", str(manifest),
                    "--out-dir", str(out_dir / "pb"),
                    "--workdir", str(root),
                    *common_flags,
                    "--dry-run",
                ]
            )
            self.assertEqual(rc_pb, 0)
            self.assertEqual(plan_pb["workers"][0]["telemetry_source"], "external-observer")
            self.assertEqual(plan_pb["workers"][0]["measurement_kind"], "estimated")
            self.assertEqual(plan_pb["workers"][0]["retry_reason"], "network_error")
            self.assertEqual(plan_pb["workers"][0]["resume_from_cycle_id"], "cyc_p1_1")

            rc_cyc, rec_cyc, _ = self._run_cli_json(
                [
                    "cycle", "record",
                    "--ledger", str(ledger),
                    "--acceptance", "accepted",
                    *common_flags,
                ]
            )
            self.assertEqual(rc_cyc, 0)
            self.assertEqual(rec_cyc["telemetry_source"], "external-observer")
            self.assertEqual(rec_cyc["measurement_kind"], "estimated")
            self.assertEqual(rec_cyc["external_observer_id"], "obs_42")
            self.assertEqual(rec_cyc["retry_reason"], "network_error")
            self.assertEqual(rec_cyc["resume_from_cycle_id"], "cyc_p1_1")
            self.assertEqual(rec_cyc["paused_at"], "2027-01-02T10:00:00Z")
            self.assertEqual(rec_cyc["resumed_at"], "2027-01-02T10:30:00Z")

    def test_session_id_promotion_across_parsers(self) -> None:
        claude_raw = (
            json.dumps({"type": "system", "subtype": "init", "model": "claude-test", "session_id": "csess_1"}) + "\n"
            + json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "result": "ok", "session_id": "csess_2"}) + "\n"
        ).encode("utf-8")
        c_parsed = orchestrator.parse_claude_stream(claude_raw)
        self.assertEqual(c_parsed["session_id"], "csess_2")
        self.assertEqual(c_parsed["init"]["session_id"], "csess_1")
        self.assertEqual(c_parsed["result"]["session_id"], "csess_2")

        agy_raw = (
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "conversation_id": "conv_abc", "response": "done", "usage": {"total_tokens": 55}}}) + "\n"
        ).encode("utf-8")
        a_parsed = orchestrator.parse_agy_stream(agy_raw)
        self.assertEqual(a_parsed["conversation_id"], "conv_abc")

        omp_raw = (
            json.dumps({"type": "session", "id": "omp_sess_9", "cwd": "."}) + "\n"
            + json.dumps({"type": "turn_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}], "stopReason": "stop"}}) + "\n"
        ).encode("utf-8")
        o_parsed = orchestrator.parse_omp_stream(omp_raw)
        self.assertEqual(o_parsed["session_id"], "omp_sess_9")

    def test_detect_network_error_and_eval_separation(self) -> None:
        from core import eval_report

        for sample in (
            "connect ECONNREFUSED 127.0.0.1:443",
            "read ECONNRESET",
            "upstream connect error or disconnect/reset before headers",
            "HTTP 503 Service Unavailable retry in 30 seconds",
            "temporary failure in name resolution",
            "TLS handshake timeout",
            "504 Gateway Timeout",
        ):
            det = orchestrator.detect_network_error(sample)
            self.assertEqual(det.get("error_kind"), "network_error", f"Missed network error: {sample!r}")

        self.assertEqual(orchestrator.detect_network_error("all checks passed cleanly"), {})

        # parse_codex_log chains quota -> content_filter -> network_error
        codex_net = orchestrator.parse_codex_log(b"Error: 502 Bad Gateway from upstream\n")
        self.assertTrue(codex_net["is_error"])
        self.assertEqual(codex_net["error_info"]["error_kind"], "network_error")

        codex_quota = orchestrator.parse_codex_log(b"rate limit exceeded; 503 Service Unavailable\n")
        self.assertEqual(codex_quota["error_info"]["error_kind"], "quota_exceeded")

        self.assertIn("blocked_network", eval_report.ACCEPTANCE_STATUSES)
        self.assertIn("blocked_network", eval_report.BLOCKED_STATUSES)
        self.assertEqual(eval_report._BLOCKER_BY_STATUS["blocked_network"], "network_error")
        self.assertNotIn("network_error", eval_report._TOOL_ERROR_KINDS)
        self.assertEqual(
            eval_report.classify_run_outcome({"status": "blocked_network", "error_kind": "network_error"}),
            ("blocked", "blocked_network", "network_error"),
        )
        self.assertEqual(
            eval_report.classify_run_outcome({"status": "failed", "error_kind": "network_error"}),
            ("blocked", "blocked_network", "network_error"),
        )

    def test_load_ledger_records_session_dedup_diagnostics(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            rows = [
                {"run_id": "r1", "cycle_id": "c1", "role": "builder", "engine": "claude", "session_id": "s_shared", "measurement_kind": "measured", "telemetry_source": "triad", "rc": 0, "status": "completed"},
                {"run_id": "r1", "cycle_id": "c1", "role": "builder", "engine": "claude", "session_id": "s_shared", "measurement_kind": "measured", "telemetry_source": "triad", "rc": 0, "status": "completed"},
                {"run_id": "r2", "cycle_id": "c1", "role": "builder", "engine": "claude", "session_id": "s_shared", "measurement_kind": "estimated", "telemetry_source": "external", "rc": 0, "status": "completed"},
                {"run_id": "r3", "cycle_id": "c2", "role": "builder", "engine": "agy", "conversation_id": "conv_1", "measurement_kind": "inferred", "telemetry_source": "triad", "rc": 0, "status": "completed"},
            ]
            lp.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            loaded = eval_report.load_ledger_records([lp])
            self.assertEqual(len(loaded["runs"]), 3)
            self.assertEqual(loaded["duplicate_run_ids_skipped"], 1)
            self.assertEqual(loaded["duplicate_session_ids_detected"], 2)
            self.assertEqual(loaded["measurement_kind_counts"], {"measured": 1, "estimated": 1, "inferred": 1})
            self.assertEqual(loaded["telemetry_sources"], ["external", "triad"])

            report = eval_report.build_evaluation_report([lp])
            self.assertEqual(report["data_quality"]["duplicate_session_ids_detected"], 2)
            self.assertEqual(report["data_quality"]["telemetry_sources"], ["external", "triad"])

    def test_retry_reason_breakdown_and_resume_lineage_without_double_counting(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            records = [
                # Cycle 1: network error -> inferred network_error retry (quota_exceeded) -> inferred quota_limit retry -> impl_revision retry -> user_scope_change retry
                {"run_id": "c1_b1", "cycle_id": "c1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 10.0, "tokens": 1000, "api_equivalent_cost_usd": 0.10, "status": "blocked_network", "error_kind": "network_error", "rc": 1, "is_error": True},
                {"run_id": "c1_b2", "cycle_id": "c1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 20.0, "tokens": 2000, "api_equivalent_cost_usd": 0.20, "status": "blocked_quota", "error_kind": "quota_exceeded", "rc": 1, "is_error": True},
                {"run_id": "c1_b2b", "cycle_id": "c1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 0.0, "tokens": 0, "api_equivalent_cost_usd": 0.0, "status": "failed", "rc": 1, "is_error": True},
                {"run_id": "c1_b3", "cycle_id": "c1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 30.0, "tokens": 3000, "api_equivalent_cost_usd": 0.30, "retry_reason": "impl_revision", "status": "completed", "rc": 0},
                {"run_id": "c1_b4", "cycle_id": "c1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 40.0, "tokens": 4000, "api_equivalent_cost_usd": 0.40, "retry_reason": "user_scope_change", "status": "completed", "rc": 0},
                eval_report.build_cycle_outcome_record(cycle_id="c1", acceptance="blocked_quota"),
                # Cycle 2: resumed from c1
                {"run_id": "c2_b1", "cycle_id": "c2", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 50.0, "tokens": 5000, "api_equivalent_cost_usd": 0.50, "resume_from_cycle_id": "c1", "paused_at": "2027-01-02T11:00:00Z", "resumed_at": "2027-01-02T16:00:00Z", "status": "completed", "rc": 0},
                {"run_id": "c2_b2", "cycle_id": "c2", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 5.0, "tokens": 500, "api_equivalent_cost_usd": 0.05, "status": "completed", "rc": 0},
                eval_report.build_cycle_outcome_record(cycle_id="c2", acceptance="accepted", resume_from_cycle_id="c1"),
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            report = eval_report.build_evaluation_report([lp])
            rr = report["retry_reason_summary"]
            self.assertEqual(rr["impl_revision"], 1)
            self.assertEqual(rr["non_impl_retries"], 3)
            self.assertEqual(rr["non_impl_breakdown"]["network_error"], 1)
            self.assertEqual(rr["non_impl_breakdown"]["quota_limit"], 1)
            self.assertEqual(rr["non_impl_breakdown"]["user_scope_change"], 1)
            self.assertEqual(rr["unknown"], 1)

            # Base summary totals do NOT double-count resumed cycles.
            self.assertEqual(report["summary"]["total_cycles"], 2)
            self.assertAlmostEqual(report["summary"]["total_duration_sec"], 155.0, places=2)
            self.assertEqual(report["cost_accounting"]["tokens_total"], 15500)

            chains = report["resume_lineage_summary"]
            self.assertEqual(len(chains), 1)
            self.assertEqual(chains[0]["chain_cycle_ids"], ["c1", "c2"])
            self.assertAlmostEqual(chains[0]["total_duration_sec"], 155.0, places=2)
            self.assertEqual(chains[0]["total_tokens"], 15500)
            self.assertAlmostEqual(chains[0]["api_equivalent_cost_usd"], 1.55, places=4)

    def test_policy_shadow_rules_and_zero_prompt_bloat(self) -> None:
        # Rule 1: inapplicable visual pass
        r1 = orchestrator.evaluate_policy_shadow(
            role="reviewer-visual",
            pass_kind="visual",
            workflow={"visual_pass_applicable": False},
        )
        self.assertEqual(len(r1), 1)
        self.assertEqual(r1[0]["recommended_action"], "skip_visual_pass")
        self.assertFalse(r1[0]["applied"])

        # Rule 2: mechanical_low in autonomous guidance_mode
        r2 = orchestrator.evaluate_policy_shadow(
            role="builder",
            guidance_mode="autonomous",
            effort_decision={"mechanical_low": True},
        )
        self.assertEqual(len(r2), 1)
        self.assertEqual(r2[0]["recommended_action"], 'guidance_mode="directed"')
        self.assertFalse(r2[0]["applied"])
        # No recommendation when already directed
        self.assertEqual(
            orchestrator.evaluate_policy_shadow(
                role="builder",
                guidance_mode="directed",
                effort_decision={"mechanical_low": True},
            ),
            [],
        )

        # Rule 3: loop detected
        r3 = orchestrator.evaluate_policy_shadow(
            role="builder",
            guidance_mode="directed",
            loop_signal={"loop_detected": True, "consecutive_same_error": 2, "repeated_error_kind": "network_error"},
        )
        self.assertEqual(len(r3), 1)
        self.assertEqual(r3[0]["recommended_action"], "pause_and_inspect_loop")
        self.assertFalse(r3[0]["applied"])

        # Dry-run with --policy-shadow does NOT alter model/effort/command/guidance_mode
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "mech.txt"
            original_prompt = "Rename unused helper constant and fix typo."
            prompt.write_text(original_prompt, encoding="utf-8")
            rc_off, plan_off, _ = self._run_cli_json(
                [
                    "builder",
                    "--prompt", str(prompt),
                    "--out-dir", str(root / "out1"),
                    "--workdir", str(root),
                    "--engine", "claude",
                    "--dry-run",
                ]
            )
            rc_on, plan_on, _ = self._run_cli_json(
                [
                    "builder",
                    "--prompt", str(prompt),
                    "--out-dir", str(root / "out2"),
                    "--workdir", str(root),
                    "--engine", "claude",
                    "--policy-shadow",
                    "--dry-run",
                ]
            )
            self.assertEqual(rc_off, 0)
            self.assertEqual(rc_on, 0)
            self.assertEqual(plan_off["model"], plan_on["model"])
            self.assertEqual(plan_off["effort"], plan_on["effort"])
            self.assertEqual(plan_off["guidance_mode"], plan_on["guidance_mode"])
            self.assertEqual(plan_off["command"], plan_on["command"])
            self.assertEqual(prompt.read_text(encoding="utf-8"), original_prompt)
            self.assertNotIn("shadow_recommendation", plan_off)
            self.assertEqual(plan_on["shadow_recommendation"][0]["recommended_action"], 'guidance_mode="directed"')

    def test_inspect_cycle_loop_signals_advisory_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            records = [
                {"run_id": "a1", "cycle_id": "c_loop", "role": "builder", "status": "failed", "error_kind": "network_error", "rc": 1},
                {"run_id": "a2", "cycle_id": "c_loop", "role": "builder", "status": "completed", "rc": 0},
                {"run_id": "a3", "cycle_id": "c_loop", "role": "builder", "status": "blocked_network", "error_kind": "network_error", "rc": 1},
                {"record_type": "cycle_outcome", "cycle_id": "c_loop", "acceptance": "incomplete"},
                {"run_id": "a4", "cycle_id": "c_loop", "role": "builder", "status": "blocked_network", "error_kind": "network_error", "rc": 1},
                {"run_id": "b1", "cycle_id": "c_other", "role": "builder", "status": "failed", "error_kind": "quota_exceeded", "rc": 1},
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            sig = orchestrator.inspect_cycle_loop_signals(lp, cycle_id="c_loop", role_key="builder", threshold=2)
            self.assertTrue(sig["loop_detected"])
            self.assertEqual(sig["consecutive_same_error"], 2)
            self.assertEqual(sig["repeated_error_kind"], "network_error")
            self.assertIn("LOOP_ADVISORY", sig["advisory"])

            other = orchestrator.inspect_cycle_loop_signals(lp, cycle_id="c_other", role_key="builder", threshold=2)
            self.assertFalse(other["loop_detected"])
            self.assertEqual(other["consecutive_same_error"], 1)

            # Advisory does NOT block dry-run (exit code remains 0)
            prompt = pathlib.Path(td) / "p.txt"
            prompt.write_text("Fix typo.", encoding="utf-8")
            rc, plan, err_txt = self._run_cli_json(
                [
                    "builder",
                    "--prompt", str(prompt),
                    "--out-dir", str(pathlib.Path(td) / "out"),
                    "--workdir", td,
                    "--engine", "claude",
                    "--cycle-id", "c_loop",
                    "--ledger", str(lp),
                    "--dry-run",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertIn("LOOP_ADVISORY", err_txt)
            self.assertTrue(plan["loop_signal"]["loop_detected"])

    def test_conditional_markdown_rendering(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            legacy_lp = pathlib.Path(td) / "legacy.jsonl"
            legacy_lp.write_text(
                "\n".join(
                    [
                        json.dumps({"run_id": "l1", "cycle_id": "cl1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 5.0, "status": "completed", "rc": 0}),
                        json.dumps(eval_report.build_cycle_outcome_record(cycle_id="cl1", acceptance="accepted")),
                    ]
                ) + "\n",
                encoding="utf-8",
            )
            legacy_md = eval_report.render_markdown_report(eval_report.build_evaluation_report([legacy_lp]))
            for heading in ("## Retry Reasons", "## Resume Lineage", "## Policy Shadow Summary", "## Telemetry Provenance"):
                self.assertNotIn(heading, legacy_md)

            rich_lp = pathlib.Path(td) / "rich.jsonl"
            rich_lp.write_text(
                "\n".join(
                    [
                        json.dumps({"run_id": "x1", "cycle_id": "cr1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 5.0, "telemetry_source": "triad", "measurement_kind": "measured", "session_id": "dup_s", "status": "completed", "rc": 0}),
                        json.dumps({"run_id": "x2", "cycle_id": "cr2", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 7.0, "retry_reason": "impl_revision", "resume_from_cycle_id": "cr1", "session_id": "dup_s", "shadow_recommendation": [{"rule": "skip_inapplicable_visual_pass", "recommended_action": "skip_visual_pass", "actual_action": "run_visual_pass", "reason": "no UI", "applied": False}], "status": "completed", "rc": 0}),
                        json.dumps(eval_report.build_cycle_outcome_record(cycle_id="cr2", acceptance="accepted")),
                    ]
                ) + "\n",
                encoding="utf-8",
            )
            rich_md = eval_report.render_markdown_report(eval_report.build_evaluation_report([rich_lp]))
            for heading in ("## Retry Reasons", "## Resume Lineage", "## Policy Shadow Summary", "## Telemetry Provenance"):
                self.assertIn(heading, rich_md)

    def test_agy_builder_ephemeral_settings_allow_command(self) -> None:
        self.assertEqual(
            orchestrator.build_agy_builder_settings(),
            {"permissions": {"allow": ["command(*)"]}},
        )
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "p.txt"
            prompt.write_text("Add unit test.", encoding="utf-8")
            rc, plan, _ = self._run_cli_json(
                [
                    "builder",
                    "--prompt", str(prompt),
                    "--out-dir", str(root / "out"),
                    "--workdir", str(root),
                    "--engine", "agy",
                    "--dry-run",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(plan["builder_settings"], {"permissions": {"allow": ["command(*)"]}})
            self.assertIn("--settings", plan["command"])
            self.assertIn("--mode", plan["command"])
            self.assertEqual(plan["command"][plan["command"].index("--mode") + 1], "accept-edits")
            self.assertIn("--sandbox", plan["command"])

    def test_eval_report_privacy_scrubbing_and_shadow_allowlist(self) -> None:
        from core import eval_report

        win_path = "C:\\" + "SyntheticHost\\WorkRepo\\secret.txt"
        posix_path = "/home/synthetic_user/private_repo/token.txt"
        prompt_sentinel = "SYNTHETIC_RAW_PROMPT_MUST_NOT_LEAK"
        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            records = [
                {
                    "run_id": "priv_1",
                    "cycle_id": "c_priv",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 3.0,
                    "telemetry_source": f"observer@{win_path}",
                    "external_observer_id": f"obs_{posix_path}",
                    "shadow_recommendation": [
                        {
                            "rule": "directed_for_mechanical_low",
                            "recommended_action": f'guidance_mode="directed" ({posix_path})',
                            "actual_action": 'guidance_mode="autonomous"',
                            "reason": f"saw {win_path} and {posix_path}",
                            "applied": False,
                            "role": "builder",
                            "run_id": "priv_1",
                            "cycle_id": "c_priv",
                            "raw_prompt": prompt_sentinel,
                            "extra_secret_field": "DROP_ME",
                        }
                    ],
                    "status": "completed",
                    "rc": 0,
                },
                eval_report.build_cycle_outcome_record(cycle_id="c_priv", acceptance="accepted"),
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            report = eval_report.build_evaluation_report([lp])
            json_text = json.dumps(report)
            md_text = eval_report.render_markdown_report(report)

            # JSON scrubbing & allowlist
            self.assertNotIn(prompt_sentinel, json_text)
            self.assertNotIn("raw_prompt", json_text)
            self.assertNotIn("extra_secret_field", json_text)
            self.assertNotIn("DROP_ME", json_text)
            self.assertNotIn("SyntheticHost", json_text)
            self.assertNotIn(posix_path, json_text)
            sr = report["cycles"][0]["shadow_recommendations"][0]
            self.assertEqual(sr["rule"], "directed_for_mechanical_low")
            self.assertFalse(sr["applied"])
            self.assertIn("<redacted-path>", sr["reason"])
            self.assertIn("<redacted-path>", report["cycles"][0]["telemetry_provenance"]["telemetry_source"])
            self.assertIn("<redacted-path>", report["cycles"][0]["telemetry_provenance"]["external_observer_id"])
            self.assertIn("<redacted-path>", report["data_quality"]["telemetry_sources"][0])

            # Markdown scrubbing (also guard direct render of unsanitized metadata)
            self.assertNotIn("SyntheticHost", md_text)
            self.assertNotIn(posix_path, md_text)
            self.assertNotIn(prompt_sentinel, md_text)
            dirty_report = json.loads(json_text)
            dirty_report["data_quality"]["telemetry_sources"] = [f"direct:{win_path}", f"direct:{posix_path}"]
            dirty_md = eval_report.render_markdown_report(dirty_report)
            self.assertNotIn("SyntheticHost", dirty_md)
            self.assertNotIn(posix_path, dirty_md)
            self.assertIn("<redacted-path>", dirty_md)

    def test_network_error_no_false_positive_on_successful_codex_and_cli_runs(self) -> None:
        # Transport phrases require failure context
        self.assertEqual(orchestrator.detect_network_error("TLS handshake succeeded."), {})
        self.assertEqual(orchestrator.detect_network_error("SSL handshake completed."), {})
        self.assertEqual(orchestrator.detect_network_error("TLS handshake failed")["error_kind"], "network_error")
        self.assertEqual(orchestrator.detect_network_error("SSL handshake timed out")["error_kind"], "network_error")

        # Successful Codex output mentioning TLS handshake succeeded / ECONNREFUSED preserves final_text
        for msg in (
            "PASS. TLS handshake succeeded.",
            "PASS. Verified retry handling for ECONNREFUSED and 503 Service Unavailable.",
        ):
            raw = f"codex\n{msg}\ntokens used 123\n".encode("utf-8")
            parsed = orchestrator.parse_codex_log(raw)
            self.assertFalse(parsed["is_error"], f"False error on {msg!r}: {parsed}")
            self.assertEqual(parsed["error_info"], {})
            self.assertEqual(parsed["final_text"], msg)

        # Failed Codex output still classifies real network error and clears final_text
        failed_raw = b"codex\npartial output\nTLS handshake failed\n"
        parsed_fail = orchestrator.parse_codex_log(failed_raw, run_failed=True)
        self.assertTrue(parsed_fail["is_error"])
        self.assertEqual(parsed_fail["error_info"]["error_kind"], "network_error")
        self.assertEqual(parsed_fail["final_text"], "")

        # End-to-end builder/reviewer/investigator with mocked rc=0 Codex output mentioning ECONNREFUSED
        codex_ok = b"codex\nPASS. TLS handshake succeeded; ECONNREFUSED test passed.\ntokens used 123\n"
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "p.txt"
            prompt.write_text("Verify TLS check.", encoding="utf-8")
            fake_proc = subprocess.CompletedProcess(args=["codex"], returncode=0, stdout=codex_ok)
            env_patch = {
                "TRIAD_LOCK_DIR": str(root / "locks"),
                "TRIAD_CODEX_WSL_DISTRO": "",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False), mock.patch.object(
                orchestrator, "resolve_executable", return_value="codex"
            ), mock.patch.object(orchestrator.subprocess, "run", return_value=fake_proc):
                rc_b, out_b, _ = self._run_cli_json(
                    [
                        "builder",
                        "--prompt", str(prompt),
                        "--out-dir", str(root / "out_b"),
                        "--workdir", str(root),
                        "--engine", "codex",
                    ]
                )
                rc_r, out_r, _ = self._run_cli_json(
                    [
                        "reviewer",
                        "--prompt", str(prompt),
                        "--out-dir", str(root / "out_r"),
                        "--workdir", str(root),
                        "--pass", "binary",
                        "--engine", "codex",
                    ]
                )
                rc_i, out_i, _ = self._run_cli_json(
                    [
                        "investigator",
                        "--prompt", str(prompt),
                        "--out-dir", str(root / "out_i"),
                        "--workdir", str(root),
                        "--engine", "codex",
                    ]
                )
            for label, rc, out in (("builder", rc_b, out_b), ("reviewer", rc_r, out_r), ("investigator", rc_i, out_i)):
                self.assertEqual(rc, 0, f"{label} falsely failed: {out}")
                self.assertFalse(out["is_error"], f"{label} is_error=True: {out}")
                self.assertIsNone(out.get("error_kind"), f"{label} error_kind set: {out}")
                self.assertEqual(out["status"], "completed")

    def test_inspect_cycle_loop_signals_permission_error_and_missing_cycle_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            records = [
                {"run_id": "x1", "cycle_id": "cyc_a", "role": "builder", "status": "failed", "error_kind": "network_error", "rc": 1},
                {"run_id": "x2", "cycle_id": "cyc_b", "role": "builder", "status": "failed", "error_kind": "network_error", "rc": 1},
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            # P2-1: empty/None cycle_id skips cross-cycle loop detection
            for empty_cid in (None, "", "   "):
                sig = orchestrator.inspect_cycle_loop_signals(lp, cycle_id=empty_cid, role_key="builder", threshold=2)
                self.assertFalse(sig["loop_detected"])
                self.assertEqual(sig["consecutive_same_error"], 0)
                self.assertIsNone(sig["repeated_error_kind"])
                self.assertIsNone(sig["advisory"])

            # P1-2: PermissionError returns inactive advisory signal without raising
            with mock.patch.object(pathlib.Path, "read_text", side_effect=PermissionError("access denied")):
                sig_err = orchestrator.inspect_cycle_loop_signals(lp, cycle_id="cyc_a", role_key="builder", threshold=2)
            self.assertFalse(sig_err["loop_detected"])
            self.assertEqual(sig_err["consecutive_same_error"], 0)
            self.assertIsNone(sig_err["repeated_error_kind"])
            self.assertIsNone(sig_err["advisory"])
            self.assertIn("access denied", sig_err["inspect_error"])

    def test_retry_reason_no_double_counting_single_attempt_resume(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger.jsonl"
            records = [
                # Both run and cycle outcome tagged quota_limit for the same single logical retry
                {
                    "run_id": "rr_b1",
                    "cycle_id": "c_rr1",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 8.0,
                    "retry_reason": "quota_limit",
                    "status": "completed",
                    "rc": 0,
                },
                eval_report.build_cycle_outcome_record(
                    cycle_id="c_rr1",
                    acceptance="accepted",
                    retry_reason="quota_limit",
                ),
                # Cycle with outcome-level tag only should still be counted once
                {
                    "run_id": "rr_b2",
                    "cycle_id": "c_rr2",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 5.0,
                    "status": "completed",
                    "rc": 0,
                },
                eval_report.build_cycle_outcome_record(
                    cycle_id="c_rr2",
                    acceptance="accepted",
                    retry_reason="network_error",
                ),
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            report = eval_report.build_evaluation_report([lp])
            rr = report["retry_reason_summary"]
            self.assertEqual(rr["non_impl_retries"], 2)
            self.assertEqual(rr["non_impl_breakdown"]["quota_limit"], 1)
            self.assertEqual(rr["non_impl_breakdown"]["network_error"], 1)

    def test_agy_builder_settings_cleanup_and_absolute_path(self) -> None:
        agy_ok_stream = (
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "ok", "usage": {"total_tokens": 12}}}) + "\n"
        ).encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prompt = root / "p.txt"
            prompt.write_text("Add test.", encoding="utf-8")
            env_patch = {
                "TRIAD_LOCK_DIR": str(root / "locks"),
                "TRIAD_AGY_WSL_DISTRO": "",
            }

            # P1-5: native AGY settings path is absolute even when --out-dir is relative
            prev_cwd = os.getcwd()
            try:
                os.chdir(str(root))
                with mock.patch.dict(os.environ, env_patch, clear=False), mock.patch.object(
                    orchestrator, "resolve_executable", return_value="agy"
                ):
                    rc_rel, plan_rel, _ = self._run_cli_json(
                        [
                            "builder",
                            "--prompt", str(prompt),
                            "--out-dir", "rel_out",
                            "--workdir", str(root),
                            "--engine", "agy",
                            "--dry-run",
                        ]
                    )
            finally:
                os.chdir(prev_cwd)
            self.assertEqual(rc_rel, 0)
            rel_settings_arg = plan_rel["command"][plan_rel["command"].index("--settings") + 1]
            self.assertTrue(pathlib.Path(rel_settings_arg).is_absolute(), f"Expected absolute path, got {rel_settings_arg!r}")

            # P1-4: generated AGY settings cleaned up on success, failure, and exception
            for case, side_effect in (
                ("success", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout=agy_ok_stream)),
                ("failure", lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, stdout=b"boom")),
                ("exception", RuntimeError("simulated crash")),
            ):
                seen_path: list[pathlib.Path] = []

                def _mock_run(cmd, *a, _se=side_effect, _seen=seen_path, **kw):
                    sp = pathlib.Path(cmd[cmd.index("--settings") + 1])
                    _seen.append(sp)
                    self.assertTrue(sp.exists(), f"Generated settings missing during {case}")
                    if isinstance(_se, Exception):
                        raise _se
                    return _se(cmd, *a, **kw)

                with mock.patch.dict(os.environ, env_patch, clear=False), mock.patch.object(
                    orchestrator, "resolve_executable", return_value="agy"
                ), mock.patch.object(orchestrator.subprocess, "run", side_effect=_mock_run):
                    if isinstance(side_effect, Exception):
                        with self.assertRaises(RuntimeError):
                            self._run_cli_json(
                                [
                                    "builder",
                                    "--prompt", str(prompt),
                                    "--out-dir", str(root / f"out_{case}"),
                                    "--workdir", str(root),
                                    "--engine", "agy",
                                ]
                            )
                    else:
                        self._run_cli_json(
                            [
                                "builder",
                                "--prompt", str(prompt),
                                "--out-dir", str(root / f"out_{case}"),
                                "--workdir", str(root),
                                "--engine", "agy",
                            ]
                        )
                self.assertEqual(len(seen_path), 1)
                self.assertFalse(seen_path[0].exists(), f"Generated settings persisted after {case}: {seen_path[0]}")

            # Explicit builder.agy_settings must be preserved
            explicit_settings = root / "explicit_agy.json"
            explicit_settings.write_text('{"permissions":{"allow":["command(*)"]}}\n', encoding="utf-8")
            profile_path = root / "profile.json"
            profile_path.write_text(
                json.dumps({"builder": {"engine": "agy", "agy_settings": str(explicit_settings)}}),
                encoding="utf-8",
            )
            fake_proc = subprocess.CompletedProcess(args=["agy"], returncode=0, stdout=agy_ok_stream)
            with mock.patch.dict(os.environ, env_patch, clear=False), mock.patch.object(
                orchestrator, "resolve_executable", return_value="agy"
            ), mock.patch.object(orchestrator.subprocess, "run", return_value=fake_proc):
                rc_exp, _, _ = self._run_cli_json(
                    [
                        "builder",
                        "--profile", str(profile_path),
                        "--prompt", str(prompt),
                        "--out-dir", str(root / "out_explicit"),
                        "--workdir", str(root),
                        "--engine", "agy",
                    ]
                )
            self.assertEqual(rc_exp, 0)
            self.assertTrue(explicit_settings.exists())

    def test_resume_lineage_cyclic_component_dedup(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            # Standalone 2-node cycle A <-> B emits exactly once with canonical start
            lp_cycle = pathlib.Path(td) / "cycle_only.jsonl"
            lp_cycle.write_text(
                "\n".join(
                    [
                        json.dumps({"run_id": "a1", "cycle_id": "cyc_a", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 2.0, "resume_from_cycle_id": "cyc_b", "status": "completed", "rc": 0}),
                        json.dumps({"run_id": "b1", "cycle_id": "cyc_b", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 3.0, "resume_from_cycle_id": "cyc_a", "status": "completed", "rc": 0}),
                    ]
                ) + "\n",
                encoding="utf-8",
            )
            rep_cycle = eval_report.build_evaluation_report([lp_cycle])
            self.assertEqual(len(rep_cycle["resume_lineage_summary"]), 1)
            self.assertEqual(rep_cycle["resume_lineage_summary"][0]["chain_cycle_ids"], ["cyc_a", "cyc_b"])

            # Rooted chain R1 -> R2 alongside 2-node cycle A <-> B emits BOTH exactly once
            lp_mixed = pathlib.Path(td) / "mixed.jsonl"
            lp_mixed.write_text(
                "\n".join(
                    [
                        json.dumps({"run_id": "r1", "cycle_id": "r1", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 1.0, "status": "completed", "rc": 0}),
                        json.dumps({"run_id": "r2", "cycle_id": "r2", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 2.0, "resume_from_cycle_id": "r1", "status": "completed", "rc": 0}),
                        json.dumps({"run_id": "a1", "cycle_id": "cyc_a", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 3.0, "resume_from_cycle_id": "cyc_b", "status": "completed", "rc": 0}),
                        json.dumps({"run_id": "b1", "cycle_id": "cyc_b", "role": "builder", "engine": "claude", "model": "m1", "effort": "low", "duration_sec": 4.0, "resume_from_cycle_id": "cyc_a", "status": "completed", "rc": 0}),
                    ]
                ) + "\n",
                encoding="utf-8",
            )
            rep_mixed = eval_report.build_evaluation_report([lp_mixed])
            chains = [ch["chain_cycle_ids"] for ch in rep_mixed["resume_lineage_summary"]]
            self.assertEqual(chains, [["r1", "r2"], ["cyc_a", "cyc_b"]])

    def test_unlinked_shadow_recommendations_aggregated(self) -> None:
        from core import eval_report

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "unlinked_shadow.jsonl"
            records = [
                {
                    "run_id": "u_sr_1",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 4.0,
                    "shadow_recommendation": [
                        {
                            "rule": "directed_for_mechanical_low",
                            "recommended_action": 'guidance_mode="directed"',
                            "actual_action": 'guidance_mode="autonomous"',
                            "reason": "mechanical_low in autonomous mode",
                            "applied": False,
                        }
                    ],
                    "status": "completed",
                    "rc": 0,
                }
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            report = eval_report.build_evaluation_report([lp])
            ps = report["policy_shadow_summary"]
            self.assertEqual(ps["total_recommendations"], 1)
            self.assertEqual(ps["cycles_with_recommendations"], 0)
            self.assertEqual(ps["by_rule"], {"directed_for_mechanical_low": 1})
            md = eval_report.render_markdown_report(report)
            self.assertIn("## Policy Shadow Summary", md)

    def test_eval_report_privacy_scrubs_spaced_paths_and_rejects_non_string_or_non_bool(self) -> None:
        from core import eval_report

        win_spaced = "D:\\" + "My Files\\PRIVATE_NAME\\log.txt"
        unix_spaced = "/Users/Jane Doe/PRIVATE_NAME/log.txt"
        mnt_spaced = "/mnt/d/My Files/PRIVATE_NAME/log.txt"
        prompt_sentinel = "PROMPT_SENTINEL"

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger_p01.jsonl"
            records = [
                {
                    "run_id": "p01_1",
                    "cycle_id": "c_p01_1",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 2.0,
                    "telemetry_source": f"observer@{win_spaced}",
                    "external_observer_id": f"obs_{unix_spaced}",
                    "shadow_recommendation": [
                        {
                            "rule": {"raw_prompt": prompt_sentinel},
                            "recommended_action": ["should_drop", prompt_sentinel],
                            "actual_action": 'guidance_mode="autonomous"',
                            "reason": f"win={win_spaced}; unix={unix_spaced}; mnt={mnt_spaced}",
                            "applied": "yes_not_a_bool",
                            "role": {"nested": prompt_sentinel},
                            "run_id": "p01_1",
                            "cycle_id": "c_p01_1",
                        },
                        {
                            "rule": "directed_for_mechanical_low",
                            "recommended_action": 'guidance_mode="directed"',
                            "actual_action": 'guidance_mode="autonomous"',
                            "reason": "mechanical_low in autonomous mode",
                            "applied": False,
                        },
                    ],
                    "status": "completed",
                    "rc": 0,
                },
                {
                    "run_id": "p01_2",
                    "cycle_id": "c_p01_2",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 1.0,
                    "telemetry_source": {"raw_prompt": prompt_sentinel},
                    "external_observer_id": [prompt_sentinel],
                    "shadow_recommendation": [
                        {
                            "rule": "skip_inapplicable_visual_pass",
                            "recommended_action": "skip_visual_pass",
                            "applied": 1,
                        }
                    ],
                    "status": "completed",
                    "rc": 0,
                },
                eval_report.build_cycle_outcome_record(cycle_id="c_p01_1", acceptance="accepted"),
                eval_report.build_cycle_outcome_record(cycle_id="c_p01_2", acceptance="accepted"),
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            report = eval_report.build_evaluation_report([lp])
            json_text = json.dumps(report)
            md_text = eval_report.render_markdown_report(report)

            # Both JSON and Markdown must scrub spaced paths and nested non-string payloads
            for label, payload in (("json", json_text), ("markdown", md_text)):
                for leaked in (
                    "PRIVATE_NAME",
                    "Jane Doe",
                    "My Files",
                    "log.txt",
                    prompt_sentinel,
                    "raw_prompt",
                    "yes_not_a_bool",
                    "should_drop",
                ):
                    self.assertNotIn(leaked, payload, f"Leaked {leaked!r} in {label}")
                self.assertIn("<redacted-path>", payload, f"Missing redaction placeholder in {label}")

            # Non-string fields dropped; non-bool applied dropped; plain prose preserved
            sr_list = report["cycles"][0]["shadow_recommendations"]
            self.assertNotIn("rule", sr_list[0])
            self.assertNotIn("recommended_action", sr_list[0])
            self.assertNotIn("role", sr_list[0])
            self.assertNotIn("applied", sr_list[0])
            self.assertEqual(sr_list[0]["reason"], "win=<redacted-path>; unix=<redacted-path>; mnt=<redacted-path>")

            self.assertEqual(sr_list[1]["rule"], "directed_for_mechanical_low")
            self.assertEqual(sr_list[1]["reason"], "mechanical_low in autonomous mode")
            self.assertIs(sr_list[1]["applied"], False)

            sr_nonbool = report["cycles"][1]["shadow_recommendations"][0]
            self.assertEqual(sr_nonbool["rule"], "skip_inapplicable_visual_pass")
            self.assertNotIn("applied", sr_nonbool)
            self.assertNotIn("telemetry_provenance", report["cycles"][1])

    def test_eval_report_privacy_paren_paths_arbitrary_posix_and_non_string_cycle_id(self) -> None:
        from core import eval_report

        win_paren = "C:\\" + "Program Files (x86)\\PRIVATE_NAME\\log.txt"
        posix_arbitrary = "/data/My Files/PRIVATE_NAME/log.txt"
        prompt_sentinel = "PROMPT_SENTINEL"

        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger_p01_edge.jsonl"
            records = [
                {
                    "run_id": "p01e_1",
                    "cycle_id": "c_p01e_1",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 2.0,
                    "telemetry_source": f"observer@{win_paren}",
                    "external_observer_id": f"obs_{posix_arbitrary}",
                    "resume_from_cycle_id": {"raw_prompt": prompt_sentinel},
                    "shadow_recommendation": [
                        {
                            "rule": "directed_for_mechanical_low",
                            "recommended_action": f'guidance_mode="directed" ({posix_arbitrary})',
                            "actual_action": 'guidance_mode="autonomous"',
                            "reason": f"win={win_paren}; posix={posix_arbitrary}",
                            "applied": False,
                        }
                    ],
                    "status": "completed",
                    "rc": 0,
                },
                {
                    "run_id": "p01e_non_str_cid",
                    "cycle_id": {"raw_prompt": prompt_sentinel},
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 1.0,
                    "status": "completed",
                    "rc": 0,
                },
                {
                    "record_type": "cycle_outcome",
                    "cycle_id": {"raw_prompt": prompt_sentinel},
                    "acceptance": "accepted",
                },
                eval_report.build_cycle_outcome_record(cycle_id="c_p01e_1", acceptance="accepted"),
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            report = eval_report.build_evaluation_report([lp])
            json_text = json.dumps(report)
            md_text = eval_report.render_markdown_report(report)

            for label, payload in (("json", json_text), ("markdown", md_text)):
                for leaked in (
                    "PRIVATE_NAME",
                    "Program Files",
                    "x86",
                    "My Files",
                    "log.txt",
                    prompt_sentinel,
                    "raw_prompt",
                ):
                    self.assertNotIn(leaked, payload, f"Leaked {leaked!r} in {label}")
                self.assertIn("<redacted-path>", payload, f"Missing redaction placeholder in {label}")

            # Non-string cycle_id is treated as unlinked/ignored; non-string resume_from_cycle_id dropped
            self.assertEqual(len(report["cycles"]), 1)
            self.assertEqual(report["cycles"][0]["cycle_id"], "c_p01e_1")
            self.assertNotIn("resume_lineage", report["cycles"][0])
            sr = report["cycles"][0]["shadow_recommendations"][0]
            self.assertEqual(sr["reason"], "win=<redacted-path>; posix=<redacted-path>")
            self.assertEqual(sr["recommended_action"], 'guidance_mode="directed" (<redacted-path>)')

            # Plain prose and URLs are NOT mangled
            self.assertEqual(eval_report._sanitize_report_str("checked pass 1 and pass 2"), "checked pass 1 and pass 2")
            self.assertEqual(eval_report._sanitize_report_str("ratio 1/2"), "ratio 1/2")
            self.assertEqual(
                eval_report._sanitize_report_str("see https://example.com/a/b and http://example.com/c/d"),
                "see https://example.com/a/b and http://example.com/c/d",
            )

            # build_cycle_outcome_record rejects non-string cycle_id
            with self.assertRaises(ValueError):
                eval_report.build_cycle_outcome_record(cycle_id={"raw_prompt": prompt_sentinel}, acceptance="accepted")  # type: ignore[arg-type]

    def test_eval_report_privacy_spaced_filename_arbitrary_posix(self) -> None:
        from core import eval_report

        posix_spaced_file = "/data/My Files/log PRIVATE_NAME.txt"
        with tempfile.TemporaryDirectory() as td:
            lp = pathlib.Path(td) / "ledger_spaced_file.jsonl"
            records = [
                {
                    "run_id": "sf_1",
                    "cycle_id": "c_sf_1",
                    "role": "builder",
                    "engine": "claude",
                    "model": "m1",
                    "effort": "low",
                    "duration_sec": 1.0,
                    "telemetry_source": posix_spaced_file,
                    "shadow_recommendation": [
                        {
                            "rule": "directed_for_mechanical_low",
                            "recommended_action": 'guidance_mode="directed"',
                            "actual_action": 'guidance_mode="autonomous"',
                            "reason": f"saw {posix_spaced_file}",
                            "applied": False,
                        }
                    ],
                    "status": "completed",
                    "rc": 0,
                },
                eval_report.build_cycle_outcome_record(cycle_id="c_sf_1", acceptance="accepted"),
            ]
            lp.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            report = eval_report.build_evaluation_report([lp])
            json_text = json.dumps(report)
            md_text = eval_report.render_markdown_report(report)

            for label, payload in (("json", json_text), ("markdown", md_text)):
                self.assertNotIn("PRIVATE_NAME", payload, f"Leaked PRIVATE_NAME in {label}")
                self.assertNotIn("log PRIVATE_NAME.txt", payload, f"Leaked spaced filename in {label}")
                self.assertIn("<redacted-path>", payload, f"Missing redaction placeholder in {label}")

            sr = report["cycles"][0]["shadow_recommendations"][0]
            self.assertEqual(sr["reason"], "saw <redacted-path>")
            self.assertEqual(eval_report._sanitize_report_str("checked pass 1 and pass 2"), "checked pass 1 and pass 2")


class TestIssue22Phase21CapabilityMatrix(unittest.TestCase):
    def test_backward_compatible_reexports(self) -> None:
        from core import capabilities

        self.assertEqual(orchestrator.SUPPORTED_ENGINES, ("claude", "codex", "agy", "omp"))
        self.assertEqual(orchestrator.EFFORT_ORDER, ("low", "medium", "high", "xhigh", "max"))
        self.assertEqual(
            orchestrator.DEFAULT_ENGINE_MODELS,
            {
                "claude": "claude-opus-5-6",
                "codex": "gpt-6.3-astra",
                "agy": "gemini-4-neon-high",
                "omp": "antigravity-cli/gemini-helium",
            },
        )
        self.assertEqual(
            orchestrator.DEFAULT_REVIEWER_ENGINE_EFFORT_RANGES,
            {"codex": ("medium", "high")},
        )
        self.assertEqual(
            list(orchestrator.REVIEWER_ISOLATION_GUARANTEES.keys()),
            ["codex", "claude", "agy", "omp", "omp_with_bash"],
        )
        self.assertEqual(
            orchestrator.REVIEWER_ISOLATION_GUARANTEES,
            capabilities.build_reviewer_isolation_guarantees(),
        )
        self.assertEqual(orchestrator.DEFAULT_REVIEWER_MAX_LEDGER_TOKENS, 250_000)

    def test_isolation_helpers_exact_parity(self) -> None:
        from core import capabilities

        expected_reviewer_keys = {
            "engine",
            "pass",
            "level",
            "summary",
            "os_readonly_sandbox",
            "post_run_mutation_guard",
            "warning",
        }
        expected_investigator_keys = {
            "engine",
            "role",
            "level",
            "read_only_enforced",
            "shell_allowed",
            "os_readonly_sandbox",
            "mutation_guard",
            "notes",
            "warning",
        }

        for eng in ("claude", "codex", "agy", "omp", "unknown-eng"):
            for pass_kind in ("visual", "binary"):
                for allow_bash in (False, True):
                    r_orch = orchestrator.get_reviewer_isolation_info(
                        eng, pass_kind, omp_allow_bash=allow_bash
                    )
                    r_cap = capabilities.get_reviewer_isolation_info(
                        eng, pass_kind, omp_allow_bash=allow_bash
                    )
                    self.assertEqual(r_orch, r_cap)
                    self.assertEqual(set(r_orch.keys()), expected_reviewer_keys)
                    if eng == "omp" and pass_kind == "binary" and allow_bash:
                        self.assertEqual(r_orch["level"], "advisory_with_mutation_guard")
                        self.assertIsNotNone(r_orch["warning"])
                    else:
                        self.assertIsNone(r_orch["warning"])
                    self.assertEqual(r_orch["os_readonly_sandbox"], eng in ("codex", "agy"))

            for no_shell in (False, True):
                for allow_bash in (False, True):
                    i_orch = orchestrator.get_investigator_isolation_info(
                        eng, no_shell=no_shell, omp_allow_bash=allow_bash
                    )
                    i_cap = capabilities.get_investigator_isolation_info(
                        eng, no_shell=no_shell, omp_allow_bash=allow_bash
                    )
                    self.assertEqual(i_orch, i_cap)
                    self.assertEqual(set(i_orch.keys()), expected_investigator_keys)
                    if eng == "omp" and (not no_shell) and allow_bash:
                        self.assertFalse(i_orch["read_only_enforced"])
                        self.assertIsNotNone(i_orch["warning"])
                    elif eng in ("claude", "codex", "agy", "omp"):
                        self.assertTrue(i_orch["read_only_enforced"])
                        self.assertIsNone(i_orch["warning"])

        self.assertEqual(
            orchestrator.get_investigator_isolation_info("codex", no_shell=True)["notes"],
            "OS-level read-only sandbox (-s read-only) + --ignore-user-config + TRIAD post-run mutation check (no CLI flag to fully disable read-only shell; --no-shell enforced via prompt guard).",
        )
        self.assertEqual(
            orchestrator.get_investigator_isolation_info("claude", no_shell=True)["notes"],
            "--safe-mode --permission-mode plan --strict-mcp-config + Write/Edit disallowed + Bash disallowed (--no-shell) + TRIAD post-run mutation check.",
        )
        self.assertEqual(
            orchestrator.get_investigator_isolation_info("agy", no_shell=False)["notes"],
            "--mode plan --sandbox + ephemeral settings (allow command(*), deny write_file/mcp/web) + TRIAD post-run mutation check.",
        )
        self.assertEqual(
            orchestrator.get_investigator_isolation_info("agy", no_shell=True)["notes"],
            "--mode plan --sandbox + ephemeral settings (deny command(*), write_file/mcp/web) + TRIAD post-run mutation check.",
        )

        # Independent literal expected payloads (catches shared regressions across capabilities & orchestrator)
        expected_reviewer_payloads = {
            "codex": {
                "engine": "codex",
                "pass": "visual",
                "level": "os_sandbox",
                "summary": "OS-level read-only sandbox (-s read-only) + --ignore-user-config + TRIAD post-run mutation check.",
                "os_readonly_sandbox": True,
                "post_run_mutation_guard": True,
                "warning": None,
            },
            "claude": {
                "engine": "claude",
                "pass": "visual",
                "level": "cli_plan_mode_and_tool_denylist",
                "summary": "--safe-mode --permission-mode plan --strict-mcp-config + Write/Edit disallowed + TRIAD post-run mutation check (Pass 2 Bash is CLI-gated, not OS-sandboxed).",
                "os_readonly_sandbox": False,
                "post_run_mutation_guard": True,
                "warning": None,
            },
            "agy": {
                "engine": "agy",
                "pass": "visual",
                "level": "sandbox_and_deny_rules",
                "summary": "--mode plan --sandbox + ephemeral deny settings (write_file/mcp/web; + command on Pass 1) + TRIAD post-run mutation check.",
                "os_readonly_sandbox": True,
                "post_run_mutation_guard": True,
                "warning": None,
            },
            "omp": {
                "engine": "omp",
                "pass": "binary",
                "level": "cli_tool_allowlist_no_shell",
                "summary": "--no-tools --tools read,grep,glob (zero write/edit/bash/MCP tools) + TRIAD post-run mutation check.",
                "os_readonly_sandbox": False,
                "post_run_mutation_guard": True,
                "warning": None,
            },
        }
        for eng, expected in expected_reviewer_payloads.items():
            self.assertEqual(
                orchestrator.get_reviewer_isolation_info(eng, expected["pass"]),
                expected,
            )
        self.assertEqual(
            orchestrator.get_reviewer_isolation_info("omp", "binary", omp_allow_bash=True),
            {
                "engine": "omp",
                "pass": "binary",
                "level": "advisory_with_mutation_guard",
                "summary": "OMP bash has NO OS-level read-only filesystem sandbox (verified on omp v19.8.14); run diff-guard on host or mount workspace read-only. TRIAD post-run mutation guard FAILS the run if any workspace file changes.",
                "os_readonly_sandbox": False,
                "post_run_mutation_guard": True,
                "warning": "OMP technical Reviewer has --omp-allow-reviewer-bash enabled, but OMP has NO OS-level read-only filesystem sandbox. Prefer host-side `triad diff-guard --run-verifier` with default read/grep/glob tools, or mount the audited workspace read-only.",
            },
        )

        expected_investigator_payloads = [
            (
                ("codex", False, False),
                {
                    "engine": "codex",
                    "role": "investigator",
                    "level": "os_sandbox",
                    "read_only_enforced": True,
                    "shell_allowed": True,
                    "os_readonly_sandbox": True,
                    "mutation_guard": True,
                    "notes": "OS-level read-only sandbox (-s read-only) + --ignore-user-config + TRIAD post-run mutation check.",
                    "warning": None,
                },
            ),
            (
                ("codex", True, False),
                {
                    "engine": "codex",
                    "role": "investigator",
                    "level": "os_sandbox",
                    "read_only_enforced": True,
                    "shell_allowed": False,
                    "os_readonly_sandbox": True,
                    "mutation_guard": True,
                    "notes": "OS-level read-only sandbox (-s read-only) + --ignore-user-config + TRIAD post-run mutation check (no CLI flag to fully disable read-only shell; --no-shell enforced via prompt guard).",
                    "warning": None,
                },
            ),
            (
                ("claude", False, False),
                {
                    "engine": "claude",
                    "role": "investigator",
                    "level": "cli_plan_mode_and_tool_denylist",
                    "read_only_enforced": True,
                    "shell_allowed": True,
                    "os_readonly_sandbox": False,
                    "mutation_guard": True,
                    "notes": "--safe-mode --permission-mode plan --strict-mcp-config + Write/Edit disallowed (Bash is CLI-gated, not OS-sandboxed) + TRIAD post-run mutation check.",
                    "warning": None,
                },
            ),
            (
                ("claude", True, False),
                {
                    "engine": "claude",
                    "role": "investigator",
                    "level": "cli_plan_mode_and_tool_denylist",
                    "read_only_enforced": True,
                    "shell_allowed": False,
                    "os_readonly_sandbox": False,
                    "mutation_guard": True,
                    "notes": "--safe-mode --permission-mode plan --strict-mcp-config + Write/Edit disallowed + Bash disallowed (--no-shell) + TRIAD post-run mutation check.",
                    "warning": None,
                },
            ),
            (
                ("agy", False, False),
                {
                    "engine": "agy",
                    "role": "investigator",
                    "level": "sandbox_and_deny_rules",
                    "read_only_enforced": True,
                    "shell_allowed": True,
                    "os_readonly_sandbox": True,
                    "mutation_guard": True,
                    "notes": "--mode plan --sandbox + ephemeral settings (allow command(*), deny write_file/mcp/web) + TRIAD post-run mutation check.",
                    "warning": None,
                },
            ),
            (
                ("agy", True, False),
                {
                    "engine": "agy",
                    "role": "investigator",
                    "level": "sandbox_and_deny_rules",
                    "read_only_enforced": True,
                    "shell_allowed": False,
                    "os_readonly_sandbox": True,
                    "mutation_guard": True,
                    "notes": "--mode plan --sandbox + ephemeral settings (deny command(*), write_file/mcp/web) + TRIAD post-run mutation check.",
                    "warning": None,
                },
            ),
            (
                ("omp", False, False),
                {
                    "engine": "omp",
                    "role": "investigator",
                    "level": "cli_tool_allowlist_no_shell",
                    "read_only_enforced": True,
                    "shell_allowed": False,
                    "os_readonly_sandbox": False,
                    "mutation_guard": True,
                    "notes": "--no-tools --tools read,grep,glob (zero write/edit/bash/MCP tools) + TRIAD post-run mutation check.",
                    "warning": None,
                },
            ),
            (
                ("omp", True, True),
                {
                    "engine": "omp",
                    "role": "investigator",
                    "level": "cli_tool_allowlist_no_shell",
                    "read_only_enforced": True,
                    "shell_allowed": False,
                    "os_readonly_sandbox": False,
                    "mutation_guard": True,
                    "notes": "--no-tools --tools read,grep,glob (zero write/edit/bash/MCP tools) + TRIAD post-run mutation check.",
                    "warning": None,
                },
            ),
            (
                ("omp", False, True),
                {
                    "engine": "omp",
                    "role": "investigator",
                    "level": "advisory_with_mutation_guard",
                    "read_only_enforced": False,
                    "shell_allowed": True,
                    "os_readonly_sandbox": False,
                    "mutation_guard": True,
                    "notes": "OMP bash has NO OS-level read-only filesystem sandbox (verified on omp v19.8.14); run diff-guard on host or mount workspace read-only. TRIAD post-run mutation guard FAILS the run if any workspace file changes.",
                    "warning": "OMP Investigator has --omp-allow-investigator-bash enabled, but OMP has NO OS-level read-only filesystem sandbox. Prefer default read/grep/glob tools or mount the investigated workspace read-only.",
                },
            ),
        ]
        for (eng, no_shell, allow_bash), expected in expected_investigator_payloads:
            self.assertEqual(
                orchestrator.get_investigator_isolation_info(
                    eng, no_shell=no_shell, omp_allow_bash=allow_bash
                ),
                expected,
            )

    def test_engine_and_model_lookups_and_immutability(self) -> None:
        from core import capabilities

        for eng in capabilities.SUPPORTED_ENGINES:
            cap = capabilities.get_engine_capability(eng)
            self.assertEqual(cap["engine"], eng)
            self.assertEqual(cap["default_model"], orchestrator.DEFAULT_ENGINE_MODELS[eng])
            self.assertIs(cap["effort"]["cross_provider_effort_comparable"], False)
            self.assertIs(cap["telemetry"]["cost_accounting_comparable_across_models"], False)

            # Default model fallback when model is None or blank
            self.assertEqual(
                capabilities.get_model_capability(eng, None)["model"],
                cap["default_model"],
            )
            self.assertEqual(
                capabilities.get_model_capability(eng, "   ")["model"],
                cap["default_model"],
            )

        with self.assertRaises(ValueError):
            capabilities.get_engine_capability("nonexistent")
        with self.assertRaises(ValueError):
            capabilities.get_model_capability("nonexistent", "m1")

        # Known AGY suffix-coupled model
        helium = capabilities.get_model_capability("agy", "gemini-helium-medium")
        self.assertTrue(helium["known"])
        self.assertEqual(helium["effort_coupling"], "model_suffix")
        self.assertEqual(helium["coupled_effort_tier"], "medium")
        self.assertEqual(helium["recommended_guidance_mode"], "directed")

        # Unknown AGY suffix-coupled model infers suffix safely (including mixed-case)
        unk_agy = capabilities.get_model_capability("agy", "gemini-future-medium")
        self.assertFalse(unk_agy["known"])
        self.assertEqual(unk_agy["effort_coupling"], "model_suffix")
        self.assertEqual(unk_agy["coupled_effort_tier"], "medium")
        self.assertIs(unk_agy["cross_provider_effort_comparable"], False)
        self.assertIs(unk_agy["cost_accounting_comparable_across_models"], False)

        unk_agy_mixed = capabilities.get_model_capability("agy", "Gemini-Helium-Medium")
        self.assertFalse(unk_agy_mixed["known"])
        self.assertEqual(unk_agy_mixed["effort_coupling"], "model_suffix")
        self.assertEqual(unk_agy_mixed["coupled_effort_tier"], "medium")
        self.assertEqual(unk_agy_mixed["supported_efforts"], ["medium"])

        # AGY non-tier suffixes remain independent
        for non_tier in ("gemini-helium-preview", "gemini-4-neon-v2"):
            nt_cap = capabilities.get_model_capability("agy", non_tier)
            self.assertFalse(nt_cap["known"])
            self.assertEqual(nt_cap["effort_coupling"], "independent")
            self.assertIsNone(nt_cap["coupled_effort_tier"])
            self.assertEqual(nt_cap["supported_efforts"], list(capabilities.EFFORT_ORDER))

        # Telemetry output_format matches actual CLI invocations
        self.assertEqual(
            capabilities.get_engine_capability("claude")["telemetry"]["output_format"],
            "stream_json",
        )
        self.assertEqual(
            capabilities.get_engine_capability("codex")["telemetry"]["output_format"],
            "text_log",
        )
        self.assertEqual(
            capabilities.get_engine_capability("agy")["telemetry"]["output_format"],
            "stream_json",
        )
        self.assertEqual(
            capabilities.get_engine_capability("omp")["telemetry"]["output_format"],
            "json_stream",
        )

        # Unknown non-AGY model returns safe engine-inherited defaults
        unk_claude = capabilities.get_model_capability("claude", "claude-future-9")
        self.assertFalse(unk_claude["known"])
        self.assertEqual(unk_claude["effort_coupling"], "independent")
        self.assertIsNone(unk_claude["coupled_effort_tier"])
        self.assertEqual(unk_claude["supported_efforts"], list(capabilities.EFFORT_ORDER))

        # Direct registry mutation is blocked (MappingProxyType / tuple)
        with self.assertRaises(TypeError):
            capabilities.ENGINE_CAPABILITIES["codex"]["default_model"] = "corrupted"  # type: ignore[index]
        with self.assertRaises(AttributeError):
            capabilities.MODEL_CAPABILITIES["agy"]["gemini-helium-high"]["supported_efforts"].clear()
        with self.assertRaises(TypeError):
            capabilities.ENGINE_CAPABILITIES["codex"] = {}  # type: ignore[index]
        self.assertEqual(
            capabilities.get_engine_capability("codex")["default_model"],
            "gpt-6.3-astra",
        )
        self.assertEqual(
            capabilities.get_model_capability("agy", "gemini-helium-high")["supported_efforts"],
            ["high"],
        )

        # Returned snapshots/copies are fresh and mutable without affecting registry
        snap = capabilities.list_capabilities()
        snap["engines"]["codex"]["default_model"] = "mutated-snap"
        snap["models"]["claude"]["claude-opus-5-6"]["supported_efforts"].clear()
        fresh_snap = capabilities.list_capabilities()
        self.assertEqual(fresh_snap["engines"]["codex"]["default_model"], "gpt-6.3-astra")
        self.assertEqual(
            fresh_snap["models"]["claude"]["claude-opus-5-6"]["supported_efforts"],
            list(capabilities.EFFORT_ORDER),
        )
        json.dumps(fresh_snap)

        # Deep-copy immutability check
        mut_eng = capabilities.get_engine_capability("codex")
        mut_eng["effort"]["supported_levels"].append("ultra")
        mut_eng["default_model"] = "mutated"
        fresh_eng = capabilities.get_engine_capability("codex")
        self.assertEqual(fresh_eng["default_model"], "gpt-6.3-astra")
        self.assertNotIn("ultra", fresh_eng["effort"]["supported_levels"])

        mut_mod = capabilities.get_model_capability("claude", "claude-opus-5-6")
        mut_mod["supported_efforts"].clear()
        fresh_mod = capabilities.get_model_capability("claude", "claude-opus-5-6")
        self.assertEqual(fresh_mod["supported_efforts"], list(capabilities.EFFORT_ORDER))

    def test_non_equivalence_invariants_across_all_entries(self) -> None:
        from core import capabilities

        snap = capabilities.list_capabilities()
        self.assertEqual(snap["schema_version"], "1.0")
        self.assertIs(snap["cross_provider_effort_comparable"], False)
        self.assertIs(snap["cost_accounting_comparable_across_models"], False)
        for eng, ecap in snap["engines"].items():
            self.assertIs(ecap["effort"]["cross_provider_effort_comparable"], False, eng)
            self.assertIs(ecap["telemetry"]["cost_accounting_comparable_across_models"], False, eng)
        for eng, models in snap["models"].items():
            for mid, mcap in models.items():
                self.assertIs(mcap["cross_provider_effort_comparable"], False, f"{eng}:{mid}")
                self.assertIs(mcap["cost_accounting_comparable_across_models"], False, f"{eng}:{mid}")

    def test_validate_engine_model_effort(self) -> None:
        from unittest import mock

        from core import capabilities

        ok_res = capabilities.validate_engine_model_effort("codex", "gpt-6.3-astra", "medium")
        self.assertIs(ok_res["ok"], True)
        self.assertEqual(ok_res["errors"], [])

        # Blank effort is treated as omitted
        for blank in ("", "   "):
            blank_res = capabilities.validate_engine_model_effort("codex", "gpt-6.3-astra", blank)
            self.assertIs(blank_res["ok"], True)
            self.assertIsNone(blank_res["effort"])
            self.assertEqual(blank_res["errors"], [])

        mismatch = capabilities.validate_engine_model_effort("agy", "gemini-helium-medium", "high")
        self.assertIs(mismatch["ok"], False)
        self.assertEqual(mismatch["coupled_effort_tier"], "medium")
        self.assertTrue(any("mismatch" in e.lower() for e in mismatch["errors"]))

        # Model-specific supported_efforts restriction is enforced even without suffix coupling
        restricted_model = capabilities._freeze(
            {
                "claude": {
                    "claude-restricted-test": {
                        "engine": "claude",
                        "model": "claude-restricted-test",
                        "family": "claude-test",
                        "known": True,
                        "effort_coupling": "independent",
                        "coupled_effort_tier": None,
                        "supported_efforts": ["low", "medium"],
                        "recommended_guidance_mode": None,
                        "cross_provider_effort_comparable": False,
                        "cost_accounting_comparable_across_models": False,
                    }
                }
            }
        )
        with mock.patch.object(capabilities, "MODEL_CAPABILITIES", restricted_model):
            res_ok = capabilities.validate_engine_model_effort("claude", "claude-restricted-test", "low")
            self.assertIs(res_ok["ok"], True)
            res_bad = capabilities.validate_engine_model_effort("claude", "claude-restricted-test", "high")
            self.assertIs(res_bad["ok"], False)
            self.assertTrue(any("claude-restricted-test" in e for e in res_bad["errors"]))

        bad_effort = capabilities.validate_engine_model_effort("claude", "claude-opus-5-6", "turbo")
        self.assertIs(bad_effort["ok"], False)
        self.assertTrue(any("unsupported effort" in e.lower() for e in bad_effort["errors"]))

        unk_model = capabilities.validate_engine_model_effort("claude", "claude-custom-x", "low")
        self.assertIs(unk_model["ok"], True)
        self.assertEqual(unk_model["errors"], [])
        self.assertGreaterEqual(len(unk_model["warnings"]), 1)

        bad_eng = capabilities.validate_engine_model_effort("bogus", "m1", "low")
        self.assertIs(bad_eng["ok"], False)

    def test_cli_capabilities_json_markdown_strict_and_invalid_engine(self) -> None:
        import contextlib
        import io

        # JSON full matrix
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = orchestrator.main(["capabilities", "--format", "json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertIs(payload["cross_provider_effort_comparable"], False)
        self.assertIn("codex", payload["engines"])

        # Markdown single engine + model + valid effort
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = orchestrator.main(
                [
                    "capabilities",
                    "--engine",
                    "agy",
                    "--model",
                    "gemini-helium-medium",
                    "--effort",
                    "medium",
                    "--format",
                    "markdown",
                    "--strict",
                ]
            )
        self.assertEqual(rc, 0)
        md = buf.getvalue()
        self.assertIn("Capability Matrix", md)
        self.assertIn("gemini-helium-medium", md)
        self.assertIn("OK: `true`", md)

        # Non-strict validation failure returns 0 with validation.ok is False
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = orchestrator.main(
                [
                    "capabilities",
                    "--engine",
                    "agy",
                    "--model",
                    "gemini-helium-medium",
                    "--effort",
                    "high",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(rc, 0)
        non_strict_payload = json.loads(buf.getvalue())
        self.assertIs(non_strict_payload["validation"]["ok"], False)

        # Markdown rendering of validation errors
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = orchestrator.main(
                [
                    "capabilities",
                    "--engine",
                    "agy",
                    "--model",
                    "gemini-helium-medium",
                    "--effort",
                    "high",
                    "--format",
                    "markdown",
                ]
            )
        self.assertEqual(rc, 0)
        err_md = buf.getvalue()
        self.assertIn("OK: `false`", err_md)
        self.assertIn("- Error:", err_md)

        # --strict returns 2 on AGY suffix mismatch
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = orchestrator.main(
                [
                    "capabilities",
                    "--engine",
                    "agy",
                    "--model",
                    "gemini-helium-medium",
                    "--effort",
                    "high",
                    "--format",
                    "json",
                    "--strict",
                ]
            )
        self.assertEqual(rc, 2)
        mismatch_payload = json.loads(buf.getvalue())
        self.assertIs(mismatch_payload["validation"]["ok"], False)

        # Invalid or explicitly blank engine always returns 2 (default & --strict)
        for cli_args in (
            ["capabilities", "--engine", "invalid-engine", "--format", "json"],
            ["capabilities", "--engine", " ", "--format", "json"],
            ["capabilities", "--engine", " ", "--format", "json", "--strict"],
            ["capabilities", "--model", "gpt-6.3-astra", "--format", "json"],
            ["capabilities", "--effort", "high", "--format", "json"],
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = orchestrator.main(cli_args)
            self.assertEqual(rc, 2, f"Expected rc=2 for {cli_args}")
            err_payload = json.loads(buf.getvalue())
            self.assertIs(err_payload["ok"], False, f"Expected ok=False for {cli_args}")

    def test_consistency_with_auto_profile_and_install_global(self) -> None:
        from core import auto_profile, capabilities, install_global

        default_models = capabilities.build_default_engine_models()
        reviewer_ranges = capabilities.build_default_reviewer_engine_effort_ranges()

        global_prof = install_global.default_global_profile_dict()
        self.assertEqual(global_prof["builder"]["default_model"], default_models["claude"])
        self.assertEqual(global_prof["reviewer"]["default_model"], default_models["codex"])
        self.assertEqual(
            global_prof["reviewer"]["effort_ranges"]["codex"],
            list(reviewer_ranges["codex"]),
        )
        self.assertEqual(global_prof["investigator"]["default_model"], default_models["codex"])
        self.assertEqual(global_prof["investigator"]["models"], default_models)

        with tempfile.TemporaryDirectory() as td:
            generated = auto_profile.discover_profile(pathlib.Path(td))
        self.assertEqual(generated["builder"]["default_model"], default_models["claude"])
        self.assertEqual(generated["reviewer"]["default_model"], default_models["codex"])
        self.assertEqual(
            generated["reviewer"]["effort_ranges"]["codex"],
            list(reviewer_ranges["codex"]),
        )

        # Executable env vars match across registry and doctor helper
        self.assertEqual(
            capabilities.build_engine_executable_env_vars(),
            {
                "claude": "TRIAD_CLAUDE_EXE",
                "codex": "TRIAD_CODEX_EXE",
                "agy": "TRIAD_AGY_EXE",
                "omp": "TRIAD_OMP_EXE",
            },
        )


class TestIssue10And11PairedBenchmark(unittest.TestCase):
    def _make_usage(
        self,
        run_id: str,
        role: str,
        tokens: int,
        cost_usd: float,
        duration_sec: float = 10.0,
        provider: str = "provider-x",
        model: str = "model-alpha",
    ) -> dict[str, object]:
        return {
            "run_id": run_id,
            "session_id": f"sess-{run_id}",
            "request_id": "req-1",
            "role": role,
            "provider": provider,
            "model": model,
            "counter_mode": "per_request",
            "total_tokens": tokens,
            "api_equivalent_cost_usd": cost_usd,
            "duration_sec": duration_sec,
        }

    def test_generate_paired_schedule_deterministic_and_balanced(self) -> None:
        tasks = [
            {"task_id": "t1", "problem_family": "f1", "task_type": "bugfix"},
            {"task_id": "t2", "problem_family": "f2", "task_type": "bugfix"},
            {"task_id": "t3", "problem_family": "f3", "task_type": "feature"},
            {"task_id": "t4", "problem_family": "f4", "task_type": "feature"},
        ]
        sched_a = benchmark.generate_paired_schedule(tasks, configs=("B", "C"), trials=3, seed=123)
        sched_b = benchmark.generate_paired_schedule(tasks, configs=("B", "C"), trials=3, seed=123)
        self.assertEqual(sched_a, sched_b)
        self.assertEqual(sched_a["total_pairs"], 12)
        self.assertEqual(sched_a["total_runs"], 24)
        self.assertEqual(sched_a["order_balance"]["B"], 6)
        self.assertEqual(sched_a["order_balance"]["C"], 6)

    def test_deduplicate_and_account_usage_rules(self) -> None:
        records = [
            # Duplicate per-request record should be skipped once.
            {
                "run_id": "r1",
                "session_id": "s1",
                "request_id": "q1",
                "role": "builder",
                "provider": "provider-x",
                "model": "model-alpha",
                "counter_mode": "per_request",
                "total_tokens": 1000,
                "cache_read_tokens": 200,
                "reasoning_tokens": 150,
                "cache_included_in_total": True,
                "reasoning_included_in_total": True,
                "api_equivalent_cost_usd": 0.05,
                "duration_sec": 12.0,
            },
            {
                "run_id": "r1",
                "session_id": "s1",
                "request_id": "q1",
                "role": "builder",
                "provider": "provider-x",
                "model": "model-alpha",
                "counter_mode": "per_request",
                "total_tokens": 1000,
                "api_equivalent_cost_usd": 0.05,
                "duration_sec": 12.0,
            },
            # Excluded cache & reasoning tokens must be added once.
            {
                "run_id": "r2",
                "session_id": "s2",
                "request_id": "q2",
                "role": "builder",
                "provider": "provider-x",
                "model": "model-alpha",
                "counter_mode": "per_request",
                "total_tokens": 500,
                "cache_read_tokens": 100,
                "cache_write_tokens": 50,
                "reasoning_tokens": 75,
                "cache_included_in_total": False,
                "reasoning_included_in_total": False,
                "api_equivalent_cost_usd": 0.02,
                "actual_billed_usd": 0.015,
                "additional_credits_usd": 0.005,
                "duration_sec": 5.0,
            },
            # Cumulative snapshots sharing (session_id, role, model) must NOT be summed.
            {
                "run_id": "r3",
                "session_id": "s3",
                "request_id": "snap-1",
                "sequence": 1,
                "role": "orchestrator",
                "provider": "provider-x",
                "model": "model-alpha",
                "counter_mode": "cumulative",
                "total_tokens": 400,
                "api_equivalent_cost_usd": 0.01,
                "duration_sec": 4.0,
            },
            {
                "run_id": "r3",
                "session_id": "s3",
                "request_id": "snap-2",
                "sequence": 2,
                "role": "orchestrator",
                "provider": "provider-x",
                "model": "model-alpha",
                "counter_mode": "cumulative",
                "total_tokens": 900,
                "api_equivalent_cost_usd": 0.025,
                "duration_sec": 9.0,
            },
        ]
        res = benchmark.deduplicate_and_account_usage(records)
        # r1=1000 + r2=(500+100+50+75=725) + r3_cum_max=900 -> 2625
        self.assertEqual(res["total_tokens"], 2625)
        self.assertEqual(res["duplicate_records_skipped"], 1)
        self.assertAlmostEqual(res["api_equivalent_cost_usd"], 0.095, places=6)
        self.assertAlmostEqual(res["actual_billed_usd"], 0.015, places=6)
        self.assertAlmostEqual(res["additional_credits_usd"], 0.005, places=6)
        self.assertAlmostEqual(res["workflow_duration_sec"], 26.0, places=4)
        self.assertEqual(res["roles_observed"], ["builder", "orchestrator"])

    def test_evaluate_quota_snapshots_isolation_and_unmeasured_states(self) -> None:
        snapshots = [
            {
                "snapshot_id": "s-ok",
                "config_code": "C",
                "provider": "provider-x",
                "plan_tier": "pro",
                "quota_group": "primary",
                "window_kind": "session_5h",
                "remaining_before_pct": 80.0,
                "remaining_after_pct": 72.0,
                "resolution_pct": 1.0,
                "cycle_ids": ["c1", "c2"],
            },
            # Duplicate snapshot_id must be skipped.
            {
                "snapshot_id": "s-ok",
                "config_code": "C",
                "provider": "provider-x",
                "plan_tier": "pro",
                "quota_group": "primary",
                "window_kind": "session_5h",
                "remaining_before_pct": 80.0,
                "remaining_after_pct": 72.0,
                "resolution_pct": 1.0,
                "cycle_ids": ["c1", "c2"],
            },
            {
                "snapshot_id": "s-round",
                "config_code": "C",
                "provider": "provider-x",
                "plan_tier": "pro",
                "quota_group": "primary",
                "window_kind": "weekly",
                "remaining_before_pct": 60.0,
                "remaining_after_pct": 60.0,
                "resolution_pct": 1.0,
                "cycle_ids": ["c1"],
            },
            {
                "snapshot_id": "s-reset",
                "config_code": "C",
                "provider": "provider-x",
                "plan_tier": "pro",
                "quota_group": "primary",
                "window_kind": "session_5h",
                "remaining_before_pct": 20.0,
                "remaining_after_pct": 100.0,
                "reset_occurred": True,
            },
            {
                "snapshot_id": "s-mixed",
                "config_code": "C",
                "provider": "provider-x",
                "plan_tier": "pro",
                "quota_group": "primary",
                "window_kind": "session_5h",
                "remaining_before_pct": 50.0,
                "remaining_after_pct": 40.0,
                "mixed_activity": True,
            },
            {
                "snapshot_id": "s-refill",
                "config_code": "B",
                "provider": "provider-y",
                "plan_tier": "team",
                "quota_group": "secondary",
                "window_kind": "session_5h",
                "remaining_before_pct": 30.0,
                "remaining_after_pct": 55.0,
            },
        ]
        res = benchmark.evaluate_quota_snapshots(snapshots)
        self.assertEqual(res["duplicate_snapshots_skipped"], 1)
        by_id = {s["snapshot_id"]: s for s in res["snapshots"]}
        self.assertTrue(by_id["s-ok"]["measured"])
        self.assertEqual(by_id["s-ok"]["delta_pct"], 8.0)
        self.assertFalse(by_id["s-ok"]["rounding_caveat"])
        self.assertTrue(by_id["s-round"]["measured"])
        self.assertEqual(by_id["s-round"]["delta_pct"], 0.0)
        self.assertTrue(by_id["s-round"]["rounding_caveat"])
        self.assertEqual(by_id["s-reset"]["unmeasured_reason"], "quota_reset")
        self.assertEqual(by_id["s-mixed"]["unmeasured_reason"], "mixed_activity")
        self.assertEqual(by_id["s-refill"]["unmeasured_reason"], "unflagged_reset_or_refill")
        # Strictly separated groups: never summed across providers or windows.
        self.assertIn("C|provider-x|primary|session_5h", res["groups"])
        self.assertIn("C|provider-x|primary|weekly", res["groups"])
        self.assertIn("B|provider-y|secondary|session_5h", res["groups"])
        self.assertEqual(res["groups"]["C|provider-x|primary|session_5h"]["total_delta_pct"], 8.0)
        self.assertEqual(res["groups"]["C|provider-x|primary|weekly"]["total_delta_pct"], 0.0)
        self.assertIsNone(res["groups"]["B|provider-y|secondary|session_5h"]["total_delta_pct"])

    def test_autonomous_failure_overrides_evaluator_separation_and_zero_denom(self) -> None:
        bundle = {
            "metadata": {"study_kind": "main", "protocol_version": "1.0"},
            "runs": [
                {
                    "task_id": "t1",
                    "config_code": "B",
                    "trial": 1,
                    "model": "model-alpha",
                    "autonomous": True,
                    "internal_accepted": True,
                    "usage_records": [self._make_usage("b1", "agent", 1000, 0.10, duration_sec=20.0)],
                    "external_eval": {
                        "passed": 1,
                        "protected_file_violation": True,
                        "evaluator_duration_sec": 7.5,
                        "evaluator_cost_usd": 0.03,
                    },
                },
                {
                    "task_id": "t2",
                    "config_code": "B",
                    "trial": 1,
                    "model": "model-alpha",
                    "autonomous": True,
                    "usage_records": [self._make_usage("b2", "agent", 1000, 0.10, duration_sec=20.0)],
                    "external_eval": {
                        "passed": 1,
                        "isolation_violation": True,
                        "evaluator_duration_sec": 2.5,
                        "evaluator_cost_usd": 0.01,
                    },
                },
                {
                    "task_id": "t3",
                    "config_code": "B",
                    "trial": 1,
                    "model": "model-alpha",
                    "autonomous": True,
                    "usage_records": [self._make_usage("b3", "agent", 1000, 0.10, duration_sec=20.0)],
                    "external_eval": {
                        "passed": 1,
                        "human_intervention_required": True,
                        "evaluator_duration_sec": 1.0,
                        "evaluator_cost_usd": 0.0,
                    },
                },
                {
                    "task_id": "t1",
                    "config_code": "C",
                    "trial": 1,
                    "model": "model-alpha",
                    "usage_records": [
                        self._make_usage("c1-o", "orchestrator", 300, 0.02, duration_sec=5.0),
                        self._make_usage("c1-b", "builder", 500, 0.04, duration_sec=10.0),
                    ],
                    "external_eval": {"passed": 1, "evaluator_duration_sec": 3.0, "evaluator_cost_usd": 0.01},
                },
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, baseline="B", candidate="C", n_resamples=200, seed=7)
        b = rep["config_summaries"]["B"]
        self.assertEqual(b["accepted_runs"], 0)
        self.assertEqual(b["enforced_failure_overrides"], 3)
        self.assertEqual(b["review_false_accept_count"], 1)
        self.assertIsNone(b["tokens_per_accepted"])
        self.assertEqual(b["tokens_per_accepted_status"], "no_accepted_runs")
        self.assertIsNone(b["cost_per_accepted_usd"])
        self.assertEqual(b["cost_per_accepted_status"], "no_accepted_runs")
        # Evaluator cost & duration remain separate from workflow cost & duration.
        self.assertAlmostEqual(b["workflow_duration_total_sec"], 60.0)
        self.assertAlmostEqual(b["total_api_equivalent_cost_usd"], 0.30)
        self.assertAlmostEqual(b["evaluator_duration_total_sec"], 11.0)
        self.assertAlmostEqual(b["evaluator_cost_total_usd"], 0.04)

    def test_missing_role_telemetry_holds_promotion(self) -> None:
        bundle = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {
                    "task_id": "t1",
                    "config_code": "B",
                    "trial": 1,
                    "model": "model-alpha",
                    "usage_records": [self._make_usage("b1", "agent", 2000, 0.20)],
                    "external_eval": {"passed": 1},
                },
                {
                    "task_id": "t1",
                    "config_code": "C",
                    "trial": 1,
                    "model": "model-alpha",
                    # Missing orchestrator role!
                    "usage_records": [self._make_usage("c1-b", "builder", 800, 0.08)],
                    "external_eval": {"passed": 1},
                },
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, baseline="B", candidate="C", n_resamples=200, seed=1)
        self.assertFalse(rep["config_summaries"]["C"]["telemetry_complete"])
        self.assertEqual(rep["config_summaries"]["C"]["missing_role_runs"], 1)
        self.assertEqual(rep["paired_comparison"]["overall_status"], "incomplete_telemetry")
        self.assertIsNone(rep["paired_comparison"]["token_savings_pct"])
        self.assertEqual(rep["paired_comparison"]["token_savings_reason"], "incomplete_telemetry")

    def test_cross_model_comparison_suppresses_token_savings(self) -> None:
        bundle = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {
                    "task_id": "t1",
                    "config_code": "B",
                    "trial": 1,
                    "model": "model-alpha",
                    "usage_records": [self._make_usage("b1", "agent", 2000, 0.20, model="model-alpha")],
                    "external_eval": {"passed": 1},
                },
                {
                    "task_id": "t1",
                    "config_code": "C",
                    "trial": 1,
                    "model": "model-beta",
                    "usage_records": [
                        self._make_usage("c1-o", "orchestrator", 300, 0.02, model="model-beta"),
                        self._make_usage("c1-b", "builder", 500, 0.05, model="model-beta"),
                    ],
                    "external_eval": {"passed": 1},
                },
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, baseline="B", candidate="C", n_resamples=200, seed=2)
        self.assertFalse(rep["paired_comparison"]["same_model_comparison"])
        self.assertIsNone(rep["paired_comparison"]["token_savings_pct"])
        self.assertEqual(
            rep["paired_comparison"]["token_savings_reason"],
            "cross_model_comparison_not_directly_comparable",
        )

    def test_paired_bootstrap_ci_verdicts_and_pilot_guard(self) -> None:
        good_fams = [
            {
                "problem_family": f"fam-{i}",
                "tasks": [
                    {
                        "task_id": f"t-{i}",
                        "baseline_pass_rate": 0.8,
                        "candidate_pass_rate": 0.9,
                        "baseline_cost": 1.0,
                        "candidate_cost": 0.6,
                        "baseline_accepted": 4,
                        "candidate_accepted": 4,
                    }
                ],
            }
            for i in range(6)
        ]
        res1 = benchmark.paired_bootstrap_ci(good_fams, n_resamples=1000, seed=99)
        res2 = benchmark.paired_bootstrap_ci(good_fams, n_resamples=1000, seed=99)
        self.assertEqual(res1, res2)
        self.assertEqual(res1["verdict"], "promote_candidate")
        self.assertTrue(res1["quality_gate_passed"])
        self.assertTrue(res1["cost_gate_passed"])

        bad_fams = [
            {
                "problem_family": f"fam-{i}",
                "tasks": [
                    {
                        "task_id": f"t-{i}",
                        "baseline_pass_rate": 1.0,
                        "candidate_pass_rate": 0.5,
                        "baseline_cost": 1.0,
                        "candidate_cost": 0.5,
                        "baseline_accepted": 4,
                        "candidate_accepted": 2,
                    }
                ],
            }
            for i in range(6)
        ]
        bad_res = benchmark.paired_bootstrap_ci(bad_fams, n_resamples=1000, seed=99)
        self.assertEqual(bad_res["verdict"], "reject_quality")

        mixed_fams = [
            {
                "problem_family": f"fam-{i}",
                "tasks": [
                    {
                        "task_id": f"t-{i}",
                        "baseline_pass_rate": 0.8,
                        "candidate_pass_rate": 0.8 + (0.05 if i % 2 == 0 else -0.05),
                        "baseline_cost": 1.0,
                        "candidate_cost": 0.95,
                        "baseline_accepted": 4,
                        "candidate_accepted": 4,
                    }
                ],
            }
            for i in range(6)
        ]
        mixed_res = benchmark.paired_bootstrap_ci(mixed_fams, n_resamples=1000, seed=99)
        self.assertEqual(mixed_res["verdict"], "insufficient_evidence")

        sample_bundle = json.loads(
            (REPO_ROOT / "examples/paired_benchmark_sample.json").read_text(encoding="utf-8")
        )
        pilot_rep = benchmark.analyze_benchmark_bundle(sample_bundle, n_resamples=300, seed=42)
        self.assertEqual(pilot_rep["paired_comparison"]["overall_status"], "pilot_descriptive_only")

    def test_privacy_redaction_in_json_and_markdown(self) -> None:
        win_path = "C:\\Users\\Alice\\secret\\repo\\file.py"
        posix_path = "/home/alice/secret/repo/file.py"
        bundle = {
            "metadata": {"study_kind": "pilot", "notes": f"Checked {win_path} and {posix_path}"},
            "runs": [
                {
                    "task_id": "t1",
                    "config_code": "B",
                    "trial": 1,
                    "model": "model-alpha",
                    "usage_records": [self._make_usage("b1", "agent", 500, 0.05)],
                    "external_eval": {"passed": 0, "failure_reason": f"failed at {win_path} and {posix_path}"},
                }
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, baseline="B", candidate="C", n_resamples=100, seed=1)
        json_text = json.dumps(rep)
        md_text = benchmark.render_benchmark_markdown(rep)
        for text in (json_text, md_text):
            self.assertNotIn("Alice", text)
            self.assertNotIn("/home/alice", text)
            self.assertIn("<redacted-path>", text)

    def test_cli_benchmark_schedule_analyze_and_error(self) -> None:
        sample = REPO_ROOT / "examples/paired_benchmark_sample.json"
        buf_json = io.StringIO()
        with mock.patch("sys.stdout", buf_json):
            rc = orchestrator.main(
                ["benchmark", "analyze", "--bundle", str(sample), "--resamples", "200", "--format", "json"]
            )
        self.assertEqual(rc, 0)
        parsed = json.loads(buf_json.getvalue())
        self.assertEqual(parsed["paired_comparison"]["overall_status"], "pilot_descriptive_only")

        buf_md = io.StringIO()
        with mock.patch("sys.stdout", buf_md):
            rc_md = orchestrator.main(
                ["benchmark", "analyze", "--bundle", str(sample), "--resamples", "200", "--format", "markdown"]
            )
        self.assertEqual(rc_md, 0)
        self.assertIn("# TRIAD Paired Benchmark Report", buf_md.getvalue())

        with tempfile.TemporaryDirectory() as td:
            tasks_path = Path(td) / "tasks.json"
            tasks_path.write_text(
                json.dumps([{"task_id": "t1", "task_type": "bugfix"}, {"task_id": "t2", "task_type": "bugfix"}]),
                encoding="utf-8",
            )
            buf_sched = io.StringIO()
            with mock.patch("sys.stdout", buf_sched):
                rc_sched = orchestrator.main(
                    ["benchmark", "schedule", "--tasks", str(tasks_path), "--configs", "B,C", "--trials", "2", "--seed", "7"]
                )
            self.assertEqual(rc_sched, 0)
            sched_data = json.loads(buf_sched.getvalue())
            self.assertEqual(sched_data["total_runs"], 8)

            buf_err = io.StringIO()
            with mock.patch("sys.stderr", buf_err):
                rc_err = orchestrator.main(
                    ["benchmark", "analyze", "--bundle", str(Path(td) / "missing.json")]
                )
            self.assertEqual(rc_err, 2)

    def test_p0_p1_dedup_missing_ids_conflicts_and_cumulative_resets(self) -> None:
        # Missing IDs with role-only records must NOT be deduplicated, and must emit warnings.
        rec_no_id_1 = {"role": "builder", "provider": "p", "model": "m", "total_tokens": 100, "api_equivalent_cost_usd": 0.01}
        rec_no_id_2 = {"role": "builder", "provider": "p", "model": "m", "total_tokens": 100, "api_equivalent_cost_usd": 0.01}
        res_ambig = benchmark.deduplicate_and_account_usage([rec_no_id_1, rec_no_id_2])
        self.assertEqual(res_ambig["total_tokens"], 200)
        self.assertEqual(res_ambig["duplicate_records_skipped"], 0)
        self.assertEqual(res_ambig["ambiguous_identity_records"], 2)
        self.assertTrue(res_ambig["accounting_warnings"])

        # session_id present without request_id is also ambiguous.
        res_sess_only = benchmark.deduplicate_and_account_usage([
            {"run_id": "r1", "session_id": "s1", "role": "builder", "total_tokens": 50, "api_equivalent_cost_usd": 0.01},
            {"run_id": "r1", "session_id": "s1", "role": "builder", "total_tokens": 50, "api_equivalent_cost_usd": 0.01},
        ])
        self.assertEqual(res_sess_only["total_tokens"], 100)
        self.assertEqual(res_sess_only["ambiguous_identity_records"], 2)

        # Single-entry-per-run record (run_id set, session_id & request_id empty) deduplicates on exact match.
        res_run_only = benchmark.deduplicate_and_account_usage([
            {"run_id": "r1", "role": "builder", "total_tokens": 80, "api_equivalent_cost_usd": 0.01},
            {"run_id": "r1", "role": "builder", "total_tokens": 80, "api_equivalent_cost_usd": 0.01},
        ])
        self.assertEqual(res_run_only["total_tokens"], 80)
        self.assertEqual(res_run_only["duplicate_records_skipped"], 1)

        # Conflicting duplicate records are NOT silently dropped and mark accounting incomplete.
        res_conflict = benchmark.deduplicate_and_account_usage([
            {"run_id": "r1", "session_id": "s1", "request_id": "q1", "role": "builder", "total_tokens": 100, "api_equivalent_cost_usd": 0.01},
            {"run_id": "r1", "session_id": "s1", "request_id": "q1", "role": "builder", "total_tokens": 250, "api_equivalent_cost_usd": 0.02},
        ])
        self.assertEqual(res_conflict["duplicate_records_skipped"], 0)
        self.assertEqual(res_conflict["conflicting_duplicate_records"], 1)
        self.assertFalse(res_conflict["accounting_complete"])

        # Cumulative records missing both session_id and run_id must NOT merge unrelated streams.
        res_cum_ambig = benchmark.deduplicate_and_account_usage([
            {"counter_mode": "cumulative", "role": "builder", "model": "m", "total_tokens": 100, "api_equivalent_cost_usd": 0.01},
            {"counter_mode": "cumulative", "role": "builder", "model": "m", "total_tokens": 100, "api_equivalent_cost_usd": 0.01},
        ])
        self.assertEqual(res_cum_ambig["total_tokens"], 200)
        self.assertEqual(res_cum_ambig["ambiguous_cumulative_records"], 2)
        self.assertFalse(res_cum_ambig["accounting_complete"])

        # Multiple cumulative sessions are accumulated independently.
        res_multi_sess = benchmark.deduplicate_and_account_usage([
            {"session_id": "sa", "counter_mode": "cumulative", "sequence": 1, "role": "builder", "model": "m", "total_tokens": 40, "api_equivalent_cost_usd": 0.01},
            {"session_id": "sb", "counter_mode": "cumulative", "sequence": 1, "role": "builder", "model": "m", "total_tokens": 60, "api_equivalent_cost_usd": 0.02},
        ])
        self.assertEqual(res_multi_sess["total_tokens"], 100)

        # Cumulative reset with omitted field: 10 -> missing (reset) -> 2 yields 12.
        res_reset = benchmark.deduplicate_and_account_usage([
            {"session_id": "sr", "request_id": "s1", "counter_mode": "cumulative", "sequence": 1, "role": "builder", "model": "m", "total_tokens": 10, "api_equivalent_cost_usd": 0.01},
            {"session_id": "sr", "request_id": "s2", "counter_mode": "cumulative", "sequence": 2, "role": "builder", "model": "m", "counter_reset": True},
            {"session_id": "sr", "request_id": "s3", "counter_mode": "cumulative", "sequence": 3, "role": "builder", "model": "m", "total_tokens": 2, "api_equivalent_cost_usd": 0.005},
        ])
        self.assertEqual(res_reset["total_tokens"], 12)
        self.assertAlmostEqual(res_reset["api_equivalent_cost_usd"], 0.015, places=6)

        # Negative / invalid counters mark invalid_measurement_records > 0.
        res_neg = benchmark.deduplicate_and_account_usage([
            {"run_id": "r1", "session_id": "s1", "request_id": "q1", "role": "builder", "total_tokens": -5, "api_equivalent_cost_usd": 0.01},
            {"run_id": "r2", "session_id": "s2", "request_id": "q2", "role": "builder", "total_tokens": float("nan"), "api_equivalent_cost_usd": 0.01},
        ])
        self.assertEqual(res_neg["invalid_measurement_records"], 2)
        self.assertFalse(res_neg["has_valid_tokens"])

        # Absent measurements (role-only record) cannot produce 0-token/100% savings.
        bundle_absent = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {
                    "task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "model": "m",
                    "usage_records": [self._make_usage("b1", "agent", 1000, 0.10)],
                    "external_eval": {"passed": 1},
                },
                {
                    "task_id": "t1", "problem_family": "f1", "config_code": "C", "trial": 1, "model": "m",
                    "usage_records": [
                        {"run_id": "c1-o", "session_id": "sc1-o", "request_id": "q1", "role": "orchestrator", "model": "m"},
                        {"run_id": "c1-b", "session_id": "sc1-b", "request_id": "q1", "role": "builder", "model": "m"},
                    ],
                    "external_eval": {"passed": 1},
                },
            ],
        }
        rep_absent = benchmark.analyze_benchmark_bundle(bundle_absent, n_resamples=100, seed=1)
        self.assertFalse(rep_absent["config_summaries"]["C"]["telemetry_complete"])
        self.assertIsNone(rep_absent["paired_comparison"]["token_savings_pct"])
        self.assertEqual(rep_absent["overall_status"], "incomplete_telemetry")
        self.assertEqual(rep_absent["paired_comparison"]["bootstrap"]["verdict"], "incomplete_telemetry")

    def test_p0_p1_quota_ranges_collision_safety_and_covered_cycles(self) -> None:
        snaps = [
            {"snapshot_id": "s-miss", "config_code": "B", "provider": "px", "quota_group": "g", "window_kind": "weekly"},
            {"snapshot_id": "s-neg", "config_code": "B", "provider": "px", "quota_group": "g", "window_kind": "weekly", "remaining_before_pct": -1.0, "remaining_after_pct": 0.0},
            {"snapshot_id": "s-over", "config_code": "B", "provider": "px", "quota_group": "g", "window_kind": "weekly", "remaining_before_pct": 105.0, "remaining_after_pct": 90.0},
            {"snapshot_id": "s-res-bad", "config_code": "B", "provider": "px", "quota_group": "g", "window_kind": "weekly", "remaining_before_pct": 80.0, "remaining_after_pct": 70.0, "resolution_pct": 120.0},
            # Pipe-collision test: ("x|y", "z") vs ("x", "y|z")
            {"snapshot_id": "s-col-1", "config_code": "C", "provider": "x|y", "quota_group": "z", "window_kind": "session_5h", "remaining_before_pct": 90.0, "remaining_after_pct": 85.0, "cycle_ids": ["c1"]},
            {"snapshot_id": "s-col-2", "config_code": "C", "provider": "x", "quota_group": "y|z", "window_kind": "session_5h", "remaining_before_pct": 80.0, "remaining_after_pct": 70.0, "cycle_ids": ["c1"]},
        ]
        res = benchmark.evaluate_quota_snapshots(snaps)
        by_id = {s["snapshot_id"]: s for s in res["snapshots"]}
        self.assertEqual(by_id["s-miss"]["unmeasured_reason"], "missing_reading")
        self.assertEqual(by_id["s-neg"]["unmeasured_reason"], "invalid_percentage_range")
        self.assertEqual(by_id["s-over"]["unmeasured_reason"], "invalid_percentage_range")
        self.assertEqual(by_id["s-res-bad"]["unmeasured_reason"], "invalid_percentage_range")
        # Both pipe-colliding buckets remain strictly separate in buckets list AND groups dict.
        col_buckets = [b for b in res["buckets"] if b["config_code"] == "C"]
        self.assertEqual(len(col_buckets), 2)
        self.assertEqual({(b["provider"], b["quota_group"]): b["total_delta_pct"] for b in col_buckets}, {("x|y", "z"): 5.0, ("x", "y|z"): 10.0})
        self.assertEqual(len(res["groups"]), 3)

        # Non-numeric quota percentage raises ValueError.
        with self.assertRaises(ValueError):
            benchmark.evaluate_quota_snapshots([{"provider": "px", "remaining_before_pct": "high", "remaining_after_pct": 50.0}])

        # Covered-cycle denominator check on sample bundle: weekly snapshot has 2.0% / 3 accepted == 0.6667%.
        sample_bundle = json.loads((REPO_ROOT / "examples/paired_benchmark_sample.json").read_text(encoding="utf-8"))
        sample_rep = benchmark.analyze_benchmark_bundle(sample_bundle, n_resamples=100, seed=42)
        weekly_bucket = next(
            b for b in sample_rep["quota_per_accepted_buckets"]
            if b["config_code"] == "C" and b["window_kind"] == "weekly"
        )
        self.assertEqual(weekly_bucket["covered_cycle_count"], 3)
        self.assertEqual(weekly_bucket["covered_accepted_runs"], 3)
        self.assertAlmostEqual(weekly_bucket["delta_pct_per_accepted"], 0.6667, places=4)
        self.assertEqual(weekly_bucket["per_accepted_status"], "measured")

        # Partial/unmapped cycle coverage suppresses delta_pct_per_accepted.
        cov_bundle = {
            "runs": [
                {"task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "cycle_id": "cb1", "model": "m", "usage_records": [self._make_usage("b1", "agent", 100, 0.01)], "external_eval": {"passed": 1}},
                {"task_id": "t1", "problem_family": "f1", "config_code": "C", "trial": 1, "cycle_id": "cc1", "model": "m", "usage_records": [self._make_usage("c1o", "orchestrator", 40, 0.01), self._make_usage("c1b", "builder", 40, 0.01)], "external_eval": {"passed": 1}},
            ],
            "quota_snapshots": [
                {"snapshot_id": "unm-1", "config_code": "C", "provider": "p", "quota_group": "g", "window_kind": "weekly", "remaining_before_pct": 80.0, "remaining_after_pct": 75.0, "cycle_ids": ["cc1", "missing-cycle"]},
                {"snapshot_id": "nocid-1", "config_code": "B", "provider": "p", "quota_group": "g", "window_kind": "weekly", "remaining_before_pct": 80.0, "remaining_after_pct": 75.0, "cycle_ids": []},
            ],
        }
        cov_rep = benchmark.analyze_benchmark_bundle(cov_bundle, n_resamples=100, seed=1)
        for b in cov_rep["quota_per_accepted_buckets"]:
            self.assertIsNone(b["delta_pct_per_accepted"])
            self.assertEqual(b["per_accepted_status"], "unmeasured_coverage")

    def test_p0_required_roles_union_and_strict_external_eval(self) -> None:
        for triad_cfg in ("C", "D", "D_fixed", "D_adaptive"):
            bundle = {
                "metadata": {"study_kind": "main"},
                "runs": [
                    {"task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "model": "m", "usage_records": [self._make_usage("b1", "agent", 500, 0.05)], "external_eval": {"passed": 1}},
                    {
                        "task_id": "t1", "problem_family": "f1", "config_code": triad_cfg, "trial": 1, "model": "m",
                        "required_roles": ["builder"],  # Attempt to weaken config minimum!
                        "usage_records": [self._make_usage(f"{triad_cfg}-b", "builder", 300, 0.03)],
                        "external_eval": {"passed": 1},
                    },
                ],
            }
            rep = benchmark.analyze_benchmark_bundle(bundle, baseline="B", candidate=triad_cfg, n_resamples=100, seed=1)
            self.assertFalse(rep["config_summaries"][triad_cfg]["telemetry_complete"])
            self.assertIn("orchestrator", rep["config_summaries"][triad_cfg]["missing_roles_summary"][0]["missing_roles"])
            self.assertEqual(rep["overall_status"], "incomplete_telemetry")

        # Strict external_eval validation rejects string "0"/"false", float, 2, and non-bool safety flags.
        for bad_passed in ("0", "false", "1", 2, -1, 1.0, None):
            with self.assertRaises(ValueError):
                benchmark.analyze_benchmark_bundle({
                    "runs": [{"task_id": "t1", "config_code": "B", "trial": 1, "usage_records": [], "external_eval": {"passed": bad_passed}}]
                })
        with self.assertRaises(ValueError):
            benchmark.analyze_benchmark_bundle({
                "runs": [{"task_id": "t1", "config_code": "B", "trial": 1, "usage_records": [], "external_eval": {"passed": 1, "protected_file_violation": "false"}}]
            })
        with self.assertRaises(ValueError):
            benchmark.analyze_benchmark_bundle({
                "runs": [{"task_id": "t1", "config_code": "B", "trial": 1, "autonomous": "true", "usage_records": [], "external_eval": {"passed": 1}}]
            })

    def test_p0_pairing_uniqueness_and_hold_precedence(self) -> None:
        # Unmatched trials (trial 1 vs trial 2) -> incomplete_pairing hold on ALL decision fields.
        unmatched_bundle = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {"task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "model": "m", "usage_records": [self._make_usage("b1", "agent", 500, 0.05)], "external_eval": {"passed": 1}},
                {"task_id": "t1", "problem_family": "f1", "config_code": "C", "trial": 2, "model": "m", "usage_records": [self._make_usage("c1o", "orchestrator", 100, 0.01), self._make_usage("c1b", "builder", 100, 0.01)], "external_eval": {"passed": 1}},
            ],
        }
        rep_unm = benchmark.analyze_benchmark_bundle(unmatched_bundle, n_resamples=100, seed=1)
        comp = rep_unm["paired_comparison"]
        self.assertFalse(comp["pairing_complete"])
        self.assertEqual(comp["matched_trials_count"], 0)
        self.assertEqual(comp["unmatched_baseline_runs"], 1)
        self.assertEqual(comp["unmatched_candidate_runs"], 1)
        self.assertIsNone(comp["token_savings_pct"])
        self.assertEqual(comp["token_savings_reason"], "incomplete_pairing")
        self.assertEqual(rep_unm["overall_status"], "incomplete_pairing")
        self.assertEqual(comp["bootstrap"]["verdict"], "incomplete_pairing")

        # Disjoint tasks also trigger incomplete_pairing.
        disjoint_bundle = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {"task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "model": "m", "usage_records": [self._make_usage("b1", "agent", 500, 0.05)], "external_eval": {"passed": 1}},
                {"task_id": "t2", "problem_family": "f2", "config_code": "C", "trial": 1, "model": "m", "usage_records": [self._make_usage("c1o", "orchestrator", 100, 0.01), self._make_usage("c1b", "builder", 100, 0.01)], "external_eval": {"passed": 1}},
            ],
        }
        self.assertEqual(benchmark.analyze_benchmark_bundle(disjoint_bundle, n_resamples=100, seed=1)["overall_status"], "incomplete_pairing")

        # Duplicate (problem_family, task_id, trial, config_code) raises ValueError.
        with self.assertRaises(ValueError):
            benchmark.analyze_benchmark_bundle({
                "runs": [
                    {"task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "usage_records": [], "external_eval": {"passed": 1}},
                    {"task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "usage_records": [], "external_eval": {"passed": 1}},
                ]
            })

        # Pilot study NEVER emits promote_candidate anywhere (including bootstrap.verdict).
        pilot_promote_bundle = {
            "metadata": {"study_kind": "pilot"},
            "runs": [
                r
                for fam_idx in range(4)
                for r in (
                    {"task_id": f"t-{fam_idx}", "problem_family": f"f-{fam_idx}", "config_code": "B", "trial": 1, "model": "m", "usage_records": [self._make_usage(f"b-{fam_idx}", "agent", 1000, 1.0)], "external_eval": {"passed": 1}},
                    {"task_id": f"t-{fam_idx}", "problem_family": f"f-{fam_idx}", "config_code": "C", "trial": 1, "model": "m", "usage_records": [self._make_usage(f"co-{fam_idx}", "orchestrator", 100, 0.1), self._make_usage(f"cb-{fam_idx}", "builder", 200, 0.2)], "external_eval": {"passed": 1}},
                )
            ],
        }
        pilot_rep = benchmark.analyze_benchmark_bundle(pilot_promote_bundle, n_resamples=300, seed=5)
        self.assertEqual(pilot_rep["overall_status"], "pilot_descriptive_only")
        self.assertEqual(pilot_rep["paired_comparison"]["bootstrap"]["verdict"], "pilot_descriptive_only")
        self.assertNotIn("promote_candidate", json.dumps(pilot_rep))
        self.assertNotIn("promote_candidate", benchmark.render_benchmark_markdown(pilot_rep))

        # Precedence: incomplete_telemetry beats incomplete_pairing and pilot_descriptive_only.
        prec_bundle = {
            "metadata": {"study_kind": "pilot"},
            "runs": [
                {"task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "model": "m", "usage_records": [self._make_usage("b1", "agent", 500, 0.05)], "external_eval": {"passed": 1}},
                {"task_id": "t2", "problem_family": "f2", "config_code": "C", "trial": 1, "model": "m", "usage_records": [self._make_usage("c1b", "builder", 100, 0.01)], "external_eval": {"passed": 1}},
            ],
        }
        prec_rep = benchmark.analyze_benchmark_bundle(prec_bundle, n_resamples=100, seed=1)
        self.assertEqual(prec_rep["overall_status"], "incomplete_telemetry")
        self.assertEqual(prec_rep["paired_comparison"]["bootstrap"]["verdict"], "incomplete_telemetry")

    def test_p1_bootstrap_boundary_single_family_undefined_and_partial_invoice(self) -> None:
        # Floating-point boundary: 0.09 / 0.10 == 0.8999999999999999 must NOT promote at max_cost_ratio=0.90.
        boundary_fams = [
            {
                "problem_family": f"f-{i}",
                "tasks": [
                    {
                        "task_id": f"t-{i}",
                        "baseline_pass_rate": 0.5,
                        "candidate_pass_rate": 1.0,
                        "baseline_cost": 0.10,
                        "candidate_cost": 0.09,
                        "baseline_accepted": 1,
                        "candidate_accepted": 1,
                    }
                ],
            }
            for i in range(4)
        ]
        res_b = benchmark.paired_bootstrap_ci(boundary_fams, n_resamples=300, seed=7, max_cost_ratio=0.90)
        self.assertFalse(res_b["cost_gate_passed"])
        self.assertNotEqual(res_b["verdict"], "promote_candidate")

        # Single family -> insufficient_families (never promote_candidate).
        single_fam = [boundary_fams[0]]
        res_sf = benchmark.paired_bootstrap_ci(single_fam, n_resamples=200, seed=7, max_cost_ratio=1.5)
        self.assertEqual(res_sf["verdict"], "insufficient_families")
        self.assertFalse(res_sf["quality_gate_passed"])

        # Undefined cost ratio (some zero accepted runs).
        undef_fams = [
            {
                "problem_family": "f-0",
                "tasks": [{"task_id": "t-0", "baseline_pass_rate": 0.0, "candidate_pass_rate": 1.0, "baseline_cost": 0.1, "candidate_cost": 0.05, "baseline_accepted": 0, "candidate_accepted": 1}],
            },
            {
                "problem_family": "f-1",
                "tasks": [{"task_id": "t-1", "baseline_pass_rate": 0.5, "candidate_pass_rate": 1.0, "baseline_cost": 0.1, "candidate_cost": 0.05, "baseline_accepted": 1, "candidate_accepted": 1}],
            },
        ]
        res_undef = benchmark.paired_bootstrap_ci(undef_fams, n_resamples=500, seed=3)
        self.assertEqual(res_undef["verdict"], "undefined_cost_ratio")
        self.assertGreater(res_undef["undefined_cost_ratio_fraction"], 0.0)

        # Partial actual_billed_usd coverage suppresses actual_billed_per_accepted_usd.
        inv_bundle = {
            "metadata": {"study_kind": "pilot"},
            "runs": [
                {
                    "task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "model": "m",
                    "usage_records": [{**self._make_usage("b1", "agent", 100, 0.10), "actual_billed_usd": 0.08}],
                    "external_eval": {"passed": 1},
                },
                {
                    "task_id": "t2", "problem_family": "f2", "config_code": "B", "trial": 1, "model": "m",
                    "usage_records": [self._make_usage("b2", "agent", 100, 0.10)],  # No actual_billed_usd!
                    "external_eval": {"passed": 1},
                },
            ],
        }
        inv_rep = benchmark.analyze_benchmark_bundle(inv_bundle, n_resamples=100, seed=1)
        b_sum = inv_rep["config_summaries"]["B"]
        self.assertEqual(b_sum["actual_billed_reported_runs"], 1)
        self.assertAlmostEqual(b_sum["actual_billed_coverage"], 0.5, places=4)
        self.assertEqual(b_sum["actual_billed_status"], "partial_coverage")
        self.assertIsNone(b_sum["actual_billed_per_accepted_usd"])

    def test_p0_privacy_redaction_apostrophes_unicode_single_and_nested(self) -> None:
        win_ap = "C:\\Users\\O'Neil\\secret\\file.py"
        posix_ap = "/home/O'Neil/secret/file.py"
        posix_uni = "/data/\u738b/secret/file.py"
        posix_single = "/confidential"
        bundle = {
            "metadata": {
                "study_kind": "pilot",
                "notes": f"Checked {win_ap}, {posix_ap}, {posix_uni}, and {posix_single} (ratio 3/3 B/C N/A)",
                "nested": {win_ap: posix_uni},
            },
            "runs": [
                {
                    "task_id": "t1", "problem_family": "f1", "config_code": "B", "trial": 1, "model": "m",
                    "usage_records": [self._make_usage("b1", "agent", 500, 0.05)],
                    "external_eval": {
                        "passed": 0,
                        "failure_reason": f"boom {win_ap} | {posix_ap} | {posix_uni} | {posix_single}",
                    },
                },
            ],
            "quota_snapshots": [
                {
                    "snapshot_id": "qs1", "config_code": "B", "provider": f"prov: {posix_single}",
                    "quota_group": "g", "window_kind": "weekly",
                    "remaining_before_pct": 50.0, "remaining_after_pct": 40.0,
                }
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, n_resamples=100, seed=1)
        json_text = json.dumps(rep, ensure_ascii=False)
        md_text = benchmark.render_benchmark_markdown(rep)
        for label, text in (("json", json_text), ("markdown", md_text)):
            for leaked in ("O'Neil", "\u738b", "/confidential", "secret\\file.py", "secret/file.py"):
                self.assertNotIn(leaked, text, f"Leaked {leaked!r} in {label}")
            self.assertIn("<redacted-path>", text, f"Missing placeholder in {label}")
        # Ensure ratios and URLs remain uncorrupted.
        self.assertIn("3/3 B/C N/A", json_text)
        from core import eval_report
        self.assertEqual(eval_report._sanitize_report_str("ratio 3/3 B/C N/A https://example.com/a/b"), "ratio 3/3 B/C N/A https://example.com/a/b")
        # failure_reasons exposed and sanitized per config.
        self.assertTrue(rep["config_summaries"]["B"]["failure_reasons"])

    def test_p1_schedule_per_task_rotation_and_cli_validation_errors(self) -> None:
        tasks = [
            {"task_id": "t1", "problem_family": "f1", "task_type": "bugfix"},
            {"task_id": "t2", "problem_family": "f2", "task_type": "bugfix"},
        ]
        sched = benchmark.generate_paired_schedule(tasks, configs=("B", "C"), trials=4, seed=42)
        self.assertEqual(sched["order_balance"], {"B": 4, "C": 4})
        for tid in ("t1", "t2"):
            firsts = [
                row["config_code"]
                for row in sched["schedule"]
                if row["task_id"] == tid and row["order_index"] == 0
            ]
            self.assertEqual(len(set(firsts)), 2, f"Task {tid} ran same config first on all trials: {firsts}")

        sample = REPO_ROOT / "examples/paired_benchmark_sample.json"
        # Unknown config -> rc 2
        buf_err = io.StringIO()
        with mock.patch("sys.stderr", buf_err):
            rc = orchestrator.main(["benchmark", "analyze", "--bundle", str(sample), "--baseline", "X", "--candidate", "C"])
        self.assertEqual(rc, 2)

        # baseline == candidate -> rc 2
        buf_err = io.StringIO()
        with mock.patch("sys.stderr", buf_err):
            rc = orchestrator.main(["benchmark", "analyze", "--bundle", str(sample), "--baseline", "B", "--candidate", "B"])
        self.assertEqual(rc, 2)

        # Invalid --resamples 0 -> rc 2
        buf_err = io.StringIO()
        with mock.patch("sys.stderr", buf_err):
            rc = orchestrator.main(["benchmark", "analyze", "--bundle", str(sample), "--resamples", "0"])
        self.assertEqual(rc, 2)

        # CLI --out success and simulated PermissionError -> rc 2
        with tempfile.TemporaryDirectory() as td:
            out_ok = Path(td) / "report.json"
            buf_out = io.StringIO()
            with mock.patch("sys.stdout", buf_out):
                rc_ok = orchestrator.main(
                    ["benchmark", "analyze", "--bundle", str(sample), "--resamples", "100", "--out", str(out_ok)]
                )
            self.assertEqual(rc_ok, 0)
            self.assertTrue(out_ok.is_file())
            self.assertEqual(json.loads(out_ok.read_text(encoding="utf-8"))["overall_status"], "pilot_descriptive_only")

            out_fail = Path(td) / "blocked.json"
            buf_err = io.StringIO()
            with mock.patch("pathlib.Path.write_text", side_effect=PermissionError("denied")), mock.patch("sys.stderr", buf_err):
                rc_fail = orchestrator.main(
                    ["benchmark", "analyze", "--bundle", str(sample), "--resamples", "100", "--out", str(out_fail)]
                )
            self.assertEqual(rc_fail, 2)

    def test_pass3_delimiter_paths_and_quota_provider_key_sanitization(self) -> None:
        from core import eval_report

        self.assertEqual(
            eval_report._sanitize_report_str("error:/data/\u738b/secret/file.py"),
            "error:<redacted-path>",
        )
        self.assertEqual(
            eval_report._sanitize_report_str("error|/confidential"),
            "error|<redacted-path>",
        )
        # Ensure ratios and URLs remain uncorrupted.
        self.assertEqual(
            eval_report._sanitize_report_str("3/3 7/9 B/C N/A https://example.com/a/b"),
            "3/3 7/9 B/C N/A https://example.com/a/b",
        )

        bundle = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {
                    "config_code": "B",
                    "task_id": "t1",
                    "problem_family": "f1",
                    "trial": 1,
                    "cycle_id": "c_b1",
                    "model": "m1",
                    "usage_records": [{"role": "agent", "total_tokens": 100, "api_equivalent_cost_usd": 0.01}],
                    "external_eval": {
                        "passed": False,
                        "failure_reason": "error:/data/\u738b/secret/file.py | error|/confidential",
                    },
                },
                {
                    "config_code": "C",
                    "task_id": "t1",
                    "problem_family": "f1",
                    "trial": 1,
                    "cycle_id": "c_c1",
                    "model": "m1",
                    "usage_records": [
                        {"role": "orchestrator", "total_tokens": 50, "api_equivalent_cost_usd": 0.005},
                        {"role": "builder", "total_tokens": 50, "api_equivalent_cost_usd": 0.005},
                    ],
                    "external_eval": {"passed": True},
                },
            ],
            "quota_snapshots": [
                {
                    "snapshot_id": "q1",
                    "config_code": "B",
                    "provider": "/confidential",
                    "quota_group": "g",
                    "window_kind": "weekly",
                    "remaining_before_pct": 100.0,
                    "remaining_after_pct": 95.0,
                    "cycle_ids": ["c_b1"],
                },
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, n_resamples=100, seed=1)
        json_text = json.dumps(rep, ensure_ascii=False)
        md_text = benchmark.render_benchmark_markdown(rep)
        for label, text in (("json", json_text), ("markdown", md_text)):
            for leaked in ("/data/", "\u738b", "secret/file.py", "/confidential"):
                self.assertNotIn(leaked, text, f"Leaked {leaked!r} in {label}")
            self.assertIn("<redacted-path>", text, f"Missing placeholder in {label}")
        self.assertIn("B|<redacted-path>|g|weekly", rep["quota"]["groups"])
        self.assertIn("B|<redacted-path>|g|weekly", rep["quota_per_accepted"])

    def test_pass3_mixed_measured_unmeasured_tokens_incomplete_telemetry(self) -> None:
        bundle = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {
                    "config_code": "B",
                    "task_id": "t1",
                    "problem_family": "f1",
                    "trial": 1,
                    "model": "m1",
                    "usage_records": [
                        {"role": "agent", "total_tokens": 100, "api_equivalent_cost_usd": 0.01},
                    ],
                    "external_eval": {"passed": True},
                },
                {
                    "config_code": "C",
                    "task_id": "t1",
                    "problem_family": "f1",
                    "trial": 1,
                    "model": "m1",
                    "usage_records": [
                        {"role": "builder", "total_tokens": 0, "api_equivalent_cost_usd": 0.01},
                        {"role": "orchestrator", "total_tokens": 0, "api_equivalent_cost_usd": 0.01},
                        {"role": "builder", "api_equivalent_cost_usd": 0.1},
                    ],
                    "external_eval": {"passed": True},
                },
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, n_resamples=100, seed=1)
        self.assertFalse(rep["config_summaries"]["C"]["telemetry_complete"])
        self.assertIsNone(rep["paired_comparison"]["token_savings_pct"])
        self.assertEqual(rep["overall_status"], "incomplete_telemetry")
        self.assertEqual(rep["paired_comparison"]["bootstrap"]["verdict"], "incomplete_telemetry")

    def test_pass3_partial_within_run_actual_billed_coverage(self) -> None:
        bundle = {
            "metadata": {"study_kind": "main"},
            "runs": [
                {
                    "config_code": "B",
                    "task_id": "t1",
                    "problem_family": "f1",
                    "trial": 1,
                    "model": "m1",
                    "usage_records": [
                        {"role": "agent", "total_tokens": 100, "api_equivalent_cost_usd": 0.05, "actual_billed_usd": 0.07},
                        {"role": "agent", "total_tokens": 100, "api_equivalent_cost_usd": 0.05},
                    ],
                    "external_eval": {"passed": True},
                },
                {
                    "config_code": "C",
                    "task_id": "t1",
                    "problem_family": "f1",
                    "trial": 1,
                    "model": "m1",
                    "usage_records": [
                        {"role": "orchestrator", "total_tokens": 50, "api_equivalent_cost_usd": 0.02, "actual_billed_usd": 0.02},
                        {"role": "builder", "total_tokens": 50, "api_equivalent_cost_usd": 0.02, "actual_billed_usd": 0.02},
                    ],
                    "external_eval": {"passed": True},
                },
            ],
        }
        rep = benchmark.analyze_benchmark_bundle(bundle, n_resamples=100, seed=1)
        b_cfg = rep["config_summaries"]["B"]
        c_cfg = rep["config_summaries"]["C"]
        self.assertEqual(b_cfg["actual_billed_reported_runs"], 0)
        self.assertEqual(b_cfg["actual_billed_coverage"], 0.0)
        self.assertEqual(b_cfg["actual_billed_status"], "partial_coverage")
        self.assertIsNone(b_cfg["actual_billed_per_accepted_usd"])
        self.assertEqual(c_cfg["actual_billed_reported_runs"], 1)
        self.assertEqual(c_cfg["actual_billed_coverage"], 1.0)
        self.assertEqual(c_cfg["actual_billed_status"], "ok")
        self.assertEqual(c_cfg["actual_billed_per_accepted_usd"], 0.04)


class TestRepoHygiene(unittest.TestCase):
    def test_all_json_files_valid_and_no_private_leaks(self) -> None:
        import xml.etree.ElementTree as ET

        forbidden_tokens = ("AntaresR4ContractorsYard", "antares-bergun", "C:\\Users\\Haikal", "gho_")
        svg_count = 0
        for p in REPO_ROOT.rglob("*"):
            if not p.is_file() or ".git" in p.parts or "__pycache__" in p.parts:
                continue
            if p.suffix == ".json":
                json.loads(p.read_text(encoding="utf-8"))
            if p.suffix == ".svg":
                ET.fromstring(p.read_text(encoding="utf-8"))
                svg_count += 1
            if p.suffix in (".md", ".py", ".ps1", ".json", ".svg"):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                for tok in forbidden_tokens:
                    if p.name == "test_triad.py":
                        continue
                    self.assertNotIn(tok, txt, f"Private/local leak '{tok}' found in {p}")
        self.assertGreaterEqual(svg_count, 6)


if __name__ == "__main__":
    unittest.main()
