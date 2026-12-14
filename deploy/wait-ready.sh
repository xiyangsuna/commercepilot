#!/usr/bin/env bash
# 等待后端就绪探针通过（deep2-ready）：供 start.sh 与 systemd
# frontend 单元 ExecStartPre 共用——后端未完全就绪前不启动前端。
# 用法：wait-ready.sh [超时秒数]（默认 120）
# 环境：CP_BACKEND_ADDR（默认 127.0.0.1:8000）
set -u

TIMEOUT_S="${1:-120}"
BACKEND_ADDR="${CP_BACKEND_ADDR:-127.0.0.1:8000}"
export NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}"
export no_proxy="$NO_PROXY"

deadline=$(( $(date +%s) + TIMEOUT_S ))
last_body=""
while [ "$(date +%s)" -lt "$deadline" ]; do
  body="$(curl -s -m 3 "http://${BACKEND_ADDR}/api/health/ready" 2>/dev/null || true)"
  if printf '%s' "$body" | grep -q '"ready"[[:space:]]*:[[:space:]]*true'; then
    echo "[wait-ready] 后端已就绪（${BACKEND_ADDR}）"
    exit 0
  fi
  last_body="$body"
  sleep 2
done

echo "[wait-ready] 后端在 ${TIMEOUT_S}s 内未就绪（${BACKEND_ADDR}）" >&2
if [ -n "$last_body" ]; then
  echo "[wait-ready] 最近一次探针结果：$last_body" >&2
else
  echo "[wait-ready] 探针无响应（后端未启动或已退出）" >&2
fi
exit 1
