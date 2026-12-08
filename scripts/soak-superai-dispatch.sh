#!/usr/bin/env bash
# 重复超级AI 分派与回收的本机模拟。
# SOAK_ROUNDS：跑几轮后停止，默认 1。
# SOAK_UNTIL_FAIL=1：一直跑到某一轮失败。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ROUNDS="${SOAK_ROUNDS:-1}"
UNTIL="${SOAK_UNTIL_FAIL:-0}"
if [[ -x "$ROOT/backend/.venv/bin/python" ]]; then
  PY="$ROOT/backend/.venv/bin/python"
else
  PY=python3
fi

round=0
while true; do
  round=$((round + 1))
  echo "[soak] round=$round rounds=$ROUNDS until_fail=$UNTIL"
  if ! (
    cd "$ROOT/backend"
    AGENTCENTER_DATA_DIR="${TMPDIR:-/tmp}/ac-soak-dispatch" \
      AI_MOCK_MODE=true \
      "$PY" -m pytest tests/test_super_ai_dispatch_soak.py -q --tb=short
  ); then
    echo "[soak] failed round=$round"
    exit 1
  fi
  if [[ "$UNTIL" != "1" && "$round" -ge "$ROUNDS" ]]; then
    break
  fi
done
echo "[soak] pass rounds=$round"
