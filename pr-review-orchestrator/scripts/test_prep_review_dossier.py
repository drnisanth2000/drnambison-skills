#!/usr/bin/env python3
"""Unit & regression tests for prep_review_dossier.py (stdlib unittest only)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prep_review_dossier as mod


class PrepReviewDossierTests(unittest.TestCase):
    def test_in_hunk_fake_plus_header_cannot_bypass_risk_scanner(self) -> None:
        diff = (
            "diff --git a/src/app.py b/src/app.py\n"
            "--- a/src/app.py\n"
            "+++ b/src/app.py\n"
            "@@ -1,2 +1,5 @@ def run():\n"
            " pass\n"
            "+++ b/package-lock.json\n"
            "+eval(user_input)\n"
            "\\ No newline at end of file\n"
            "+DROP TABLE users;\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            risks = mod.scan_risks(diff, ["src/app.py"], Path(tmp))
        cats = [(h["category"], h["file"], h["line"]) for h in risks["pattern_hits"]]
        self.assertIn(("unsafe_shell_or_eval", "src/app.py", 3), cats)
        # '\ No newline at end of file' must NOT advance current_line
        self.assertIn(("destructive_sql", "src/app.py", 4), cats)

    def test_env_var_detection_and_compose_exact_word_and_comment_strip(self) -> None:
        diff = (
            "diff --git a/app.py b/app.py\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -1,1 +1,4 @@\n"
            '+a = os.environ.get("API_KEY")\n'
            '+b = os.getenv("REAL_KEY")\n'
            '+c = myenv.IGNORED_VAR\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "compose.yml").write_text(
                "services:\n  app:\n    environment:\n"
                "      # API_KEY is commented out\n"
                "      API_KEY_BACKUP: ${API_KEY_BACKUP:-}\n"
                "      REAL_KEY: ${REAL_KEY:-}\n",
                encoding="utf-8",
            )
            risks = mod.scan_risks(diff, ["app.py"], repo)
        self.assertEqual(risks["added_env_vars"], ["API_KEY", "REAL_KEY"])
        self.assertEqual(risks["unforwarded_env_vars"], ["API_KEY"])

    def test_symlink_compose_file_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            target = repo / "real.txt"
            target.write_text("API_KEY: x\n", encoding="utf-8")
            (repo / "compose.yml").symlink_to(target)
            self.assertEqual(mod.find_compose_files(repo), [])

    def test_quoted_git_paths_and_root_drizzle_glob(self) -> None:
        self.assertEqual(mod.decode_git_path('"b/caf\\303\\251.py"'), "café.py")
        self.assertEqual(
            mod.parse_diff_git_b_path('diff --git "a/dir/my file.py" "b/dir/my file.py"'),
            "dir/my file.py",
        )
        self.assertTrue(mod.matches_any("drizzle/0001_init.sql", mod.SENSITIVE_PATH_GLOBS))
        self.assertTrue(mod.matches_any("server/drizzle/0001_init.sql", mod.SENSITIVE_PATH_GLOBS))

    def test_context_line_and_arrow_function_symbol_discovery(self) -> None:
        diff = (
            "diff --git a/src/math.ts b/src/math.ts\n"
            "--- a/src/math.ts\n"
            "+++ b/src/math.ts\n"
            "@@ -1,4 +1,4 @@\n"
            " export const sum = (a: number, b: number) => {\n"
            "-  return a;\n"
            "+  return a + b;\n"
            " };\n"
            "@@ -10,3 +10,3 @@ export const calcTotal = () => {\n"
            "-  return 1;\n"
            "+  return 2;\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            risks = mod.scan_risks(diff, ["src/math.ts"], Path(tmp))
        self.assertIn("sum", risks["modified_symbols"])
        self.assertIn("calcTotal", risks["modified_symbols"])

    def test_stale_chunk_cleanup_oversized_split_and_excluded_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "diff_chunk_2.diff").write_text("stale", encoding="utf-8")
            (out / "diff_chunk_3.diff").write_text("stale", encoding="utf-8")

            big_lines = [
                "diff --git a/big.py b/big.py\n",
                "--- a/big.py\n",
                "+++ b/big.py\n",
                "@@ -1,1 +1,120 @@\n",
            ] + [f"+x_{i} = {i}\n" for i in range(120)]
            file_diffs = [
                ("package-lock.json", "diff --git a/package-lock.json b/package-lock.json\n+lock\n"),
                ("big.py", "".join(big_lines)),
            ]
            chunks, excluded = mod.write_chunks(file_diffs, out, max_lines=50)
            self.assertEqual(excluded, ["package-lock.json"])
            self.assertGreaterEqual(len(chunks), 3)
            for c in chunks:
                self.assertLessEqual(c["lines"], 50)
            # Re-run with a tiny 1-chunk diff: old diff_chunk_2/3 must be removed
            chunks2, _ = mod.write_chunks([("a.py", "diff --git a/a.py b/a.py\n+ok\n")], out, max_lines=50)
            self.assertEqual(len(chunks2), 1)
            self.assertFalse((out / "diff_chunk_2.diff").exists())
            self.assertFalse((out / "diff_chunk_3.diff").exists())

    def test_rejects_flag_like_base_ref(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                mod.validate_git_ref("--output=/tmp/evil", Path(tmp))

    def test_git_diff_ignores_color_and_noprefix_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            out = Path(tmp) / "out"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            subprocess.run(["git", "config", "color.ui", "always"], cwd=repo, check=True)
            subprocess.run(["git", "config", "diff.noprefix", "true"], cwd=repo, check=True)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "checkout", "-b", "feat"], cwd=repo, check=True, capture_output=True)
            (repo / "app.py").write_text("import os\nx = os.environ.get('NEW_SECRET_VAR')\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "add env"], cwd=repo, check=True, capture_output=True)

            script = Path(__file__).resolve().parent / "prep_review_dossier.py"
            res = subprocess.run(
                [sys.executable, str(script), "--repo", str(repo), "--base", "main", "--out", str(out)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("1 chunk(s)", res.stdout)
            dossier = (out / "dossier.json").read_text(encoding="utf-8")
            self.assertIn("NEW_SECRET_VAR", dossier)


if __name__ == "__main__":
    unittest.main()
