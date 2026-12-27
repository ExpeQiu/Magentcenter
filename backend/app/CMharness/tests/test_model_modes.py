import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cmharness.model import command_model


ROOT = Path(__file__).resolve().parents[1]


class ModelModesTests(unittest.TestCase):
    def test_cli_modes(self):
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp)
            task = json.loads((ROOT / "examples/task.json").read_text())
            task.update(source="report.txt", sections=["更新"])
            (workspace / "task.json").write_text(json.dumps(task))
            adapter = workspace / "adapter"
            adapter.write_text(
                f"#!{sys.executable}\n"
                "import sys,json\n"
                "r=json.load(sys.stdin); h=r['history']; t=r['task']; s=t['source']\n"
                "if not h: print('malformed')\n"
                "elif len(h)==1: print(json.dumps(dict(type='call_tool', name='read_file', args=dict(path=s))))\n"
                "else:\n"
                " q=h[-1]['text'].strip()\n"
                " print(json.dumps(dict(type='finish',sections=[dict(heading=t['sections'][0],body=q,quote=q,source=s)])))\n"
            )
            adapter.chmod(0o700)
            for text, args, turns in [
                ("第一份资料", [], 2), ("第二份资料", [], 2),
                ("外部命令资料", ["--model-command", str(adapter)], 3),
            ]:
                with self.subTest(text=text):
                    (workspace / task["source"]).write_text(text)
                    proc = subprocess.run(
                        [sys.executable, "-m", "cmharness", "run", "--workspace", temp,
                         "--task", "task.json", "--out", str(workspace / "runs"), *args],
                        cwd=ROOT, capture_output=True, text=True,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    run = Path(proc.stdout.strip())
                    result = json.loads((run / "result.json").read_text())
                    self.assertEqual((result["turns"], result["calls"]), (turns, 1))
                    self.assertIn(f"> {text}\n", (run / "brief.md").read_text())

    def test_model_command_timeout(self):
        with patch("cmharness.model.subprocess.run", side_effect=subprocess.TimeoutExpired("adapter", 30)) as invoke:
            with self.assertRaisesRegex(RuntimeError, "30 秒"):
                command_model("adapter")({}, [])
            self.assertEqual(invoke.call_args.kwargs["timeout"], 30)
