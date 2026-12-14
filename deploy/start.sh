#!/usr/bin/env bash
# CommercePilot 统一启动入口（deep2-ready）：一条命令起全栈，
# 后端完全就绪前不启动前端，不存在「只起了前端」的半启动状态。
#
# 用法：
#   deploy/start.sh start [--build]     本地形态：后端→等就绪→探活→Caddy
#   deploy/start.sh stop                停止本地形态全栈
#   deploy/start.sh status              查看就绪分项与站点状态
#   deploy/start.sh restart [--build]   重启本地形态全栈
#   deploy/start.sh start --systemd     试用形态：systemd 依赖链统一启动
#   deploy/start.sh stop --systemd      试用形态停止
#   deploy/start.sh status --systemd    试用形态状态
#
# 环境变量（本地形态）：
#   CP_BACKEND_PORT   后端端口（默认 8000）
#   CP_CADDY_PORT     站点端口（默认 4173）
#   CP_READY_TIMEOUT  等就绪超时秒数（默认 120）
#   CP_RUN_DIR        pid/日志/标记目录（默认 /tmp/commercepilot-run）
#   CP_BACKEND_APP    uvicorn 应用（默认 app.main:app）
#   CP_CADDY_BIN      Caddy 可执行文件（默认自动探测）
#   ADMIN_USERNAME / ADMIN_PASSWORD / JWT_SECRET 等后端配置直接透传；
#   未设 ADMIN_PASSWORD 时本地形态使用开发默认值并打印警告（仅本地）。
#
# 调度与任务队列均在后端进程内（APScheduler + 进程内/Arq 线程队列），
# 无需单独进程；全栈即 后端 + 探活守护 + Caddy 三个进程。
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_PORT="${CP_BACKEND_PORT:-8000}"
CADDY_PORT="${CP_CADDY_PORT:-4173}"
BACKEND_ADDR="127.0.0.1:${BACKEND_PORT}"
READY_TIMEOUT="${CP_READY_TIMEOUT:-120}"
RUN_DIR="${CP_RUN_DIR:-/tmp/commercepilot-run}"
BACKEND_APP="${CP_BACKEND_APP:-app.main:app}"
PYTHON_BIN="${CP_PYTHON:-$REPO_ROOT/.venv/bin/python}"
export NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}"
export no_proxy="$NO_PROXY"

if [ -n "${CP_CADDY_BIN:-}" ]; then
  CADDY_BIN="$CP_CADDY_BIN"
elif [ -x "$HOME/workspace/tools/caddy/caddy-bin" ]; then
  CADDY_BIN="$HOME/workspace/tools/caddy/caddy-bin"
else
  CADDY_BIN="$(command -v caddy || true)"
fi

CMD="${1:-start}"
SYSTEMD=0
BUILD=0
for arg in "$@"; do
  case "$arg" in
    --systemd) SYSTEMD=1 ;;
    --build) BUILD=1 ;;
  esac
done

log() { echo "[start] $*"; }
err() { echo "[start] $*" >&2; }

systemctl_cmd() {
  if systemctl --user show-environment >/dev/null 2>&1; then
    echo "systemctl --user"
  else
    echo "systemctl"
  fi
}

