"""Exercise the Pages staging script against every dashboard JSON request."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class PagesPublicAssetsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("bash"), "Pages staging requires Bash")
    def test_staged_artifact_contains_every_requested_public_json_feed(self):
        workflow = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
        stage = workflow.split("- name: Stage public dashboard assets", 1)[1].split(
            "- name: Stage upstream MIT attribution", 1,
        )[0]
        script = textwrap.dedent(stage.split("run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            (workspace / "docs").symlink_to(ROOT / "docs", target_is_directory=True)
            result = subprocess.run(
                ["bash", "-c", script], cwd=workspace,
                capture_output=True, text=True, timeout=30, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            artifact = workspace / "build/pages"
            html = (artifact / "index.html").read_text(encoding="utf-8")
            feeds = set(re.findall(r"fetch\(\s*['\"](data/[\w./-]+\.json)['\"]", html))
            self.assertIn("data/admissions_community_reports.json", feeds)
            for feed in feeds:
                with self.subTest(feed=feed):
                    self.assertTrue((artifact / feed).is_file(), f"Missing public feed: {feed}")
                    json.loads((artifact / feed).read_text(encoding="utf-8"))
            self.assertFalse(any(artifact.rglob("*.md")))
            self.assertFalse(any(artifact.rglob("*.enc")))


if __name__ == "__main__":
    unittest.main()
