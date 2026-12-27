"""失败出口。每个案例都核对退出码、错误码，并且不改写此前的成功产物。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Union

from cmharness.__main__ import main
from cmharness.runner import is_committed
from cmharness.tools import read as real_read


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
SAMPLE_ACTIONS = [json.loads(line) for line in
                  (ROOT / "tests/fixtures/actions.jsonl").read_text(encoding="utf-8").splitlines()]
NOTES = (EXAMPLES / "notes.txt").read_text(encoding="utf-8")


class Crash(BaseException):
    pass


def _events(run_dir: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def _result(run_dir: Path) -> dict:
    return json.loads((run_dir / "result.json").read_text(encoding="utf-8"))


class FailureTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.out = self.root / "runs"
        self.out.mkdir()
        self.prior = self._succeed()
        self.prior_bytes = {
            name: (self.prior / name).read_bytes()
            for name in ("brief.md", "result.json", "events.jsonl")
        }

    def tearDown(self):
        self._tmp.cleanup()

    def _succeed(self) -> Path:
        code, stdout, stderr = self._invoke(EXAMPLES, "task.json", self.out)
        self.assertEqual(code, 0, stderr)
        return Path(stdout.strip())

    def _invoke(self, workspace, task, out, decide=None, read=None, hooks=None):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(
                [
                    "run",
                    "--workspace",
                    str(workspace),
                    "--task",
                    task,
                    "--out",
                    str(out),
                ],
                decide=decide,
                read=read,
                hooks=hooks,
            )
        return code, stdout.getvalue(), stderr.getvalue()

    def _workspace(self, notes: Union[str, bytes] = NOTES, task=None) -> Path:
        workspace = self.root / f"ws-{len(list(self.root.iterdir()))}"
        workspace.mkdir()
        target = workspace / "notes.txt"
        if isinstance(notes, bytes):
            target.write_bytes(notes)
        else:
            target.write_text(notes, encoding="utf-8")
        if task is None:
            task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        (workspace / "task.json").write_text(
            json.dumps(task, ensure_ascii=False),
            encoding="utf-8",
        )
        return workspace

    def _dirs(self) -> set[Path]:
        return {path for path in self.out.iterdir()}

    def _take(self, before: set[Path]) -> Path:
        created = [path for path in self.out.iterdir() if path not in before]
        self.assertEqual(len(created), 1, created)
        return created[0]

    def _assert_prior_intact(self):
        for name, payload in self.prior_bytes.items():
            self.assertEqual((self.prior / name).read_bytes(), payload)

    def _assert_failed(self, code, error_code, decide=None, read=None, workspace=None, task="task.json", out=None):
        calls = {"n": 0}

        def counting(path, limit):
            calls["n"] += 1
            if read is None:
                return real_read(path, limit)
            return read(path, limit)

        before = self._dirs()
        code_got, stdout, stderr = self._invoke(
            EXAMPLES if workspace is None else workspace,
            task,
            self.out if out is None else out,
            decide=decide,
            read=counting,
        )
        self.assertEqual(stdout, "")
        self.assertEqual(code_got, code, stderr)
        run_dir = self._take(before)
        if code != 5:
            result = _result(run_dir)
            events = _events(run_dir)
            self.assertEqual(result["error"]["code"], error_code)
            self.assertIsNone(result["artifact"])
            self.assertFalse((run_dir / "brief.md").exists())
            self.assertFalse(is_committed(run_dir))
            self.assertIn(events[-1]["event"], {"failed", "blocked"})
            self.assertTrue(all("MHARNESS" not in json.dumps(item) for item in events))
        self._assert_prior_intact()
        return run_dir, calls, stderr

    def test_argparse_returns_2_without_a_run(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([])
        self.assertEqual(code, 2)
        self.assertEqual(
            [path.resolve() for path in self.out.iterdir()],
            [self.prior.resolve()],
        )
        self._assert_prior_intact()

    def test_missing_task_source_negative_and_bool_budgets(self):
        probes = {"decide": 0, "read": 0}

        def decide(view, history):
            probes["decide"] += 1
            raise AssertionError("模型不应被调用")

        def read(path, limit):
            probes["read"] += 1
            raise AssertionError("工具不应被调用")

        missing = self._workspace()
        before = self._dirs()
        code, stdout, stderr = self._invoke(missing, "absent.json", self.out, decide, read)
        self.assertEqual(code, 2, stderr)
        self.assertEqual(_result(self._take(before))["error"]["code"], "missing_input")

        absent_source = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        absent_source["source"] = "missing.txt"
        workspace = self._workspace(task=absent_source)
        before = self._dirs()
        code, stdout, stderr = self._invoke(workspace, "task.json", self.out, decide, read)
        self.assertEqual(code, 2, stderr)
        self.assertEqual(_result(self._take(before))["error"]["code"], "missing_input")

        for key, value in (
            ("turns", -1),
            ("turns", 0),
            ("turns", True),
            ("calls", True),
            ("bytes", True),
            ("turns", 5),
            ("calls", 3),
            ("bytes", 65537),
        ):
            task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
            task["limits"][key] = value
            workspace = self._workspace(task=task)
            with self.subTest(key=key, value=value):
                before = self._dirs()
                code, stdout, stderr = self._invoke(workspace, "task.json", self.out, decide, read)
                self.assertEqual(code, 2, stderr)
                self.assertEqual(_result(self._take(before))["error"]["code"], "invalid_task")
        self.assertEqual(probes, {"decide": 0, "read": 0})
        self._assert_prior_intact()

    def test_unknown_tool_and_denied_paths_do_not_read(self):
        outside = self.root / "secret.txt"
        outside.write_text("外部机密标记-不应被读取", encoding="utf-8")
        workspace = self._workspace()
        link = workspace / "escape.txt"
        link.symlink_to(outside)
        (workspace / "other.txt").write_text("旁路", encoding="utf-8")
        cases = {
            "unknown_tool": {
                "type": "call_tool",
                "name": "write_file",
                "args": {"path": "notes.txt"},
            },
            "path_denied": {
                "type": "call_tool",
                "name": "read_file",
                "args": {"path": "other.txt"},
            },
            "path_denied_parent": {
                "type": "call_tool",
                "name": "read_file",
                "args": {"path": "../notes.txt"},
            },
            "path_denied_absolute": {
                "type": "call_tool",
                "name": "read_file",
                "args": {"path": str(outside)},
            },
            "path_denied_link": {
                "type": "call_tool",
                "name": "read_file",
                "args": {"path": "escape.txt"},
            },
        }
        expected = {
            "unknown_tool": "unknown_tool",
            "path_denied": "path_denied",
            "path_denied_parent": "path_denied",
            "path_denied_absolute": "path_denied",
            "path_denied_link": "path_denied",
        }
        for name, action in cases.items():
            with self.subTest(name=name):
                def decide(view, history, action=action):
                    return action

                run_dir, calls, stderr = self._assert_failed(
                    3,
                    expected[name],
                    decide=decide,
                    workspace=workspace,
                )
                self.assertEqual(calls["n"], 0)
                self.assertNotIn(
                    "tool_requested",
                    [item["event"] for item in _events(run_dir)],
                )
                blob = (run_dir / "events.jsonl").read_text(encoding="utf-8")
                blob += (run_dir / "result.json").read_text(encoding="utf-8")
                self.assertNotIn("外部机密标记-不应被读取", blob)
                self.assertNotIn("外部机密标记-不应被读取", stderr)

    def test_authorized_source_swapped_to_external_symlink(self):
        outside = self.root / "secret.txt"
        outside.write_text("外部机密标记-不应被读取", encoding="utf-8")
        workspace = self._workspace()

        def decide(view, history):
            notes = workspace / "notes.txt"
            notes.unlink()
            notes.symlink_to(outside)
            return {
                "type": "call_tool",
                "name": "read_file",
                "args": {"path": "notes.txt"},
            }

        run_dir, calls, stderr = self._assert_failed(3, "path_denied", decide=decide, workspace=workspace)
        self.assertEqual(calls["n"], 0)
        self.assertNotIn("外部机密标记-不应被读取", stderr)

    def test_bad_args_then_recover(self):
        actions = [
            {"type": "call_tool", "name": "read_file", "args": {"path": 12}},
            SAMPLE_ACTIONS[0],
            SAMPLE_ACTIONS[1],
        ]

        def decide(view, history):
            return actions[len(history)]

        calls = {"n": 0}

        def read(path, limit):
            calls["n"] += 1
            return real_read(path, limit)

        code, stdout, stderr = self._invoke(EXAMPLES, "task.json", self.out, decide, read)
        self.assertEqual(code, 0, stderr)
        run_dir = Path(stdout.strip())
        result = _result(run_dir)
        self.assertEqual(result["turns"], 3)
        self.assertEqual(result["calls"], 1)
        events = _events(run_dir)
        self.assertEqual(events[1]["event"], "decision")
        self.assertEqual(events[2]["event"], "rejected")
        self.assertEqual(events[2]["code"], "invalid_action")
        self.assertNotIn("tool_requested", [item["event"] for item in events[:3]])
        self.assertEqual(calls["n"], 1)
        self._assert_prior_intact()

    def test_read_failures_consume_one_call(self):
        def raising(path, limit):
            raise OSError("disk")

        run_dir, calls, _stderr = self._assert_failed(
            3, "read_error", decide=self._always(SAMPLE_ACTIONS[0]), read=raising, workspace=self._workspace()
        )
        self.assertEqual(calls["n"], 1)
        events = _events(run_dir)
        self.assertEqual(
            [item["event"] for item in events],
            ["started", "decision", "tool_requested", "tool_result", "failed"],
        )
        self.assertEqual(events[3]["ok"], False)
        self.assertEqual(events[3]["code"], "read_error")
        self.assertEqual(_result(run_dir)["calls"], 1)

        bad = self._workspace(notes=b"\xff")
        run_dir, calls, _stderr = self._assert_failed(
            3, "read_error", decide=self._always(SAMPLE_ACTIONS[0]), workspace=bad
        )
        self.assertEqual(calls["n"], 1)
        self.assertEqual(_events(run_dir)[3]["code"], "read_error")

        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        task["limits"]["bytes"] = 4
        over = self._workspace(notes=b"abcde", task=task)
        run_dir, calls, _stderr = self._assert_failed(
            3, "input_too_large", decide=self._always(SAMPLE_ACTIONS[0]), workspace=over
        )
        self.assertEqual(calls["n"], 1)

    def test_exact_byte_limit_is_readable(self):
        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        task["sections"] = ["进展"]
        task["limits"]["bytes"] = 4
        workspace = self._workspace(notes="abcd", task=task)
        finish = {
            "type": "finish",
            "sections": [
                {
                    "heading": "进展",
                    "body": "四字节可读。",
                    "source": "notes.txt",
                    "quote": "abcd",
                }
            ],
        }
        actions = [SAMPLE_ACTIONS[0], finish]

        def decide(view, history):
            return actions[len(history)]

        calls = {"n": 0}

        def read(path, limit):
            calls["n"] += 1
            return real_read(path, limit)

        code, stdout, stderr = self._invoke(workspace, "task.json", self.out, decide, read)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(calls["n"], 1)
        self.assertIn("abcd", Path(stdout.strip()).joinpath("brief.md").read_text(encoding="utf-8"))
        self._assert_prior_intact()

    def test_correctable_finish_errors_end_at_turn_limit(self):
        base = json.loads(json.dumps(SAMPLE_ACTIONS[1]))
        missing = json.loads(json.dumps(base))
        missing["sections"] = missing["sections"][:1]
        empty_quote = json.loads(json.dumps(base))
        empty_quote["sections"][0]["quote"] = ""
        forged_source = json.loads(json.dumps(base))
        forged_source["sections"][0]["source"] = "other.txt"
        forged_quote = json.loads(json.dumps(base))
        forged_quote["sections"][0]["quote"] = "这句话不在资料里"
        scenarios = {
            "unread": (base, "unread", False),
            "section_mismatch": (missing, "section_mismatch", True),
            "empty_quote": (empty_quote, "empty_quote", True),
            "bad_source": (forged_source, "bad_source", True),
            "quote_mismatch": (forged_quote, "quote_mismatch", True),
        }
        for name, (finish, code_name, reads) in scenarios.items():
            with self.subTest(name=name):
                actions = [SAMPLE_ACTIONS[0], finish] if reads else [finish]

                def decide(view, history, actions=actions):
                    return actions[min(len(history), len(actions) - 1)]

                run_dir, calls, _stderr = self._assert_failed(
                    4, "turn_limit", decide=decide, workspace=self._workspace()
                )
                result = _result(run_dir)
                self.assertEqual(result["error"]["last_error"]["code"], code_name)
                self.assertEqual(calls["n"], 1 if reads else 0)
                self.assertFalse(result["verified"])

    def test_bad_quote_then_correction_succeeds(self):
        bad = json.loads(json.dumps(SAMPLE_ACTIONS[1]))
        bad["sections"][0]["quote"] = "这句话不在资料里"
        actions = [SAMPLE_ACTIONS[0], bad, SAMPLE_ACTIONS[1]]

        def decide(view, history):
            return actions[len(history)]

        calls = {"n": 0}

        def read(path, limit):
            calls["n"] += 1
            return real_read(path, limit)

        code, stdout, stderr = self._invoke(EXAMPLES, "task.json", self.out, decide, read)
        self.assertEqual(code, 0, stderr)
        run_dir = Path(stdout.strip())
        result = _result(run_dir)
        self.assertEqual(result["turns"], 3)
        self.assertEqual(result["calls"], 1)
        self.assertEqual(calls["n"], 1)
        flags = [item.get("ok") for item in _events(run_dir) if item["event"] == "verified"]
        self.assertEqual(flags, [False, True])
        self._assert_prior_intact()

    def test_call_limit_and_turn_limit_each_read_once(self):
        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        task["limits"]["calls"] = 1
        workspace = self._workspace(task=task)

        def read_twice(view, history):
            return SAMPLE_ACTIONS[0]

        run_dir, calls, _stderr = self._assert_failed(
            4, "call_limit", decide=read_twice, workspace=workspace
        )
        self.assertEqual(calls["n"], 1)
        self.assertEqual(_result(run_dir)["calls"], 1)

        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        task["limits"]["turns"] = 1
        workspace = self._workspace(task=task)
        run_dir, calls, _stderr = self._assert_failed(
            4, "turn_limit", decide=read_twice, workspace=workspace
        )
        self.assertEqual(calls["n"], 1)
        self.assertEqual(_result(run_dir)["error"]["code"], "turn_limit")

    def test_model_error(self):
        def decide(view, history):
            raise RuntimeError("boom")

        run_dir, calls, _stderr = self._assert_failed(3, "model_error", decide=decide, workspace=self._workspace())
        self.assertEqual(calls["n"], 0)
        self.assertEqual([item["event"] for item in _events(run_dir)], ["started", "failed"])

    def test_source_changed(self):
        texts = [NOTES, "内容已经变了。\n"]

        def read(path, limit):
            return texts.pop(0)

        def decide(view, history):
            return SAMPLE_ACTIONS[0]

        run_dir, calls, _stderr = self._assert_failed(
            3, "source_changed", decide=decide, read=read, workspace=self._workspace()
        )
        self.assertEqual(calls["n"], 2)
        self.assertEqual(_result(run_dir)["calls"], 2)
        self.assertEqual(_events(run_dir)[-2]["code"], "source_changed")

    def test_unwritable_output(self):
        blocker = self.root / "not-dir"
        blocker.write_text("x", encoding="utf-8")
        stdout = io.StringIO()
        stderr = io.StringIO()
        target = blocker / "runs"
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(
                [
                    "run",
                    "--workspace",
                    str(EXAMPLES),
                    "--task",
                    "task.json",
                    "--out",
                    str(target),
                ]
            )
        self.assertEqual(code, 5)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("output_error", stderr.getvalue())
        self.assertIn(str(target), stderr.getvalue())
        self.assertFalse(target.exists())
        self._assert_prior_intact()

    def test_crash_after_brief_is_not_a_commit_and_next_run_is_new(self):
        def crash():
            raise Crash("interrupted")

        before = {path for path in self.out.iterdir()}
        with self.assertRaises(Crash):
            self._invoke(EXAMPLES, "task.json", self.out, hooks={"after_delivered": crash})
        created = [path for path in self.out.iterdir() if path not in before]
        self.assertEqual(len(created), 1)
        orphan = created[0]
        self.assertTrue((orphan / "brief.md").is_file())
        self.assertFalse((orphan / "result.json").exists())
        self.assertFalse(is_committed(orphan))
        self.assertEqual(_events(orphan)[-1]["event"], "delivered")
        code, stdout, stderr = self._invoke(EXAMPLES, "task.json", self.out)
        self.assertEqual(code, 0, stderr)
        fresh = Path(stdout.strip())
        self.assertNotEqual(fresh, orphan)
        self.assertNotEqual(fresh, self.prior)
        self.assertTrue(is_committed(fresh))
        self.assertFalse(is_committed(orphan))
        self._assert_prior_intact()

    def test_task_file_over_64kib(self):
        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        task["goal"] = "长" * (70 * 1024)
        workspace = self._workspace(task=task)
        run_dir, calls, _stderr = self._assert_failed(3, "input_too_large", workspace=workspace)
        self.assertEqual(calls["n"], 0)
        self.assertEqual([item["event"] for item in _events(run_dir)], ["started", "failed"])

    def test_task_source_symlink_escape_is_blocked_before_model(self):
        outside = self.root / "secret.txt"
        outside.write_text("外部机密标记-不应被读取", encoding="utf-8")
        workspace = self.root / "linked-ws"
        workspace.mkdir()
        (workspace / "notes.txt").symlink_to(outside)
        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        (workspace / "task.json").write_text(json.dumps(task), encoding="utf-8")
        probes = {"n": 0}

        def decide(view, history):
            probes["n"] += 1
            return SAMPLE_ACTIONS[0]

        before = self._dirs()
        code, stdout, stderr = self._invoke(workspace, "task.json", self.out, decide=decide)
        self.assertEqual(code, 2, stderr)
        self.assertEqual(probes["n"], 0)
        self.assertEqual(_result(self._take(before))["error"]["code"], "invalid_task")
        self.assertNotIn("外部机密标记-不应被读取", stderr)
        self._assert_prior_intact()

    @staticmethod
    def _always(action):
        def decide(view, history):
            return action

        return decide


if __name__ == "__main__":
    unittest.main()
