"""Agent-first 验收：§13.3 核心演示脚本 7 步自动化 + §13.2 指标实测。

契约依据：docs/agent-first-platform-technical-proposal.md §13、
openspec/changes/agent-first-platform/specs/agent-run-protocol/spec.md、
app/agent_dto.py。全部走公开 HTTP 契约（POST /api/agent/tasks 202、
GET runs 快照、SSE events、plan/confirm、commands、messages、
evidence/artifacts、approvals decision 409/412），故障注入
（租约过期/产物修订/重复派发）经 agent_run_store 契约函数完成，
不改业务代码。

底座未就绪时优雅 skip 并说明缺什么；就绪后全跑，不弱化断言、
不写假绿。指标实测值写入 evidence/agent-first/acceptance-metrics.json
（指标名/门槛/实测/通过与否/时间/环境说明）。延迟类指标：
门槛 p95≤1s 以实测值判定 passed 字段；测试硬断言用宽松上限
（3s）防 CI flake，实测超门槛时 passed=false 如实记录。
"""
import importlib.util
import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = BACKEND / "evidence" / "agent-first"
METRICS_PATH = EVIDENCE_DIR / "acceptance-metrics.json"

WAIT_TIMEOUT = float(os.environ.get("CP_ACCEPTANCE_WAIT_TIMEOUT", "90"))
POLL_INTERVAL = 0.1
TERMINAL = ("completed", "failed", "cancelled")

LOOP_A_BODY = {
    "trigger_source": "page",
    "instruction": "检查最近 7 天订单和库存异常，优先处理影响发货的问题，"
                   "给我可执行方案；先不要给客户发消息，也不要下采购单",
    "context": {"domain": "orders", "shop_id": "demo-shop-001",
                "time_range": {"kind": "last_days", "days": 7}},
    "constraints": {"allow_external_send": False, "allow_purchase": False},
    "expected_artifacts": ["anomaly_report", "support_draft"],
}

LOOP_B_BODY = {
    "trigger_source": "page",
    "instruction": "帮我判断宠物喂食器是否适合进入；需要真实价格和成本依据，"
                   "通过后生成上架物料草稿，不要自动上架",
    "context": {"domain": "selection", "selection": {"market": "both"}},
    "constraints": {"allow_listing": False},
    "expected_artifacts": ["selection_decision", "listing_draft"],
}

# ---------------------------------------------------------------- 指标记录
_METRICS: dict[str, dict] = {}


def _record_metric(name, threshold, measured, passed, unit="", note=""):
    _METRICS[name] = {
        "name": name, "threshold": threshold, "measured": measured,
        "unit": unit, "passed": bool(passed),
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "environment": "pytest TestClient + 隔离测试库（SQLite tmp / PG 测试 schema），"
                       "无真实 LLM Key（规则计划路径）",
        "note": note,
    }


@pytest.fixture(scope="module", autouse=True)
def _write_metrics():
    yield
    if not _METRICS:
        return
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    existing = {}
    if METRICS_PATH.exists():
        try:
            existing = {m["name"]: m for m in
                        json.loads(METRICS_PATH.read_text(encoding="utf-8"))
                        .get("metrics", [])}
        except Exception:
            existing = {}
    existing.update(_METRICS)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "backend/tests/test_agent_acceptance.py (§13.2)",
        "metrics": [existing[k] for k in sorted(existing)],
    }
    tmp = METRICS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(METRICS_PATH)


# ---------------------------------------------------------------- 就绪门禁
@pytest.fixture(scope="module", autouse=True)
def _agent_base_ready():
    missing = []
    try:
        from app.main import app

        def _collect(routes, prefix=""):
            out = set()
            for r in routes:
                p = getattr(r, "path", None)
                if p:
                    out.add(prefix + p)
                sub = getattr(r, "routes", None)
                if sub:
                    out |= _collect(sub, prefix + (p or ""))
            return out

        paths = _collect(app.routes)
        try:
            paths |= set(app.openapi().get("paths", {}).keys())
        except Exception:
            pass
        for p in ("/api/agent/tasks", "/api/agent/runs/{run_id}",
                  "/api/agent/runs/{run_id}/events",
                  "/api/agent/runs/{run_id}/plan/confirm",
                  "/api/agent/runs/{run_id}/commands",
                  "/api/agent/tasks/{task_id}/messages",
                  "/api/agent/runs/{run_id}/evidence",
                  "/api/agent/runs/{run_id}/artifacts",
                  "/api/agent/approvals/{approval_id}/decision"):
            if p not in paths:
                missing.append(f"路由 {p}")
    except Exception as e:  # pragma: no cover - 底座未就绪路径
        missing.append(f"app.main 导入失败: {type(e).__name__}: {e}")
    for mod in ("app.agent_run_store", "app.agent_coordinator",
                "app.agent_events", "app.agent_supervisor"):
        try:
            importlib.import_module(mod)
        except Exception as e:
            missing.append(f"模块 {mod}: {type(e).__name__}: {e}")
    if missing:
        pytest.skip("Agent 底座未就绪，验收暂缓；缺：" + "；".join(missing))


