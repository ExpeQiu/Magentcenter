"""宿主门面。读工具向宿主要字节；模型可离线摘录，也可由宿主逐轮决策。"""

import hashlib
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Optional

from .model import decide as offline_decide
from .runner import Journal, TaskError, _validate_task_shape, exit_code_for, run
from .tools import ReadError, ReadResult, ToolError, unsafe_relative


SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,100}$")
TURN_FIELDS = {"type", "sessionId", "home", "goal", "source", "sections", "limits", "model", "kind"}
CHAT_FIELDS = {"type", "sessionId", "home", "goal", "limits", "model", "kind"}
CHAT_REQUIRED = {"type", "sessionId", "home", "goal", "model", "kind"}
CHAT_CAPS = {"turns": 24, "calls": 20, "bytes": 65536}
CHAT_CALL_KEYS = {"type", "name", "args"}
CHAT_FINISH_KEYS = {"type", "text"}
TURN_REQUIRED = {"type", "sessionId", "home", "goal", "source", "sections"}
RESUME_FIELDS = {"type", "sessionId", "home"}


def authorize_declared(workspace: Path, source: str, args: dict) -> Path:
    """核对路径是否就是任务声明的资料。不读取磁盘。"""
    if not isinstance(args, dict):
        raise ToolError("path_denied", "路径不在授权范围内")
    path_text = args.get("path")
    if not isinstance(path_text, str) or unsafe_relative(path_text) or path_text != source:
        raise ToolError("path_denied", "路径不在授权范围内")
    root = Path(workspace).resolve()
    candidate = (root / path_text).resolve()
    if not candidate.is_relative_to(root):
        raise ToolError("path_denied", "解析后的路径逃出工作区")
    return candidate


class _Bridge:
    def __init__(self, stdin, stdout, workspace: Path):
        self.stdin = stdin
        self.stdout = stdout
        self.workspace = workspace
        self.calls = 0

    def send(self, payload: dict) -> None:
        self.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.stdout.flush()

    def read(self, path: Path, limit: int) -> ReadResult:
        relative = path.resolve().relative_to(self.workspace.resolve()).as_posix()
        self.calls += 1
        call_id = f"c{self.calls}"
        self.send(
            {
                "type": "tool_call",
                "name": "read_file",
                "callId": call_id,
                "arguments": {"path": relative},
                "limit": limit,
            }
        )
        line = self.stdin.readline()
        if line == "":
            raise ReadError("read_error", "宿主未返回工具结果")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReadError("read_error", "宿主结果不是合法 JSON") from exc
        if not isinstance(reply, dict) or reply.get("type") != "tool_result" or reply.get("callId") != call_id:
            raise ReadError("read_error", "宿主结果与本次调用不对应")
        if reply.get("ok") is not True:
            code = reply.get("code") if isinstance(reply.get("code"), str) and reply.get("code") else "read_error"
            message = reply.get("message") if isinstance(reply.get("message"), str) and reply.get("message") else "宿主拒绝读取"
            raise ReadError(code, message)
        text = reply.get("text")
        if not isinstance(text, str):
            raise ReadError("read_error", "宿主未返回文本")
        data = text.encode("utf-8")
        if len(data) > limit:
            raise ReadError("input_too_large", "资料超过字节上限")
        return ReadResult(text, hashlib.sha256(data).hexdigest())

    def decide(self, task_view: dict, history: list) -> dict:
        """向宿主索取一轮动作。结构错误留给执行循环按 invalid_action 修正。"""
        self.send({"type": "model_request", "task": task_view, "history": history})
        line = self.stdin.readline()
        if line == "":
            raise RuntimeError("宿主未返回模型决策")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError:
            return {"type": "invalid"}
        if not isinstance(reply, dict) or reply.get("type") != "model_action":
            return {"type": "invalid"}
        action = reply.get("action")
        if not isinstance(action, dict):
            return {"type": "invalid"}
        return action

    def invoke(self, name: str, args: dict) -> dict:
        self.calls += 1
        call_id = f"c{self.calls}"
        self.send({"type": "tool_call", "name": name, "callId": call_id, "arguments": args})
        line = self.stdin.readline()
        if line == "":
            raise ReadError("read_error", "宿主未返回工具结果")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReadError("read_error", "宿主结果不是合法 JSON") from exc
        if not isinstance(reply, dict) or reply.get("type") != "tool_result" or reply.get("callId") != call_id:
            raise ReadError("read_error", "宿主结果与本次调用不对应")
        if reply.get("ok") is not True:
            code = reply.get("code") if isinstance(reply.get("code"), str) and reply.get("code") else "tool_error"
            message = reply.get("message") if isinstance(reply.get("message"), str) and reply.get("message") else "宿主拒绝执行"
            return {"ok": False, "code": code, "message": message}
        text = reply.get("text")
        if not isinstance(text, str):
            raise ReadError("read_error", "宿主未返回文本")
        return {"ok": True, "text": text}


