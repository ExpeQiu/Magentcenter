#!/usr/bin/env bash
# 超级AI 链路验收（不建会挂住的执行任务）。
# 1 云端健康 cloud/槽位 0
# 2 本机健康 full
# 3 飞书 URL 校验
# 4 无 Client Token 的 turn 拒绝
# 5 云端 Client enroll +「系统是否正常」
# 6 云端信息链 channel=client
# 7 本机 turn 走云端转发或本机闭环，并写入信息链
# 8 本机 Overview 三问
# 日志：logs/verify-superai-chain.log
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${AGENTCENTER_LOG_DIR_LOCAL:-$ROOT/logs}"
LOG_FILE="$LOG_DIR/verify-superai-chain.log"
REMOTE="${AGENTCENTER_CLOUD_HOST:-root@47.113.225.93}"
HOST_ONLY="${REMOTE##*@}"
CLOUD_URL="${AGENTCENTER_CLOUD_URL:-http://${HOST_ONLY}:8080}"
LOCAL_URL="${AGENTCENTER_URL:-http://127.0.0.1:8013}"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=accept-new)

mkdir -p "$LOG_DIR"
exec > >(tee -a "$LOG_FILE") 2>&1

pass=0
fail=0
log() { echo "$(date '+%Y-%m-%d %H:%M:%S') [chain] $*"; }

check() {
  local name="$1"
  local ok="$2"
  local detail="${3:-}"
  if [[ "$ok" == "1" ]]; then
    echo "[chain] $name ... PASS ${detail}"
    pass=$((pass + 1))
  else
    echo "[chain] $name ... FAIL ${detail}"
    fail=$((fail + 1))
  fi
}

log "begin cloud=$CLOUD_URL local=$LOCAL_URL"

HEALTH="$(curl -sf --max-time 8 "$CLOUD_URL/api/health" || true)"
if echo "$HEALTH" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d.get("status")=="ok" and d.get("deploy_profile")=="cloud" and d.get("execution_slots")==0'; then
  check "云端健康 profile=cloud slots=0" 1
else
  check "云端健康 profile=cloud slots=0" 0
fi

LOCAL_HEALTH="$(curl -sf --max-time 8 "$LOCAL_URL/api/health" || true)"
if echo "$LOCAL_HEALTH" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d.get("status")=="ok" and d.get("deploy_profile")=="full"'; then
  check "本机健康 profile=full" 1
else
  check "本机健康 profile=full" 0
fi

CHAL="$(curl -sf --max-time 8 -H 'Content-Type: application/json' \
  -d '{"type":"url_verification","challenge":"chain-ping"}' \
  "$CLOUD_URL/api/sources/feishu/events" || true)"
if echo "$CHAL" | python3 -c 'import json,sys; assert json.load(sys.stdin).get("challenge")=="chain-ping"'; then
  check "飞书 URL 校验" 1
else
  check "飞书 URL 校验" 0 "$CHAL"
fi

NOAUTH="$(curl -s -o /tmp/ac-chain-noauth.txt -w '%{http_code}' --max-time 8 \
  -H 'Content-Type: application/json' \
  -d '{"text":"系统是否正常","workspace_slug":"cyber"}' \
  "$CLOUD_URL/api/super-ai/client/turn" || true)"
if [[ "$NOAUTH" == "401" || "$NOAUTH" == "403" ]]; then
  check "无 Client Token 拒绝" 1 "HTTP $NOAUTH"
else
  check "无 Client Token 拒绝" 0 "HTTP $NOAUTH"
fi

CLOUD_CHAIN="$("${SSH[@]}" "$REMOTE" python3 - <<'PY'
import json, pathlib, urllib.error, urllib.request, uuid
base = "http://127.0.0.1:8080"
env = pathlib.Path("/opt/agentcenter/app/.env").read_text(encoding="utf-8")
token = ""
for line in env.splitlines():
    if line.startswith("FLEET_ENROLL_TOKEN="):
        token = line.split("=", 1)[1].strip().strip("\"'")
        break
if not token:
    print("missing-enroll")
    raise SystemExit(0)
center = str(uuid.uuid4())
body = json.dumps({
    "enroll_token": token,
    "center_id": center,
    "client_id": f"chain-{center[:8]}",
    "workspace_id": "cyber",
    "protocol_version": 2,
}).encode()
req = urllib.request.Request(base + "/api/v2/clients/enroll", data=body, headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=15) as resp:
        enrolled = json.load(resp)
except urllib.error.HTTPError as e:
    print(f"enroll-{e.code}")
    raise SystemExit(0)
ct = enrolled.get("client_token") or ""
sid = f"chain-{center[:8]}"
turn_body = json.dumps({"text": "系统是否正常", "workspace_slug": "cyber", "session_id": sid}).encode()
req2 = urllib.request.Request(
    base + "/api/super-ai/client/turn",
    data=turn_body,
    headers={"Content-Type": "application/json", "X-Client-Token": ct},
)
try:
    with urllib.request.urlopen(req2, timeout=60) as resp:
        turn = json.load(resp)
