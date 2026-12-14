#!/usr/bin/env bash
# CommercePilot 本地一键启动（macOS 优先，Linux 兼容）
#
# 用法：
#   scripts/run-local.sh            启动（首次自动装依赖/构建/生成本地配置）
#   scripts/run-local.sh --no-open  启动但不自动打开浏览器
#   scripts/run-local.sh status     查看本地服务状态
#   scripts/run-local.sh stop       停止本地服务
#
# 口径（与桌面启动包一致）：
#   - 单端口 8790 托管前端+API，监听 0.0.0.0（局域网可达）
#   - 本地配置写 backend/.env（首次生成 owner 密码，不进仓库）
#   - Python 3.12 venv（.venv），前端构建增量（dist 未过期跳过）
#   - 二次启动目标 <10 秒到可打开页面
#
# 可调环境变量：
#   CP_LOCAL_PORT   端口（默认 8790）
#   CP_LOCAL_HOST   监听地址（默认 0.0.0.0；只想本机访问设 127.0.0.1）
#   CP_PYTHON       指定 Python 解释器（默认自动探测 python3.12/3.11/python3）
#   CP_USE_PG       设 1 走 PostgreSQL 模式（企业级主存储）：须先备好 PG 并
#                   在 backend/.env（或进程 env）设 DATABASE_URL，脚本会
#                   校验连通性并给出两种备法（Docker 容器 PG / brew PG）；
#                   不设走 SQLite 快速路径（本地开发兜底，行为不变）
#   DATABASE_URL    PostgreSQL 连接串（CP_USE_PG=1 时必填），例：
#                   postgresql://commercepilot:<密码>@127.0.0.1:5432/commercepilot
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"
FRONTEND_DIR="$REPO_ROOT/frontend"
VENV_DIR="$REPO_ROOT/.venv"
ENV_FILE="$BACKEND_DIR/.env"
RUN_DIR="$BACKEND_DIR/data"
PID_FILE="$RUN_DIR/local-server.pid"
LOG_FILE="$RUN_DIR/local-server.log"
PORT="${CP_LOCAL_PORT:-8790}"
HOST="${CP_LOCAL_HOST:-0.0.0.0}"
BASE_URL="http://127.0.0.1:${PORT}"
NO_OPEN=0

log() { printf '[CommercePilot] %s\n' "$*"; }
err() { printf '[CommercePilot] %s\n' "$*" >&2; }