def serve(stdin, stdout) -> int:
    """处理一行请求。成功时最后一行是 result，退出码为 0。"""
    line = stdin.readline()
    if line.strip() == "":
        _send(stdout, {"type": "result", "ok": False, "code": "invalid_task", "message": "缺少请求"})
        return 2
    try:
        request = json.loads(line)
    except json.JSONDecodeError:
        _send(stdout, {"type": "result", "ok": False, "code": "invalid_task", "message": "请求不是合法 JSON"})
        return 2
    if not isinstance(request, dict):
        _send(stdout, {"type": "result", "ok": False, "code": "invalid_task", "message": "请求必须是对象"})
        return 2
    kind = request.get("type")
    try:
        if kind == "resume":
            return _resume(request, stdout)
        if kind == "turn":
            return _turn(request, stdin, stdout)
    except TaskError as exc:
        _send(stdout, {"type": "result", "ok": False, "code": exc.code, "message": exc.message})
        return 2 if exc.code in {"invalid_task", "missing_input", "missing_session"} else 3
    except OSError as exc:
        detail = exc.strerror or str(exc)
        _send(stdout, {"type": "result", "ok": False, "code": "output_error", "message": f"无法写入会话：{detail}"})
        return 5
    _send(stdout, {"type": "result", "ok": False, "code": "invalid_task", "message": "请求类型无效"})
    return 2


def _turn(request: dict, stdin, stdout) -> int:
    if request.get("kind") == "chat":
        return _chat(request, stdin, stdout)
    if request.get("kind") not in {None, "brief"}:
        raise TaskError("invalid_task", "任务类型无效")
    if set(request) - TURN_FIELDS or not TURN_REQUIRED <= set(request):
        raise TaskError("invalid_task", "请求字段不符合契约")
    session_id = _session_id(request.get("sessionId"))
    home = _home(request.get("home"))
    limits = request.get("limits", {"turns": 4, "calls": 2, "bytes": 65536})
    task = {
        "goal": request.get("goal"),
        "source": request.get("source"),
        "sections": request.get("sections"),
        "limits": limits,
    }
    _validate_task_shape(task)
    if unsafe_relative(task["source"]):
        raise TaskError("invalid_task", "资料路径无效")
    model = request.get("model", "offline")
    if model not in {"offline", "host"}:
        raise TaskError("invalid_task", "模型模式无效")
    session_dir = _session_dir(home, session_id)
    workspace = session_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())
    run_dir = session_dir / run_id
    run_dir.mkdir()
    _log(run_id, session_id, "started", model)
    bridge = _Bridge(stdin, stdout, workspace)

    def on_event(record: dict) -> None:
        bridge.send({**record, "type": "event"})

    result = run(
        task,
        workspace,
        run_dir,
        offline_decide if model == "offline" else bridge.decide,
        bridge.read,
        hooks={"on_event": on_event},
        authorize_path=authorize_declared,
    )
    if result["status"] != "succeeded":
        error = result.get("error") or {}
        _log(run_id, session_id, "failed")
        _send(
            stdout,
            {
                "type": "result",
                "ok": False,
                "sessionId": session_id,
                "runId": run_id,
                "code": error.get("code", "failed"),
                "message": error.get("message", "内核未完成"),
            },
        )
        return exit_code_for(result)
    final = (run_dir / "brief.md").read_text(encoding="utf-8")
    payload = {
        "sessionId": session_id,
        "runId": run_id,
        "status": "succeeded",
        "finalResponse": final,
    }
    _write_json(session_dir / "latest.json", payload)
    _log(run_id, session_id, "succeeded")
    _send(stdout, {"type": "result", "ok": True, "resumed": False, **payload})
    return 0


