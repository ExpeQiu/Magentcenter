"""在没有兄弟仓库的临时目录里复跑模板。"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _copy_project(dest: Path) -> None:
    for name in ("cmharness", "examples", "tests"):
        source = ROOT / name
        target = dest / name

        def ignore(directory, entries):
            skipped = []
            for entry in entries:
                if entry in {"__pycache__", ".git", "runs"} or entry.startswith("._"):
                    skipped.append(entry)
            return skipped

        shutil.copytree(source, target, ignore=ignore)


class IsolationTests(unittest.TestCase):
    def test_copy_runs_without_pythonpath_or_sibling_repos(self):
        if os.environ.get("MHARNESS_ISOLATED") == "1":
            return
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "proj"
            _copy_project(dest)
            self.assertFalse((dest / "deepseek-harness").exists())
            self.assertFalse((dest / "hermes-agent-main").exists())
            env = os.environ.copy()
            env["PYTHONPATH"] = ""
            env["MHARNESS_ISOLATED"] = "1"
            suite = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                cwd=dest,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(suite.returncode, 0, suite.stdout + "\n" + suite.stderr)
            sample = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "cmharness",
                    "run",
                    "--workspace",
                    "examples",
                    "--task",
                    "task.json",
                    "--out",
                    "runs",
                ],
                cwd=dest,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(sample.returncode, 0, sample.stderr)
            self.assertTrue(Path(sample.stdout.strip()).is_dir())


if __name__ == "__main__":
    unittest.main()
