import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote

import uvicorn

REPO_ROOT = Path(__file__).resolve().parent.parent


def local_database_urls(compose):
    services = compose["services"]
    postgres = services["postgres"]
    redis = services["redis"]
    pg_env = postgres["environment"]
    pg_port = next(p["published"] for p in postgres["ports"] if p["target"] == 5432)
    redis_port = next(p["published"] for p in redis["ports"] if p["target"] == 6379)
    user = quote(pg_env["POSTGRES_USER"], safe="")
    password = quote(pg_env["POSTGRES_PASSWORD"], safe="")
    database = quote(pg_env["POSTGRES_DB"], safe="")
    redis_password = quote(redis["environment"]["REDIS_PASSWORD"], safe="")
    return {
        "DATABASE_URL": f"postgresql://{user}:{password}@127.0.0.1:{pg_port}/{database}",
        "REDIS_URL": f"redis://:{redis_password}@127.0.0.1:{redis_port}/0",
    }


def start_local_services(explicit_urls):
    command = ["docker", "compose", "--project-directory", str(REPO_ROOT),
               "--env-file", str(REPO_ROOT / ".env"),
               "-f", str(REPO_ROOT / "docker-compose.local.yml")]
    result = subprocess.run(command + ["config", "--format", "json"],
                            check=True, capture_output=True, text=True,
                            encoding="utf-8", timeout=30)
    urls = local_database_urls(json.loads(result.stdout))
    print("[CommercePilot] 等待本地 PostgreSQL / Redis 就绪…", flush=True)
    subprocess.run(command + ["up", "-d", "--wait", "--wait-timeout", "120",
                              "postgres", "redis"],
                   check=True, capture_output=True, text=True,
                   encoding="utf-8", timeout=600)
    for name, value in urls.items():
        os.environ[name] = explicit_urls.get(name, value)
    print("[CommercePilot] 本地 Docker 中间件已就绪，持久化数据卷保持不变", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="CommercePilot 本地 / 服务器启动入口")
    parser.add_argument("--mode", choices=("local", "server"),
                        default=os.environ.get("CP_RUNTIME_MODE", "server"),
                        help="local 启动 Docker 中间件；server 使用已有服务（默认）")
    parser.add_argument("--env-file", type=Path, help="显式指定后端环境文件")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if args.mode not in ("local", "server"):
        parser.error("CP_RUNTIME_MODE 必须是 local 或 server")
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1–65535 之间")
    env_file = args.env_file or (Path(os.environ["CP_ENV_FILE"])
                                 if os.environ.get("CP_ENV_FILE") else None)
    if env_file is not None and not env_file.is_file():
        parser.error("指定的后端环境文件不存在")
    if env_file is not None:
        os.environ["CP_ENV_FILE"] = str(env_file.resolve())
    explicit_urls = {key: os.environ[key] for key in ("DATABASE_URL", "REDIS_URL")
                     if key in os.environ}
    if args.mode == "local" and any(not value.strip() for value in explicit_urls.values()):
        parser.error("本地模式不能使用空连接串；请移除空的 DATABASE_URL / REDIS_URL")
    os.environ["CP_RUNTIME_MODE"] = args.mode
    from app.config import load_env_file
    load_env_file()
    if args.mode == "local":
        try:
            start_local_services(explicit_urls)
        except (OSError, subprocess.SubprocessError) as exc:
            parser.exit(1, f"本地 Docker 中间件未就绪（{type(exc).__name__}），"
                           "后端未启动；请确认 Docker Desktop 已运行并检查本地 .env。\n")
    else:
        print("[CommercePilot] 服务器模式：使用已有服务，不启动 Docker、不隐式读取本地配置",
              flush=True)
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else "auto"
    uvicorn.run("app.main:app", host=args.host, port=args.port, loop=loop)


if __name__ == "__main__":
    main()