def _chat(request: dict, stdin, stdout) -> int:
    if set(request) - CHAT_FIELDS or not CHAT_REQUIRED <= set(request):
        raise TaskError("invalid_task", "请求字段不符合契约")
    if request.get("model") != "host":
        raise TaskError("invalid_task", "聊天必须由宿主决策")
    goal = request.get("goal")
    if not isinstance(goal, str) or goal.strip() == "":
        raise TaskError("invalid_task", "goal 必须是非空字符串")
    limits = _chat_limits(request.get("limits", dict(CHAT_CAPS)))
    session_id = _session_id(request.get("sessionId"))
    home = _home(request.get("home"))
    session_dir = _session_dir(home, session_id)
    run_id = str(uuid.uuid4())
    run_dir = session_dir / run_id
    run_dir.mkdir()
    _log(run_id, session_id, "started", "host")
    bridge = _Bridge(stdin, stdout, session_dir)
    journal = Journal(run_dir, run_id, lambda record: bridge.send({**record, "type": "event"}))
    history = _load_transcript(session_dir)
    steps = chat_steps(goal, limits, history, journal)
    try:
        try:
            request = next(steps)
            while True:
                kind, first, second = request
                try:
                    value = bridge.decide(first, second) if kind == "decide" else bridge.invoke(first, second)
                except Exception as exc:
                    request = steps.throw(exc)
                else:
                    request = steps.send(value)
        except TaskError as exc:
            status = 4 if exc.code in {"turn_limit", "call_limit"} else 3
            return _chat_stop(stdout, journal, session_id, run_id, exc.code, exc.message, status)
        except StopIteration as done:
            text = done.value
            _remember(session_dir, goal, text)
            payload = {"sessionId": session_id, "runId": run_id, "status": "succeeded", "finalResponse": text}
            _write_json(session_dir / "latest.json", payload)
            _log(run_id, session_id, "succeeded")
            _send(stdout, {"type": "result", "ok": True, "resumed": False, **payload})
            return 0
    finally:
        journal.close()


def chat_steps(goal, limits, history, journal):
    """Share the host loop between the JSONL transport and async in-process adapters."""
    limits = _chat_limits(limits)
    turns_used = 0
    calls_used = 0
    journal.emit("started")
    while True:
        if turns_used >= limits["turns"]:
            raise TaskError("turn_limit", "轮次已用尽")
        turns_used += 1
        journal.turn = turns_used
        try:
            action = yield ("decide", {"goal": goal}, history)
        except Exception as exc:
            raise TaskError("model_error", f"模型异常：{exc}")
        journal.emit("decision", action=action.get("type") if isinstance(action, dict) else "invalid")
        problem = _chat_action_error(action)
        if problem:
            journal.emit("rejected", code="invalid_action")
            history.append({"type": "error", "code": "invalid_action", "message": problem})
            continue
        if action["type"] == "call_tool":
            if calls_used >= limits["calls"]:
                raise TaskError("call_limit", "工具次数已用尽")
            calls_used += 1
            name = action["name"]
            journal.emit("tool_requested", name=name)
            try:
                outcome = yield ("invoke", name, action["args"])
            except ReadError as exc:
                raise TaskError(exc.code, exc.message)
            journal.emit("tool_result", name=name, ok=outcome["ok"], **({} if outcome["ok"] else {"code": outcome["code"]}))
            if outcome["ok"]:
                if len(outcome["text"].encode("utf-8")) > limits["bytes"]:
                    raise TaskError("input_too_large", "工具结果超过字节上限")
                history.append({"type": "tool_result", "name": name, "text": outcome["text"]})
            else:
                history.append({"type": "error", "code": outcome["code"], "message": outcome["message"]})
            continue
        text = action["text"]
        if text.strip() == "":
            journal.emit("rejected", code="empty_reply")
            history.append({"type": "error", "code": "empty_reply", "message": "答复为空"})
            continue
        if len(text.encode("utf-8")) > limits["bytes"]:
            journal.emit("rejected", code="input_too_large")
            history.append({"type": "error", "code": "input_too_large", "message": "答复超过字节上限"})
            continue
        journal.emit("delivered", artifact="reply")
        return text


