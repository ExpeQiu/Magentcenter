#!/usr/bin/env bash
# 用已配置的真实超级AI模型跑分派与回收。密钥只留在临时文件，不打印。
# 本机 .env 没配时，从云端数据目录读取。AGENTCENTER_CLOUD_HOST 可覆盖。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE="${AGENTCENTER_CLOUD_HOST:-root@47.113.225.93}"
SECRET="$(mktemp)"
chmod 600 "$SECRET"
cleanup() { rm -f "$SECRET"; }
trap cleanup EXIT

load_local() {
  local envfile="$ROOT/.env"
  [[ -f "$envfile" ]] || return 1
  python3 - "$envfile" "$SECRET" <<'PY'
import sys
from pathlib import Path
src, dest = Path(sys.argv[1]), Path(sys.argv[2])
wanted = ("SUPER_AI_BASE_URL", "SUPER_AI_MODEL", "SUPER_AI_API_KEY")
found = {}
for line in src.read_text(encoding="utf-8").splitlines():
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    key = key.strip()
    if key in wanted:
        found[key] = value.strip().strip("\"'")
if not all(found.get(key) for key in wanted):
    raise SystemExit(1)
dest.write_text("".join(f"{key}={found[key]}\n" for key in wanted), encoding="utf-8")
PY
}

load_cloud() {
  ssh -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=accept-new "$REMOTE" python3 - <<'PY' >"$SECRET"
import json
from pathlib import Path
env = {}
text = Path("/opt/agentcenter/app/.env").read_text(encoding="utf-8", errors="replace")
for line in text.splitlines():
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    env[key.strip()] = value.strip().strip("\"'")
data = {}
path = Path("/opt/agentcenter/data/super_ai.json")
if path.is_file():
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        data = raw
base = str(data.get("base_url") or env.get("SUPER_AI_BASE_URL") or "").strip()
model = str(data.get("model") or env.get("SUPER_AI_MODEL") or "").strip()
key = str(data.get("api_key") if "api_key" in data else env.get("SUPER_AI_API_KEY") or "").strip()
if not (base and model and key):
    raise SystemExit(1)
print(f"SUPER_AI_BASE_URL={base}")
print(f"SUPER_AI_MODEL={model}")
print(f"SUPER_AI_API_KEY={key}")
PY
}

if ! load_local; then
  load_cloud
fi

set -a
# shellcheck disable=SC1090
source "$SECRET"
set +a

if [[ -x "$ROOT/backend/.venv/bin/python" ]]; then
  PY="$ROOT/backend/.venv/bin/python"
else
  PY=python3
fi

echo "[live] model=${SUPER_AI_MODEL} key_set=yes"
cd "$ROOT/backend"
AI_MOCK_MODE=false "$PY" -m pytest tests/test_super_ai_live.py -q --tb=short