usage() {
  sed -n '2,25p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

# ---------------------------------------------------------------- 状态/停止
server_pid() {
  if [ -f "$PID_FILE" ]; then
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      echo "$pid"
      return 0
    fi
  fi
  return 1
}

cmd_status() {
  if pid="$(server_pid)"; then
    log "本地服务运行中（PID $pid）"
    log "运营端：$BASE_URL/  管理后台：$BASE_URL/admin.html"
    if [ "${CP_USE_PG:-}" = "1" ] || [ -n "$(env_get DATABASE_URL)" ]; then
      log "数据面：PostgreSQL（DATABASE_URL 已配置）"
    else
      log "数据面：SQLite 快速路径"
    fi
    if curl -s -m 3 "$BASE_URL/api/health/ready" | grep -q '"ready":true'; then
      log "就绪探针：ready"
    else
      log "就绪探针：未就绪（启动中或异常，日志：$LOG_FILE）"
    fi
  else
    log "本地服务未运行。启动：scripts/run-local.sh"
  fi
}

cmd_stop() {
  if pid="$(server_pid)"; then
    kill "$pid" 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.5
    done
    kill -9 "$pid" 2>/dev/null || true
    rm -f "$PID_FILE"
    log "已停止（PID $pid）"
  else
    log "没有运行中的本地服务"
  fi
}

# ---------------------------------------------------------------- 环境检查
find_python() {
  local cand
  for cand in "${CP_PYTHON:-}" python3.12 python3.11 python3; do
    [ -n "$cand" ] || continue
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        command -v "$cand"
        return 0
      fi
    fi
  done
  return 1
}

check_env() {
  if ! PYTHON_BIN="$(find_python)"; then
    err "未找到 Python 3.11+。安装指引（macOS）："
    err "  1) 先装 Homebrew：https://brew.sh"
    err "  2) brew install python@3.12"
    err "  3) 重新运行本脚本"
    exit 1
  fi
  log "Python：$PYTHON_BIN ($("$PYTHON_BIN" --version 2>&1))"
  if ! command -v node >/dev/null 2>&1; then
    err "未找到 Node.js（前端构建需要 Node 20+）。安装指引（macOS）："
    err "  brew install node@20   # 或到 https://nodejs.org 下载 LTS"
    err "  装好后重新运行本脚本"
    exit 1
  fi
  local node_major
  node_major="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
  if [ "$node_major" -lt 20 ]; then
    err "Node.js 版本过低（当前 $(node --version)，需要 20+）：brew upgrade node 或 brew install node@20"
    exit 1
  fi
  log "Node：$(node --version)"
}

# ---------------------------------------------------------------- 依赖与构建
ensure_venv() {
  if [ ! -x "$VENV_DIR/bin/python" ]; then
    log "创建虚拟环境 .venv …"
    "$PYTHON_BIN" -m venv "$VENV_DIR"
  fi
  local req="$BACKEND_DIR/requirements.txt"
  local stamp="$VENV_DIR/.cp-requirements.sha256"
  local digest
  digest="$("$VENV_DIR/bin/python" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$req")"
  if [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$digest" ]; then
    log "后端依赖已是最新（跳过安装）"
  else
    log "安装后端依赖（首次较慢，之后增量跳过）…"
    "$VENV_DIR/bin/python" -m pip install --upgrade pip --quiet
    "$VENV_DIR/bin/python" -m pip install -r "$req"
    printf '%s' "$digest" > "$stamp"
  fi
}

frontend_stale() {
  local dist_index="$FRONTEND_DIR/dist/index.html"
  [ -f "$dist_index" ] || return 0
  [ -d "$FRONTEND_DIR/node_modules" ] || return 0
  local newer
  newer="$(find "$FRONTEND_DIR/src" "$FRONTEND_DIR/public" \
    "$FRONTEND_DIR/index.html" "$FRONTEND_DIR/admin.html" \
    "$FRONTEND_DIR/package.json" "$FRONTEND_DIR/package-lock.json" \
    "$FRONTEND_DIR/vite.config.ts" \
    -newer "$dist_index" -print -quit 2>/dev/null || true)"
  [ -n "$newer" ]
}

ensure_frontend() {
  if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
    log "安装前端依赖（首次较慢）…"
    (cd "$FRONTEND_DIR" && npm ci)
  fi
  if frontend_stale; then
    log "构建前端 …"
    (cd "$FRONTEND_DIR" && npm run build)
  else
    log "前端构建已是最新（跳过构建）"
  fi
}

# ---------------------------------------------------------------- 本地配置
gen_secret() {
  "$VENV_DIR/bin/python" -c 'import secrets; print(secrets.token_urlsafe(24))'
}

env_get() {
  # env_get KEY -> backend/.env 中的值（无则空）
  [ -f "$ENV_FILE" ] || return 0
  grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- || true
}

ensure_env_file() {
  mkdir -p "$RUN_DIR"
  if [ -f "$ENV_FILE" ] && [ -n "$(env_get OWNER_PASSWORD)" ]; then
    log "本地配置已存在：backend/.env"
    return 0
  fi
  log "首次启动：生成本地配置 backend/.env …"
  local owner_user owner_pass admin_pass jwt_secret
  owner_user="$(env_get OWNER_USERNAME)"
  owner_user="${owner_user:-owner}"
  if [ -t 0 ]; then
    printf '设置所有者账号用户名 [%s]：' "$owner_user"
    read -r input_user || true
    [ -n "${input_user:-}" ] && owner_user="$input_user"
    while true; do
      printf '设置所有者密码（至少 8 位，输入不回显）：'
      read -r -s owner_pass || true
      printf '\n'
      if [ "${#owner_pass}" -lt 8 ]; then
        err "密码至少 8 位，请重试"
        continue
      fi
      printf '再输一次确认：'
      read -r -s owner_pass2 || true
      printf '\n'
      if [ "$owner_pass" != "$owner_pass2" ]; then
        err "两次输入不一致，请重试"
        continue
      fi
      break
    done
  else
    owner_pass="$(gen_secret)"
    log "非交互环境：已生成随机所有者密码（见 backend/.env 的 OWNER_PASSWORD）"
  fi
  admin_pass="$(gen_secret)"
  jwt_secret="$(gen_secret)"
  {
    printf '# CommercePilot 本地配置（scripts/run-local.sh 首次生成，勿提交到仓库）\n'
    printf 'OWNER_USERNAME=%s\n' "$owner_user"
    printf 'OWNER_PASSWORD=%s\n' "$owner_pass"
    printf 'ADMIN_USERNAME=admin\n'
    printf 'ADMIN_PASSWORD=%s\n' "$admin_pass"
    printf 'JWT_SECRET=%s\n' "$jwt_secret"
    printf 'CP_SERVE_FRONTEND=1\n'
    printf 'CP_WARMUP=1\n'
    printf 'CP_SEED_DEMO=1\n'
    printf '# 数据面默认 SQLite 快速路径；切 PostgreSQL（企业级主存储）：备好 PG 后取消下行注释填连接串，并以 CP_USE_PG=1 启动（见 docs/local-run.md）\n'
    printf '# DATABASE_URL=postgresql://commercepilot:<密码>@127.0.0.1:5432/commercepilot\n'
    printf '# CP_PROFILE=development\n'
    # 模型三选一：默认无 key 规则兜底；填 DeepSeek/百炼 key 后重启即切换。
    printf '# DEEPSEEK_API_KEY=\n'
    printf '# DASHSCOPE_API_KEY=\n'
    # Muse 桥接源头（所有者本人可选）：填隧道地址+token 后取消注释两行。
    printf '# MUSE_BRIDGE=1\n'
    printf '# MUSE_BRIDGE_BASE_URL=\n'
    printf '# MUSE_BRIDGE_SOURCE_URL=\n'
    printf '# MUSE_BRIDGE_SOURCE_TOKEN=\n'
  } > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  log "本地配置已生成（backend/.env，权限 600）"
  log "登录账号：$owner_user（所有者）/ admin（管理员，密码见 backend/.env）"
}

# ---------------------------------------------------------------- 数据面（PG 模式）
pg_guidance() {
  err "PostgreSQL 备法二选一（详见 docs/local-run.md「PostgreSQL 模式」）："
  err "  方式 A（Docker 容器 PG，推荐）："
  err "    docker compose up -d postgres   # 用仓库 compose 只起 postgres 服务"
  err "    # 或单容器：docker run -d --name commercepilot-pg -e POSTGRES_DB=commercepilot -e POSTGRES_USER=commercepilot -e POSTGRES_PASSWORD=<自设强密码> -p 127.0.0.1:5432:5432 -v commercepilot-pgdata:/var/lib/postgresql/data pgvector/pgvector:pg16"
  err "  方式 B（本地 brew PG）："
  err "    brew install postgresql@16 pgvector && brew services start postgresql@16"
  err "    createdb commercepilot   # pgvector 扩展后端启动时幂等启用（无扩展诚实降级）"
  err "  然后在 backend/.env 写入（密码与上面一致）："
  err "    DATABASE_URL=postgresql://commercepilot:<密码>@127.0.0.1:5432/commercepilot"
  err "  再以 CP_USE_PG=1 scripts/run-local.sh 启动。"
}

check_data_plane() {
  # 本地运行口径：CP_PROFILE 默认 development（进程 env / backend/.env 可覆盖）
  if [ -z "${CP_PROFILE:-}" ]; then
    CP_PROFILE="$(env_get CP_PROFILE)"
    CP_PROFILE="${CP_PROFILE:-development}"
  fi
  export CP_PROFILE
  local db_url="${DATABASE_URL:-}"
  [ -n "$db_url" ] || db_url="$(env_get DATABASE_URL)"
  if [ "${CP_USE_PG:-}" != "1" ] && [ -z "$db_url" ]; then
    log "数据面：SQLite 快速路径（本地开发兜底；企业级 PG 模式：CP_USE_PG=1，见 docs/local-run.md）"
    return 0
  fi
  if [ "${CP_USE_PG:-}" != "1" ]; then
    log "检测到 DATABASE_URL 已配置：后端会读 backend/.env 的 DATABASE_URL 走 PostgreSQL，自动按 PG 模式校验（想回 SQLite 请注释掉该行）"
  fi
  if [ -z "$db_url" ]; then
    err "CP_USE_PG=1 但未找到 DATABASE_URL（进程 env 与 backend/.env 均未设）。"
    pg_guidance
    exit 1
  fi
  export DATABASE_URL="$db_url"
  log "数据面：PostgreSQL 模式（CP_PROFILE=$CP_PROFILE），校验连通性 …"
  local pg_out
  if ! pg_out="$("$VENV_DIR/bin/python" - "$db_url" <<'PY'
import socket, sys
from urllib.parse import urlparse
u = urlparse(sys.argv[1])
host = u.hostname or "127.0.0.1"
port = u.port or 5432
db = (u.path or "/").lstrip("/") or "(default)"
try:
    with socket.create_connection((host, port), timeout=3):
        pass
except OSError as e:
    print(f"unreachable {host}:{port} db={db} err={e}", file=sys.stderr)
    sys.exit(1)
print(f"reachable {host}:{port} db={db}")
try:
    import psycopg
except ImportError:
    print("psycopg-not-installed（仅端口校验；后端按 requirements 安装后实连）")
    sys.exit(0)
try:
    with psycopg.connect(sys.argv[1], connect_timeout=3) as c:
        c.execute("SELECT 1")
        row = c.execute("SELECT 1 FROM pg_extension WHERE extname='vector'").fetchone()
        print("pgvector: present" if row else "pgvector: absent（知识库向量路将诚实降级，见部署文档）")
except Exception as e:
    print(f"connect-failed {type(e).__name__}: {e}", file=sys.stderr)
    sys.exit(1)
PY
)"; then
    err "PostgreSQL 连通性校验未通过：请确认 PG 已启动、DATABASE_URL 的主机/端口/库名/密码正确。"
    pg_guidance
    exit 1
  fi
  printf '%s\n' "$pg_out" | while IFS= read -r line; do log "  PG: $line"; done
  log "PostgreSQL 连通性校验通过（连接串已注入后端进程 env，密码不打印）"
}

