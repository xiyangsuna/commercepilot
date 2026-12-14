#!/usr/bin/env bash
# 就绪探活守护（deep2-ready）：每 2 秒探活后端就绪探针，维护
# Caddy 的 ready 标记文件。后端就绪→标记存在→Caddy serve 应用；
# 后端未就绪/崩溃→标记移除→Caddy 只 serve「系统启动中」占位页。
# 状态变化记一行日志（管理侧可见失败分项，用户侧只见占位页）。
# 环境：CP_BACKEND_ADDR（默认 127.0.0.1:8000）
#       CP_FLAG_DIR（默认 /tmp/commercepilot-ready）
#       CP_WATCH_INTERVAL_S（默认 2）
set -u

BACKEND_ADDR="${CP_BACKEND_ADDR:-127.0.0.1:8000}"
FLAG_DIR="${CP_FLAG_DIR:-/tmp/commercepilot-ready}"
FLAG_FILE="${FLAG_DIR}/ready.flag"
INTERVAL_S="${CP_WATCH_INTERVAL_S:-2}"
export NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}"
export no_proxy="$NO_PROXY"

mkdir -p "$FLAG_DIR"
rm -f "$FLAG_FILE"
state="starting"
echo "[ready-watcher] 启动探活 backend=${BACKEND_ADDR} flag=${FLAG_FILE}"

while true; do
  body="$(curl -s -m 3 "http://${BACKEND_ADDR}/api/health/ready" 2>/dev/null || true)"
  if printf '%s' "$body" | grep -q '"ready"[[:space:]]*:[[:space:]]*true'; then
    [ -f "$FLAG_FILE" ] || touch "$FLAG_FILE"
    if [ "$state" != "ready" ]; then
      echo "[ready-watcher] 后端就绪，站点切换为正常应用"
      state="ready"
    fi
  else
    rm -f "$FLAG_FILE"
    if [ "$state" != "not-ready" ]; then
      if [ -n "$body" ]; then
        echo "[ready-watcher] 后端未就绪，站点只显示启动占位页；探针：$body"
      else
        echo "[ready-watcher] 后端无响应，站点只显示启动占位页"
      fi
      state="not-ready"
    fi
  fi
  sleep "$INTERVAL_S"
done
