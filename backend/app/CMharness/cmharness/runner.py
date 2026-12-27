"""执行循环。计数、证据、事件和终态只在这里推进。"""

import copy
import hashlib
import json
import os
import sys
from pathlib import Path

from .tools import ReadError, ToolError, authorize, unsafe_relative
from .verify import render, verify


TASK_MAX_BYTES = 64 * 1024
HARD_CAPS = {"turns": 4, "calls": 2, "bytes": 65536}
TASK_FIELDS = {"goal", "source", "sections", "limits"}
LIMIT_FIELDS = {"turns", "calls", "bytes"}
CALL_KEYS = {"type", "name", "args"}
FINISH_KEYS = {"type", "sections"}
SECTION_KEYS = {"heading", "body", "source", "quote"}
ARGS_KEYS = {"path"}
BLOCKED_CODES = {"missing_input", "invalid_task"}


class TaskError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class _OutputError(Exception):
    pass


class Journal:
    def __init__(self, run_dir: Path, run_id: str, listener=None):
        self.run_id = run_id
        self.turn = 0
        self.seq = 0
        self._listener = listener
        self._handle = open(run_dir / "events.jsonl", "a", encoding="utf-8")

    def emit(self, event: str, **fields):
        self.seq += 1
        record = {
            "run_id": self.run_id,
            "seq": self.seq,
            "turn": self.turn,
            "event": event,
        }
        record.update(fields)
        self._handle.write(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        )
        self._handle.flush()
        if self._listener is not None:
            self._listener(record)

    def close(self):
        if self._handle.closed:
            return
        self._handle.close()


def load_task(workspace: Path, task_rel: str) -> dict:
    """校验工作区、任务文件和资料路径。不调用模型，也不读取资料内容。"""
    workspace = Path(workspace)
    if not workspace.exists() or not workspace.is_dir():
        raise TaskError("missing_input", "工作区不存在")
    if not isinstance(task_rel, str) or unsafe_relative(task_rel):
        raise TaskError("invalid_task", "任务路径无效")
    task_path = _resolve_inside(workspace, task_rel)
    if not task_path.exists():
        raise TaskError("missing_input", "任务文件不存在")
    if not task_path.is_file():
        raise TaskError("invalid_task", "任务不是普通文件")
    try:
        with open(task_path, "rb") as handle:
            raw = handle.read(TASK_MAX_BYTES + 1)
    except OSError as exc:
        raise TaskError("missing_input", f"无法读取任务：{exc.strerror or exc}") from exc
    if len(raw) > TASK_MAX_BYTES:
        raise TaskError("input_too_large", "任务文件超过 64 KiB")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TaskError("invalid_task", "任务文件不是合法 JSON") from exc
    _validate_task_shape(data)
    source = data["source"]
    if unsafe_relative(source):
        raise TaskError("invalid_task", "资料路径无效")
    source_path = _resolve_inside(workspace, source)
    if not source_path.exists():
        raise TaskError("missing_input", "资料文件不存在")
    if not source_path.is_file():
        raise TaskError("invalid_task", "资料不是普通文件")
    return data


def _resolve_inside(workspace: Path, rel: str) -> Path:
    root = Path(workspace).resolve()
    candidate = (root / rel).resolve()
    if not candidate.is_relative_to(root):
        raise TaskError("invalid_task", "解析后的路径逃出工作区")
    return candidate


