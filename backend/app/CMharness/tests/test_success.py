"""成功路径：子进程样例、重复运行，以及模型在读到结果之前看不到原文。"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cmharness.model import decide as sample_decide
from cmharness.runner import is_committed, load_task, run
from cmharness.tools import read as real_read
from cmharness.verify import render, verify


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
FIXTURES = ROOT / "tests" / "fixtures"
SAMPLE_ACTIONS = [json.loads(line) for line in
                  (ROOT / "tests/fixtures/actions.jsonl").read_text(encoding="utf-8").splitlines()]
NOTES = (EXAMPLES / "notes.txt").read_text(encoding="utf-8")


def _events(run_dir: Path) -> list[dict]:
    lines = (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


class SuccessTests(unittest.TestCase):
    def test_sample_actions_match_handwritten_fixture(self):
        task = load_task(EXAMPLES, "task.json")
        history = [{"type": "tool_result", "path": task["source"], "text": NOTES}]
        self.assertEqual(sample_decide(task, []), SAMPLE_ACTIONS[0])
        self.assertEqual(sample_decide(task, history), SAMPLE_ACTIONS[1])

    def test_render_matches_handwritten_brief(self):
        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        text = render(task, SAMPLE_ACTIONS[1])
        self.assertEqual(text, (FIXTURES / "brief.md").read_text(encoding="utf-8"))

    def test_render_escapes_markdown_controls(self):
        task = {"goal": "A * B", "sections": ["进展"]}
        proposal = {
            "sections": [
                {
                    "heading": "进展",
                    "body": "use `code`",
                    "source": "notes.txt",
                    "quote": "a > b",
                }
            ]
        }
        text = render(task, proposal)
        self.assertIn(r"A \* B", text)
        self.assertIn(r"use \`code\`", text)
        self.assertIn(r"> a \> b", text)

    def test_verify_rejects_noncontiguous_quote_and_long_body(self):
        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        evidence = {"notes.txt": {"text": NOTES, "sha256": "x"}}
        proposal = json.loads(json.dumps(SAMPLE_ACTIONS[1]))
        proposal["sections"][0]["quote"] = "三个小组下周"
        errors = verify(task, proposal, evidence)
        self.assertIn("quote_mismatch", [item["code"] for item in errors])
        long_body = "文" * 801
        proposal = json.loads(json.dumps(SAMPLE_ACTIONS[1]))
        proposal["sections"][0]["body"] = long_body
        errors = verify(task, proposal, evidence)
        self.assertIn("body_too_long", [item["code"] for item in errors])
        proposal["sections"][0]["body"] = "文" * 790
        proposal["sections"][1]["body"] = "文" * 10
        self.assertEqual(verify(task, proposal, evidence), [])

    def test_scripted_model_sees_source_only_after_read(self):
        seen = []

        def decide(view, history):
            seen.append({"view": view, "history": history})
            return sample_decide(view, history)

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            run_dir.mkdir()
            task = load_task(EXAMPLES, "task.json")
            result = run(task, EXAMPLES, run_dir, decide, real_read)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["turns"], 2)
            self.assertEqual(result["calls"], 1)
            self.assertTrue(is_committed(run_dir))
            self.assertEqual(
                (run_dir / "brief.md").read_text(encoding="utf-8"),
                (FIXTURES / "brief.md").read_text(encoding="utf-8"),
            )
        self.assertEqual(len(seen), 2)
        self.assertEqual(set(seen[0]["view"]), {"goal", "sections", "source"})
        self.assertEqual(seen[0]["history"], [])
        self.assertNotIn(NOTES, json.dumps(seen[0], ensure_ascii=False))
        self.assertEqual(seen[1]["history"][0]["text"], NOTES)
        self.assertNotIn(NOTES, json.dumps(seen[1]["view"], ensure_ascii=False))

    def test_cli_sample_is_repeatable_and_does_not_overwrite(self):
        env = os.environ.copy()
        env["PYTHONPATH"] = ""
        env["MHARNESS_SENTINEL"] = "sentinel-do-not-log"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "runs"
            first = self._cli(out, env)
            second = self._cli(out, env)
            self.assertNotEqual(first, second)
            self.assertEqual(
                (first / "brief.md").read_bytes(),
                (FIXTURES / "brief.md").read_bytes(),
            )
            self.assertEqual(
                (first / "brief.md").read_bytes(),
                (first / "brief.md").read_bytes(),
            )
            unchanged = (first / "brief.md").read_bytes()
            self.assertEqual((first / "brief.md").read_bytes(), unchanged)
            result = json.loads((first / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["run_id"], first.name)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["turns"], 2)
            self.assertEqual(result["calls"], 1)
            self.assertTrue(result["verified"])
            self.assertEqual(result["artifact"], "brief.md")
            self.assertIsNone(result["error"])
            events = _events(first)
            self.assertEqual(
                [item["event"] for item in events],
                [
                    "started",
                    "decision",
                    "tool_requested",
                    "tool_result",
                    "decision",
                    "verified",
                    "delivered",
                ],
            )
            self.assertEqual([item["seq"] for item in events], list(range(1, 8)))
            self.assertTrue(all(item["run_id"] == first.name for item in events))
            requested = [item for item in events if item["event"] == "tool_requested"]
            resulted = [item for item in events if item["event"] == "tool_result"]
            self.assertEqual(requested[0]["call_id"], "c1")
            self.assertEqual(requested[0]["call_id"], resulted[0]["call_id"])
            self.assertEqual(requested[0]["source"], "notes.txt")
            digest = hashlib.sha256(NOTES.encode("utf-8")).hexdigest()
            self.assertEqual(resulted[0]["sha256"], digest)
            self.assertTrue(resulted[0]["ok"])
            self.assertTrue(events[-2]["ok"])
            blob = "\n".join(
                path.read_text(encoding="utf-8")
                for path in (
                    first / "events.jsonl",
                    first / "result.json",
                    first / "brief.md",
                )
            )
            self.assertNotIn("sentinel-do-not-log", blob)
            self.assertNotIn(NOTES, (first / "events.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((first / "brief.md").read_bytes(), unchanged)
            self.assertNotEqual((second / "brief.md").read_bytes(), b"")
            self.assertEqual((first / "brief.md").read_bytes(), unchanged)

    def _cli(self, out: Path, env: dict) -> Path:
        proc = subprocess.run(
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
                str(out),
            ],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        run_dir = Path(proc.stdout.strip())
        self.assertEqual(proc.stdout, f"{run_dir}\n")
        self.assertTrue(run_dir.is_dir())
        self.assertEqual(run_dir.parent.resolve(), out.resolve())
        return run_dir


if __name__ == "__main__":
    unittest.main()
