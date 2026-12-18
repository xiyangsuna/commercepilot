"""工具健康体系：活体冒烟套件 + 结果落库 + 管理端健康聚合。

用户指令（2026-12-17）：「工具保证测试是正常的」——注册表里每个工具
都要有活体冒烟测试（真实调用一次并断言结果结构），坏工具修好、
修不好下线并保证替代路线覆盖；管理端出工具健康面板。

冒烟口径（诚实分级，不把「未配置」误报为「坏」）：
- pass：真实调用成功且结果结构符合断言；
- needs_config：工具诚实返回未配置状态（缺 key/白名单/登录态），
  不是崩溃——健康口径计为「可用性受限」而非失败；
- gate_ok：commit 写工具未批准时被网关正确拦截（approval_required），
  证明注册与审批门正常；不真实执行写动作；
- network_degraded：网络类失败（连接/超时），环境问题而非代码坏；
- degraded：工具失败但降级缓存/演示兜底（冒烟关缓存兜底，故少见）；
- fail：代码异常/结构漂移/无冒烟用例——真正的坏工具，CI 拦截；
- skipped_write：写工具在未授权 --allow-writes 时跳过真实执行。

每个注册工具必须有冒烟用例：覆盖守卫（missing_smoke_cases）在
pytest 中断言为空，新工具无用例即 CI 红。

落库：tool_smoke_results（工具/时间/状态/延迟/错误摘要），管理端
GET /api/admin/tool-health 聚合每工具状态、最近冒烟时间、成功率、
连续失败数。方案见 docs/tool-health-plan.md。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone

from . import db

STATUS_PASS = "pass"
STATUS_NEEDS_CONFIG = "needs_config"
STATUS_GATE_OK = "gate_ok"
STATUS_NETWORK = "network_degraded"
STATUS_DEGRADED = "degraded"
STATUS_FAIL = "fail"
STATUS_SKIPPED_WRITE = "skipped_write"

# 计为「健康」的冒烟状态（needs_config 是配置缺口不是工具坏）
HEALTHY_STATUSES = (STATUS_PASS, STATUS_NEEDS_CONFIG, STATUS_GATE_OK)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- 用例注册表
# 每工具：args 最小合法参数；mode: live（真实调用）/ gate（审批门验证）；
# write: 真实执行有写副作用（脚本默认跳过，pytest 隔离库执行）；
# network: 依赖外网（失败按 network_degraded 分级）；
# expect(value) -> (ok: bool, detail: str)：结构断言。

def _is_dict(v):
    return isinstance(v, dict), f"type={type(v).__name__}"


def _dict_with(*keys):
    def check(v):
        if not isinstance(v, dict):
            return False, f"期望 dict，got {type(v).__name__}"
        missing = [k for k in keys if k not in v]
        return (not missing), (f"缺字段 {missing}" if missing else "ok")
    return check


def _is_list(v):
    return isinstance(v, list), f"type={type(v).__name__} len={len(v) if isinstance(v, list) else '-'}"


def _honest_status(v):
    """连接器查询类：ok=True 或诚实 needs_key/error 状态 dict 均可。"""
    if not isinstance(v, dict):
        return False, f"期望 dict，got {type(v).__name__}"
    if "status" not in v and "ok" not in v:
        return False, "缺 status/ok 字段"
    return True, f"status={v.get('status')}"


SMOKE_CASES: dict = {
    # ---- 本地静态工具（agents/tools_registry）----
    "search_hotspots": {"args": {"market": "all", "limit": 3}, "expect": _is_list},
    "get_brand": {"args": {"name": "宠乐派 PawJoy"},
                  "expect": _dict_with("name", "sov", "sentiment")},
    "list_brands": {"args": {"market": "all"},
                    "expect": _dict_with("items", "total")},
    "calc_profit": {"args": {"price_cny": 100.0, "cost_cny": 40.0},
                    "expect": _dict_with("unit_profit", "margin_rate")},
    "triage_ticket": {"args": {"text": "我想申请退货退款"},
                      "expect": _dict_with("category", "handoff_path")},
    "analyze_selection": {"args": {"keyword": "宠物用品", "market": "both"},
                          "expect": _dict_with("data_status", "candidates"),
                          "network": True},
    "list_data_sources": {"args": {}, "expect": _is_dict},
    "sorftime_call": {"args": {"tool_name": "product_search", "arguments": "{}"},
                      "expect": _is_dict, "needs_config_ok": True},
    # ---- 办公工具（services/office_registry）----
    "office_generate_report": {"args": {"kind": "weekly"},
                               "expect": _dict_with("report_id", "title"),
                               "write": True},
    "office_qa": {"args": {"question": "退款售后怎么回复"}, "expect": _is_dict},
    "office_extract_minutes": {
        "args": {"text": "决定：周五上新。张三负责整理素材，周四前完成。"},
        "expect": _is_dict},
    "office_analyze_sheet": {"args": {"csv_text": "商品,金额\nA,10\nB,20"},
                             "expect": _is_dict},
    "office_data_snapshot": {"args": {"days": 7}, "expect": _is_dict},
    # ---- 连接器工具（connectors/mcp_tools）----
    "send_dingtalk_card": {"mode": "gate", "args": {"title": "冒烟测试"}},
    "send_feishu_card": {"mode": "gate", "args": {"title": "冒烟测试"}},
    "send_wecom_message": {"mode": "gate", "args": {"title": "冒烟测试"}},
    "send_webhook_message": {"mode": "gate", "args": {"title": "冒烟测试"}},
    "request_approval": {"args": {"kind": "custom", "ref_id": "smoke",
                                  "title": "冒烟测试审批", "summary": "工具冒烟"},
                         "expect": _dict_with("approval"), "write": True},
    "query_connector_status": {"args": {}, "expect": _is_dict},
    "query_weather": {"args": {"city": "杭州"}, "expect": _honest_status,
                      "network": True},
    "query_amap_poi": {"args": {"keyword": "咖啡", "city": "杭州"},
                       "expect": _honest_status, "needs_config_ok": True,
                       "network": True},
    "query_express": {"args": {"tracking_no": "SF0000000000"},
                      "expect": _honest_status, "needs_config_ok": True,
                      "network": True},
    # ---- Freefall 连接器工具 ----
    "freefall.health": {"args": {"probe": False}, "expect": _is_dict,
                        "needs_config_ok": True},
    "freefall.observe": {"args": {}, "expect": _is_dict, "needs_config_ok": True},
    "freefall.preview": {"args": {"actions": [], "app": "smoke"}, "expect": _is_dict,
                         "needs_config_ok": True},
    "freefall.task_status": {"args": {"task_id": 0}, "expect": _is_dict,
                             "needs_config_ok": True},
    "freefall.tasks": {"args": {}, "expect": _is_dict, "needs_config_ok": True},
    "freefall.decide": {"args": {"questions": [{"id": "q1", "text": "冒烟？"}]},
                        "expect": _is_dict, "needs_config_ok": True},
    "freefall.stop": {"args": {}, "expect": _is_dict, "needs_config_ok": True},
    "freefall.act": {"mode": "gate", "args": {"actions": [{"type": "click"}], "app": "smoke"}},
    "freefall.point": {"mode": "gate", "args": {"instruction": "冒烟定位", "app": "smoke"}},
    "freefall.run_task": {"mode": "gate", "args": {"text": "冒烟任务", "app": "smoke"}},
    "freefall.set_mode": {"mode": "gate", "args": {"mode": "dry-run"}},
    # ---- 浏览器工具 ----
    "browser.open_page": {"args": {"url": "https://example.com"},
                          "expect": _is_dict, "needs_config_ok": True,
                          "network": True},
    "browser.snapshot": {"args": {}, "expect": _is_dict, "needs_config_ok": True},
    "browser.preview": {"args": {"action": "browser.open_page",
                                 "url": "https://example.com"},
                        "expect": _is_dict, "needs_config_ok": True},
    "browser.plan": {"args": {"actions": [{"action": "browser.open_page",
                                           "url": "https://example.com"}]},
                     "expect": _is_dict, "needs_config_ok": True},
    "browser.click": {"mode": "gate", "args": {"ref": "e0"}},
    "browser.fill": {"mode": "gate", "args": {"ref": "e0", "value": "smoke"}},
    "browser.loop": {"mode": "gate",
                     "args": {"steps": [{"action": "browser.open_page",
                                         "url": "https://example.com"}]}},
    # ---- 双闭环工具（agent_loops）----
    "orders.anomaly_scan": {"args": {"days": 7},
                            "expect": _dict_with("anomalies")},
    "inventory.low_stock": {"args": {}, "expect": _dict_with("items")},
    "inventory.overview": {"args": {},
                           "expect": _dict_with("total_skus", "low_stock_count")},
    "selection.analyze": {"args": {"keyword": "宠物用品", "market": "both"},
                          "expect": _dict_with("data_status", "candidates"),
                          "network": True},
    "selection.calc_profit": {"args": {"price_cny": 100.0, "cost_cny": 40.0},
                              "expect": _dict_with("unit_profit", "margin_rate")},
    "orders.create_anomaly_ticket": {"mode": "gate", "args": {"order_id": 999999999}},
    "support.create_ticket": {"args": {"text": "工具冒烟测试工单"},
                              "expect": _dict_with("ticket_id"), "write": True,
                              "approved_live": True},
    "listing.deliver_draft": {"args": {"artifact_id": "smoke"},
                              "expect": _dict_with("listed"),
                              "approved_live": True},
    "station.write_draft": {"args": {"kind": "smoke_draft"},
                            "expect": _dict_with("business_ref"),
                            "approved_live": True},
    # ---- 动态注册（analysis_graph）----
    "domestic_price.search": {"args": {"keyword": "宠物用品"},
                              "expect": _dict_with("items", "data_status"),
                              "network": True},
}


def all_registered_tools() -> list:
    """全部可执行工具规格（注册表 40 + 动态注册 10，与运行时一致）。"""
    from .services.office_registry import register_office_tools
    register_office_tools()
    from .agents.tools_registry import build_robust_specs
    from . import agent_loops  # noqa: F401  import 即注册双闭环工具
    from .agents.analysis_graph import _domestic_price_spec
    _domestic_price_spec()
    from .tools_robust import ROBUST_TOOLS
    specs = {s.name: s for s in build_robust_specs()}
    for name, spec in ROBUST_TOOLS.items():
        specs.setdefault(name, spec)
    return [specs[k] for k in sorted(specs)]


def missing_smoke_cases() -> list:
    """有注册无冒烟用例的工具（CI 覆盖守卫：必须为空）。"""
    return [s.name for s in all_registered_tools() if s.name not in SMOKE_CASES]


def tool_inventory() -> list:
    """工具盘点：名称/域/类别/副作用/审批/数据源/冒烟模式。"""
    out = []
    for spec in all_registered_tools():
        case = SMOKE_CASES.get(spec.name) or {}
        out.append({
            "name": spec.name, "description": spec.description,
            "category": spec.category, "side_effect": spec.side_effect,
            "risk_level": spec.risk_level,
            "approval_required": bool(spec.approval_required),
            "permission_scope": list(spec.permission_scope),
            "capability": spec.capability, "source_kind": spec.source_kind,
            "fallback_tools": list(spec.fallback_tools),
            "result_provenance": spec.result_provenance,
            "smoke_mode": case.get("mode", "live"),
            "smoke_write": bool(case.get("write")),
            "smoke_network": bool(case.get("network")),
            "has_smoke_case": spec.name in SMOKE_CASES,
        })
    return out


# ---------------------------------------------------------------- 冒烟运行

def _classify_result(case: dict, result) -> tuple:
    """ToolResult -> (冒烟状态, 详情)。关缓存兜底后失败即真失败。"""
    from .tools_robust import classify_value_status
    if result.ok and not result.degraded:
        vcls = classify_value_status(result.value)
        if vcls:
            if vcls["error_kind"] == "needs_config":
                return STATUS_NEEDS_CONFIG, "工具诚实返回未配置状态"
            if vcls["error_kind"] == "network":
                return STATUS_NETWORK, "数据源不可达（值内声明）"
            return STATUS_FAIL, f"值内声明错误状态：{vcls['error_kind']}"
        expect = case.get("expect")
        if expect:
            ok, detail = expect(result.value)
            if not ok:
                return STATUS_FAIL, f"结构断言失败：{detail}"
            return STATUS_PASS, detail
        return STATUS_PASS, "ok"
    if result.ok and result.degraded:
        return STATUS_DEGRADED, f"降级兜底：{result.degradation_reason[:120]}"
    kind = result.error_kind or "tool_exception"
    if kind == "needs_config" and case.get("needs_config_ok", True):
        return STATUS_NEEDS_CONFIG, result.error[:160]
    if kind in ("network", "timeout") and case.get("network"):
        return STATUS_NETWORK, result.error[:160]
    if kind == "blocked" and case.get("needs_config_ok"):
        # 浏览器白名单/安全门拒绝：未配置场景下的诚实拒绝，非崩溃
        return STATUS_NEEDS_CONFIG, result.error[:160]
    return STATUS_FAIL, f"{kind}: {result.error[:160]}"


def run_one(spec, case: dict, *, allow_writes: bool = False) -> dict:
    """单工具冒烟：经统一网关真实调用（关缓存兜底，测真活体）。"""
    from .tools_robust import execute_tool
    t0 = time.time()
    base = {"tool": spec.name, "checked_at": _now(),
            "mode": case.get("mode", "live")}
    if case.get("mode") == "gate":
        # commit 写工具：未批准必须被拦截（证明注册+审批门正常），不真执行
        r = execute_tool(spec.name, agent="Supervisor", approved=False,
                         use_cache_fallback=False, **(case.get("args") or {}))
        latency = int((time.time() - t0) * 1000)
        if not r.ok and r.error_kind == "approval_required":
            return {**base, "status": STATUS_GATE_OK, "ok": True,
                    "latency_ms": latency, "error_kind": "",
                    "error_summary": "", "detail": "审批门正确拦截未批准写动作"}
        return {**base, "status": STATUS_FAIL, "ok": False,
                "latency_ms": latency, "error_kind": r.error_kind or "tool_exception",
                "error_summary": (r.error or "未批准写动作未被拦截")[:200],
                "detail": "gate 断言失败：未批准调用未返回 approval_required"}
    if case.get("write") and not allow_writes:
        return {**base, "status": STATUS_SKIPPED_WRITE, "ok": True,
                "latency_ms": 0, "error_kind": "", "error_summary": "",
                "detail": "写工具：未授权 --allow-writes，跳过真实执行（pytest 隔离库覆盖）"}
    approved = True if case.get("approved_live") else None
    r = execute_tool(spec.name, agent="Supervisor", approved=approved,
                     use_cache_fallback=False, **(case.get("args") or {}))
    latency = int((time.time() - t0) * 1000)
    status, detail = _classify_result(case, r)
    return {**base, "status": status, "ok": status in HEALTHY_STATUSES,
            "latency_ms": latency,
            "error_kind": "" if status == STATUS_PASS else (r.error_kind or ""),
            "error_summary": (r.error or "")[:200] if status == STATUS_FAIL else "",
            "detail": detail}


def run_smoke(tools: list = None, *, allow_writes: bool = False,
              persist: bool = True, source: str = "script") -> dict:
    """全量冒烟：逐工具真实调用，汇总并（可选）落库供健康面板。"""
    run_id = f"smoke-{uuid.uuid4().hex[:12]}"
    started = _now()
    specs = all_registered_tools()
    if tools:
        wanted = set(tools)
        specs = [s for s in specs if s.name in wanted]
    results = []
    for spec in specs:
        case = SMOKE_CASES.get(spec.name)
        if case is None:
            results.append({"tool": spec.name, "status": STATUS_FAIL, "ok": False,
                            "latency_ms": 0, "error_kind": "no_smoke_case",
                            "error_summary": "工具已注册但无冒烟用例",
                            "detail": "覆盖守卫：新工具必须补冒烟用例",
                            "checked_at": _now(), "mode": "live"})
            continue
        try:
            results.append(run_one(spec, case, allow_writes=allow_writes))
        except Exception as e:  # 冒烟框架自身异常也落为 fail，不吞
            results.append({"tool": spec.name, "status": STATUS_FAIL, "ok": False,
                            "latency_ms": 0, "error_kind": "smoke_harness",
                            "error_summary": f"{type(e).__name__}: {e}"[:200],
                            "detail": "冒烟执行异常", "checked_at": _now(),
                            "mode": case.get("mode", "live")})
    summary = {}
    for r in results:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    total = len(results)
    checked = [r for r in results if r["status"] != STATUS_SKIPPED_WRITE]
    healthy = sum(1 for r in checked if r["status"] in HEALTHY_STATUSES)
    report = {"run_id": run_id, "source": source, "started_at": started,
              "finished_at": _now(), "total": total, "healthy": healthy,
              "healthy_rate": round(healthy / len(checked), 4) if checked else None,
              "summary": summary, "results": results,
              "failures": [r for r in results if r["status"] == STATUS_FAIL]}
    if persist:
        try:
            persist_results(run_id, results, source)
            report["persisted"] = True
        except Exception as e:
            report["persisted"] = False
            report["persist_error"] = f"{type(e).__name__}: {e}"
    return report


# ---------------------------------------------------------------- 落库与聚合

_TABLE_DDL = (
    "CREATE TABLE IF NOT EXISTS tool_smoke_results("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, tool_name TEXT, "
    "status TEXT, ok BOOLEAN, latency_ms INTEGER, error_kind TEXT, "
    "error_summary TEXT, detail TEXT, source TEXT, created_at TEXT)")


def _ensure_table(c):
    c.execute(_TABLE_DDL)


def persist_results(run_id: str, results: list, source: str) -> int:
    c = db.conn()
    try:
        _ensure_table(c)
        for r in results:
            c.execute(
                "INSERT INTO tool_smoke_results(run_id,tool_name,status,ok,"
                "latency_ms,error_kind,error_summary,detail,source,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (run_id, r["tool"], r["status"], bool(r["ok"]),
                 int(r.get("latency_ms") or 0), r.get("error_kind") or "",
                 r.get("error_summary") or "", r.get("detail") or "",
                 source, r.get("checked_at") or _now()))
        c.commit()
        return len(results)
    finally:
        c.close()


def _recent_rows(limit_per_tool: int = 50) -> dict:
    c = db.conn()
    try:
        _ensure_table(c)
        rows = c.execute(
            "SELECT tool_name,status,ok,latency_ms,error_kind,error_summary,"
            "detail,source,created_at,run_id FROM tool_smoke_results "
            "ORDER BY id DESC LIMIT ?", (limit_per_tool * 80,)).fetchall()
    finally:
        c.close()
    by_tool: dict = {}
    for row in rows:
        name = row[0]
        bucket = by_tool.setdefault(name, [])
        if len(bucket) < limit_per_tool:
            bucket.append({"status": row[1], "ok": bool(row[2]),
                           "latency_ms": row[3], "error_kind": row[4],
                           "error_summary": row[5], "detail": row[6],
                           "source": row[7], "created_at": row[8],
                           "run_id": row[9]})
    return by_tool


def health_summary(window: int = 50) -> dict:
    """管理端工具健康聚合：每工具状态/最近冒烟/成功率/连续失败。

    状态口径：healthy（最近健康）/ needs_config（最近未配置）/
    failing（最近 fail）/ degraded（最近网络降级）/ unknown（无样本）。
    成功率 = 健康状态数/窗口样本数，带分母；无样本为 None（诚实空状态）。
    """
    inventory = {t["name"]: t for t in tool_inventory()}
    try:
        by_tool = _recent_rows(window)
    except Exception as e:
        return {"available": False, "reason": f"{type(e).__name__}: {e}",
                "tools": [], "generated_at": _now()}
    tools = []
    for name, meta in inventory.items():
        # skipped_write 不是一次检查，不进成功率分母与连续失败计数
        rows = [r for r in (by_tool.get(name) or [])
                if r["status"] != STATUS_SKIPPED_WRITE]
        if not rows:
            tools.append({**meta, "health": "unknown", "last_status": None,
                          "last_checked_at": None, "success_rate": None,
                          "samples": 0, "consecutive_failures": 0,
                          "avg_latency_ms": None, "last_error": ""})
            continue
        last = rows[0]
        healthy_n = sum(1 for r in rows if r["status"] in HEALTHY_STATUSES)
        consec = 0
        for r in rows:
            if r["status"] == STATUS_FAIL:
                consec += 1
            else:
                break
        lat = [r["latency_ms"] for r in rows if r["latency_ms"]]
        if last["status"] == STATUS_FAIL:
            health = "failing"
        elif last["status"] == STATUS_NEEDS_CONFIG:
            health = "needs_config"
        elif last["status"] in (STATUS_NETWORK, STATUS_DEGRADED):
            health = "degraded"
        else:
            health = "healthy"
        tools.append({**meta, "health": health,
                      "last_status": last["status"],
                      "last_checked_at": last["created_at"],
                      "success_rate": round(healthy_n / len(rows), 4),
                      "samples": len(rows),
                      "consecutive_failures": consec,
                      "avg_latency_ms": round(sum(lat) / len(lat), 1) if lat else None,
                      "last_error": last["error_summary"] or last["detail"] or ""})
    counts = {}
    for t in tools:
        counts[t["health"]] = counts.get(t["health"], 0) + 1
    return {"available": True, "generated_at": _now(), "window": window,
            "total_tools": len(tools), "health_counts": counts,
            "tools": tools}