except urllib.error.HTTPError as e:
    print(f"turn-{e.code}")
    raise SystemExit(0)
run_id = turn.get("run_id") or ""
intent = turn.get("intent") or ""
reply = turn.get("reply") or ""
if not run_id or intent != "system" or not reply:
    print(f"bad-turn intent={intent} run={bool(run_id)} reply={bool(reply)}")
    raise SystemExit(0)
entry = pathlib.Path("/opt/agentcenter/data/entry_code")
session = ""
if entry.is_file():
    code = entry.read_text(encoding="utf-8").strip()
    ureq = urllib.request.Request(
        base + "/api/session/unlock",
        data=json.dumps({"code": code}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(ureq, timeout=10) as resp:
        session = json.load(resp).get("token") or ""
creq = urllib.request.Request(base + "/api/chain?run_id=" + run_id, headers={"X-AgentCenter-Session": session})
try:
    with urllib.request.urlopen(creq, timeout=10) as resp:
        rows = json.load(resp)
except urllib.error.HTTPError as e:
    print(f"turn-ok chain-{e.code}")
    raise SystemExit(0)
hit = [r for r in rows if r.get("channel") == "client" and (r.get("detail") or {}).get("origin") == "super_ai"]
print("ok" if hit else "chain-miss")
PY
)" || CLOUD_CHAIN="err"
if [[ "$CLOUD_CHAIN" == "ok" ]]; then
  check "云端 Client turn + 信息链" 1
else
  check "云端 Client turn + 信息链" 0 "$CLOUD_CHAIN"
fi

LOCAL_TURN="$(LOCAL_URL="$LOCAL_URL" python3 - <<'PY'
import json, os, urllib.error, urllib.request
from pathlib import Path
base = os.environ["LOCAL_URL"]
data = Path.home() / "Library/Application Support/AgentCenter/data"
session = ""
token_file = data / "local_session.token"
if token_file.is_file():
    session = token_file.read_text(encoding="utf-8").strip()
if not session:
    entry = data / "entry_code"
    if entry.is_file():
        req = urllib.request.Request(
            base + "/api/session/unlock",
            data=json.dumps({"code": entry.read_text().strip()}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            session = json.load(resp).get("token") or ""
if not session:
    print("no-session")
    raise SystemExit(0)
headers = {"Content-Type": "application/json", "X-AgentCenter-Session": session}
body = json.dumps({
    "text": "系统是否正常",
    "workspace_slug": "cyber",
    "session_id": "chain-local-system",
}).encode()
req = urllib.request.Request(base + "/api/super-ai/turn", data=body, headers=headers)
try:
    with urllib.request.urlopen(req, timeout=90) as resp:
        turn = json.load(resp)
except urllib.error.HTTPError as e:
    print(f"turn-{e.code}")
    raise SystemExit(0)
run_id = turn.get("run_id") or ""
if turn.get("intent") != "system" or not run_id or not turn.get("reply"):
    print(f"bad-turn intent={turn.get('intent')}")
    raise SystemExit(0)
creq = urllib.request.Request(base + "/api/chain?run_id=" + run_id, headers=headers)
with urllib.request.urlopen(creq, timeout=10) as resp:
    rows = json.load(resp)
channels = {r.get("channel") for r in rows}
if "web_via_cloud" in channels:
    print("ok via-cloud")
elif "web" in channels:
    print("ok local")
else:
    print("chain-miss " + ",".join(sorted(c or "" for c in channels)))
PY
)" || LOCAL_TURN="err"
if [[ "$LOCAL_TURN" == ok* ]]; then
  check "本机超级AI turn + 信息链" 1 "$LOCAL_TURN"
else
  check "本机超级AI turn + 信息链" 0 "$LOCAL_TURN"
fi

OV="$(LOCAL_URL="$LOCAL_URL" python3 - <<'PY'
import json, os, urllib.request
from pathlib import Path
base = os.environ["LOCAL_URL"]
data = Path.home() / "Library/Application Support/AgentCenter/data"
session = (data / "local_session.token").read_text().strip() if (data / "local_session.token").is_file() else ""
req = urllib.request.Request(
    base + "/api/v2/superagent/overview",
    headers={"X-AgentCenter-Session": session},
)
with urllib.request.urlopen(req, timeout=10) as resp:
    ov = json.load(resp)
qs = ov.get("questions") or {}
health = ov.get("health") or {}
assert "need_me" in qs and qs.get("healthy") and qs.get("history")
assert "ok" in health and "slots" in (health.get("detail") or {})
print("ok")
PY
)" || OV="err"
if [[ "$OV" == "ok" ]]; then
  check "本机 Overview 三问" 1
else
  check "本机 Overview 三问" 0 "$OV"
fi

log "结果 pass=$pass fail=$fail"
[[ "$fail" == "0" ]]