# ---------------------------------------------------------------- 启动
port_busy() {
  "$VENV_DIR/bin/python" - "$1" <<'PY' 2>/dev/null
import socket, sys
s = socket.socket()
# 与 uvicorn 一致开 SO_REUSEADDR：刚停服的 TIME_WAIT 不算占用
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(0)   # 占用
else:
    sys.exit(1)   # 空闲
finally:
    s.close()
PY
}

open_browser() {
  [ "$NO_OPEN" = "1" ] && return 0
  if command -v open >/dev/null 2>&1; then
    open "$BASE_URL/" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$BASE_URL/" >/dev/null 2>&1 || true
  fi
}

cmd_start() {
  local t0=$SECONDS
  check_env
  if pid="$(server_pid)"; then
    log "本地服务已在运行（PID $pid）：$BASE_URL/"
    open_browser
    return 0
  fi
  ensure_venv
  ensure_frontend
  ensure_env_file
  check_data_plane
  if port_busy "$PORT"; then
    err "端口 $PORT 已被占用。换端口：CP_LOCAL_PORT=8791 scripts/run-local.sh"
    err "或先停占用进程：lsof -i :$PORT"
    exit 1
  fi
  mkdir -p "$RUN_DIR"
  export NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}"
  export no_proxy="$NO_PROXY"
  log "启动后端（单端口 $PORT 托管前端+API）…"
  # 直接后台启动并记录 uvicorn 本身的 PID（不用子 shell 包裹，
  # 避免 PID 指向 shell 导致 stop 杀不干净、输出管道被占住）
  nohup "$VENV_DIR/bin/python" -m uvicorn app.main:app \
    --app-dir "$BACKEND_DIR" --host "$HOST" --port "$PORT" \
    >"$LOG_FILE" 2>&1 &
  echo $! >"$PID_FILE"
  disown 2>/dev/null || true
  local waited=0
  while [ "$waited" -lt 400 ]; do
    if curl -s -m 3 "$BASE_URL/api/health/ready" | grep -q '"ready":true'; then
      break
    fi
    if ! server_pid >/dev/null; then
      err "后端进程已退出，日志末尾："
      tail -30 "$LOG_FILE" >&2 || true
      exit 1
    fi
    sleep 0.3
    waited=$((waited + 1))
  done
  if [ "$waited" -ge 400 ]; then
    err "等待就绪超时（120s），请看日志：$LOG_FILE"
    exit 1
  fi
  local elapsed=$((SECONDS - t0))
  log "已就绪（本次启动耗时 ${elapsed}s）"
  log "运营端：$BASE_URL/"
  log "管理后台：$BASE_URL/admin.html"
  log "局域网访问：http://<本机局域网IP>:$PORT/（监听 $HOST）"
  log "停止：scripts/run-local.sh stop"
  open_browser
}

main() {
  local cmd="${1:-start}"
  case "$cmd" in
    start) ;;
    --no-open) NO_OPEN=1; cmd="start" ;;
    status) cmd_status; return 0 ;;
    stop) cmd_stop; return 0 ;;
    -h|--help|help) usage; return 0 ;;
    *) err "未知参数：$cmd"; usage >&2; exit 1 ;;
  esac
  if [ "${2:-}" = "--no-open" ]; then NO_OPEN=1; fi
  cmd_start
}

main "$@"
