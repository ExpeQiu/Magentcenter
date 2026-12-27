"""宿主门面：授权读取由宿主执行，会话可再次打开。"""

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path

from cmharness.hostturn import authorize_declared, serve
from cmharness.runner import run


NOTES = "试运行已覆盖三个小组。\n下周收集各组反馈。\n"


def _turn_request(home: Path) -> dict:
    return {
        "type": "turn",
        "sessionId": "chat-1",
        "home": str(home),
        "goal": "给项目组写一页试运行简报",
        "source": "notes.txt",
        "sections": ["进展", "下一步"],
        "limits": {"turns": 4, "calls": 2, "bytes": 65536},
    }


def _lines(stdout: StringIO) -> list[dict]:
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


class HostTurnTests(unittest.TestCase):
    def test_host_supplies_text_and_resume_skips_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            stdin = StringIO(
                json.dumps(_turn_request(home), ensure_ascii=False)
                + "\n"
                + json.dumps(
                    {"type": "tool_result", "callId": "c1", "ok": True, "text": NOTES},
                    ensure_ascii=False,
                )
                + "\n"
            )
            stdout = StringIO()
            code = serve(stdin, stdout)
            self.assertEqual(code, 0, stdout.getvalue())
            messages = _lines(stdout)
            self.assertIn("delivered", [item.get("event") for item in messages if item.get("type") == "event"])
            result = messages[-1]
            self.assertTrue(result["ok"])
            self.assertFalse(result["resumed"])
            self.assertIn("试运行已覆盖三个小组。", result["finalResponse"])
            self.assertIn("来源：notes.txt", result["finalResponse"])
            self.assertNotIn(NOTES, json.dumps([item for item in messages if item.get("type") == "event"], ensure_ascii=False))

            resume_out = StringIO()
            resume_code = serve(
                StringIO(json.dumps({"type": "resume", "sessionId": "chat-1", "home": str(home)}) + "\n"),
                resume_out,
            )
            self.assertEqual(resume_code, 0, resume_out.getvalue())
            again = _lines(resume_out)[-1]
            self.assertTrue(again["resumed"])
            self.assertEqual(again["finalResponse"], result["finalResponse"])

    def test_escape_path_never_calls_host_read(self):
        calls = []

        def decide(_task, _history):
            return {"type": "call_tool", "name": "read_file", "args": {"path": "../secret"}}

        def read(path, _limit):
            calls.append(str(path))
            raise AssertionError("越权读取进入了宿主")

        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            run_dir = Path(tmp) / "run"
            workspace.mkdir()
            run_dir.mkdir()
            result = run(
                {
                    "goal": "给项目组写一页试运行简报",
                    "source": "notes.txt",
                    "sections": ["进展", "下一步"],
                    "limits": {"turns": 4, "calls": 2, "bytes": 65536},
                },
                workspace,
                run_dir,
                decide,
                read,
                authorize_path=authorize_declared,
            )
        self.assertEqual(calls, [])
        self.assertEqual(result["error"]["code"], "path_denied")

    def test_host_model_reads_before_it_sees_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            request = _turn_request(home)
            request["model"] = "host"
            finish = {
                "type": "finish",
                "sections": [
                    {"heading": "进展", "body": "试运行已覆盖三个小组。", "source": "notes.txt", "quote": "试运行已覆盖三个小组。"},
                    {"heading": "下一步", "body": "下周收集各组反馈。", "source": "notes.txt", "quote": "下周收集各组反馈。"},
                ],
            }
            stdin = StringIO(
                "\n".join(
                    json.dumps(line, ensure_ascii=False)
                    for line in (
                        request,
                        {"type": "model_action", "action": {"type": "invalid"}},
                        {"type": "model_action", "action": {"type": "call_tool", "name": "read_file", "args": {"path": "notes.txt"}}},
                        {"type": "tool_result", "callId": "c1", "ok": True, "text": NOTES},
                        {"type": "model_action", "action": finish},
                    )
                )
                + "\n"
            )
            stdout = StringIO()
            code = serve(stdin, stdout)
            self.assertEqual(code, 0, stdout.getvalue())
            messages = _lines(stdout)
            requests = [item for item in messages if item.get("type") == "model_request"]
            self.assertEqual(len(requests), 3)
            self.assertEqual(requests[0]["history"], [])
            self.assertNotIn("下周收集各组反馈", json.dumps(requests[1], ensure_ascii=False))
            self.assertEqual(requests[2]["history"][-1]["text"], NOTES)
            self.assertIn("来源：notes.txt", messages[-1]["finalResponse"])

    def test_host_model_denied_path_skips_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            request = _turn_request(home)
            request["model"] = "host"
            stdin = StringIO(
                json.dumps(request, ensure_ascii=False)
                + "\n"
                + json.dumps(
                    {"type": "model_action", "action": {"type": "call_tool", "name": "read_file", "args": {"path": "../secret"}}},
                    ensure_ascii=False,
                )
                + "\n"
            )
            stdout = StringIO()
            code = serve(stdin, stdout)
            messages = _lines(stdout)
            self.assertNotEqual(code, 0)
            self.assertEqual([item["type"] for item in messages if item.get("type") == "tool_call"], [])
            self.assertEqual(messages[-1]["code"], "path_denied")

    def test_chat_keeps_the_reply_for_the_next_turn(self):
        limits = {"turns": 24, "calls": 20, "bytes": 65536}
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)

            def once(goal, action):
                request = {
                    "type": "turn",
                    "kind": "chat",
                    "model": "host",
                    "sessionId": "chat-1",
                    "home": str(home),
                    "goal": goal,
                    "limits": limits,
                }
                stdout = StringIO()
                code = serve(
                    StringIO(json.dumps(request, ensure_ascii=False) + "\n" + json.dumps(action, ensure_ascii=False) + "\n"),
                    stdout,
                )
                self.assertEqual(code, 0, stdout.getvalue())
                return _lines(stdout)

            first = once("private-A 普通问答", {"type": "model_action", "action": {"type": "finish", "text": "普通内核答复"}})
            self.assertEqual(first[-1]["finalResponse"], "普通内核答复")
            second_request = {
                "type": "turn",
                "kind": "chat",
                "model": "host",
                "sessionId": "chat-1",
                "home": str(home),
                "goal": "继续",
                "limits": limits,
            }
            stdout = StringIO()
            code = serve(
                StringIO(
                    json.dumps(second_request, ensure_ascii=False)
                    + "\n"
                    + json.dumps({"type": "model_action", "action": {"type": "finish", "text": "仍在同一个内核会话"}}, ensure_ascii=False)
                    + "\n"
                ),
                stdout,
            )
            self.assertEqual(code, 0, stdout.getvalue())
            messages = _lines(stdout)
            opening = next(item for item in messages if item.get("type") == "model_request")
            self.assertEqual(opening["history"][0], {"type": "exchange", "role": "user", "text": "private-A 普通问答"})
            self.assertEqual(opening["history"][1]["text"], "普通内核答复")
            self.assertEqual(messages[-1]["finalResponse"], "仍在同一个内核会话")

    def test_unknown_model_mode_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            request = _turn_request(Path(tmp))
            request["model"] = "remote"
            stdout = StringIO()
            code = serve(StringIO(json.dumps(request) + "\n"), stdout)
            self.assertEqual(code, 2)
            self.assertEqual(_lines(stdout)[-1]["code"], "invalid_task")


if __name__ == "__main__":
    unittest.main()
