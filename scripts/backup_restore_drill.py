#!/usr/bin/env python3
"""试用 PG 备份恢复演练：pg_dump 业务 schema → 恢复到独立演练库 →
校验表数/关键表行数 → 删除演练库。不触碰试用库数据，不打印连接串。

用法: DATABASE_URL=... python3 scripts/backup_restore_drill.py
  或: python3 scripts/backup_restore_drill.py --env-file <trial.env>
输出 JSON：备份大小/耗时、恢复+校验耗时（RTO 口径）、校验结果。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

KEY_TABLES = ("users", "real_store_tasks", "decision_records",
              "merchant_memories", "agent_runs")


def _database_url(env_file: str | None) -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    if env_file:
        for line in Path(env_file).read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?DATABASE_URL=(.+)", line)
            if m:
                return m.group(1).strip().strip("'\"")
    raise SystemExit("DATABASE_URL 未设置（env 或 --env-file）")


def _pg_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    cand = Path.home() / "workspace/cp-trial-pg/pginstall/bin" / name
    if cand.exists():
        return str(cand)
    raise SystemExit(f"{name} 不可用")


def _tool_env(tool: str) -> dict:
    env = dict(os.environ)
    lib = Path(tool).resolve().parent.parent / "lib"
    if lib.is_dir():
        env["LD_LIBRARY_PATH"] = str(lib) + os.pathsep + env.get(
            "LD_LIBRARY_PATH", "")
    return env


def _run(cmd, tool):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900,
                       env=_tool_env(tool))
    if r.returncode != 0:
        raise SystemExit(f"{Path(tool).name} 失败: {r.stderr.strip()[:300]}")
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", default=None)
    ap.add_argument("--out-dir", default=str(
        Path.home() / "workspace/goals/commercepilot-agent"
        / "hidden_files/backups-drill"))
    args = ap.parse_args()
    url = _database_url(args.env_file)

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                           / "backend"))
    os.environ["DATABASE_URL"] = url
    from app import db as app_db  # noqa: E402
    schema = app_db._business_schema()

    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    parts = conninfo_to_dict(url)
    src_db = parts.get("dbname") or "postgres"
    drill_db = "commercepilot_drill_" + datetime.now(
        timezone.utc).strftime("%Y%m%d%H%M%S")
    maint = make_conninfo(**{**parts, "dbname": "postgres"})
    drill_url = make_conninfo(**{**parts, "dbname": drill_db})

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dump = out_dir / f"drill-{drill_db}.dump"

    t0 = time.monotonic()
    pg_dump = _pg_tool("pg_dump")
    _run([pg_dump, url, "-Fc", f"--schema={schema}", "--no-owner",
          "--no-privileges", "-f", str(dump)], pg_dump)
    backup_s = round(time.monotonic() - t0, 2)

    def counts(conn_url):
        with psycopg.connect(conn_url) as c:
            tables = [r[0] for r in c.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname=%s"
                " ORDER BY 1", (schema,)).fetchall()]
            rows = {}
            for t in KEY_TABLES:
                if t in tables:
                    rows[t] = c.execute(
                        f'SELECT count(*) FROM "{schema}"."{t}"'
                    ).fetchone()[0]
            return tables, rows

    src_tables, src_rows = counts(url)
    t1 = time.monotonic()
    with psycopg.connect(maint, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{drill_db}"')
    # 业务表含 public.vector 列：演练库先装扩展（试用库同款），
    # 否则 pg_restore 建表失败；扩展不可用时如实报错不掩盖。
    with psycopg.connect(drill_url, autocommit=True) as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS vector")
    try:
        pg_restore = _pg_tool("pg_restore")
        r = subprocess.run([pg_restore, "--no-owner", "--no-privileges",
                            "-d", drill_url, str(dump)],
                           capture_output=True, text=True, timeout=900,
                           env=_tool_env(pg_restore))
        # 容忍 public schema 已存在（与 db.restore_backup 同口径）
        errs = [ln for ln in r.stderr.splitlines()
                if "error" in ln.lower()
                and "already exists" not in ln.lower()
                and "errors ignored on restore" not in ln.lower()]
        if errs:
            raise SystemExit(f"pg_restore 失败: {errs[0][:300]}")
        dst_tables, dst_rows = counts(drill_url)
    finally:
        with psycopg.connect(maint, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{drill_db}" WITH (FORCE)')
    rto_s = round(time.monotonic() - t1, 2)
    ok = src_tables == dst_tables and src_rows == dst_rows
    print(json.dumps({
        "ok": ok, "schema": schema, "source_db": src_db,
        "drill_db_dropped": True, "dump_file": str(dump),
        "dump_bytes": dump.stat().st_size, "backup_seconds": backup_s,
        "restore_verify_seconds_rto": rto_s,
        "tables": len(src_tables), "key_table_rows": src_rows,
        "restored_key_table_rows": dst_rows,
        "at": datetime.now(timezone.utc).isoformat(),
    }, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