def _validate_task_shape(data) -> None:
    if not isinstance(data, dict) or set(data) != TASK_FIELDS:
        raise TaskError("invalid_task", "任务字段不符合契约")
    goal = data["goal"]
    if not isinstance(goal, str) or goal == "":
        raise TaskError("invalid_task", "goal 必须是非空字符串")
    source = data["source"]
    if not isinstance(source, str) or source == "":
        raise TaskError("invalid_task", "source 必须是单个文件路径")
    sections = data["sections"]
    if not isinstance(sections, list) or not sections:
        raise TaskError("invalid_task", "sections 必须是非空列表")
    seen = set()
    for name in sections:
        if not isinstance(name, str) or name.strip() == "" or "\n" in name or "\r" in name:
            raise TaskError("invalid_task", "栏目名必须是非空单行")
        if name in seen:
            raise TaskError("invalid_task", "栏目名重复")
        seen.add(name)
    limits = data["limits"]
    if not isinstance(limits, dict) or set(limits) != LIMIT_FIELDS:
        raise TaskError("invalid_task", "limits 字段不符合契约")
    for key, cap in HARD_CAPS.items():
        value = limits[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= cap:
            raise TaskError("invalid_task", f"{key} 必须是不超过 {cap} 的正整数")


def validate_action(action):
    """动作结构非法时返回 invalid_action，合法时返回 None。"""
    if not isinstance(action, dict):
        return {"code": "invalid_action", "message": "动作必须是对象"}
    action_type = action.get("type")
    if action_type == "call_tool":
        if set(action) != CALL_KEYS:
            return {"code": "invalid_action", "message": "call_tool 字段不符合契约"}
        if not isinstance(action["name"], str) or action["name"] == "":
            return {"code": "invalid_action", "message": "工具名必须是非空字符串"}
        args = action["args"]
        if not isinstance(args, dict) or set(args) != ARGS_KEYS:
            return {"code": "invalid_action", "message": "args 必须只包含 path"}
        if not isinstance(args["path"], str):
            return {"code": "invalid_action", "message": "path 必须是字符串"}
        return None
    if action_type == "finish":
        if set(action) != FINISH_KEYS:
            return {"code": "invalid_action", "message": "finish 字段不符合契约"}
        sections = action["sections"]
        if not isinstance(sections, list):
            return {"code": "invalid_action", "message": "sections 必须是列表"}
        for item in sections:
            if not isinstance(item, dict) or set(item) != SECTION_KEYS:
                return {"code": "invalid_action", "message": "栏目字段不符合契约"}
            for key in SECTION_KEYS:
                if not isinstance(item[key], str):
                    return {"code": "invalid_action", "message": f"{key} 必须是字符串"}
        return None
    return {"code": "invalid_action", "message": "没有可执行的动作"}


def is_committed(run_dir: Path) -> bool:
    """孤立简报不能当成交付。只有成功结果指向可读的 brief.md 才算提交。"""
    run_dir = Path(run_dir)
    result_path = run_dir / "result.json"
    try:
        data = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return (
        data.get("status") == "succeeded"
        and data.get("artifact") == "brief.md"
        and (run_dir / "brief.md").is_file()
    )


def exit_code_for(result: dict) -> int:
    if result["status"] == "succeeded":
        return 0
    code = (result.get("error") or {}).get("code")
    if result["status"] == "blocked" or code in BLOCKED_CODES:
        return 2
    if code in {"turn_limit", "call_limit"}:
        return 4
    if code == "output_error":
        return 5
    return 3


def run(task, workspace, run_dir, decide, read, hooks=None, authorize_path=None) -> dict:
    """执行已通过结构校验的任务。模型只能看到目标、栏目、授权路径和历史副本。"""
    hooks = hooks or {}
    if authorize_path is None:
        authorize_path = authorize
    workspace = Path(workspace)
    run_dir = Path(run_dir)
    run_id = run_dir.name
    journal = Journal(run_dir, run_id, hooks.get("on_event"))
    turns_used = 0
    calls_used = 0
    evidence = {}
    history = []
    last_error = None
    verified = False
    limits = task["limits"]
    max_turns = limits["turns"]
    max_calls = limits["calls"]
    byte_limit = limits["bytes"]
    source = task["source"]
    task_view = {
        "goal": task["goal"],
        "sections": list(task["sections"]),
        "source": source,
    }
    try:
        journal.emit("started")
        while True:
            if turns_used >= max_turns:
                return _close_limited(
                    journal,
                    run_dir,
                    run_id,
                    "turn_limit",
                    "轮次已用尽",
                    turns_used,
                    calls_used,
                    verified,
                    last_error,
                )
            turns_used += 1
            journal.turn = turns_used
            try:
                action = copy.deepcopy(
                    decide(copy.deepcopy(task_view), copy.deepcopy(history))
                )
            except Exception as exc:
                return _close_failed(
                    journal,
                    run_dir,
                    run_id,
                    "model_error",
                    f"模型异常：{exc}",
                    turns_used,
                    calls_used,
                    verified,
                    None,
                )
            decision = {"action": action.get("type") if isinstance(action, dict) else "invalid"}
            if isinstance(action, dict) and action.get("type") == "call_tool":
                name = action.get("name")
                if isinstance(name, str):
                    decision["name"] = name
            journal.emit("decision", **decision)
            structure_error = validate_action(action)
            if structure_error:
                last_error = structure_error
                journal.emit("rejected", code="invalid_action")
                history.append(
                    {
                        "type": "error",
                        "code": "invalid_action",
                        "message": structure_error["message"],
                    }
                )
                continue
            if action["type"] == "call_tool":
                outcome = _call_tool(
                    journal,
                    run_dir,
                    run_id,
                    workspace,
                    source,
                    action,
                    evidence,
                    history,
                    read,
                    byte_limit,
                    calls_used,
                    max_calls,
                    turns_used,
                    verified,
                    last_error,
                    authorize_path,
                )
                if isinstance(outcome, dict):
                    return outcome
                calls_used, last_error = outcome
                continue
            errors = verify(task, action, evidence)
            if errors:
                verified = False
                last_error = _verify_error(errors)
                journal.emit("verified", ok=False, code=errors[0]["code"])
                history.append(
                    {
                        "type": "error",
                        "code": last_error["code"],
                        "message": last_error["message"],
                    }
                )
                continue
            verified = True
            last_error = None
            journal.emit("verified", ok=True)
            rendered = render(task, action)
            _publish_brief(run_dir, rendered)
            journal.emit("delivered", artifact="brief.md")
            hook = hooks.get("after_delivered")
            if hook is not None:
                hook()
            result = _result_payload(
                run_id, "succeeded", turns_used, calls_used, True, "brief.md", None
            )
            _commit_result(run_dir, result)
            return result
    except Exception as exc:
        _cleanup_uncommitted(run_dir)
        message = f"无法写入产物 {run_dir}: {exc}"
        try:
            journal.emit("failed", code="output_error")
            result = _result_payload(
                run_id,
                "failed",
                turns_used,
                calls_used,
                verified,
                None,
                {"code": "output_error", "message": message},
            )
            _commit_result(run_dir, result)
            return result
        except Exception as nested:
            print(
                f"output_error: {message}; {nested}",
                file=sys.stderr,
                flush=True,
            )
            return _result_payload(
                run_id,
                "failed",
                turns_used,
                calls_used,
                verified,
                None,
                {"code": "output_error", "message": message},
            )
    finally:
        journal.close()


def abort(run_dir: Path, run_id: str, error: TaskError) -> dict:
    """任务还没进入模型循环时落下可解析的终态。"""
    journal = Journal(Path(run_dir), run_id)
    status = "blocked" if error.code in BLOCKED_CODES else "failed"
    terminal = "blocked" if status == "blocked" else "failed"
    try:
        journal.emit("started")
        journal.emit(terminal, code=error.code)
        result = _result_payload(
            run_id,
            status,
            0,
            0,
            False,
            None,
            {"code": error.code, "message": error.message},
        )
        _commit_result(Path(run_dir), result)
        return result
    finally:
        journal.close()


def _call_tool(
    journal,
    run_dir,
    run_id,
    workspace,
    source,
    action,
    evidence,
    history,
    read,
    byte_limit,
    calls_used,
    max_calls,
    turns_used,
    verified,
    last_error,
    authorize_path,
):
    if action["name"] != "read_file":
        journal.emit("rejected", code="unknown_tool")
        return _close_failed(
            journal,
            run_dir,
            run_id,
            "unknown_tool",
            "工具不在白名单内",
            turns_used,
            calls_used,
            verified,
            None,
        )
    try:
        path = authorize_path(workspace, source, action["args"])
    except ToolError as exc:
        journal.emit("rejected", code=exc.code)
        return _close_failed(
            journal,
            run_dir,
            run_id,
            exc.code,
            exc.message,
            turns_used,
            calls_used,
            verified,
            None,
        )
    if calls_used >= max_calls:
        journal.emit("rejected", code="call_limit")
        return _close_limited(
            journal,
            run_dir,
            run_id,
            "call_limit",
            "读取次数已用尽",
            turns_used,
            calls_used,
            verified,
            last_error,
        )
    calls_used += 1
    call_id = f"c{calls_used}"
    journal.emit("tool_requested", call_id=call_id, source=source)
    try:
        text, digest = _invoke_read(read, path, byte_limit)
    except ReadError as exc:
        journal.emit(
            "tool_result",
            call_id=call_id,
            source=source,
            ok=False,
            code=exc.code,
        )
        return _close_failed(
            journal,
            run_dir,
            run_id,
            exc.code,
            exc.message,
            turns_used,
            calls_used,
            verified,
            None,
        )
    previous = evidence.get(source)
    if previous is not None and previous["sha256"] != digest:
        journal.emit(
            "tool_result",
            call_id=call_id,
            source=source,
            ok=False,
            code="source_changed",
        )
        return _close_failed(
            journal,
            run_dir,
            run_id,
            "source_changed",
            "重复读取时原文摘要发生变化",
            turns_used,
            calls_used,
            verified,
            None,
        )
    evidence[source] = {"text": text, "sha256": digest}
    journal.emit(
        "tool_result",
        call_id=call_id,
        source=source,
        ok=True,
        sha256=digest,
    )
    history.append(
        {"type": "tool_result", "name": "read_file", "path": source, "text": text}
    )
    return calls_used, None


def _invoke_read(read, path: Path, limit: int):
    try:
        value = read(path, limit)
    except ReadError:
        raise
    except OSError as exc:
        raise ReadError("read_error", f"读取失败：{exc.strerror or exc}") from exc
    if not isinstance(value, str):
        raise ReadError("read_error", "读取结果无效")
    digest = getattr(value, "sha256", None)
    if not isinstance(digest, str):
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return str(value), digest


def _verify_error(errors: list[dict]) -> dict:
    first = errors[0]
    payload = {
        "code": first["code"],
        "message": first["message"],
        "errors": errors,
    }
    if first.get("section") is not None:
        payload["section"] = first["section"]
    return payload


def _close_failed(
    journal, run_dir, run_id, code, message, turns, calls, verified, last_error
):
    journal.emit("failed", code=code)
    return _write_terminal(
        run_dir, run_id, "failed", turns, calls, verified, code, message, last_error
    )


def _close_limited(
    journal, run_dir, run_id, code, message, turns, calls, verified, last_error
):
    journal.emit("failed", code=code)
    return _write_terminal(
        run_dir, run_id, "failed", turns, calls, verified, code, message, last_error
    )


def _write_terminal(
    run_dir, run_id, status, turns, calls, verified, code, message, last_error
):
    error = {"code": code, "message": message}
    if last_error:
        error["last_error"] = last_error
    result = _result_payload(run_id, status, turns, calls, verified, None, error)
    _commit_result(Path(run_dir), result)
    return result


def _result_payload(run_id, status, turns, calls, verified, artifact, error) -> dict:
    return {
        "run_id": run_id,
        "status": status,
        "turns": turns,
        "calls": calls,
        "verified": verified,
        "artifact": artifact,
        "error": error,
    }


def _publish_brief(run_dir: Path, rendered: str) -> None:
    temporary = run_dir / ".brief.md.tmp"
    try:
        temporary.write_text(rendered, encoding="utf-8")
        if temporary.read_text(encoding="utf-8") != rendered:
            raise _OutputError("回读与渲染内容不一致")
        os.replace(temporary, run_dir / "brief.md")
    except OSError as exc:
        raise _OutputError(exc.strerror or str(exc)) from exc


def _commit_result(run_dir: Path, result: dict) -> None:
    temporary = run_dir / ".result.json.tmp"
    payload = json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n"
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, run_dir / "result.json")


def _cleanup_uncommitted(run_dir: Path) -> None:
    for name in (".brief.md.tmp", ".result.json.tmp", "brief.md"):
        try:
            (run_dir / name).unlink(missing_ok=True)
        except OSError:
            pass
