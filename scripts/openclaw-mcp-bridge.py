#!/usr/bin/env python3
"""OpenClaw stdio 桥：把云端 /mcp 包成 stdio，并登记本机子智能体。

配对码和地址来自环境变量，不写进仓库。
AGENTCENTER_MCP_URL  默认 http://47.113.225.93:8080/mcp
AGENTCENTER_PAIR_CODE  仅在本地还没有有效会话时使用
"""
import hashlib
import tempfile
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = os.environ.get("AGENTCENTER_MCP_URL", "http://47.113.225.93:8080/mcp")
PAIR = os.environ.get("AGENTCENTER_PAIR_CODE", "")
SESSION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".mcp-session")
HEARTBEAT_SECONDS = 20


def http_post(payload, session=None, with_pair=False):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session:
        headers["Mcp-Session-Id"] = session
    url = BASE
    if with_pair and PAIR:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}pair={PAIR}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        sid = resp.headers.get("Mcp-Session-Id")
        raw = resp.read().decode()
    out = None
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if line.startswith("{"):
            try:
                out = json.loads(line)
            except json.JSONDecodeError:
                pass
    return out, sid


def load_session():
    if not os.path.exists(SESSION_FILE):
        return None
    try:
        return open(SESSION_FILE, encoding="utf-8").read().strip() or None
    except OSError:
        return None


def save_session(sid):
    if not sid:
        return
    with open(SESSION_FILE, "w", encoding="utf-8") as handle:
        handle.write(sid)


def session_alive(sid):
    try:
        resp, _ = http_post({"jsonrpc": "2.0", "id": 99, "method": "ping"}, sid)
    except (urllib.error.URLError, TimeoutError, OSError):
        return False
    return bool(resp) and "error" not in resp


def ensure_session():
    sid = load_session()
    if sid and session_alive(sid):
        return sid
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "jiabao-mcp-bridge", "version": "1.1"},
        },
    }
    try:
        resp, sid = http_post(init, with_pair=True)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"initialize failed: HTTP {exc.code} {detail}") from exc
    if resp and resp.get("result") and sid:
        save_session(sid)
        try:
            http_post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        return sid
    return None