pid_alive() {
  local f="$1"
  [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null
}

site_state() {
  # 输出 app / placeholder / down
  local body
  body="$(curl -s -m 3 "http://127.0.0.1:${CADDY_PORT}/" 2>/dev/null || true)"
  if [ -z "$body" ]; then
    echo "down"
  elif printf '%s' "$body" | grep -q "系统启动中"; then
    echo "placeholder"
  else
    echo "app"
  fi
}

verify_site_app() {
  local i state
  for i in $(seq 1 15); do
    state="$(site_state)"
    if [ "$state" = "app" ]; then
      log "站点已切换为正常应用：http://127.0.0.1:${CADDY_PORT}/"
      return 0
    fi
    sleep 1
  done
  err "站点未切换为正常应用（当前状态：$(site_state)），请查看日志：$RUN_DIR/"
  return 1
}

start_local() {
  mkdir -p "$RUN_DIR"
  if pid_alive "$RUN_DIR/backend.pid" || pid_alive "$RUN_DIR/caddy.pid"; then
    err "全栈似乎已在运行（$RUN_DIR 存在存活 pid），先执行 stop 或用 status 查看"
    return 1
  fi
  if [ ! -x "$PYTHON_BIN" ]; then
    err "未找到后端 Python：$PYTHON_BIN（请先创建 .venv 或设 CP_PYTHON）"
    return 1
  fi
  if [ -z "$CADDY_BIN" ] || [ ! -x "$CADDY_BIN" ]; then
    err "未找到 Caddy 可执行文件（请安装 caddy 或设 CP_CADDY_BIN）"
    return 1
  fi
  if [ "$BUILD" = "1" ]; then
    log "构建前端…"
    (cd "$REPO_ROOT/frontend" && npm run build) || { err "前端构建失败"; return 1; }
  fi
  if [ ! -f "$REPO_ROOT/frontend/dist/index.html" ]; then
    err "前端构建产物不存在：frontend/dist/index.html（先执行 start --build 或 cd frontend && npm run build）"
    return 1
  fi
  if [ -z "${ADMIN_PASSWORD:-}" ]; then
    export ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
    export ADMIN_PASSWORD="commercepilot-dev"
    log "警告：未设 ADMIN_PASSWORD，本地形态使用开发默认管理员 ${ADMIN_USERNAME} / commercepilot-dev（仅限本地开发，正式部署请设置环境变量）"
  fi

  rm -f "$RUN_DIR/ready.flag"
  log "启动后端（${BACKEND_ADDR}，应用 ${BACKEND_APP}）…"
  (
    cd "$REPO_ROOT/backend" || exit 1
    nohup "$PYTHON_BIN" -m uvicorn "$BACKEND_APP" \
      --host 127.0.0.1 --port "$BACKEND_PORT" \
      > "$RUN_DIR/backend.log" 2>&1 &
    echo $! > "$RUN_DIR/backend.pid"
  )
  log "等待后端完全就绪（迁移/播种/调度/队列/配置）…"
  if ! CP_BACKEND_ADDR="$BACKEND_ADDR" bash "$REPO_ROOT/deploy/wait-ready.sh" "$READY_TIMEOUT"; then
    err "后端未能就绪，整体启动失败：前端未启动。失败分项见上方探针结果，后端日志尾部："
    tail -n 30 "$RUN_DIR/backend.log" >&2 || true
    if pid_alive "$RUN_DIR/backend.pid"; then
      kill "$(cat "$RUN_DIR/backend.pid")" 2>/dev/null || true
    fi
    rm -f "$RUN_DIR/backend.pid"
    return 1
  fi

  log "启动就绪探活守护…"
  CP_BACKEND_ADDR="$BACKEND_ADDR" CP_FLAG_DIR="$RUN_DIR" \
    nohup bash "$REPO_ROOT/deploy/ready-watcher.sh" \
    > "$RUN_DIR/watcher.log" 2>&1 &
  echo $! > "$RUN_DIR/watcher.pid"

  log "启动前端站点（Caddy :${CADDY_PORT}）…"
  (
    cd "$REPO_ROOT" || exit 1
    CP_SITE_ADDR=":${CADDY_PORT}" CP_BACKEND_ADDR="$BACKEND_ADDR" \
    CP_FLAG_DIR="$RUN_DIR" \
      nohup "$CADDY_BIN" run --config deploy/Caddyfile --adapter caddyfile \
      > "$RUN_DIR/caddy.log" 2>&1 &
    echo $! > "$RUN_DIR/caddy.pid"
  )
  sleep 1
  if ! pid_alive "$RUN_DIR/caddy.pid"; then
    err "Caddy 启动失败，日志尾部："
    tail -n 30 "$RUN_DIR/caddy.log" >&2 || true
    stop_local
    return 1
  fi
  verify_site_app || { stop_local; return 1; }
  log "全栈启动完成：站点 http://127.0.0.1:${CADDY_PORT}/  后端 ${BACKEND_ADDR}  日志 $RUN_DIR/"
  return 0
}

stop_local() {
  local name
  for name in caddy watcher backend; do
    if pid_alive "$RUN_DIR/$name.pid"; then
      kill "$(cat "$RUN_DIR/$name.pid")" 2>/dev/null || true
      log "已停止 $name"
    fi
    rm -f "$RUN_DIR/$name.pid"
  done
  rm -f "$RUN_DIR/ready.flag"
  return 0
}

status_local() {
  local name
  for name in backend watcher caddy; do
    if pid_alive "$RUN_DIR/$name.pid"; then
      echo "$name: 运行中 (pid $(cat "$RUN_DIR/$name.pid"))"
    else
      echo "$name: 未运行"
    fi
  done
  echo "就绪探针（后端直查）："
  curl -s -m 3 "http://${BACKEND_ADDR}/api/health/ready" || echo "  无响应"
  echo
  echo "站点状态：$(site_state)（app=正常应用 placeholder=启动占位页 down=无响应）"
}

start_systemd() {
  local sc
  sc="$(systemctl_cmd)"
  log "systemd 统一启动（$sc start commercepilot-tunnel.service，依赖链拉起全栈）…"
  $sc start commercepilot-tunnel.service || return 1
  CP_BACKEND_ADDR="$BACKEND_ADDR" bash "$REPO_ROOT/deploy/wait-ready.sh" "$READY_TIMEOUT" || return 1
  verify_site_app
}

stop_systemd() {
  local sc
  sc="$(systemctl_cmd)"
  $sc stop commercepilot-tunnel.service commercepilot-frontend.service \
    commercepilot-ready-watcher.service commercepilot-backend.service
}

status_systemd() {
  local sc
  sc="$(systemctl_cmd)"
  $sc status commercepilot-backend.service commercepilot-ready-watcher.service \
    commercepilot-frontend.service commercepilot-tunnel.service --no-pager || true
  echo "就绪探针（后端直查）："
  curl -s -m 3 "http://${BACKEND_ADDR}/api/health/ready" || echo "  无响应"
  echo
  echo "站点状态：$(site_state)（app=正常应用 placeholder=启动占位页 down=无响应）"
}

case "$CMD" in
  start)
    if [ "$SYSTEMD" = "1" ]; then start_systemd; else start_local; fi
    ;;
  stop)
    if [ "$SYSTEMD" = "1" ]; then stop_systemd; else stop_local; fi
    ;;
  status)
    if [ "$SYSTEMD" = "1" ]; then status_systemd; else status_local; fi
    ;;
  restart)
    if [ "$SYSTEMD" = "1" ]; then
      stop_systemd; start_systemd
    else
      stop_local; start_local
    fi
    ;;
  *)
    err "未知命令：$CMD（支持 start|stop|status|restart，可加 --systemd / --build）"
    exit 2
    ;;
esac
