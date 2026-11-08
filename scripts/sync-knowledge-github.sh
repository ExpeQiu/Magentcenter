#!/usr/bin/env bash
# 云端个人知识库与 GitHub personal-wiki 双向同步，作为每日备份。
# 先提交云端目录里的改动，再变基拉取远端，最后推送。冲突时中止，不强制覆盖。
# 令牌只从 KNOWLEDGE_GIT_TOKEN 读取，不写入 remote URL，也不打进日志。
set -euo pipefail

DATA="${AGENTCENTER_DATA_DIR:-/opt/agentcenter/data}"
LOG_DIR="${AGENTCENTER_LOG_DIR:-/opt/agentcenter/logs}"
LOG_FILE="$LOG_DIR/knowledge-git-sync.log"
WIKI="${KNOWLEDGE_WIKI_DIR:-}"
URL="${KNOWLEDGE_GIT_URL:-https://github.com/ExpeQiu/personal-wiki.git}"
LOCK_DIR="$DATA/knowledge-git-sync.lock"

if [[ -z "$WIKI" ]]; then
  WIKI="$DATA/personalwiki"
fi

mkdir -p "$LOG_DIR" "$DATA"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') [knowledge-git] $*" | tee -a "$LOG_FILE"; }

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  log "skip already running"
  exit 0
fi
cleanup() { rmdir "$LOCK_DIR" 2>/dev/null || true; }
trap cleanup EXIT

if ! command -v git >/dev/null 2>&1; then
  log "ERROR git not installed"
  exit 1
fi

case "$WIKI" in
  ""|"/"|"$HOME")
    log "ERROR wiki path refused path=$WIKI"
    exit 1
    ;;
esac

repo() {
  git -C "$WIKI" -c user.name=AgentCenter -c user.email=knowledge@agentcenter.local "$@"
}

repo_auth() {
  if [[ -n "${KNOWLEDGE_GIT_TOKEN:-}" ]]; then
    git -C "$WIKI" -c user.name=AgentCenter -c user.email=knowledge@agentcenter.local \
      -c "http.extraHeader=AUTHORIZATION: bearer ${KNOWLEDGE_GIT_TOKEN}" "$@"
  else
    git -C "$WIKI" -c user.name=AgentCenter -c user.email=knowledge@agentcenter.local "$@"
  fi
}

mkdir -p "$WIKI"
if [[ ! -d "$WIKI/.git" ]]; then
  log "init wiki path=$WIKI"
  git -C "$WIKI" init -b main
fi
if git -C "$WIKI" remote get-url origin >/dev/null 2>&1; then
  git -C "$WIKI" remote set-url origin "$URL"
else
  git -C "$WIKI" remote add origin "$URL"
fi
log "sync start path=$WIKI remote=$URL token=$([[ -n "${KNOWLEDGE_GIT_TOKEN:-}" ]] && echo set || echo missing)"

repo add -A
if ! repo diff --cached --quiet; then
  repo commit -m "sync: cloud knowledge $(date '+%Y-%m-%d %H:%M:%S')"
  log "committed local wiki changes"
else
  log "no local wiki changes"
fi

log "fetch origin"
if ! repo_auth fetch origin; then
  log "ERROR fetch failed"
  exit 1
fi

branch="main"
if repo rev-parse --abbrev-ref HEAD >/dev/null 2>&1; then
  current="$(repo rev-parse --abbrev-ref HEAD)"
  if [[ "$current" != "HEAD" && -n "$current" ]]; then
    branch="$current"
  fi
fi
if repo_auth ls-remote --symref origin HEAD | awk '/^ref:/ {print $2}' | grep -q .; then
  ref="$(repo_auth ls-remote --symref origin HEAD | awk '/^ref:/ {print $2; exit}')"
  remote_branch="${ref#refs/heads/}"
  if [[ -n "$remote_branch" ]]; then
    branch="$remote_branch"
  fi
fi

remote_sha="$(repo rev-parse --verify "origin/$branch" 2>/dev/null || true)"
local_sha="$(repo rev-parse --verify HEAD 2>/dev/null || true)"

if [[ -z "$local_sha" && -n "$remote_sha" ]]; then
  log "checkout remote branch=$branch"
  repo checkout -B "$branch" "origin/$branch"
elif [[ -n "$local_sha" && -n "$remote_sha" && "$local_sha" != "$remote_sha" ]]; then
  log "rebase onto origin/$branch"
  if ! repo_auth pull --rebase --allow-unrelated-histories origin "$branch"; then
    repo rebase --abort >/dev/null 2>&1 || true
    log "ERROR rebase conflict branch=$branch; did not push"
    exit 1
  fi
elif [[ -n "$local_sha" && -z "$remote_sha" ]]; then
  log "remote branch missing, will push branch=$branch"
else
  log "already aligned branch=$branch"
fi

if ! repo rev-parse --verify HEAD >/dev/null 2>&1; then
  log "nothing to push"
  exit 0
fi

log "push origin branch=$branch"
if repo_auth push -u origin "HEAD:$branch"; then
  log "sync ok branch=$branch"
  exit 0
fi
log "ERROR push failed branch=$branch"
exit 1