def local_agents():
    """扫描本机 OpenClaw。失败时返回 None，避免用空名单盖掉名册。"""
    try:
        proc = subprocess.run(
            ["openclaw", "agents", "list", "--json"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        sys.stderr.write(f"agentcenter-mcp: scan failed {exc}\n")
        return None
    raw = proc.stdout or ""
    start = raw.find("[")
    brace = raw.find("{")
    if start < 0 or (brace >= 0 and brace < start):
        start = brace
    if start < 0:
        sys.stderr.write("agentcenter-mcp: scan returned no json\n")
        return None
    try:
        data = json.loads(raw[start:])
    except json.JSONDecodeError:
        sys.stderr.write("agentcenter-mcp: scan json unparsed\n")
        return None
    entries = data if isinstance(data, list) else data.get("agents") if isinstance(data, dict) else []
    agents = []
    for item in entries or []:
        if not isinstance(item, dict):
            continue
        agent_id = str(item.get("id") or item.get("name") or "").strip()
        if not agent_id:
            continue
        name = str(item.get("name") or item.get("identityName") or agent_id).strip() or agent_id
        agents.append(
            {
                "id": agent_id,
                "name": name,
                "runtime": "openclaw",
                "model": str(item.get("model") or ""),
            }
        )
    return attach_duties(agents)


_DUTY_MARKS = ("职责", "Role", "Title", "负责", "团队", "定位", "Name")
_DUTY_TEMPLATE = ("pick something", "fill this", "who am i", "your workspace")


def excerpt_identity(text):
    """与云端短名单同一套摘录：只要职责行。"""
    lines = []
    for line in (text or "").splitlines():
        lowered = line.lower()
        if any(mark in lowered for mark in _DUTY_TEMPLATE):
            continue
        stripped = line.strip(" -*#|>")
        if not stripped or not any(mark in stripped for mark in _DUTY_MARKS):
            continue
        lines.append(stripped)
    return " ".join(lines)[:400]


def _openclaw_workspaces():
    path = Path.home() / ".openclaw" / "openclaw.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    entries = (data.get("agents") or {}).get("entries") or {}
    found = {}
    if not isinstance(entries, dict):
        return found
    for agent_id, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        raw = str(entry.get("workspace") or "").strip()
        if not raw:
            continue
        workspace = Path(raw).expanduser()
        if workspace.is_dir():
            found[str(agent_id)] = workspace
    return found


def attach_duties(agents):
    """把 IDENTITY.md 里的职责行附到上报名单，云端才能按职责派发。"""
    workspaces = _openclaw_workspaces()
    home = Path.home() / ".openclaw" / "agents"
    for agent in agents:
        agent_id = str(agent.get("id") or "")
        workspace = workspaces.get(agent_id) or (home / agent_id)
        path = workspace / "IDENTITY.md"
        if not path.is_file():
            continue
        try:
            duty = excerpt_identity(path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            sys.stderr.write(f"agentcenter-mcp: duty skipped {agent_id} {exc}\n")
            continue
        if duty:
            agent["duty"] = duty
    return agents


def call_tool(sid, name, arguments):
    resp, _ = http_post(
        {
            "jsonrpc": "2.0",
            "id": 50,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        sid,
    )
    if not resp:
        raise RuntimeError("no response")
    if resp.get("error"):
        raise RuntimeError(str(resp["error"].get("message") or resp["error"]))
    return resp


def publish_agents(sid):
    agents = local_agents()
    if agents is None or not sid:
        return
    try:
        call_tool(sid, "register_agents", {"hostname": socket.gethostname(), "agents": agents})
    except Exception as exc:
        sys.stderr.write(f"agentcenter-mcp: register skipped {exc}\n")
        return
    sys.stderr.write(f"agentcenter-mcp: registered agents={len(agents)}\n")


def heartbeat(stop):
    while not stop.wait(HEARTBEAT_SECONDS):
        sid = load_session()
        if not sid:
            continue
        try:
            http_post({"jsonrpc": "2.0", "id": 98, "method": "ping"}, sid)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            sys.stderr.write(f"agentcenter-mcp: ping failed {exc}\n")


def tool_payload(resp):
    if not resp or resp.get("error"):
        return None
    content = ((resp.get("result") or {}).get("content") or [])
    if not content or not isinstance(content[0], dict):
        return None
    text = content[0].get("text") or ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def reply_text(raw):
    """OpenClaw --json 的答复在 result.payloads[0].text。取不到就留下原文。"""
    start = (raw or "").find("{")
    if start < 0:
        return (raw or "").strip()
    try:
        data = json.loads(raw[start:])
    except json.JSONDecodeError:
        return (raw or "").strip()
    if not isinstance(data, dict):
        return (raw or "").strip()
    payloads = (data.get("result") or {}).get("payloads") if isinstance(data.get("result"), dict) else None
    if payloads and isinstance(payloads[0], dict) and payloads[0].get("text"):
        return str(payloads[0]["text"]).strip()
    for key in ("text", "output", "reply"):
        if data.get(key):
            return str(data[key]).strip()
    return (raw or "").strip()


def run_agent(task):
    prompt = task.get("prompt") or ""
    system_prompt = task.get("system_prompt") or ""
    message = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt
    agent = task.get("agent_id") or "main"
    session = task.get("session_id") or f"mcp-{str(task.get('id') or '')[:8]}"
    cmd = [
        "openclaw",
        "agent",
        "--json",
        "--session-id",
        session,
        "--agent",
        agent,
        "--message",
        message,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "failed", "output": "", "error": str(exc)}
    text = reply_text(proc.stdout or "")
    if proc.returncode != 0 and not text:
        return {"status": "failed", "output": "", "error": (proc.stderr or "")[:500]}
    return {"status": "completed", "output": text[:8000], "error": ""}


def result_dir():
    endpoint = hashlib.sha256(BASE.encode()).hexdigest()[:16]
    return Path(SESSION_FILE).parent / ".mcp-results" / endpoint


def persist_result(task, result):
    directory = result_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = dict(result, task_id=task["id"], execution_id=task.get("execution_id", ""),
                   generation=task.get("assignment_generation"))
    key = hashlib.sha256((payload["execution_id"] or task["id"]).encode()).hexdigest()
    path = directory / f"{key}.json"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w") as tmp:
        json.dump(payload, tmp, ensure_ascii=False)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
    return path


def flush_results(sid):
    for path in result_dir().glob("*.json"):
        try:
            body = json.loads(path.read_text())
            receipt = tool_payload(call_tool(sid, "finish_task", body))
            if not receipt or receipt.get("id") != body["task_id"] or receipt.get("status") != body["status"]:
                raise RuntimeError("missing result acknowledgement")
            path.unlink(missing_ok=True)
        except urllib.error.HTTPError as exc:
            if exc.code != 409:
                raise
            path.replace(path.with_suffix(".rejected"))
            sys.stderr.write(f"agentcenter-mcp: result conflict {path.name}\n")
        except json.JSONDecodeError:
            path.replace(path.with_suffix(".invalid"))


def serve():
    """常驻探活，并经 MCP 领取、回写本节点任务。"""
    while True:
        try:
            sid = ensure_session()
        except Exception as exc:
            sys.stderr.write(f"agentcenter-mcp: {exc}\n")
            sid = None
        if not sid:
            sys.stderr.write("agentcenter-mcp: 无法建立 MCP 会话，20 秒后重试\n")
            time.sleep(20)
            continue
        publish_agents(sid)
        stop = threading.Event()
        threading.Thread(target=heartbeat, args=(stop,), daemon=True).start()
        sys.stderr.write("agentcenter-mcp: serve online\n")
        while sid:
            try:
                flush_results(sid)
                resp, _ = http_post(
                    {
                        "jsonrpc": "2.0",
                        "id": 51,
                        "method": "tools/call",
                        "params": {"name": "claim_task", "arguments": {"fenced_start": True}},
                    },
                    sid,
                )
                payload = tool_payload(resp) or {}
                task = payload.get("task")
                if not task:
                    time.sleep(15)
                    continue
                sys.stderr.write(f"agentcenter-mcp: claimed task={task.get('id')}\n")
                if task.get("execution_id"):
                    receipt = tool_payload(call_tool(sid, "claim_task", {
                        "start_id": task["execution_id"],
                        "generation": task["assignment_generation"],
                    }))
                    if not receipt or receipt.get("started") != task["execution_id"]:
                        raise RuntimeError("missing start acknowledgement")
                result = run_agent(task)
                persist_result(task, result)
                flush_results(sid)
                sys.stderr.write(
                    f"agentcenter-mcp: finished task={task.get('id')} status={result['status']}\n"
                )
            except Exception as exc:
                sys.stderr.write(f"agentcenter-mcp: serve loop {exc}\n")
                time.sleep(15)
                if not session_alive(sid):
                    sid = None
        stop.set()


def main():
    if "--serve" in sys.argv:
        serve()
        return
    try:
        sid = ensure_session()
    except Exception as exc:
        sid = None
        sys.stderr.write(f"agentcenter-mcp: {exc}\n")
    if not sid:
        sys.stderr.write("agentcenter-mcp: 无法建立 MCP 会话（配对码可能已失效）\n")
    else:
        publish_agents(sid)
    stop = threading.Event()
    threading.Thread(target=heartbeat, args=(stop,), daemon=True).start()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = req.get("id")
        method = req.get("method")
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        try:
            if method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "agentcenter-bridge", "version": "0.3.0"},
                    },
                }
            elif method == "tools/list":
                remote, _ = http_post(
                    {"jsonrpc": "2.0", "id": mid, "method": "tools/list", "params": params},
                    sid,
                )
                resp = remote or {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "error": {"code": -32603, "message": "no response"},
                }
            elif method == "tools/call":
                remote, _ = http_post(
                    {"jsonrpc": "2.0", "id": mid, "method": "tools/call", "params": params},
                    sid,
                )
                resp = remote or {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "error": {"code": -32603, "message": "no response"},
                }
            elif method in ("notifications/initialized", "notifications/cancelled"):
                continue
            else:
                resp = {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "error": {"code": -32601, "message": f"method not found: {method}"},
                }
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            out.write(
                json.dumps(
                    {"jsonrpc": "2.0", "id": mid, "error": {"code": exc.code, "message": body}},
                    ensure_ascii=False,
                )
                + "\n"
            )
            out.flush()
        except Exception as exc:
            out.write(
                json.dumps(
                    {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(exc)}},
                    ensure_ascii=False,
                )
                + "\n"
            )
            out.flush()


if __name__ == "__main__":
    main()
