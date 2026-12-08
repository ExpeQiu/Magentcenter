"""设备侧连接器。

扫描本机 OpenClaw / Hermes，上报给云端协调器，绑定后领取任务并在本机执行。
只使用标准库，可单独安装：pip install agentcenter-fleet && fleet-edge

环境变量：
  AGENTCENTER_URL        云端协调器，默认 http://127.0.0.1:8013
  FLEET_ENROLL_TOKEN     与云端 .env 相同
  FLEET_NODE_ID          优先；否则读 AGENTCENTER_DATA_DIR/node_identity.json；最后才主机名 slug
  FLEET_NODE_NAME
  FLEET_NODE_TOKEN_FILE  令牌落盘路径
  AGENTCENTER_DATA_DIR   与本地 Core 共用身份与 PID
  FLEET_MOCK=1           不调用本机 CLI
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import platform
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

logger = logging.getLogger("fleet-edge")
_RESULT_LOCK = threading.Lock()
_PERMANENT_HTTP = {400, 403, 404, 409}


class FinishRejected(RuntimeError):
    def __init__(self, code: int):
        self.code = code
        super().__init__(f"finish rejected http {code}")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def resolved_node_token(saved: str, returned: str) -> str:
    """已绑定的节点再握手时，云端不换发令牌，要留着原来的。"""
    return (returned or "").strip() or (saved or "").strip()


def handshake_proof(secret: str, role: str, material: str) -> str:
    msg = f"fleet.handshake.v1.{role}.{material}".encode()
    mac = hmac.new(secret.encode(), msg, hashlib.sha256)
    return mac.hexdigest()


def sign_body(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return mac.hexdigest()


class Cloud:
    def __init__(self, base: str, enroll_token: str, node_token: str = ""):
        self.base = base.rstrip("/")
        self.enroll_token = enroll_token
        self.node_token = node_token

    def _request(self, method: str, path: str, payload: dict | None = None, auth: bool = False) -> dict:
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if auth:
            req.add_header("X-Node-Token", self.node_token)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            logger.error("cloud %s %s -> %s %s", method, path, e.code, detail[:300])
            raise

    def enroll(self, body: dict) -> dict:
        body = {**body, "enroll_token": self.enroll_token}
        result = self._request("POST", "/api/fleet/enroll", body)
        self.node_token = result.get("node_token") or ""
        logger.info("enrolled node=%s mode=%s", result.get("node_id"), result.get("mode"))
        return result

    def handshake(self, body: dict) -> dict:
        """把本机资源绑定到云端，并取回其他端的资源与能力。"""
        nonce = secrets.token_hex(16)
        offered = self._request(
            "POST",
            "/api/fleet/handshake",
            {**body, "enroll_token": self.enroll_token, "nonce": nonce},
        )
        challenge = str(offered.get("challenge") or "")
        expected = handshake_proof(self.enroll_token, "cloud", f"{nonce}.{challenge}")
        proof = str(offered.get("cloud_proof") or "")
        if len(expected) != len(proof) or not hmac.compare_digest(expected, proof):
            logger.error("cloud handshake proof mismatch node=%s", body.get("node_id"))
            raise RuntimeError("cloud handshake proof mismatch")
        accepted = self._request(
            "POST",
            "/api/fleet/handshake/accept",
            {
                "enroll_token": self.enroll_token,
                "node_id": body.get("node_id") or "",
                "proof": handshake_proof(self.enroll_token, "client", challenge),
            },
        )
        self.node_token = resolved_node_token(self.node_token, str(accepted.get("node_token") or ""))
        peers = accepted.get("peers") or []
        logger.info(
            "handshake bound node=%s agents=%d peers=%d",
            accepted.get("node_id"),
            len(accepted.get("agents") or []),
            len(peers) if isinstance(peers, list) else 0,
        )
        return accepted

    def heartbeat(self, body: dict) -> None:
        self._request("POST", "/api/fleet/heartbeat", body, auth=True)

    def call_agent(self, node_id: str, runtime: str, agent_id: str, prompt: str) -> dict:
        """让其他端上的智能体或子智能体执行任务。云端负责派到那一台。"""
        result = self._request(
            "POST",
            "/api/fleet/call",
            {
                "node_id": node_id,
                "runtime": runtime,
                "agent_id": agent_id,
                "prompt": prompt,
            },
            auth=True,
        )
        logger.info(
            "call peer node=%s runtime=%s agent=%s task=%s kind=%s",
            result.get("node_id"),
            runtime,
            agent_id,
            result.get("id"),
            result.get("kind"),
        )
        return result

    def claim(self) -> dict | None:
        data = self._request("POST", "/api/fleet/claim", {}, auth=True)
        return data.get("task")

    def finish(self, task_id: str, body: dict) -> None:
        try:
            self._request("POST", f"/api/fleet/tasks/{task_id}/finish", body, auth=True)
        except urllib.error.HTTPError as exc:
            if exc.code in _PERMANENT_HTTP:
                raise FinishRejected(exc.code) from exc
            raise


def slug_node_id(hostname: str) -> str:
    base = (hostname or "").split(".")[0].lower()
    base = re.sub(r"[^a-z0-9_-]", "-", base).strip("-")
    return (base or "device")[:64]


def resolve_node_id(explicit: str = "", hostname: str = "") -> str:
    """优先显式 ID，其次与 Core 共用的 node_identity.json，最后才主机名 slug。"""
    if (explicit or "").strip():
        return explicit.strip()
    data_dir = Path(
        _env("AGENTCENTER_DATA_DIR")
        or str(Path.home() / "Library/Application Support/AgentCenter/data")
    )
    identity_path = data_dir / "node_identity.json"
    if identity_path.is_file():
        try:
            raw = json.loads(identity_path.read_text(encoding="utf-8"))
            node_id = str(raw.get("node_id") or "").strip()
            if node_id:
                logger.info("node_id from identity path=%s", identity_path)
                return node_id
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("identity read failed path=%s err=%s", identity_path, exc)
    return slug_node_id(hostname or socket.gethostname())


_COMPUTER_PLATFORMS = {"darwin", "win32", "windows"}
_AUDIO_SINK = "0000110b-0000-1000-8000-00805f9b34fb"
_BT_DEVICE = re.compile(r"^Device\s+([0-9A-Fa-f:]{17})\s+(.+)$")


def hardware_profile(mode: str, platform_name: str) -> bool:
    """与云端 hardware_link 同一条规则：非电脑平台的 plugin / webhook。"""
    kind = (mode or "").strip().lower()
    host = (platform_name or "").strip().lower()
    return kind in {"plugin", "webhook"} and bool(host) and host not in _COMPUTER_PLATFORMS


def signals_from_bluetooth(devices_text: str, infos: dict[str, str]) -> list[dict]:
    """只保留已经连上的蓝牙音频输出口。"""
    found: list[dict] = []
    seen: set[str] = set()
    for line in devices_text.splitlines():
        match = _BT_DEVICE.match(line.strip())
        if not match:
            continue
        mac = match.group(1).upper()
        name = match.group(2).strip() or mac
        info = infos.get(mac, "")
        lowered = info.lower()
        if _AUDIO_SINK not in lowered and "audio sink" not in lowered:
            continue
        connected = any(part.strip().lower() == "connected: yes" for part in info.splitlines())
        if not connected or mac in seen:
            continue
        seen.add(mac)
        found.append(
            {
                "id": f"bt:{mac}",
                "name": name[:128],
                "kind": "audio",
                "direction": "control",
                "state": "connected",
            }
        )
    return found


def scan_bluetooth_signals() -> list[dict]:
    if not shutil.which("bluetoothctl"):
        logger.info("bluetoothctl missing")
        return []
    devices = _run_scan(["bluetoothctl", "devices"])
    infos: dict[str, str] = {}
    for line in devices.splitlines():
        match = _BT_DEVICE.match(line.strip())
        if not match:
            continue
        mac = match.group(1)
        infos[mac.upper()] = _run_scan(["bluetoothctl", "info", mac])
    found = signals_from_bluetooth(devices, infos)
    logger.info("local scan signals=%d", len(found))
    return found


def _run_scan(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("scan failed cmd=%s err=%s", cmd[0], e)
        return ""
    return proc.stdout or ""


def _agents_from_openclaw_text(raw: str) -> list[dict]:
    start = raw.find("[")
    brace = raw.find("{")
    if start < 0 or (brace >= 0 and brace < start):
        start = brace
    if start < 0:
        return []
    try:
        data = json.loads(raw[start:])
    except json.JSONDecodeError:
        logger.warning("openclaw scan json unparsed head=%r", raw[:180])
        return []
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        entries = data.get("agents") or []
    else:
        return []
    agents: list[dict] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        agent_id = str(item.get("id") or item.get("name") or "").strip()
        if not agent_id:
            continue
        agents.append(
            {
                "id": agent_id,
                "name": str(item.get("name") or agent_id),
                "runtime": "openclaw",
                "model": str(item.get("model") or ""),
            }
        )
    return agents


def _scan_openclaw() -> list[dict]:
    agents: list[dict] = []
    if shutil.which("openclaw"):
        agents = _agents_from_openclaw_text(_run_scan(["openclaw", "agents", "list", "--json"]))
    if agents:
        return agents
    root = Path.home() / ".openclaw" / "agents"
    if not root.is_dir():
        return []
    for child in sorted(root.iterdir()):
        if child.is_dir() and not child.name.startswith("."):
            agents.append(
                {
                    "id": child.name,
                    "name": child.name,
                    "runtime": "openclaw",
                    "model": "",
                }
            )
    return agents


_HERMES_PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def hermes_executable() -> str | None:
    """systemd 用户服务的 PATH 不含 ~/.local/bin，不能只靠命令名。"""
    configured = os.environ.get("HERMES_EXECUTABLE", "").strip()
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("hermes")
    if found:
        return found
    home = Path.home()
    for candidate in (
        home / ".local" / "bin" / "hermes",
        home / ".hermes" / "hermes-agent" / "venv" / "bin" / "hermes",
        home / ".hermes" / "hermes-agent" / ".venv" / "bin" / "hermes",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def hermes_profile(agent: str) -> str:
    """只把 Hermes 认的配置名传进去。名册里的「Iot bot」这类名字会被 CLI 当成子命令。"""
    profile = (agent or "").strip()
    if not profile or profile == "default" or not _HERMES_PROFILE_RE.match(profile):
        return ""
    return profile


def hermes_command(agent: str, prompt: str) -> list[str] | None:
    executable = hermes_executable()
    if not executable:
        return None
    command = [executable]
    profile = hermes_profile(agent)
    if profile:
        command.extend(["--profile", profile])
    elif (agent or "").strip() and (agent or "").strip() != "default":
        logger.info("hermes profile skipped agent=%s reason=invalid-id", agent)
    command.extend(["chat", "-q", prompt, "--quiet", "--source", "tool", "--accept-hooks"])
    return command


def _scan_hermes() -> list[dict]:
    executable = hermes_executable()
    if not executable:
        return []
    text = _run_scan([executable, "profile", "list"])
    agents: list[dict] = []
    seen: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith("profile") or set(stripped) <= {"─", "-", " "}:
            continue
        token = stripped.lstrip("◆* ").split()
        if not token:
            continue
        profile_id = token[0]
        if profile_id.lower() in {"profile", "model", "gateway", "alias", "distribution"}:
            continue
        if not re.match(r"^[A-Za-z0-9_.-]+$", profile_id) or profile_id in seen:
            continue
        seen.add(profile_id)
        model = token[1] if len(token) > 1 and token[1] not in {"—", "-"} else ""
        agents.append(
            {
                "id": profile_id,
                "name": f"Hermes/{profile_id}",
                "runtime": "hermes",
                "model": model,
            }
        )
    return agents


_DUTY_MARKS = ("职责", "Role", "Title", "负责", "团队", "定位", "Name")
_DUTY_TEMPLATE = ("pick something", "fill this", "who am i", "your workspace")


def excerpt_identity(text: str) -> str:
    """与云端短名单同一套摘录：只要职责行，不要整份章程。"""
    lines: list[str] = []
    for line in (text or "").splitlines():
        lowered = line.lower()
        if any(mark in lowered for mark in _DUTY_TEMPLATE):
            continue
        stripped = line.strip(" -*#|>")
        if not stripped or not any(mark in stripped for mark in _DUTY_MARKS):
            continue
        lines.append(stripped)
    return " ".join(lines)[:400]


def _openclaw_workspaces() -> dict[str, Path]:
    path = Path.home() / ".openclaw" / "openclaw.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    entries = (data.get("agents") or {}).get("entries") or {}
    found: dict[str, Path] = {}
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


def _identity_file(agent: dict, workspaces: dict[str, Path]) -> Path | None:
    agent_id = str(agent.get("id") or "")
    runtime = str(agent.get("runtime") or "")
    if runtime == "openclaw":
        workspace = workspaces.get(agent_id) or (Path.home() / ".openclaw" / "agents" / agent_id)
        candidate = workspace / "IDENTITY.md"
        return candidate if candidate.is_file() else None
    if runtime == "hermes":
        root = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
        for relative in (Path("profiles") / agent_id, Path("agents") / agent_id):
            candidate = root / relative / "IDENTITY.md"
            if candidate.is_file():
                return candidate
    return None


def attach_duties(agents: list[dict]) -> list[dict]:
    workspaces = _openclaw_workspaces()
    attached = 0
    for agent in agents:
        path = _identity_file(agent, workspaces)
        if path is None:
            continue
        try:
            duty = excerpt_identity(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            logger.info("duty read failed agent=%s", agent.get("id"))
            continue
        if duty:
            agent["duty"] = duty
            attached += 1
    logger.info("local scan duties=%d agents=%d", attached, len(agents))
    return agents


def scan_agents() -> list[dict]:
    started = time.perf_counter()
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in _scan_openclaw() + _scan_hermes():
        key = (item["runtime"], item["id"])
        if key in seen:
            continue
        seen.add(key)
        found.append(item)
    attach_duties(found)
    logger.info(
        "local scan agents=%d elapsed_ms=%.0f",
        len(found),
        (time.perf_counter() - started) * 1000,
    )
    return found


def openclaw_gateway_running() -> bool:
    """本机 Gateway 已在跑时，agent --local 会被拒绝。"""
    if not shutil.which("openclaw"):
        return False
    try:
        proc = subprocess.run(
            ["openclaw", "gateway", "status"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("gateway status failed err=%s", e)
        return False
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    running = "Runtime: running" in text
    logger.info("openclaw gateway running=%s", running)
    return running


def gateway_blocks_local(text: str) -> bool:
    return "Run without --local" in text or "Gateway is running" in text


def openclaw_command(task: dict, prompt: str, *, local: bool) -> list[str]:
    agent = task.get("agent_id") or "default"
    session = task.get("session_id") or f"fleet-{str(task.get('id') or '')[:8]}"
    cmd = ["openclaw", "agent"]
    if local:
        cmd.append("--local")
    cmd.extend(
        [
            "--json",
            "--session-id",
            session,
            "--agent",
            agent,
            "--message",
            prompt,
        ]
    )
    return cmd


def run_local(task: dict, mock: bool) -> dict:
    runtime = task.get("runtime") or "openclaw"
    agent = task.get("agent_id") or "default"
    prompt = task.get("prompt") or ""
    system_prompt = task.get("system_prompt") or ""
    started = time.monotonic()
    logger.info(
        "execute task=%s runtime=%s agent=%s prompt_len=%d mock=%s",
        task.get("id"),
        runtime,
        agent,
        len(prompt),
        mock,
    )
    if mock:
        text = f"[mock:{runtime}/{agent}] {prompt[:200]}"
        return {
            "status": "completed",
            "output": text,
            "error": "",
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    full = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt
    if runtime == "hermes":
        command = hermes_command(agent, full)
        if not command:
            logger.error("hermes executable missing task=%s", task.get("id"))
            return {
                "status": "failed",
                "output": "",
                "error": "hermes not found",
                "duration_ms": 0,
            }
        logger.info("hermes execute task=%s executable=%s profile=%s", task.get("id"), command[0], hermes_profile(agent) or "default")
        commands = [command]
    else:
        use_local = not openclaw_gateway_running()
        commands = [openclaw_command(task, full, local=use_local)]
        if use_local:
            commands.append(openclaw_command(task, full, local=False))

    last = {"status": "failed", "output": "", "error": "runtime failed", "duration_ms": 0}
    for index, cmd in enumerate(commands):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except FileNotFoundError:
            return {"status": "failed", "output": "", "error": f"{cmd[0]} not found", "duration_ms": 0}
        except subprocess.TimeoutExpired:
            return {
                "status": "timeout",
                "output": "",
                "error": "local runtime timeout",
                "duration_ms": 600000,
            }
        duration_ms = int((time.monotonic() - started) * 1000)
        if proc.returncode == 0:
            logger.info("execute done task=%s duration_ms=%s local_flag=%s", task.get("id"), duration_ms, "--local" in cmd)
            return {
                "status": "completed",
                "output": (proc.stdout or "").strip(),
                "error": "",
                "duration_ms": duration_ms,
            }
        err = (proc.stderr or proc.stdout or "runtime failed").strip()
        last = {
            "status": "failed",
            "output": proc.stdout or "",
            "error": err[:4000],
            "duration_ms": duration_ms,
        }
        if index + 1 < len(commands) and gateway_blocks_local(err):
            logger.warning("retry without --local task=%s", task.get("id"))
            continue
        logger.error("execute failed task=%s code=%s", task.get("id"), proc.returncode)
        return last
    return last


def deliver_result(cloud: Cloud, store, task_id: str, result: dict) -> bool:
    """回传一条已落盘的结果。网络错误留下次补发，业务拒绝不再重试。"""
    with _RESULT_LOCK:
        try:
            cloud.finish(task_id, result)
        except FinishRejected as exc:
            store.mark_rejected(task_id, f"http {exc.code}")
            logger.error("result rejected task=%s code=%s", task_id, exc.code)
            return False
        except Exception as exc:
            store.note_error(task_id, type(exc).__name__)
            logger.exception("result delivery waiting task=%s", task_id)
            return False
        store.ack(task_id)
        logger.info("result delivered task=%s status=%s", task_id, result.get("status"))
        return True


def flush_pending(cloud: Cloud, store) -> tuple[int, int]:
    sent = 0
    held = 0
    for item in store.pending():
        if deliver_result(cloud, store, item["task_id"], item["result"]):
            sent += 1
        elif store.pending() and any(row["task_id"] == item["task_id"] for row in store.pending()):
            held += 1
    if sent or held:
        logger.info("result flush sent=%s held=%s", sent, held)
    return sent, held


def result_retry_loop(cloud: Cloud, stop: threading.Event) -> None:
    delay = 2.0
    while not stop.is_set():
        held = 0
        try:
            _sent, held = flush_pending(cloud, get_store())
        except Exception:
            logger.exception("result retry loop failed")
            held = 1
        delay = min(60.0, max(2.0, delay * 2)) if held else 2.0
        jitter = random.uniform(0, delay * 0.25)
        if stop.wait(delay + jitter):
            logger.info("result retry stopped")
            return


def execute_and_finish(cloud: Cloud, task: dict, mock: bool) -> None:
    store = get_store()
    attempt = int(task.get("attempt") or 1)
    if not store.begin(task["id"], attempt):
        logger.info("duplicate execution skipped task=%s attempt=%s", task.get("id"), attempt)
        for item in store.pending():
            if item["task_id"] == task["id"]:
                deliver_result(cloud, store, task["id"], item["result"])
        return
    result = run_local(task, mock)
    store.save_result(task["id"], result)
    deliver_result(cloud, store, task["id"], result)


def get_store() -> "EdgeStore":
    from agentcenter_fleet.store import EdgeStore

    path = _env("FLEET_EDGE_DB") or str(Path.home() / ".agentcenter" / "edge.db")
    return EdgeStore(path)


def serve_webhook(cloud: Cloud, port: int, secret: str, mock: bool) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            ts = self.headers.get("X-Fleet-Timestamp") or ""
            sig = self.headers.get("X-Fleet-Signature") or ""
            try:
                fresh = abs(int(time.time()) - int(ts)) <= 300
            except ValueError:
                fresh = False
            expected = sign_body(secret, ts, body)
            if not fresh or not hmac.compare_digest(expected, sig):
                logger.warning("webhook signature rejected")
                self.send_response(401)
                self.end_headers()
                return
            try:
                payload = json.loads(body.decode())
                task = payload.get("task") or {}
            except json.JSONDecodeError:
                self.send_response(400)
                self.end_headers()
                return
            if not task.get("id"):
                self.send_response(400)
                self.end_headers()
                return
            logger.info("webhook accepted task=%s", task["id"])
            threading.Thread(
                target=execute_and_finish, args=(cloud, task, mock), daemon=True
            ).start()
            raw = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, fmt: str, *args) -> None:
            logger.info("webhook " + fmt, *args)

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    logger.info("webhook listening port=%s", port)
    server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description="AgentCenter 设备连接器")
    parser.add_argument("--base-url", default=_env("AGENTCENTER_URL", "http://127.0.0.1:8013"))
    parser.add_argument("--enroll-token", default=_env("FLEET_ENROLL_TOKEN"))
    parser.add_argument("--node-id", default=_env("FLEET_NODE_ID"))
    parser.add_argument("--name", default=_env("FLEET_NODE_NAME"))
    parser.add_argument("--runtimes", default=_env("FLEET_RUNTIMES", "openclaw,hermes"))
    parser.add_argument("--token-file", default=_env("FLEET_NODE_TOKEN_FILE"))
    parser.add_argument("--mode", choices=["plugin", "webhook"], default=_env("FLEET_MODE", "plugin"))
    parser.add_argument("--webhook-url", default=_env("FLEET_WEBHOOK_URL"))
    parser.add_argument("--webhook-port", type=int, default=int(_env("FLEET_WEBHOOK_PORT", "8766") or "8766"))
    parser.add_argument("--mock", action="store_true", default=_env("FLEET_MOCK") in {"1", "true", "yes"})
    parser.add_argument("--once", action="store_true", help="领取并执行一条后退出")
    args = parser.parse_args()

    log_dir = Path.home() / ".agentcenter" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "fleet-edge.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_path, encoding="utf-8"),
        ],
    )
    logger.info("log file=%s", log_path)
    if not args.enroll_token:
        logger.error("需要 FLEET_ENROLL_TOKEN")
        return 2

    hostname = socket.gethostname()
    node_id = resolve_node_id(args.node_id, hostname)
    platform_name = platform.system().lower()
    hardware = hardware_profile(args.mode, platform_name)
    if hardware:
        agents = []
        signals = scan_bluetooth_signals()
        logger.info("hardware link signals=%d platform=%s", len(signals), platform_name)
    else:
        signals = []
        agents = scan_agents()
        if not agents:
            logger.error("本机没有扫到 OpenClaw 或 Hermes 智能体，无法上报")
            return 2
    token_path = Path(args.token_file or str(Path.home() / ".agentcenter" / f"{node_id}.token"))
    cloud = Cloud(args.base_url, args.enroll_token)
    identity = {
        "hostname": hostname,
        "platform": platform_name,
        "agents": agents,
        "signals": signals,
    }
    if token_path.is_file():
        cloud.node_token = token_path.read_text(encoding="utf-8").strip()
        logger.info("loaded node token file=%s", token_path)
    hello = {
        "node_id": node_id,
        "name": args.name or hostname.split(".")[0] or node_id,
        "hostname": hostname,
        "platform": identity["platform"],
        "agents": agents,
        "signals": signals,
        "mode": args.mode,
        "webhook_url": args.webhook_url if args.mode == "webhook" else "",
    }
    try:
        accepted = cloud.handshake(hello)
    except Exception:
        if not cloud.node_token:
            logger.exception("handshake failed node=%s", node_id)
            return 2
        logger.exception("handshake failed, keep saved token node=%s", node_id)
    else:
        token = resolved_node_token(cloud.node_token, str(accepted.get("node_token") or ""))
        if not token:
            logger.error("handshake missing node token node=%s", node_id)
            return 2
        if accepted.get("node_token"):
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(token, encoding="utf-8")
            try:
                token_path.chmod(0o600)
            except OSError:
                logger.warning("chmod token file failed path=%s", token_path)
        peers = accepted.get("peers") or []
        logger.info(
            "bound local agents=%d peers=%d node=%s",
            len(agents),
            len(peers) if isinstance(peers, list) else 0,
            node_id,
        )

    if args.mode == "webhook":
        threading.Thread(
            target=serve_webhook,
            args=(cloud, args.webhook_port, args.enroll_token, args.mock),
            daemon=True,
        ).start()

    flush_pending(cloud, get_store())
    stop_retry = threading.Event()
    threading.Thread(
        target=result_retry_loop,
        args=(cloud, stop_retry),
        name="fleet-result-retry",
        daemon=True,
    ).start()

    scan_box = {"at": time.time(), "agents": agents, "signals": signals}

    def current_agents() -> list[dict]:
        if hardware:
            return []
        if time.time() - scan_box["at"] >= 60:
            scan_box["agents"] = scan_agents()
            scan_box["at"] = time.time()
        return scan_box["agents"]

    def current_signals() -> list[dict]:
        if not hardware:
            return []
        if time.time() - scan_box["at"] >= 60:
            scan_box["signals"] = scan_bluetooth_signals()
            scan_box["at"] = time.time()
        return scan_box["signals"]

    def beat_loop() -> None:
        while True:
            try:
                cloud.heartbeat(
                    {
                        "hostname": hostname,
                        "platform": identity["platform"],
                        "agents": current_agents(),
                        "signals": current_signals(),
                    }
                )
            except Exception:
                logger.exception("heartbeat failed")
            time.sleep(15)

    threading.Thread(target=beat_loop, name="fleet-heartbeat", daemon=True).start()

    while True:
        if args.mode == "plugin":
            try:
                task = cloud.claim()
            except Exception:
                logger.exception("claim failed")
                task = None
            if task:
                execute_and_finish(cloud, task, args.mock)
                if args.once:
                    return 0
        elif args.once:
            return 0
        time.sleep(3)


if __name__ == "__main__":
    raise SystemExit(main())
