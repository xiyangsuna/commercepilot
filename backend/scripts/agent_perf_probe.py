"""Agent-first 性能探针（§13.2 指标的独立实测，非 pytest）。

对本地后端实测三项延迟并输出 JSON 到
evidence/agent-first/perf-probe.json：
- 创建受理 p95：POST /api/agent/tasks 往返时延（门槛 p95≤1s）；
- 事件可见 p95：创建受理后首个运行事件（seq≥2）经 SSE
  events?once=1 可读的时延（端到端可见口径，含规划启动；
  emit→可见的纯传输口径由 test_agent_acceptance 实测）；
- 快照查询 p95：GET /api/agent/runs/{id} 往返时延。

纪律：
- 无后端/登录失败时明确报错退出（exit 2），写入诚实的状态 JSON，
  不造假数值；
- 写请求（创建任务）只打本地实例（127.0.0.1/localhost/::1）；
  非本地 base-url 仅做 health 只读检查，除非显式
  --allow-remote-writes（试用栈只允许 health 类只读请求）；
- 探针创建的任务测后逐个 cancel 清理。

用法：
    cd backend && python scripts/agent_perf_probe.py \
        [--base-url http://127.0.0.1:8000] [--samples 20] \
        [--username admin --password ...]   # 或环境变量
        # CP_PROBE_USERNAME / CP_PROBE_PASSWORD
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

BACKEND = Path(__file__).resolve().parent.parent
OUT_PATH = BACKEND / "evidence" / "agent-first" / "perf-probe.json"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

LOOP_A_BODY = {
    "instruction": "检查最近 7 天订单和库存异常，优先处理影响发货的问题，"
                   "给我可执行方案；先不要给客户发消息，也不要下采购单",
    "context": {"domain": "orders", "shop_id": "demo-shop-001",
                "time_range": {"kind": "last_days", "days": 7}},
    "constraints": {"allow_external_send": False, "allow_purchase": False},
}


def _p95(values):
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def _write(payload: dict) -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")


def _fail(reason: str, base_url: str) -> int:
    payload = {
        "status": "unreachable",
        "base_url": base_url,
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "error": reason,
        "metrics": None,
        "note": "探针未测得数值（不造假）；请先启动本地后端后重跑",
    }
    _write(payload)
    print(f"探针失败：{reason}", file=sys.stderr)
    print(f"状态已写入 {OUT_PATH}", file=sys.stderr)
    return 2


def main() -> int:
    ap = argparse.ArgumentParser(description="Agent-first 性能探针")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--samples", type=int, default=20)
    ap.add_argument("--username",
                    default=os.environ.get("CP_PROBE_USERNAME", "admin"))
    ap.add_argument("--password",
                    default=os.environ.get("CP_PROBE_PASSWORD", ""))
    ap.add_argument("--allow-remote-writes", action="store_true",
                    help="允许对非本地 base-url 发写请求（默认拒绝）")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")

    try:
        import httpx
    except ImportError:
        return _fail("httpx 未安装（pip install httpx 后重跑）", base)

    host = urlparse(base).hostname or ""
    is_local = host in LOCAL_HOSTS
    # trust_env=False：本地探针不走环境代理（且规避个别 httpx 版本
    # 对代理模式串的 URL 解析缺陷）
    client = httpx.Client(base_url=base, timeout=30.0, trust_env=False)

    # 1) health 只读检查（本地与远程均可）
    try:
        r = client.get("/api/health")
    except Exception as e:
        return _fail(f"后端不可达 GET /api/health: {type(e).__name__}: {e}",
                     base)
    if r.status_code != 200:
        return _fail(f"health 非 200: {r.status_code} {r.text[:200]}", base)

    if not is_local and not args.allow_remote_writes:
        payload = {
            "status": "health_only",
            "base_url": base,
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "health": r.json() if r.headers.get(
                "content-type", "").startswith("application/json") else r.text[:200],
            "metrics": None,
            "note": "非本地 base-url 按纪律只做 health 只读检查；"
                    "写请求实测请指向本地实例或加 --allow-remote-writes",
        }
        _write(payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    # 2) 登录（会话 cookie）
    if not args.password:
        return _fail("缺登录密码：传 --password 或 CP_PROBE_PASSWORD", base)
    r = client.post("/api/auth/login", json={
        "username": args.username, "password": args.password})
    if r.status_code != 200:
        return _fail(f"登录失败: {r.status_code} {r.text[:200]}", base)

    # 3) 创建受理 p95
    accept_lat, run_ids = [], []
    for i in range(args.samples):
        body = dict(LOOP_A_BODY)
        body["idempotency_key"] = f"perf-probe-{int(time.time())}-{i}"
        t0 = time.perf_counter()
        r = client.post("/api/agent/tasks", json=body)
        accept_lat.append(time.perf_counter() - t0)
        if r.status_code != 202:
            return _fail(f"创建任务非 202: {r.status_code} {r.text[:200]}",
                         base)
        run_ids.append(r.json()["run_id"])

    # 4) 快照查询 p95
    snap_lat = []
    for rid in run_ids:
        t0 = time.perf_counter()
        r = client.get(f"/api/agent/runs/{rid}")
        snap_lat.append(time.perf_counter() - t0)
        if r.status_code != 200:
            return _fail(f"快照非 200: {r.status_code} {r.text[:200]}", base)

    # 5) 事件可见 p95：新任务创建后首个运行事件可读时延（5 个样本）
    visible_lat = []
    for i in range(5):
        body = dict(LOOP_A_BODY)
        body["idempotency_key"] = f"perf-probe-vis-{int(time.time())}-{i}"
        t0 = time.perf_counter()
        r = client.post("/api/agent/tasks", json=body)
        if r.status_code != 202:
            return _fail(f"可见性样本创建非 202: {r.status_code}", base)
        rid = r.json()["run_id"]
        run_ids.append(rid)
        seen = False
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ev = client.get(f"/api/agent/runs/{rid}/events",
                            params={"after_seq": 1, "once": 1})
            if ev.status_code == 200 and "data:" in ev.text:
                seen = True
                break
            time.sleep(0.05)
        if not seen:
            return _fail(f"运行 {rid} 30s 内无事件可见", base)
        visible_lat.append(time.perf_counter() - t0)

    # 6) 清理探针任务
    for rid in run_ids:
        try:
            client.post(f"/api/agent/runs/{rid}/commands",
                        json={"command": "cancel"})
        except Exception:
            pass

    payload = {
        "status": "ok",
        "base_url": base,
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "samples": {"accept": len(accept_lat), "snapshot": len(snap_lat),
                    "event_visible": len(visible_lat)},
        "metrics": {
            "task_accept_latency_p95": {
                "threshold_s": 1.0, "measured_s": round(_p95(accept_lat), 4),
                "passed": _p95(accept_lat) <= 1.0},
            "snapshot_query_latency_p95": {
                "threshold_s": 1.0, "measured_s": round(_p95(snap_lat), 4),
                "passed": _p95(snap_lat) <= 1.0},
            "event_visible_latency_p95": {
                "threshold_s": 1.0, "measured_s": round(_p95(visible_lat), 4),
                "passed": _p95(visible_lat) <= 1.0,
                "note": "创建受理→首个运行事件 SSE 可读（端到端口径，"
                        "含规划启动）；纯传输口径见验收测试"},
        },
        "raw_s": {
            "accept": [round(x, 4) for x in accept_lat],
            "snapshot": [round(x, 4) for x in snap_lat],
            "event_visible": [round(x, 4) for x in visible_lat],
        },
    }
    _write(payload)
    print(json.dumps(payload["metrics"], ensure_ascii=False, indent=2))
    print(f"完整结果已写入 {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