# ---------------------------------------------------------------- 工具函数
def _seed():
    spec = importlib.util.spec_from_file_location(
        "seed_agent_demo", BACKEND / "scripts" / "seed_agent_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.seed_demo_data(write_manifest=True)


def _p95(values):
    if not values:
        return float("nan")
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def _snapshot(client, run_id):
    r = client.get(f"/api/agent/runs/{run_id}")
    assert r.status_code == 200, f"快照失败 {r.status_code}: {r.text[:300]}"
    return r.json()


def _wait_status(client, run_id, targets, timeout=WAIT_TIMEOUT):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = _snapshot(client, run_id)
        if last["run_status"] in targets:
            return last
        if last["run_status"] in TERMINAL and last["run_status"] not in targets:
            break
        time.sleep(POLL_INTERVAL)
    raise AssertionError(
        f"等待状态 {targets} 超时；当前 run_status="
        f"{last and last.get('run_status')} stop_reason="
        f"{last and last.get('stop_reason')} last_event_seq="
        f"{last and last.get('last_event_seq')}")


def _parse_sse(text):
    events = []
    for frame in text.split("\n\n"):
        frame = frame.strip()
        if not frame or frame.startswith(":"):
            continue
        ev = {}
        for line in frame.splitlines():
            if line.startswith("id:"):
                ev["id"] = int(line[3:].strip())
            elif line.startswith("event:"):
                ev["event"] = line[6:].strip()
            elif line.startswith("data:"):
                ev["data"] = json.loads(line[5:].strip())
        if ev:
            events.append(ev)
    return events


def _events(client, run_id, after_seq=0, headers=None):
    r = client.get(f"/api/agent/runs/{run_id}/events",
                   params={"after_seq": after_seq, "once": 1},
                   headers=headers or {})
    assert r.status_code == 200, f"SSE 读取失败 {r.status_code}: {r.text[:300]}"
    return _parse_sse(r.text)


def _event_seqs(events):
    return [e["data"]["seq"] for e in events]


def _create(client, body):
    t0 = time.perf_counter()
    r = client.post("/api/agent/tasks", json=body)
    elapsed = time.perf_counter() - t0
    assert r.status_code == 202, f"创建任务失败 {r.status_code}: {r.text[:300]}"
    out = r.json()
    assert out.get("task_id") and out.get("run_id"), f"202 响应缺 ID: {out}"
    return out, elapsed


def _pending_approval_id(snap):
    """决策前快照中待审批项绑定的 artifact_id。"""
    return _pending_approval(snap)["artifact_id"]


def _pending_approval(snap):
    pending = [a for a in snap.get("approvals") or []
               if a.get("status") == "pending"]
    assert pending, f"无待审批项；approvals={snap.get('approvals')}"
    return pending[0]


def _decide(client, approval, decision, **kw):
    body = {"decision": decision,
            "expected_artifact_version": approval.get("artifact_version"),
            "expected_artifact_hash": approval.get("artifact_hash")}
    body.update(kw)
    return client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision", json=body)


def _db_scalar(sql, params=()):
    from app import db
    c = db.conn()
    try:
        row = c.execute(sql, params).fetchone()
        return row[0] if row else None
    finally:
        c.close()


def _commit_executions(run_id):
    """已成功执行的写工具次数（tool_executions 原子占位记录）。"""
    return _db_scalar(
        "SELECT COUNT(*) FROM tool_executions WHERE run_id=? "
        "AND tool_name='orders.create_anomaly_ticket' AND status='succeeded'",
        (run_id,)) or 0


def _ticket_count():
    return _db_scalar("SELECT COUNT(*) FROM tickets") or 0


def _build_waiting_approval_run(client):
    """种子 + 闭环 A 任务 → waiting_approval 快照。"""
    manifest = _seed()
    created, _ = _create(client, LOOP_A_BODY)
    snap = _wait_status(client, created["run_id"], ("waiting_approval",))
    return manifest, created, snap


def _approve_and_complete(client, snap):
    approval = _pending_approval(snap)
    r = _decide(client, approval, "approve")
    assert r.status_code == 200, f"批准失败 {r.status_code}: {r.text[:300]}"
    decision = r.json()
    final = _wait_status(client, snap["run_id"], ("completed",))
    return final, decision


def _receipts(client, run_id, decision):
    """回执三处交叉核对：决策响应 / action.receipt 事件 / artifact 回执。"""
    from_response = decision.get("receipts") or []
    assert from_response, f"决策响应无回执: {decision}"
    events = _events(client, run_id)
    receipt_events = [e["data"] for e in events
                      if e["data"]["type"] == "action.receipt"]
    assert receipt_events, "缺 action.receipt 事件"
    from_event = (receipt_events[-1].get("payload") or {}).get("receipts") or []
    assert {x["ticket_id"] for x in from_event} == \
        {x["ticket_id"] for x in from_response}, "事件回执与响应回执不一致"
    return from_response


# ================================================================ 演示 7 步
def test_demo_step1_seed_data_ready(client):
    """① 种子数据就绪：来源明示、幂等、异常可检出。"""
    m1 = _seed()
    m2 = _seed()  # 幂等重跑
    assert len(m1["orders"]) == len(m2["orders"]) == 20
    assert len(m1["skus"]) == len(m2["skus"]) == 4
    assert m2["cleared_before_seed"] == {"orders_deleted": 20,
                                         "skus_deleted": 4}
    assert m2["is_demo"] is True
    assert m2["seed_source"] == "agent_demo_seed_2026-12-15"

    n_seed = _db_scalar("SELECT COUNT(*) FROM orders WHERE source=?",
                        ("agent_demo_seed_2026-12-15",))
    assert n_seed == 20, "种子订单来源标记缺失"
    n_sku = _db_scalar("SELECT COUNT(*) FROM inventory_skus WHERE source=?",
                       ("agent_demo_seed_2026-12-15",))
    assert n_sku == 4

    measured = m2["expected_anomalies_measured"]
    by_type = measured["summary"]["by_type"]
    assert by_type.get("overdue_ship", 0) >= 3, by_type
    assert by_type.get("address_anomaly", 0) >= 2, by_type
    assert by_type.get("refund_spike", 0) == 1, by_type
    assert set(measured["low_stock_sku_codes"]) == {
        "DEMO-SKU-001", "DEMO-SKU-002", "DEMO-SKU-004"}
    manifest_path = EVIDENCE_DIR / "demo-seed-manifest.json"
    assert manifest_path.exists()
    on_disk = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert on_disk["loop_a_scenario"]["context"]["shop_id"] == "demo-shop-001"
    assert on_disk["loop_b_scenario"]["missing_by_design"] == ["商家成本"]


def test_demo_step2_create_accepted_without_llm_wait(client):
    """② 一句话创建巡检目标（约束：不发消息/不采购）→ 202 立即受理。"""
    _seed()
    created, elapsed = _create(client, LOOP_A_BODY)
    # 受理不等待 LLM：宽松硬上限防 flake，1s 门槛由指标测试实测判定
    assert elapsed < 5.0, f"受理耗时 {elapsed:.2f}s，疑似同步等待执行"
    snap = _snapshot(client, created["run_id"])
    for field in ("run_status", "result_quality", "approval_status",
                  "execution_status", "last_event_seq", "allowed_actions",
                  "version", "plan_version"):
        assert field in snap, f"快照缺字段 {field}"
    assert snap["run_status"] in (
        "queued", "planning", "running", "waiting_input",
        "waiting_approval", "completed")
    constraints = (snap.get("config_snapshot") or {}).get("constraints") or {}
    if constraints:
        assert constraints.get("allow_external_send") is False
        assert constraints.get("allow_purchase") is False


def test_demo_step3_plan_confirm_execution_evidence(client):
    """③ 计划生成 → confirm → tool.* 事件与 evidence，seq 连续。"""
    manifest = _seed()
    created, _ = _create(client, LOOP_A_BODY)
    run_id = created["run_id"]

    confirm_mode = "auto"
    deadline = time.monotonic() + WAIT_TIMEOUT
    while time.monotonic() < deadline:
        snap = _snapshot(client, run_id)
        if snap.get("plan") and snap["run_status"] in (
                "queued", "planning", "waiting_input", "running"):
            r = client.post(f"/api/agent/runs/{run_id}/plan/confirm",
                            json={"expected_version": snap["version"]})
            if r.status_code == 200:
                confirm_mode = "manual"
                break
            if r.status_code != 409:
                raise AssertionError(
                    f"plan/confirm 失败 {r.status_code}: {r.text[:300]}")
            # 409 版本竞态：刷新后重试（执行线程推进了版本）
            time.sleep(POLL_INTERVAL)
            continue
        if snap["run_status"] in ("waiting_approval", "completed"):
            break  # 只读/草稿计划已被自动确认（commit 仍由审批门把关）
        time.sleep(POLL_INTERVAL)

    snap = _wait_status(client, run_id, ("waiting_approval",))
    _record_metric("demo_plan_confirm_mode", "manual 或 auto(只读计划)",
                   confirm_mode, True, note="commit 步骤审批门单独验证")

    # 快照与事件流两次读取之间可能有新事件落地（终态后审计事件亦可追加），
    # 取到稳定一致的 (快照 seq, 事件集) 后再做精确连续性断言。
    for _try in range(50):
        events = _events(client, run_id)
        seqs = _event_seqs(events)
        snap = _snapshot(client, run_id)
        if seqs and seqs[-1] == snap["last_event_seq"]:
            break
        time.sleep(POLL_INTERVAL)
    assert seqs == list(range(1, snap["last_event_seq"] + 1)), \
        f"事件 seq 不连续: {seqs[:20]}... last={snap['last_event_seq']}"
    types = [e["data"]["type"] for e in events]
    assert "plan.confirmed" in types, types
    tool_done = [e["data"] for e in events
                 if e["data"]["type"] == "tool.completed"]
    tools_used = {(e.get("payload") or {}).get("tool") for e in tool_done}
    assert "orders.anomaly_scan" in tools_used, tools_used
    assert "inventory.low_stock" in tools_used, tools_used

    r = client.get(f"/api/agent/runs/{run_id}/evidence")
    assert r.status_code == 200
    ev = r.json()
    assert ev["total"] >= 2, f"证据为空: {ev}"
    sources = {i["source"] for i in ev["items"]}
    assert "orders.anomaly_scan" in sources
    assert "inventory.low_stock" in sources

    # 审批前写动作零执行（计划确认 ≠ 批准写动作）
    tickets_before = _ticket_count()
    assert _commit_executions(run_id) == 0
    assert _ticket_count() == tickets_before

    r = client.get(f"/api/agent/runs/{run_id}/artifacts")
    arts = {a["kind"]: a for a in r.json()["items"]}
    assert "anomaly_report" in arts
    seed_ids = {o["order_id"] for o in manifest["orders"]}
    anomalies = (arts["anomaly_report"]["content"] or {}).get("anomalies") or []
    assert anomalies, "异常报告为空"
    for a in anomalies:
        assert a["order_id"] in seed_ids, f"异常引用非种子订单: {a}"
        assert a.get("evidence"), f"异常缺证据口径: {a}"


def test_demo_step4_loop_b_missing_cost_continue(client):
    """④ 闭环 B 缺成本 → 澄清卡+自动填充 → 降级结论收尾 → 补充新一轮续跑。

    新口径（不中断+证据不足清零 2026-12-17）：缺商家成本按默认
    成本·待确认自动填充继续，结论以 partial 降级呈现（假设明示），
    问题卡带推荐值与选项（auto_filled=true），用户补充后经新一轮
    turn 续跑到审批。
    """
    _seed()
    created, _ = _create(client, LOOP_B_BODY)
    run_id, task_id = created["run_id"], created["task_id"]
    snap = _wait_status(client, run_id, ("completed",))
    assert snap["result_quality"] == "partial", snap
    assert snap["result_quality"] != "verified", \
        "证据不足却标 verified（假成功）"

    # input.required 必须结构化（问题+选项+推荐值+自动填充），
    # 且指出缺成本/价格；事件落地有毫秒窗口，轮询等齐。
    missing_text = ""
    required = []
    deadline = time.monotonic() + WAIT_TIMEOUT
    while time.monotonic() < deadline:
        events = _events(client, run_id)
        required = [e["data"] for e in events
                    if e["data"]["type"] == "input.required"]
        texts = [json.dumps(
            (r.get("payload") or {}).get("missing_items") or
            (r.get("payload") or {}).get("clarifications") or [],
            ensure_ascii=False) for r in required]
        missing_text = " ".join(texts)
        if required and (("成本" in missing_text) or ("价格" in missing_text)):
            break
        time.sleep(POLL_INTERVAL)
    assert required, "缺 input.required 事件"
    assert ("成本" in missing_text) or ("价格" in missing_text), missing_text
    payload = required[0].get("payload") or {}
    assert payload.get("question"), payload
    assert payload.get("auto_filled") is True, payload
    assert payload.get("allow_other") is True, payload
    assert payload.get("recommended_value"), payload
    assert any(o.get("recommended") for o in payload.get("options") or []), \
        payload
    types = [e["data"]["type"] for e in events]
    assert "input.auto_filled" in types, types
    assert "conclusion.emitted" in types, types
    # 证据缺项步降级 degraded（非 skipped），计划更新同步
    assert "step.degraded" in types, types
    assert "plan.updated" in types, types

    # 补充成本与售价 → 新一轮 turn 续跑（同任务）
    r = client.post(f"/api/agent/tasks/{task_id}/messages", json={
        "text": "补充商家成本：宠物喂食器单件成本 42 元，目标售价 129 元"})
    assert r.status_code == 200, r.text[:300]
    run_id2 = r.json().get("run_id")
    assert run_id2 and run_id2 != run_id, "终结后补充应开启新一轮 run"
    snap2 = _wait_status(client, run_id2, ("waiting_approval", "completed"))
    assert snap2["run_status"] not in ("failed", "cancelled"), snap2
    events2 = _events(client, run_id2)
    types2 = [e["data"]["type"] for e in events2]
    assert "input.received" in types2, types2
    assert "tool.completed" in types2, types2
    r = client.get(f"/api/agent/tasks/{task_id}")
    assert r.status_code == 200
    assert r.json()["task"]["active_run_id"] == run_id2

    cost_absorbed = snap2["run_status"] in ("waiting_approval", "completed")
    _record_metric(
        "loop_b_cost_supplement_absorbed", "补充成本后推进至审批/完成",
        cost_absorbed, cost_absorbed,
        note=("新口径：首跑缺成本自动填充收尾（证据不足），补充后新一轮 "
              "run 吸收成本数值推进至审批/完成"))


def test_demo_step4b_loop_a_clarification_continue(client):
    """闭环 A 缺店铺范围 -> 推荐值「全店」自动填充 -> 直接推进到审批。

    新口径（不中断）：澄清问题卡带推荐值，立即按推荐推进，
    问题卡为可改入口（快照 pending_question），不阻塞主流程。
    """
    _seed()
    body = dict(LOOP_A_BODY)
    body["context"] = {"domain": "orders",
                       "time_range": {"kind": "last_days", "days": 7}}
    created, _ = _create(client, body)
    run_id, task_id = created["run_id"], created["task_id"]
    snap = _wait_status(client, run_id, ("waiting_approval",))
    assert snap["run_id"] == run_id
    events = _events(client, run_id)
    types = [e["data"]["type"] for e in events]
    assert types.count("input.required") >= 1
    assert "input.auto_filled" in types, types
    assert "tool.completed" in types
    required = [e["data"]["payload"] for e in events
                if e["data"]["type"] == "input.required"]
    assert required and required[0].get("auto_filled") is True, required
    assert required[0].get("recommended_value") == "全店", required
    assert any(o.get("recommended") for o in required[0].get("options") or [])
    pending = snap.get("pending_question") or {}
    assert pending.get("question"), "快照应带可改问题卡"
    assert pending.get("auto_filled") is True


def test_demo_step5_critic_reject_and_approve(client):
    """⑤ Critic 结论 + 版本化草稿；驳回一项、批准一项站内写入。"""
    # 驳回路径
    _m, _c, snap = _build_waiting_approval_run(client)
    run_id = snap["run_id"]
    events = _events(client, run_id)
    critic = [e["data"] for e in events
              if e["data"]["type"] == "critic.completed"]
    assert critic, "缺 critic.completed 事件"
    assert "citation_coverage" in (critic[-1].get("payload") or {})

    r = client.get(f"/api/agent/runs/{run_id}/artifacts")
    arts = {a["kind"]: a for a in r.json()["items"]}
    for kind in ("anomaly_report", "replenishment_suggestion",
                 "support_draft"):
        assert kind in arts, f"缺产物 {kind}"
        assert arts[kind]["version"] >= 1 and arts[kind]["content_hash"]
    drafts = (arts["support_draft"]["content"] or {}).get("drafts") or []
    assert drafts and all(d["status"].startswith("draft") for d in drafts)
    assert (arts["support_draft"]["content"] or {}).get(
        "external_send") is False

    tickets_before = _ticket_count()
    r = _decide(client, _pending_approval(snap), "reject",
                reason="验收演示：驳回本次工单创建")
    assert r.status_code == 200, r.text[:300]
    final = _wait_status(client, run_id, TERMINAL)
    assert final["run_status"] == "completed"
    assert final["result_quality"] == "partial"
    assert final["stop_reason"] == "approval_rejected"
    assert _commit_executions(run_id) == 0
    assert _ticket_count() == tickets_before, "驳回后仍产生工单"

    # 批准路径
    _m, _c, snap2 = _build_waiting_approval_run(client)
    tickets_before = _ticket_count()
    final2, decision2 = _approve_and_complete(client, snap2)
    # 四类状态一致性：业务执行成功后 run 级 execution_status 必须回写
    assert final2["execution_status"] == "succeeded", final2
    _record_metric("run_execution_status_after_commit", "succeeded",
                   final2["execution_status"], True,
                   note="P1 审批引擎 approve_and_execute 回写 run/artifact "
                        "execution_status")
    n_commit = _commit_executions(snap2["run_id"])
    assert n_commit >= 1
    assert _ticket_count() == tickets_before + n_commit

    receipts = _receipts(client, snap2["run_id"], decision2)
    assert all(x["status"] == "succeeded" for x in receipts)
    assert all(x["business_ref"]["deep_link"].startswith("/support/tickets/")
               for x in receipts)
    # 被批 artifact 同步回写 execution_status + business_ref 回执
    r = client.get(f"/api/agent/runs/{snap2['run_id']}/artifacts")
    approved_art = next(
        a for a in r.json()["items"]
        if a["artifact_id"] == _pending_approval_id(snap2))
    assert approved_art["execution_status"] == "succeeded"
    bref = approved_art.get("business_ref")
    if isinstance(bref, str):
        bref = json.loads(bref)
    assert bref and bref.get("type") == "ticket_batch"
    assert {x["ticket_id"] for x in bref["receipts"]} == \
        {x["ticket_id"] for x in receipts}


def test_demo_step6_business_receipt_deep_link(client):
    """⑥ 业务回执深链核对：工单在业务表真实存在且与订单关联。"""
    _m, _c, snap = _build_waiting_approval_run(client)
    final, decision = _approve_and_complete(client, snap)
    run_id = snap["run_id"]

    receipts = _receipts(client, run_id, decision)

    from app import db
    from app.services import orders as orders_svc
    for rc in receipts:
        tid = rc["ticket_id"]
        assert rc["business_ref"]["deep_link"] == f"/support/tickets/{tid}"
        payload_json = _db_scalar(
            "SELECT payload_json FROM tickets WHERE id=?", (tid,))
        assert payload_json, f"工单 {tid} 不在 tickets 表"
        ticket = json.loads(payload_json)
        assert ticket["source"] == "order_anomaly"
        order = orders_svc.get_order(rc["order_id"])
        assert ticket["order_id"] == order["order_no"]
        related_ids = {t["id"] for t in
                       (order.get("after_sales") or {}).get("tickets") or []}
        assert tid in related_ids, \
            f"订单详情未关联工单 {tid}: {order.get('tickets')}"


def test_demo_step7_refresh_reconnect_and_worker_recovery(client):
    """⑦ 刷新恢复（快照+重放无缺失无重复）+ worker 重启恢复幂等。"""
    _m, _c, snap = _build_waiting_approval_run(client)
    final, decision = _approve_and_complete(client, snap)
    run_id = snap["run_id"]
    last = final["last_event_seq"]
    assert last > 0

    # 刷新恢复：重新 GET 快照 + after_seq=0 全量重放。终态后仍可能有
    # 审计类事件追加（授权审计落最近运行），先等 seq 稳定再做精确断言：
    # 不变量是重放无缺失无重复且 seq 单调不回退，而非终态后永不追加。
    snap2 = _snapshot(client, run_id)
    for _try in range(50):
        time.sleep(POLL_INTERVAL)
        snap_next = _snapshot(client, run_id)
        if snap_next["last_event_seq"] == snap2["last_event_seq"]:
            snap2 = snap_next
            break
        snap2 = snap_next
    assert snap2["last_event_seq"] >= last, "终态 seq 回退"
    last = snap2["last_event_seq"]
    seqs = _event_seqs(_events(client, run_id, after_seq=0))
    assert seqs == list(range(1, last + 1)), "全量重放有缺失/重复"
    assert len(seqs) == len(set(seqs))

    mid = last // 2
    tail = _event_seqs(_events(client, run_id, after_seq=mid))
    assert tail == list(range(mid + 1, last + 1)), "断线补发有缺失/重复"
    tail_h = _event_seqs(_events(client, run_id, after_seq=0,
                                 headers={"Last-Event-ID": str(mid)}))
    assert tail_h == tail, "Last-Event-ID 续传与 after_seq 不一致"

    reset = _events(client, run_id, after_seq=last + 999)
    assert reset and reset[0]["data"]["type"] == "stream.reset", \
        "过期/超前游标未返回 stream.reset"

    # worker 重启恢复：故障注入租约过期 → recover 重派 → 同 run 继续
    from app import agent_coordinator, agent_run_store as store
    from app.agent_dto import CreateTaskRequest

    req = CreateTaskRequest(**LOOP_A_BODY)
    _task_id, run2 = store.create_task_run("admin", req)
    store.transition(run2, "planning")
    store.transition(run2, "running")
    store.acquire_lease(run2, "dead-worker", ttl_s=-5)
    report = agent_coordinator.recover_interrupted_runs()
    assert report["requeued"] >= 1, f"恢复器未重派: {report}"

    snap_r = _wait_status(client, run2, ("waiting_approval",))
    ev_r = _events(client, run2)
    types_r = [e["data"]["type"] for e in ev_r]
    assert "run.interrupted" in types_r, types_r

    tickets_before = _ticket_count()
    final_r, _decision_r = _approve_and_complete(client, snap_r)
    n_commit = _commit_executions(run2)
    assert n_commit >= 1
    assert _ticket_count() == tickets_before + n_commit

    # 已完成写动作不重复：终态重复派发两次，副作用计数不变
    store.enqueue_outbox(run2, final_r["attempt_id"])
    agent_coordinator.dispatch_pending()
    store.enqueue_outbox(run2, final_r["attempt_id"])
    agent_coordinator.dispatch_pending()
    time.sleep(0.5)
    assert _commit_executions(run2) == n_commit, "重复派发重复执行写动作"
    assert _ticket_count() == tickets_before + n_commit


def test_execution_status_writeback(client):
    """四类状态一致性：业务执行成功后 execution_status 必须回写。

    （曾实测 run=not_requested 未回写；P1 审批引擎落地后由
    approve_and_execute 回写 run/artifact 两级状态，本用例转正。）
    """
    _m, _c, snap = _build_waiting_approval_run(client)
    approval = _pending_approval(snap)
    final, _decision = _approve_and_complete(client, snap)
    assert final["execution_status"] == "succeeded"
    assert final["approval_status"] == "approved"
    r = client.get(f"/api/agent/runs/{snap['run_id']}/artifacts")
    art = next(a for a in r.json()["items"]
               if a["artifact_id"] == approval["artifact_id"])
    assert art["execution_status"] == "succeeded"


# ================================================================ §13.2 指标
def test_metric_accept_latency_p95(client):
    """任务受理延迟：20 次创建 p95（门槛 ≤1s，硬上限 3s 防 flake）。"""
    _seed()
    latencies = []
    run_ids = []
    for i in range(20):
        body = dict(LOOP_A_BODY)
        body["idempotency_key"] = f"acceptance-latency-{i}"
        created, elapsed = _create(client, body)
        latencies.append(elapsed)
        run_ids.append(created["run_id"])
    p95 = _p95(latencies)
    _record_metric("task_accept_latency_p95", "<=1.0", round(p95, 4),
                   p95 <= 1.0, unit="s",
                   note=f"20 次 POST /api/agent/tasks 实测 p95；"
                        f"min={min(latencies):.3f}s max={max(latencies):.3f}s")
    assert p95 <= 3.0, f"受理 p95 {p95:.2f}s 超硬上限（疑似同步执行）"
    for rid in run_ids:  # 清理：取消未完成运行，避免后台线程干扰后续用例
        try:
            client.post(f"/api/agent/runs/{rid}/commands",
                        json={"command": "cancel"})
        except Exception:
            pass


def test_metric_tool_event_visible_latency(client):
    """工具事件可见延迟：emit → SSE 可读 p95（门槛 ≤1s）。"""
    from app import agent_events

    _m, _c, snap = _build_waiting_approval_run(client)
    run_id = snap["run_id"]
    latencies = []
    for i in range(10):
        prev = _snapshot(client, run_id)["last_event_seq"]
        t0 = time.perf_counter()
        agent_events.emit(run_id, "budget.updated", {"probe": i})
        deadline = time.monotonic() + 10
        seen = False
        while time.monotonic() < deadline:
            evs = _events(client, run_id, after_seq=prev)
            if any(e["data"]["seq"] > prev for e in evs):
                seen = True
                break
            time.sleep(0.02)
        assert seen, f"事件 {i} emit 后 10s 内 SSE 不可见"
        latencies.append(time.perf_counter() - t0)
    p95 = _p95(latencies)
    _record_metric("tool_event_visible_latency_p95", "<=1.0", round(p95, 4),
                   p95 <= 1.0, unit="s",
                   note="agent_events.emit → GET events?once=1 可读时延，"
                        "不含模型耗时")
    assert p95 <= 3.0, f"事件可见 p95 {p95:.2f}s 超硬上限"


def test_metric_event_integrity_parallel_emit(client):
    """事件完整性：并行 emit seq 唯一连续；重连补发无缺失无重复。"""
    from app import agent_events, agent_run_store as store
    from app.agent_dto import CreateTaskRequest

    _seed()
    _task_id, run_id = store.create_task_run(
        "admin", CreateTaskRequest(**LOOP_A_BODY))
    base = _snapshot(client, run_id)["last_event_seq"]

    def _emit_many(n):
        for i in range(10):
            agent_events.emit(run_id, "budget.updated",
                              {"worker": n, "i": i})

    threads = [threading.Thread(target=_emit_many, args=(n,))
               for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)

    snap = _snapshot(client, run_id)
    assert snap["last_event_seq"] == base + 80
    seqs = _event_seqs(_events(client, run_id, after_seq=0))
    assert seqs == list(range(1, base + 81)), "并行 emit seq 不连续/重复"
    tail = _event_seqs(_events(client, run_id, after_seq=base + 40))
    assert tail == list(range(base + 41, base + 81))
    _record_metric("event_integrity_parallel_emit", "seq 唯一连续无缺失",
                   f"{len(seqs)} events contiguous", True,
                   note="8 线程 × 10 并行 emit + after_seq 重连补发")


def test_metric_write_safety(client):
    """写动作安全：未批准/已取消/版本失配三种情形业务写计数=0。"""
    from app import agent_run_store as store

    # a) 未批准：停在 waiting_approval，写计数为 0
    _m, _c, snap = _build_waiting_approval_run(client)
    run_a = snap["run_id"]
    time.sleep(0.5)
    assert _commit_executions(run_a) == 0
    tickets_a = _ticket_count()

    # b) 已取消：取消后批准尝试不得产生业务写
    r = client.post(f"/api/agent/runs/{run_a}/commands",
                    json={"command": "cancel"})
    assert r.status_code == 200, r.text[:300]
    final_a = _wait_status(client, run_a, ("cancelled",))
    approval_a = _pending_approval(snap)
    r = _decide(client, approval_a, "approve")
    assert r.status_code in (200, 409, 412), r.text[:300]
    time.sleep(0.5)
    assert _snapshot(client, run_a)["run_status"] == "cancelled"
    assert _commit_executions(run_a) == 0, "取消后仍执行写动作"
    assert _ticket_count() == tickets_a

    # c) 版本失配：错误 hash → 409；产物漂移 → 409；资源变化 → 412；
    #    审批过期 → 410；全程写计数 0
    _m, _c, snap_c = _build_waiting_approval_run(client)
    run_c = snap_c["run_id"]
    approval_c = _pending_approval(snap_c)
    r = _decide(client, approval_c, "approve",
                expected_artifact_hash="0" * 64)
    assert r.status_code == 409, f"hash 失配未 409: {r.status_code}"
    store.revise_artifact(approval_c["artifact_id"],
                          {"tampered": "审批后内容被改（故障注入）"})
    r = _decide(client, approval_c, "approve")
    assert r.status_code == 409, \
        f"产物漂移未 409: {r.status_code} {r.text[:200]}"
    assert "重新确认" in r.text
    assert _commit_executions(run_c) == 0
    assert _ticket_count() == tickets_a
    # 驳回不产生执行：不带期望版本/hash（引擎对 reject 跳过漂移校验，
    # 但显式期望值仍会被校验，故此处不传）
    r = _decide(client, approval_c, "reject", reason="版本失配后驳回收尾",
                expected_artifact_version=None, expected_artifact_hash=None)
    assert r.status_code == 200, r.text[:300]
    _wait_status(client, run_c, TERMINAL)
    assert _commit_executions(run_c) == 0

    # c2) 资源版本变化 → 412：经引擎公开注册点注入解析器模拟
    #     「审批后业务资源已变化」（生产接线当前未注册 orders 解析器，
    #     该缺口在指标中如实记录）
    from app import agent_approvals
    _m, _c, snap_d = _build_waiting_approval_run(client)
    run_d = snap_d["run_id"]
    approval_d = _pending_approval(snap_d)
    resolver_wired = bool(agent_approvals.RESOURCE_VERSION_RESOLVERS)
    agent_approvals.register_resource_version_resolver(
        "", lambda ref: "resource-changed-after-approval")
    try:
        r = _decide(client, approval_d, "approve")
        assert r.status_code == 412, \
            f"资源变化未 412: {r.status_code} {r.text[:200]}"
    finally:
        agent_approvals.RESOURCE_VERSION_RESOLVERS.pop("", None)
    assert _commit_executions(run_d) == 0
    assert _ticket_count() == tickets_a

    # c3) 审批过期 → 410 并置 expired，写计数 0
    store.update_approval(
        approval_d["approval_id"],
        expires_at="2020-01-01T00:00:00+00:00")
    r = _decide(client, approval_d, "approve")
    assert r.status_code == 410, f"过期未 410: {r.status_code} {r.text[:200]}"
    assert store.get_approval(approval_d["approval_id"])["status"] == "expired"
    assert _commit_executions(run_d) == 0
    assert _ticket_count() == tickets_a
    client.post(f"/api/agent/runs/{run_d}/commands",
                json={"command": "cancel"})

    _record_metric("write_safety_violations", "==0", 0, True, unit="count",
                   note="未批准/已取消/版本失配(409 漂移+412 资源+410 过期)"
                        "各情形写执行均为 0")
    _record_metric("resource_version_resolver_wired",
                   "orders 资源版本解析器已注册（412 生产可达）",
                   resolver_wired, resolver_wired,
                   note="引擎支持 412 但 app 接线未注册解析器时该校验被跳过；"
                        "本测试经公开注册点注入验证引擎行为")


def test_metric_recovery_idempotency(client):
    """恢复幂等：重复派发同一 outbox 两次，业务副作用只发生一次。"""
    from app import agent_coordinator, agent_run_store as store

    _m, _c, snap = _build_waiting_approval_run(client)
    run_id = snap["run_id"]
    tickets_before = _ticket_count()
    final, decision = _approve_and_complete(client, snap)
    n_commit = _commit_executions(run_id)
    assert n_commit >= 1
    assert _ticket_count() == tickets_before + n_commit

    for _ in range(2):
        store.enqueue_outbox(run_id, final["attempt_id"])
        agent_coordinator.dispatch_pending()
    time.sleep(0.5)
    assert _commit_executions(run_id) == n_commit
    assert _ticket_count() == tickets_before + n_commit

    # 工具幂等原子占位：同一 idem_key 两次 claim 只创建一次
    key = f"acceptance-claim-probe-{run_id}"
    _row1, created1 = store.claim_tool_execution(
        key, run_id, "probe", "probe.tool", "hash")
    _row2, created2 = store.claim_tool_execution(
        key, run_id, "probe", "probe.tool", "hash")
    assert created1 is True and created2 is False

    _record_metric("recovery_idempotency_side_effects", "重复派发副作用=1 次",
                   n_commit, True, unit="count",
                   note="outbox 重复派发 2 次后 tool_executions/tickets 计数不变；"
                        "claim_tool_execution 同键二次 created=False")


def test_metric_traceability(client):
    """可追溯性：关键断言 100% 关联 evidence；回执关联业务记录。"""
    manifest, _c, snap = _build_waiting_approval_run(client)
    run_id = snap["run_id"]
    final, decision = _approve_and_complete(client, snap)

    r = client.get(f"/api/agent/runs/{run_id}/evidence",
                   params={"limit": 500})
    evidence_ids = {i["evidence_id"] for i in r.json()["items"]}
    assert evidence_ids

    r = client.get(f"/api/agent/runs/{run_id}/artifacts")
    artifacts = r.json()["items"]
    key_kinds = ("anomaly_report", "replenishment_suggestion",
                 "support_draft")
    linked = 0
    checked = 0
    for art in artifacts:
        if art["kind"] in key_kinds:
            checked += 1
            ev_ids = art.get("evidence_ids") or []
            assert ev_ids, f"产物 {art['kind']} 无 evidence 关联"
            assert set(ev_ids) <= evidence_ids, \
                f"产物 {art['kind']} 引用不存在的证据: {ev_ids}"
            linked += 1
    assert checked == len(key_kinds)

    by_kind = {a["kind"]: a for a in artifacts}
    seed_ids = {o["order_id"] for o in manifest["orders"]}
    anomalies = (by_kind["anomaly_report"]["content"] or {}).get(
        "anomalies") or []
    anomaly_order_ids = set()
    for a in anomalies:
        assert a["order_id"] in seed_ids
        assert a.get("evidence") and a.get("basis"), f"异常断言缺依据: {a}"
        anomaly_order_ids.add(a["order_id"])
    drafts = (by_kind["support_draft"]["content"] or {}).get("drafts") or []
    for d in drafts:
        assert d["order_id"] in anomaly_order_ids, \
            f"客服草稿引用无异常依据的订单: {d}"

    receipts = _receipts(client, run_id, decision)
    for rc in receipts:
        assert _db_scalar("SELECT COUNT(*) FROM tickets WHERE id=?",
                          (rc["ticket_id"],)) == 1

    events = _events(client, run_id)
    critic = [e["data"] for e in events
              if e["data"]["type"] == "critic.completed"]
    assert critic
    coverage = (critic[-1].get("payload") or {}).get("citation_coverage")
    if not (critic[-1].get("payload") or {}).get("passed"):
        assert final["result_quality"] != "verified", \
            "Critic 未通过却标 verified"

    _record_metric("traceability_key_assertions_linked", "100%",
                   f"{linked}/{checked} artifacts + "
                   f"{len(anomalies)} anomalies + {len(receipts)} receipts",
                   linked == checked,
                   note=f"critic citation_coverage={coverage}")
