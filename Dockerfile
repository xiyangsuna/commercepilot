# CommercePilot — Render（Docker runtime）单服务镜像
#
# 落点：本文件放 commercepilot 仓库根目录，构建上下文 = 仓库根
# （backend/ 与 frontend/ 同级），源码在仓内构建，不在构建时克隆。
# 与仓库既有 Dockerfile.backend / Dockerfile.frontend 的上下文口径一致。
#
# 运行形态与 scripts/run-local.sh 完全同构，只换两处：
#   - 端口读 Render 注入的 PORT 环境变量（缺省 7860）：uvicorn 监听
#     ${PORT:-7860}，Render 的健康检查与流量都打这个端口；
#   - 配置只走进程环境变量（Render 后台 Environment 注入，见
#     render.yaml 的 envVars 清单），镜像内不带 backend/.env；
#     CP_PROFILE=development 时后端也不会隐式生成本地配置，账号口令
#     全部由 Render 后台提供。
# 单端口同源托管：CP_SERVE_FRONTEND=1 后，uvicorn 同端口 serve
# frontend/dist（backend/app/local_frontend.py 的既有口径，
# CP_FRONTEND_DIST 显式指到镜像内路径），/admin.html 为管理端入口。
# /data 在 Render 免费档是临时盘：重启/重部署后 SQLite 重新播种
# 演示数据，按演示口径使用，不要放真实经营数据。

# ---------- 阶段 1：前端构建（口径同 Dockerfile.frontend） ----------
FROM node:20-alpine AS frontend-build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---------- 阶段 2：运行时 ----------
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/user \
    CP_SERVE_FRONTEND=1 \
    CP_PROFILE=development \
    CP_SEED_DEMO=1 \
    CP_WARMUP=1 \
    CP_FRONTEND_DIST=/app/frontend/dist \
    COMMERCEPILOT_DB_PATH=/data/commercepilot.db \
    COMMERCEPILOT_CHECKPOINT_PATH=/data/checkpoints.db

# Node 运行时 + qodercli：后端 Qoder provider 以子进程调用官方
# qodercli 无头模式（-p -o json），镜像内必须有 node 与 qodercli。
# 版本与本地实装一致（Node 20 LTS / @qoder-ai/qodercli 全局安装）。
RUN set -eux; \
    case "$(uname -m)" in \
      x86_64) NODE_ARCH="x64" ;; \
      aarch64|arm64) NODE_ARCH="arm64" ;; \
      *) echo "unsupported arch: $(uname -m)" >&2; exit 1 ;; \
    esac; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl xz-utils ca-certificates; \
    curl -fsSL "https://nodejs.org/dist/v20.19.0/node-v20.19.0-linux-${NODE_ARCH}.tar.xz" -o /tmp/node.tar.xz; \
    tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1; \
    rm /tmp/node.tar.xz; \
    npm install -g @qoder-ai/qodercli; \
    apt-get purge -y curl xz-utils; \
    apt-get autoremove -y; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装依赖再拷源码，利用层缓存（口径同 Dockerfile.backend）
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/ ./backend/
COPY --from=frontend-build /build/dist ./frontend/dist

# 运行时用户 uid 1000（与 Spaces 版保持同一口径）。HOME 与 ~/.qoder
# 必须由该用户干净持有：qodercli 在属主异常的配置目录上会以 EPERM
# 拒绝读写登录存储（本机实测教训），故建号时即建目录并一次 chown
# 到位；/data 为 SQLite 兜底库与 checkpoint 的落点（Render 免费档
# 为临时盘，重启/重部署后演示数据重新播种，符合演示口径）。
RUN useradd --create-home --uid 1000 user \
    && mkdir -p /data /home/user/.qoder \
    && chown -R user:user /app /data /home/user
USER user

EXPOSE 7860

# 健康检查端口与启动命令同口径读 PORT（Render 本身以 render.yaml 的
# healthCheckPath 探活为准，此处仅作镜像自检的一致性保留）
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=5 \
    CMD python -c "import os,sys,urllib.request; p=os.environ.get('PORT','7860'); sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+p+'/api/health', timeout=4).status==200 else 1)"

# 启动命令与 run-local.sh 同构：uvicorn app.main:app --app-dir backend
# 端口读 Render 注入的 PORT，缺省 7860（本地/Space 口径不变）
WORKDIR /app/backend
CMD ["sh", "-c", "uvicorn app.main:app --app-dir /app/backend --host 0.0.0.0 --port ${PORT:-7860}"]
