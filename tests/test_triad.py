"""Comprehensive test suite for TRIAD-Orchestration."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core import diff_guard, make_contact_sheet, orchestrator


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


class TestRepoHygiene(unittest.TestCase):
    def test_all_json_files_valid_and_no_private_leaks(self) -> None:
        forbidden_tokens = ("AntaresR4ContractorsYard", "antares-bergun", "C:\\Users\\Haikal", "gho_")
        for p in REPO_ROOT.rglob("*"):
            if not p.is_file() or ".git" in p.parts or "__pycache__" in p.parts:
                continue
            if p.suffix == ".json":
                json.loads(p.read_text(encoding="utf-8"))
            if p.suffix in (".md", ".py", ".ps1", ".json"):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                for tok in forbidden_tokens:
                    if p.name == "test_triad.py":
                        continue
                    self.assertNotIn(tok, txt, f"Private/local leak '{tok}' found in {p}")


if __name__ == "__main__":
    unittest.main()
