"""统一运行事件（Agent-first P0，方案 §9.3/§9.4）。

agent_run_events 是产品运行日志真源：(run_id, seq) 唯一，seq 在数据库
事务内串行分配（PG 对 runs 行 SELECT ... FOR UPDATE；SQLite 用
BEGIN IMMEDIATE 语义），事件插入与 runs.last_event_seq 更新同事务提交。
payload 落库前脱敏：敏感键剔除、长字符串截断 2000 字符。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from . import db
from .config import is_postgres

_SENSITIVE_SUBSTRINGS = (
    "token", "secret", "password", "passwd", "authorization",
    "api_key", "apikey", "credential", "private_key", "access_key",
)
_MAX_STR = 2000

# ---------------------------------------------------------------- 真实链路事件契约
# Codex 式真实回答链路：计划→工具→反思→补查→Critic→结论全程可见。
# 工具终态沿用既有 tool.completed/tool.failed（即 tool.finished 契约：
# 带 duration_ms 与 evidence_summary）；新增类型如下。前端按本表渲染
# 反思/Critic 轮次行；payload 字段为最小保证集（可多不可少）。
REAL_CHAIN_EVENT_TYPES = {
    "plan.round",          # 循环逐轮规划决策（理由摘要+拟调工具）
    "reflection.round",    # 反思轮次（证据账本裁决与下一步决定）
    "requery.started",     # 补查（关联触发它的证据缺口）
    "critic.challenge",    # Critic 单条质疑
    "critic.revision",     # Critic 修正动作（拦截/降级/剥离无据断言）
    "conclusion.emitted",  # 结论发出（带证据引用；被拦截时带 missing）
}

# 事件字段契约（前端跟进线据此渲染；测试以此断言字段完备性）
# item_id 为丝滑度改造的条目关联键：工具事件 item_id=tool_call_id，
# 计划事件 item_id=f"plan_{run_id}"，结论事件 item_id=f"conclusion_{run_id}"
# （emit_in_txn 统一补齐，见 enrich_item_id）。
EVENT_CONTRACT = {
    "plan.created": ["rationale", "execution_mode", "execution_mode_reason",
                     "item_id"],
    # 计划聚合更新（thinking-chain）：每次计划/步骤状态变更下发完整
    # 步骤状态表，前端计划卡只消费这一条通道原地更新。status 取
    # pending/running/completed/degraded/skipped/blocked/failed，
    # degraded 为证据缺项降级执行（degraded-step-execution）。
    "plan.updated": ["plan_version", "steps", "item_id"],
    # 计划修订（底座 set_plan 发射）：字段保证集含人话修订原因
    "plan.revised": ["plan_version", "added_steps", "rerun_steps",
                     "reason", "human_summary", "item_id"],
    # 流式推理摘要：delta 增量上屏，completed 落权威全文（拼接一致）
    "reasoning.delta": ["item_id", "round", "text_delta"],
    "reasoning.completed": ["item_id", "round", "text"],
    # 中途推理结构化引用：based_on_evidence_ids + tool_result_refs
    # （tool_call_id→evidence_ids），由 emit 层补齐/校验（见
    # enrich_reasoning_refs），前端推理行内渲染证据角标。
    "plan.round": ["round", "rationale", "execution_mode", "finish",
                   "tool_calls", "based_on_evidence_ids",
                   "tool_result_refs"],
    "tool.started": ["tool", "tool_call_id", "item_id", "args_summary",
                     "args_keys"],
    "tool.completed": ["tool", "tool_call_id", "item_id", "status",
                       "duration_ms", "evidence_summary", "human_summary",
                       "detail"],
    "tool.failed": ["tool", "tool_call_id", "item_id", "status",
                    "duration_ms", "evidence_summary", "human_summary",
                    "detail"],
    "evidence.added": ["evidence_id", "source"],
    "reflection.round": ["round", "phase", "present_kinds", "missing_kinds",
                         "sufficient", "note", "decision",
                         "independent_source_count",
                         "based_on_evidence_ids", "tool_result_refs"],
    "requery.started": ["tool", "gap", "origin"],
    "critic.challenge": ["issue_type", "severity", "detail"],
    "critic.revision": ["action", "detail"],
    "critic.completed": ["passed", "reasons", "independent_source_count",
                         "missing"],
    # 证据门禁降级（evidence-gate）：status 只取 concluded /
    # awaiting_approval（blocked 仅约束/安全拦截）；quality 两档
    # verified/partial；claims 每条 {text, evidence_ids, level,
    # level_basis}；confidence {level, basis}；receipt 四段回执
    # {conclusion:{claims,gaps,risks}, confidence, gaps, touchpoints}。
    "conclusion.emitted": ["status", "verdict", "execution_mode",
                           "evidence_ids", "missing", "item_id",
                           "quality", "confidence", "claims", "receipt"],
    # 完成回执：run.completed 载荷含四段 receipt 与 result_quality
    "run.completed": ["receipt", "result_quality"],
}

# 丝滑度事件契约（S2/S3/S5/S6/S12）：规划里程碑/骨架预览/步骤增量、
# 结论分节、工具进度与重试。payload 字段为最小保证集（可多不可少）。
SMOOTHNESS_EVENT_CONTRACT = {
    # 规划真实里程碑：phase ∈ context_ready/model_calling/
    # response_received/validating/repairing/plan_ready；stage_summary
    # 为确定性状态内容摘要（已读证据数/当前阶段动作，不编造推理）
    "plan.phase": ["item_id", "phase", "label", "elapsed_s",
                   "stage_summary"],
    # 确定性骨架预览（规则模板草稿，plan.created 权威覆盖）
    "plan.preview": ["item_id", "steps", "draft", "note"],
    # 正式计划步骤增量（index 为 1 起序号，step={step_id,title,agent_role}）
    "plan.step_added": ["item_id", "index", "total", "step"],
    # 结论分节（证据门禁降级）：永远逐节发 claims（带等级），其后
    # gap 节与 risk 节。section_kind ∈ claim|gap|risk；claim 节
    # claim={text,evidence_ids,level,level_basis}；gap 节
    # items=[{item,cause,attempted_routes,entry}]；risk 节
    # items=[{text,severity,claim_index?}]。claim_text/evidence_ids
    # 为兼容字段（claim 节与 claim 同步，gap/risk 节为摘要文案）。
    "conclusion.delta": ["item_id", "section_index", "claim_text",
                         "evidence_ids", "section_kind", "claim",
                         "items"],
    # 长工具周期进度（ticker 发出带 elapsed_s/progress_label；
    # 浏览器截帧进度带 frames，契约只保证三字段）
    "tool.progress": ["tool", "tool_call_id", "item_id", "phase"],
    # 网关退避重试可见（attempt 为即将执行的尝试序号）
    "tool.retry": ["tool", "tool_call_id", "item_id", "attempt",
                   "reason", "backoff_ms"],
}

# 等待/看门狗事件契约（Supervisor 链路，非 loop 链路）：等待状态必须
# 可见——澄清问题事件带问题文本+选项+超时默认假设，前端据此渲染
# 问题卡（question 为主渲染字段，clarifications 为兼容字段）。
WAITING_EVENT_CONTRACT = {
    # 澄清不阻塞：input.required 带推荐值与自动填充说明，问题卡为
    # 可改入口；options 每项 {value,label,recommended}，allow_other=true。
    "input.required": ["question", "questions", "options", "allow_other",
                       "recommended_value", "auto_filled", "auto_fill",
                       "clarifications", "default_assumption", "timeout_s",
                       "deadline_at", "timeout_action", "touchpoint"],
    "input.auto_filled": ["field", "value", "reason", "touchpoint"],
    # 证据不足处置：诊断 → 自动修复 → 行动卡（拒绝是最后手段）
    "evidence.gap_diagnosed": ["gaps", "missing_items", "repair_plan",
                               "max_repair_rounds", "touchpoint"],
    "evidence.repair_attempted": ["gap_kind", "action", "attempt",
                                  "max_attempts"],
    "evidence.repaired": ["gap_kind", "action", "attempt"],
    "evidence.action_required": ["missing", "why", "entry_path",
                                 "entry_label", "quick_fill_fields",
                                 "options", "touchpoint",
                                 "repair_attempts"],
    "approval.required": ["approval_id", "touchpoint"],
    "clarification.timeout": ["assumed", "assumption", "timeout_action",
                              "question"],
    "approval.timeout": ["assumed", "assumption", "approval_id"],
    "step.blocked": ["step_id", "reason"],
    "step.skipped": ["step_id", "reason"],
    # 步骤降级执行：证据缺项步记 degraded 并产出降级产物，
    # skipped 仅保留给约束/决策禁止步
    "step.degraded": ["step_id", "reason"],
    "watchdog.triggered": ["diagnosis", "action", "stall_s"],
    "watchdog.recovered": ["diagnosis", "action"],
    # 替代路线引擎：失败/证据不足时自动绕行，切换全程可见；
    # 全部路线穷尽才 route.exhausted + evidence.action_required 收尾。
    "route.planned": ["routes", "route_count", "human_summary"],
    "route.switched": ["from_route", "to_route", "reason", "human_summary"],
    "route.attempted": ["route_id", "route_kind", "attempt", "outcome",
                        "human_summary"],
    "route.exhausted": ["attempts_total", "routes_tried", "human_summary"],
}

# 替代路线事件类型（前端按此渲染路线切换行；payload 含 from/to/
# reason/human_summary，route.attempted 带 outcome 与证据引用）
ROUTE_EVENT_TYPES = {
    "route.planned", "route.switched", "route.attempted", "route.exhausted",
}

EVENT_CONTRACT_ALL = {**EVENT_CONTRACT, **WAITING_EVENT_CONTRACT,
                      **SMOOTHNESS_EVENT_CONTRACT}


def enrich_item_id(type, payload, run_id):
    """item_id 统一补齐（条目原地演进关联键）：

    工具类事件（带 tool_call_id）item_id 复用 tool_call_id 并显式
    带字段；plan.* 条目 item_id=f"plan_{run_id}"；conclusion.*
    item_id=f"conclusion_{run_id}"。已有 item_id 不覆盖。
    """
    p = dict(payload or {})
    if p.get("item_id"):
        return p
    if p.get("tool_call_id"):
        p["item_id"] = p["tool_call_id"]
    elif str(type or "").startswith("plan."):
        p["item_id"] = f"plan_{run_id}"
    elif str(type or "").startswith("conclusion."):
        p["item_id"] = f"conclusion_{run_id}"
    return p


# ---------------------------------------------------- 中途推理结构化引用
# plan.round / reflection.round 必须携带 based_on_evidence_ids 与
# tool_result_refs（tool_call_id→evidence_ids），使中途每一步「为什么
# 这么走」可追溯到证据。调用方（supervisor 反思）能给出更精确的
# 引用时直接带字段；emit 层对缺失字段按本 run 已落账事件确定性补齐
# （evidence.added + tool.completed 的 evidence_summary），保证两条
# 执行线（supervisor / loop_engine）同一契约。rationale 中的证据
# 引用（[ev_xxx] 形式）逐个校验存在性：不存在的引用剥离并记录
# citation_validation，不呈现虚假引用。

_REASONING_REF_TYPES = {"plan.round", "reflection.round"}


def _scan_reasoning_refs(c, run_id):
    """从本 run 已落账事件扫描证据引用账本（有界：最近 300 条）。

    返回 (based_on_evidence_ids, tool_result_refs, known_ids)：
    based_on 取全部非演示 evidence.added 的 evidence_id（保序去重，
    上限 50）；tool_result_refs 由 tool.completed 的
    evidence_summary.items[].id 按 tool_call_id 分组。
    """
    based_on: list = []
    seen: set = set()
    refs: dict = {}
    try:
        rows = c.execute(
            "SELECT type, payload_json FROM agent_run_events"
            " WHERE run_id=? AND type IN ('evidence.added',"
            " 'tool.completed') ORDER BY seq DESC LIMIT 300",
            (run_id,)).fetchall()
    except Exception:
        return based_on, refs, seen
    for r in reversed(rows):
        try:
            p = _loads(r["payload_json"], {}) or {}
        except Exception:
            continue
        if r["type"] == "evidence.added":
            eid = p.get("evidence_id")
            if eid and not p.get("is_demo") and eid not in seen:
                seen.add(eid)
                based_on.append(eid)
        else:
            tcid = p.get("tool_call_id")
            items = ((p.get("evidence_summary") or {}).get("items")
                     or [])
            ids = [i.get("id") for i in items
                   if isinstance(i, dict) and i.get("id")
                   and not i.get("is_demo")]
            if tcid and ids:
                refs.setdefault(str(tcid), [])
                for i in ids:
                    if i not in refs[str(tcid)]:
                        refs[str(tcid)].append(i)
                    if i not in seen:
                        seen.add(i)
                        based_on.append(i)
    return based_on[-50:], refs, seen


def validate_rationale_citations(text, known_ids):
    """校验 rationale/note 中的 [evidence_id] 引用存在性。

    返回 (clean_text, validation)：不存在的引用替换为
    「[引用已校验移除]」并在 validation.invalid 中记录；无引用时
    validation 为 None（不产生噪音字段）。
    """
    import re as _re
    text = str(text or "")
    cited = _re.findall(r"\[(ev[_\-][A-Za-z0-9_\-]+)\]", text)
    if not cited:
        return text, None
    known = set(known_ids or [])
    invalid = [c for c in dict.fromkeys(cited) if c not in known]
    clean = text
    for bad in invalid:
        clean = clean.replace(f"[{bad}]", "[引用已校验移除]")
    return clean, {"cited": list(dict.fromkeys(cited)),
                   "invalid": invalid,
                   "action": ("strip_invalid_citations" if invalid
                              else "all_valid")}


def enrich_reasoning_refs(c, run_id, type, payload):
    """plan.round/reflection.round 引用字段补齐与校验（emit 层统一）。"""
    p = dict(payload or {})
    if type not in _REASONING_REF_TYPES:
        return p
    based_on, refs, known = _scan_reasoning_refs(c, run_id)
    if not p.get("based_on_evidence_ids"):
        p["based_on_evidence_ids"] = based_on
    else:
        known |= set(p["based_on_evidence_ids"])
    if not p.get("tool_result_refs"):
        p["tool_result_refs"] = refs
    for field in ("rationale", "note"):
        if p.get(field):
            clean, validation = validate_rationale_citations(
                p[field], known)
            if validation is not None:
                p[field] = clean
                p["citation_validation"] = validation
            break
    return p


def summarize_args(args, max_chars=240):
    """工具参数摘要：键=值截断串（脱敏后），供 tool.started 展示。

    只展示执行摘要，不含思维链；敏感键经 redact 剔除，长值截断。
    """
    clean = redact(args or {})
    if not isinstance(clean, dict) or not clean:
        return "（无参数）"
    parts = []
    for k in sorted(clean):
        v = clean[k]
        text = v if isinstance(v, str) else _dumps(v)
        parts.append(f"{k}={str(text)[:60]}")
    out = "，".join(parts)
    return out[:max_chars]


def human_tool_summary(tool, ok, value=None, error=None) -> str:
    """工具完成人话摘要：一句商家能懂的话（原始参数串进 detail）。

    只陈述工具实际产出（计数/状态/数据时间），不编造数字；失败时
    给出可行动的简述。前端 tool 卡片主文案读此字段（human_summary）。
    """
    tool = str(tool or "工具")
    v = value if isinstance(value, dict) else {}
    if not ok:
        reason = str(error or "执行失败").strip()
        return f"{tool} 未能完成：{reason[:80]}"
    if tool == "selection.analyze":
        n = len(v.get("candidates") or [])
        ds = v.get("data_status") or ""
        when = v.get("data_time") or v.get("data_as_of") or ""
        when_txt = f"，数据时间 {str(when)[:10]}" if when else ""
        if ds in ("real", "real_partial") and n:
            return f"已获取 {n} 个候选的真实价格数据{when_txt}"
        return (f"选品研究完成：候选 {n} 个，数据状态 {ds or '未知'}"
                f"{when_txt}（未取得真实价格样本时结论会明示缺口）")
    if tool == "selection.calc_profit":
        profit = v.get("unit_profit")
        margin = v.get("margin_rate")
        if profit is not None:
            margin_txt = (f"，毛利率 {float(margin) * 100:.1f}%"
                          if isinstance(margin, (int, float)) else "")
            return f"已完成利润测算：单件利润 {profit} 元{margin_txt}"
        return "已完成利润测算"
    if tool == "orders.anomaly_scan":
        total = v.get("total_orders_scanned") or 0
        n = len(v.get("anomalies") or [])
        return f"已扫描 {total} 条订单，发现异常 {n} 条"
    if tool == "inventory.low_stock":
        n = len(v.get("items") or [])
        return f"已检查库存：低库存 {n} 个 SKU"
    if tool == "inventory.overview":
        return (f"库存总览：共 {v.get('total_skus') or 0} 个 SKU，"
                f"低库存 {v.get('low_stock_count') or 0} 个")
    if tool == "orders.create_anomaly_ticket":
        return "已创建站内异常工单"
    if tool == "support.create_ticket":
        return "已创建站内客服工单草稿"
    if tool == "listing.deliver_draft":
        return "上架物料草稿已交付确认（未自动上架）"
    if tool == "station.write_draft":
        return "站内草稿已写入"
    if tool.startswith("browser."):
        frames = v.get("frames") or []
        return f"已完成页面观察取证（{len(frames)} 帧截图）" if frames \
            else "已完成页面观察取证"
    count = None
    for k in ("items", "candidates", "products", "hotspots", "anomalies"):
        if isinstance(v.get(k), list):
            count = len(v[k])
            break
    if count is not None:
        return f"已完成 {tool}，获得 {count} 条结果"
    if isinstance(value, (list, tuple)):
        return f"已完成 {tool}，获得 {len(value)} 条结果"
    return f"已完成 {tool}"


def summarize_evidence(items, cap=8):
    """证据摘要：条数 + 前 cap 条 {id,kind,source,title}（截断）。"""
    items = list(items or [])
    return {
        "count": len(items),
        "items": [{"id": e.get("id"), "kind": e.get("kind"),
                   "source": e.get("source"),
                   "title": str(e.get("title") or e.get("summary") or "")[:60],
                   "is_demo": bool(e.get("is_demo"))}
                  for e in items[:cap]],
        "sources": sorted({str(e.get("source")) for e in items
                           if e.get("source")}),
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _is_sensitive_key(key) -> bool:
    k = str(key).lower()
    if k == "key" or k.endswith("_key"):
        return True
    return any(s in k for s in _SENSITIVE_SUBSTRINGS)


def redact(payload):
    """递归脱敏：剔除敏感键，长字符串截断 2000 字符。返回新对象。"""
    if isinstance(payload, dict):
        out = {}
        for k, v in payload.items():
            if _is_sensitive_key(k):
                continue
            out[k] = redact(v)
        return out
    if isinstance(payload, (list, tuple)):
        return [redact(v) for v in payload]
    if isinstance(payload, str):
        return payload[:_MAX_STR]
    return payload


def _begin_immediate(c):
    """SQLite 下开启 BEGIN IMMEDIATE 事务（写锁前置，串行化 seq 分配）。"""
    if is_postgres():
        return
    try:
        c.execute("BEGIN IMMEDIATE")
    except Exception:
        # 已在事务内（调用方已开启）：busy_timeout 兜底串行化
        pass


# 事务内待发布事件登记：emit_in_txn 只落库不发布（事务可能回滚），
# 事件先登记到连接的 pending 列表；调用方 commit 后调
# publish_pending(conn) 发布到事件总线，rollback 后调
# discard_pending(conn) 丢弃。未发布的事件由 SSE 的 DB 对账兜底
# （list_events 补拉），不丢不重（seq 去重）。
# 值保留 conn 强引用防 id 复用误发已回滚事件；publish/discard 后释放。
_pending: dict = {}  # id(conn) -> (conn, [event, ...])


def publish_pending(conn) -> None:
    """commit 后发布该连接事务内登记的全部事件到总线（保序）。"""
    entry = _pending.pop(id(conn), None)
    if not entry:
        return
    from . import agent_event_bus
    for ev in entry[1]:
        agent_event_bus.publish(ev)


def discard_pending(conn) -> None:
    """rollback 后丢弃该连接未提交的待发布事件。"""
    _pending.pop(id(conn), None)


def emit_in_txn(c, run_id, type, payload=None, *, step_id=None,
                agent_role=None, attempt_id=""):
    """在调用方已开启的事务内分配 seq 并插入事件（不 commit）。

    调用方须已持有 runs 行锁（PG: SELECT ... FOR UPDATE；SQLite:
    BEGIN IMMEDIATE）。供 agent_run_store.transition 等同事务复用。
    事件登记 pending，commit 后由调用方 publish_pending 发布。
    """
    event = {
        "schema_version": 1,
        "event_id": f"evt_{uuid.uuid4().hex}",
        "seq": 0,
        "task_id": "",
        "run_id": run_id,
        "attempt_id": attempt_id or "",
        "step_id": step_id,
        "agent_role": agent_role,
        "type": type,
        "occurred_at": _now(),
        "payload": redact(enrich_item_id(
            type, enrich_reasoning_refs(c, run_id, type, payload),
            run_id)),
    }
    if is_postgres():
        # seq 分配 + 事件插入合并为单条 CTE 语句：UPDATE 行锁串行化
        # 分配（不依赖先行 SELECT 锁的可见性），语句原子、插入失败
        # 时递增一并回滚不产生空洞。原 UPDATE+INSERT 两语句使持锁
        # 窗口跨一次往返，并行 emit（路线探针/心跳/工具线程）在
        # 负载下排队放大；单语句后持锁只剩语句本身。
        row = c.execute(
            "WITH u AS (UPDATE runs"
            " SET last_event_seq=COALESCE(last_event_seq,0)+1"
            " WHERE run_id=? RETURNING last_event_seq, task_id,"
            " attempt_id),"
            " ins AS (INSERT INTO agent_run_events(id, run_id, seq,"
            " schema_version, type, step_id, agent_role, attempt_id,"
            " payload_json, occurred_at)"
            " SELECT ?, ?, u.last_event_seq, 1, ?, ?, ?,"
            " COALESCE(NULLIF(?,''), u.attempt_id, ''), ?, ? FROM u"
            " RETURNING seq, attempt_id)"
            " SELECT ins.seq, u.task_id, ins.attempt_id FROM ins, u",
            (run_id, event["event_id"], run_id, type, step_id,
             agent_role, attempt_id or "",
             _dumps(event["payload"]), event["occurred_at"])).fetchone()
        if row is None:
            raise KeyError(f"run 不存在: {run_id}")
        event["seq"] = int(row[0])
        event["task_id"] = row[1] or ""
        event["attempt_id"] = row[2] or ""
    else:
        row = c.execute(
            "SELECT last_event_seq, task_id, attempt_id FROM runs"
            " WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"run 不存在: {run_id}")
        seq = int(row[0] or 0) + 1
        event["seq"] = seq
        event["task_id"] = row[1] or ""
        event["attempt_id"] = attempt_id or (row[2] or "")
        c.execute("UPDATE runs SET last_event_seq=? WHERE run_id=?",
                  (seq, run_id))
        c.execute(
            "INSERT INTO agent_run_events(id, run_id, seq, schema_version,"
            " type, step_id, agent_role, attempt_id, payload_json,"
            " occurred_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (event["event_id"], run_id, seq, 1, type, step_id, agent_role,
             event["attempt_id"], _dumps(event["payload"]),
             event["occurred_at"]))
    _pending.setdefault(id(c), (c, []))[1].append(event)
    return event


def emit(run_id, type, payload=None, *, step_id=None, agent_role=None,
         attempt_id="", conn=None):
    """写入一条运行事件并返回事件 dict（RunEvent 形状）。

    conn 给定时在该连接事务内写入且不 commit（调用方负责提交，
    并在 commit 后调 publish_pending(conn) 发布到事件总线；未发布
    时 SSE 对账兜底）；否则自开事务：PG 锁 runs 行、SQLite
    BEGIN IMMEDIATE，串行分配 seq，commit 后即时 publish。
    """
    from . import agent_run_store as store
    store.ensure_schema()
    if conn is not None:
        return emit_in_txn(conn, run_id, type, payload, step_id=step_id,
                           agent_role=agent_role, attempt_id=attempt_id)
    last_exc = None
    import time as _time
    for _attempt in range(10):
        c = db.conn()
        try:
            _begin_immediate(c)
            # PG 不再先 SELECT FOR UPDATE：emit_in_txn 的
            # UPDATE...RETURNING 本身即行锁串行化 seq 分配，
            # 先行 SELECT 只是多一次往返且拉长持锁窗口（并行
            # emit 排队放大）；SQLite 仍靠 BEGIN IMMEDIATE。
            event = emit_in_txn(c, run_id, type, payload, step_id=step_id,
                                agent_role=agent_role, attempt_id=attempt_id)
            c.commit()
            publish_pending(c)
            return event
        except Exception as e:  # 唯一键冲突等：回滚后退避重试分配
            last_exc = e
            try:
                c.rollback()
            except Exception:
                pass
            discard_pending(c)
            if isinstance(e, KeyError):
                raise
            _time.sleep(min(0.5, 0.02 * (2 ** _attempt)))
        finally:
            c.close()
    # 重试耗尽不得让 run 静默死亡（完整性加固）：先尝试落一条
    # run.degraded 明示事件写失败；仍写不进则直接置 run failed
    # 并写 error 字段（绕过事件通道的最后手段），再抛错让执行线
    # 收尾。看门狗对终态不再干预，运行有界终止且原因可见。
    _degraded_ok = False
    try:
        c = db.conn()
        try:
            _begin_immediate(c)
            emit_in_txn(c, run_id, "run.degraded",
                        {"phase": "event_write",
                         "failed_event_type": type,
                         "error": f"{last_exc.__class__.__name__}: {last_exc}"[:300],
                         "note": "事件写入重试耗尽，运行将有界收尾"},
                        step_id=step_id, agent_role=agent_role,
                        attempt_id=attempt_id)
            c.commit()
            publish_pending(c)
            _degraded_ok = True
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            discard_pending(c)
        finally:
            c.close()
    except Exception:
        pass
    if not _degraded_ok:
        _mark_run_failed_direct(
            run_id, f"event_write_failed: {last_exc.__class__.__name__}: "
                    f"{str(last_exc)[:200]}")
    raise RuntimeError(f"事件写入失败（重试耗尽）: {last_exc}")


def _mark_run_failed_direct(run_id, reason) -> None:
    """事件通道不可用时的最后收尾：直写 runs 置 failed + error。

    只动非终态运行；error 列不存在时降级为只写 stop_reason。
    """
    try:
        c = db.conn()
        try:
            try:
                c.execute(
                    "UPDATE runs SET run_status='failed', status='failed',"
                    " stop_reason=?, error=?,"
                    " version=COALESCE(version,1)+1, updated_at=?"
                    " WHERE run_id=?"
                    " AND run_status NOT IN ('completed','failed','cancelled')",
                    (str(reason)[:200], str(reason)[:500], _now(), run_id))
            except Exception:
                try:
                    c.rollback()
                except Exception:
                    pass
                c.execute(
                    "UPDATE runs SET run_status='failed', status='failed',"
                    " stop_reason=?, version=COALESCE(version,1)+1,"
                    " updated_at=? WHERE run_id=?"
                    " AND run_status NOT IN ('completed','failed','cancelled')",
                    (str(reason)[:200], _now(), run_id))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def _event_row(r):
    payload = _loads(r["payload_json"], {})
    # task_id 不在事件表内：由 list_events 关联 runs 补齐；单行构造时留空
    return {
        "schema_version": int(r["schema_version"] or 1),
        "event_id": r["id"],
        "seq": int(r["seq"]),
        "task_id": r["task_id"] if "task_id" in r.keys() else "",
        "run_id": r["run_id"],
        "attempt_id": r["attempt_id"] or "",
        "step_id": r["step_id"],
        "agent_role": r["agent_role"],
        "type": r["type"],
        "occurred_at": r["occurred_at"],
        "payload": payload if isinstance(payload, dict) else {"value": payload},
    }


def latest_conclusion_receipt(run_id) -> dict:
    """快照通道的结论/回执：取最新 conclusion.emitted 与四段 receipt。

    历史运行打开时前端回放窗口可能覆盖不到终态事件，快照须自带
    conclusion/receipt 才能独立呈现回执（不再只靠事件回放重建）。
    receipt 优先取 seq 最新者（run.completed 的完成回执与
    conclusion.emitted 同构，取新）。
    """
    from . import agent_run_store as store
    store.ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT type, payload_json FROM agent_run_events"
            " WHERE run_id=? AND type IN ('conclusion.emitted',"
            " 'run.completed') ORDER BY seq DESC LIMIT 5",
            (run_id,)).fetchall()
    finally:
        c.close()
    conclusion = None
    receipt = None
    for r in rows:
        payload = _loads(r["payload_json"], {})
        if not isinstance(payload, dict):
            continue
        if receipt is None and isinstance(payload.get("receipt"), dict):
            receipt = payload["receipt"]
        if conclusion is None and r["type"] == "conclusion.emitted":
            conclusion = {
                "status": payload.get("status"),
                "verdict": payload.get("verdict"),
                "execution_mode": payload.get("execution_mode"),
                "quality": payload.get("quality"),
                "confidence": payload.get("confidence"),
                "claims": payload.get("claims") or [],
                "missing": payload.get("missing") or [],
                "evidence_ids": payload.get("evidence_ids") or [],
            }
        if conclusion is not None and receipt is not None:
            break
    return {"conclusion": conclusion, "receipt": receipt}


def list_events(run_id, after_seq=0, limit=200):
    """按 seq 升序返回 after_seq 之后的事件（SSE 补发/重放用）。"""
    from . import agent_run_store as store
    store.ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT e.*, r.task_id AS task_id FROM agent_run_events e"
            " LEFT JOIN runs r ON r.run_id = e.run_id"
            " WHERE e.run_id=? AND e.seq>? ORDER BY e.seq ASC LIMIT ?",
            (run_id, int(after_seq or 0), int(limit))).fetchall()
        return [_event_row(r) for r in rows]
    finally:
        c.close()