def _chat_limits(value) -> dict:
    if not isinstance(value, dict) or set(value) != set(CHAT_CAPS):
        raise TaskError("invalid_task", "limits 字段不符合契约")
    limits = {}
    for key, cap in CHAT_CAPS.items():
        number = value[key]
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= cap:
            raise TaskError("invalid_task", f"{key} 必须是不超过 {cap} 的正整数")
        limits[key] = number
    return limits


def _chat_action_error(action) -> Optional[str]:
    if not isinstance(action, dict):
        return "动作必须是对象"
    if action.get("type") == "call_tool":
        if set(action) != CHAT_CALL_KEYS:
            return "call_tool 字段不符合契约"
        if not isinstance(action.get("name"), str) or action.get("name") == "":
            return "工具名必须是非空字符串"
        if not isinstance(action.get("args"), dict):
            return "args 必须是对象"
        return None
    if action.get("type") == "finish":
        if set(action) != CHAT_FINISH_KEYS or not isinstance(action.get("text"), str):
            return "finish 必须只包含文本"
        return None
    return "没有可执行的动作"


def _chat_stop(stdout, journal: Journal, session_id: str, run_id: str, code: str, message: str, status: int) -> int:
    journal.emit("failed", code=code)
    _log(run_id, session_id, "failed")
    _send(stdout, {"type": "result", "ok": False, "sessionId": session_id, "runId": run_id, "code": code, "message": message})
    return status


def _load_transcript(session_dir: Path) -> list:
    path = session_dir / "transcript.json"
    if not path.is_file():
        return []
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(saved, list):
        return []
    history = []
    for item in saved:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        text = item.get("text")
        if role in {"user", "assistant"} and isinstance(text, str):
            history.append({"type": "exchange", "role": role, "text": text})
    return history


def _remember(session_dir: Path, goal: str, reply: str) -> None:
    rows = []
    for item in _load_transcript(session_dir):
        rows.append({"role": item["role"], "text": item["text"]})
    rows.extend(({"role": "user", "text": goal}, {"role": "assistant", "text": reply}))
    _write_json(session_dir / "transcript.json", rows)


def _resume(request: dict, stdout) -> int:
    if set(request) != RESUME_FIELDS:
        raise TaskError("invalid_task", "请求字段不符合契约")
    session_id = _session_id(request.get("sessionId"))
    home = _home(request.get("home"))
    latest = _session_dir(home, session_id) / "latest.json"
    if not latest.is_file():
        raise TaskError("missing_session", "会话没有可恢复的答复")
    try:
        saved = json.loads(latest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TaskError("output_error", "会话记录无法读取") from exc
    if not isinstance(saved, dict) or not isinstance(saved.get("finalResponse"), str):
        raise TaskError("output_error", "会话记录无法读取")
    run_id = saved.get("runId") if isinstance(saved.get("runId"), str) else ""
    _log(run_id, session_id, "resumed")
    _send(
        stdout,
        {
            "type": "result",
            "ok": True,
            "resumed": True,
            "sessionId": session_id,
            "runId": run_id,
            "finalResponse": saved["finalResponse"],
        },
    )
    return 0


def _session_id(value) -> str:
    if not isinstance(value, str) or SESSION_ID.fullmatch(value) is None:
        raise TaskError("invalid_task", "会话编号无效")
    return value


def _home(value) -> Path:
    if not isinstance(value, str) or value == "" or not Path(value).is_absolute():
        raise TaskError("invalid_task", "会话目录必须是绝对路径")
    return Path(value)


def _session_dir(home: Path, session_id: str) -> Path:
    root = home.resolve()
    directory = root / "sessions" / session_id
    if not directory.is_relative_to(root):
        raise TaskError("invalid_task", "会话路径无效")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _write_json(path: Path, payload: dict) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _send(stdout, payload: dict) -> None:
    stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    stdout.flush()


def _log(run_id: str, session_id: str, status: str, model: Optional[str] = None) -> None:
    payload = {"event": "cmharness_turn", "run_id": run_id, "session_id": session_id, "status": status}
    if model is not None:
        payload["model"] = model
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), file=sys.stderr, flush=True)
