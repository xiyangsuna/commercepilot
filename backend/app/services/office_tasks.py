"""办公任务执行与外部对接（deep2-office）。

任务执行：复用 LoopEngine 只读入口 run_loop_custom（自定义工具集），
不修改引擎；产出进待批准集合（office_outputs），批准后可生成
网页发布载荷供 P 线发布管理消费。
外部对接：千问/豆包走官方模型 API（百炼/火山方舟）做连接器探活；
千问办公/豆包工作本体无官方任务 API 时只做能力对齐；WorkBuddy
有官方开放平台（Open API + MCP 连接器），配置即用、未配置明示。
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

from .. import db
from .office_core import data_snapshot, ensure_office_schema

TASK_KINDS = {
    "organize": "整理资料",
    "copywriting": "生成文案",
    "data_check": "数据核对",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tool_gather(state, **_args):
    from ..agents.loop_engine import ToolOutcome, make_evidence
    snap = data_snapshot(7)
    evs = []
    for key, dom in snap["domains"].items():
        if dom.get("ok"):
            evs.append(make_evidence(
                state.next_ev_seq(), "office_data", f"站内数据：{dom.get('source')}",
                "office_snapshot", platform="commercepilot",
                key_numbers={"domain": key}, tool="office.gather_data",
                detail={"data": dom.get("data")}, independent=True))
    return ToolOutcome(ok=True, evidence=evs, ctx_updates={"snapshot": snap},
                       summary=f"采集站内数据域 {len(evs)} 个")


def _tool_knowledge(state, **_args):
    from ..agents.loop_engine import ToolOutcome, make_evidence
    from . import knowledge
    hits = knowledge.search(q=state.question[:60], limit=3)
    evs = []
    for pb in hits[:3]:
        evs.append(make_evidence(
            state.next_ev_seq(), "playbook", str(pb.get("title") or "知识条目"),
            "knowledge_base", platform="knowledge", url=pb.get("source_url") or "",
            key_numbers={"scene": pb.get("scene")}, tool="office.knowledge",
            detail={"playbook_id": pb.get("id"), "steps": (pb.get("steps") or [])[:3]},
            independent=True))
    return ToolOutcome(ok=True, evidence=evs,
                       ctx_updates={"playbooks": hits[:3]},
                       summary=f"知识库命中 {len(evs)} 条")


def _draft_text(task_kind: str, question: str, payload: dict, snap: dict, playbooks: list) -> str:
    domains = snap.get("domains") or {}
    if task_kind == "copywriting":
        topic = payload.get("topic") or question
        lines = [f"【文案草稿】{topic}", "",
                 f"卖点一：{topic}，为日常使用场景而设计，省心耐用。",
                 "卖点二：细节做工扎实，售后响应及时，买得放心。",
                 "行动号召：现在下单，享店铺活动价，库存有限先到先得。"]
        if playbooks:
            lines += ["", "参考经验：" + "；".join(
                str(pb.get("title")) for pb in playbooks[:2])]
        lines += ["", "说明：规则版文案模板（无大模型改写），发布前请人工润色并核对合规用词。"]
        return "\n".join(lines)
    if task_kind == "data_check":
        claimed = payload.get("claimed") or {}
        lines = ["【数据核对】", f"核对问题：{question}"]
        sales = (domains.get("sales") or {}).get("data") or {}
        orders = (domains.get("orders") or {}).get("data") or {}
        checks = []
        if "sales_amount" in claimed:
            actual = sales.get("total_amount")
            same = actual is not None and abs(float(claimed["sales_amount"]) - float(actual)) < 0.01
            checks.append(f"销售金额：申报 ¥{claimed['sales_amount']}，站内 ¥{actual}，"
                          + ("一致" if same else "不一致，请复核口径与窗口"))
        if "order_count" in claimed:
            actual = orders.get("order_count")
            same = actual is not None and int(claimed["order_count"]) == int(actual)
            checks.append(f"订单数：申报 {claimed['order_count']}，站内 {actual}，"
                          + ("一致" if same else "不一致，请复核口径与窗口"))
        if not checks:
            checks.append(f"站内口径：近 7 天销售金额 ¥{sales.get('total_amount')}（记录 {sales.get('record_count')} 条），"
                          f"订单 {orders.get('order_count')} 单。请提供待核对数字后可逐项比对。")
        return "\n".join(lines + checks + ["", "口径：站内 sales_records/orders，窗口近 7 天。"])
    lines = ["【资料整理】", f"任务：{question}", "", "站内数据摘要："]
    for key, dom in domains.items():
        if dom.get("ok"):
            lines.append(f"- {dom.get('source')}：{json.dumps(dom.get('data'), ensure_ascii=False, default=str)[:200]}")
        else:
            lines.append(f"- {dom.get('source')}：读取失败（{dom.get('error')}）")
    if playbooks:
        lines += ["", "相关经验："]
        for pb in playbooks[:3]:
            lines.append(f"- 《{pb.get('title')}》：" + "；".join((pb.get("steps") or [])[:2]))
    lines += ["", "说明：规则版整理（数据聚合+知识引用），关键结论请人工复核。"]
    return "\n".join(lines)


def _tool_draft(state, **_args):
    from ..agents.loop_engine import ToolOutcome, make_evidence
    task_kind = state.payload.get("office_task_kind") or "organize"
    text = _draft_text(task_kind, state.question, state.payload,
                       state.ctx.get("snapshot") or {}, state.ctx.get("playbooks") or [])
    ev = make_evidence(state.next_ev_seq(), "draft", "办公产出草稿", "office_draft",
                       key_numbers={"task_kind": task_kind, "chars": len(text)},
                       tool="office.draft", detail={"draft": text}, independent=False)
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates={"draft_text": text},
                       summary="草稿已生成（待人工批准）")


def _conclude_office(state):
    draft = state.ctx.get("draft_text") or ""
    data_evs = [e for e in state.evidence if e["kind"] == "office_data"]
    hard = []
    if not draft:
        hard.append("产出草稿未生成")
    if not data_evs:
        hard.append("无站内数据证据，产出缺数据依据")
    gate = {"passed": not hard, "reasons": hard,
            "rule": "草稿生成且至少一个站内数据域证据 → 进入待批准集合"}
    task_kind = state.payload.get("office_task_kind") or "organize"
    conclusion = {"verdict": "draft_ready" if gate["passed"] else "insufficient_evidence",
                  "verdict_label": "产出已生成（待人工批准）" if gate["passed"] else "证据不足",
                  "conclusion": (f"{TASK_KINDS.get(task_kind, task_kind)}完成，产出待人工批准。"
                                 if gate["passed"] else "证据不足：" + "；".join(hard)),
                  "gate": gate, "draft": draft, "task_kind": task_kind,
                  "analysis_mode": "loop_office", "mode_label": "办公任务（自主循环）",
                  "next_actions": ["人工批准产出后使用或发布"] if gate["passed"]
                  else ["补齐站内数据后重跑"]}
    return conclusion, gate, "completed" if gate["passed"] else "blocked_by_critic"


def run_office_task(task_kind: str, question: str, payload: dict | None = None) -> dict:
    if task_kind not in TASK_KINDS:
        raise ValueError("任务类型不受支持，请选择整理资料、生成文案或数据核对。")
    if not str(question or "").strip():
        raise ValueError("任务描述为空，请先写清要办的办公任务。")
    from ..agents.loop_engine import (LoopConfig, LoopTool, RulePlanner,
                                      make_reflect_fn, run_loop_custom)
    tools = [
        LoopTool("office.gather_data", "采集站内数据快照（销售/订单/商品/库存/客户/复盘）",
                 ("office_data",), _tool_gather),
        LoopTool("office.knowledge", "检索站内知识库经验条目", ("playbook",), _tool_knowledge),
        LoopTool("office.draft", "生成办公产出草稿（待人工批准）", ("draft",), _tool_draft,
                 prerequisites=lambda s: "office.gather_data" in s.tools_run),
    ]
    planner = RulePlanner(tools)
    reflect = make_reflect_fn(["office_data", "draft"], tools)
    body = dict(payload or {})
    body["office_task_kind"] = task_kind
    run = run_loop_custom(tools, planner, reflect, _conclude_office,
                          config=LoopConfig(), task_kind="office",
                          question=str(question).strip(), payload=body)
    conclusion = run.get("conclusion") or {}
    output = save_output(task_kind, f"{TASK_KINDS[task_kind]}：{str(question).strip()[:40]}",
                         conclusion.get("draft") or "", run.get("run_id"),
                         {"gate": run.get("gate"), "status": run.get("status"),
                          "loop": conclusion.get("loop")})
    return {"run": {"run_id": run.get("run_id"), "status": run.get("status"),
                    "mode": run.get("mode"), "steps": run.get("steps"),
                    "evidence_count": len(run.get("evidence") or [])},
            "output": output}


def save_output(task_kind: str, title: str, content: str, run_id: str | None,
                detail: dict | None = None) -> dict:
    ensure_office_schema()
    oid = f"out-{uuid.uuid4().hex[:12]}"
    c = db.conn()
    c.execute("INSERT INTO office_outputs VALUES(?,?,?,?,?,?,?,?,?,?)",
              (oid, task_kind, title, content, run_id, "pending",
               json.dumps(detail or {}, ensure_ascii=False, default=str),
               _now(), None, None))
    c.commit()
    c.close()
    return {"id": oid, "task_kind": task_kind, "task_label": TASK_KINDS.get(task_kind, task_kind),
            "title": title, "content": content, "run_id": run_id, "status": "pending",
            "created_at": _now()}


def list_outputs(status: str = "") -> list:
    ensure_office_schema()
    c = db.conn()
    if status:
        rows = c.execute("SELECT id,task_kind,title,content,run_id,status,created_at,decided_at,decided_by "
                         "FROM office_outputs WHERE status=? ORDER BY created_at DESC", (status,)).fetchall()
    else:
        rows = c.execute("SELECT id,task_kind,title,content,run_id,status,created_at,decided_at,decided_by "
                         "FROM office_outputs ORDER BY created_at DESC").fetchall()
    c.close()
    return [{"id": r[0], "task_kind": r[1], "task_label": TASK_KINDS.get(r[1], r[1]),
             "title": r[2], "content": r[3], "run_id": r[4], "status": r[5],
             "created_at": r[6], "decided_at": r[7], "decided_by": r[8]} for r in rows]


def decide_output(output_id: str, approved: bool, decided_by: str = "商家") -> dict:
    ensure_office_schema()
    c = db.conn()
    cur = c.execute("UPDATE office_outputs SET status=?, decided_at=?, decided_by=? "
                    "WHERE id=? AND status='pending'",
                    ("approved" if approved else "rejected", _now(), decided_by, output_id))
    c.commit()
    c.close()
    if not cur.rowcount:
        raise ValueError("产出不存在或已处理，请刷新待批准列表。")
    return {"id": output_id, "status": "approved" if approved else "rejected"}


def publish_payload(output_id: str) -> dict:
    ensure_office_schema()
    c = db.conn()
    row = c.execute("SELECT title,content,status FROM office_outputs WHERE id=?",
                    (output_id,)).fetchone()
    c.close()
    if not row:
        raise ValueError("产出不存在。")
    if row[2] != "approved":
        raise ValueError("产出尚未批准，批准后才能生成发布载荷。")
    return {"title": row[0], "markdown": row[1], "format": "markdown",
            "source": "office_pack", "output_id": output_id,
            "note": "发布载荷已生成，实际发布由网页发布管理（P 线）执行"}


def _env_present(*names) -> str:
    for n in names:
        if os.environ.get(n):
            return n
    return ""


def connectors_status() -> dict:
    qwen_key = _env_present("DASHSCOPE_API_KEY")
    ark_key = _env_present("ARK_API_KEY", "VOLCENGINE_API_KEY")
    wb_key = _env_present("WORKBUDDY_API_KEY")
    return {"connectors": [
        {"id": "qwen_bailian", "platform": "千问（阿里云百炼模型 API）",
         "channel": "official_api", "status": "configured" if qwen_key else "needs_config",
         "missing_env": [] if qwen_key else ["DASHSCOPE_API_KEY"],
         "note": "千问办公（QwenWork）本体未核实到面向第三方的任务 API；模型能力经百炼 OpenAI 兼容接口接入，配置密钥后可用探活验证。",
         "office_alignment": "文档/表格/PPT/纪要/知识库问答已在站内对齐实现（办公能力包）"},
        {"id": "doubao_ark", "platform": "豆包（火山方舟模型 API）",
         "channel": "official_api", "status": "configured" if ark_key else "needs_config",
         "missing_env": [] if ark_key else ["ARK_API_KEY"],
         "note": "豆包工作本体未核实到面向第三方的任务 API；豆包大模型经火山方舟按量 API 接入，配置密钥后可用探活验证。",
         "office_alignment": "办公任务模式（拆任务/调工具/交付成品）已对齐站内循环引擎+待批准集合"},
        {"id": "workbuddy_open", "platform": "WorkBuddy（腾讯开放平台）",
         "channel": "official_open_api_mcp", "status": "configured" if wb_key else "needs_config",
         "missing_env": [] if wb_key else ["WORKBUDDY_API_KEY"],
         "note": "WorkBuddy 开放平台提供 Open API 与 MCP 连接器通道；配置密钥后可按官方文档联调，未配置前仅提供 MCP 配置模板与能力对齐。",
         "office_alignment": "专家/Skills/连接器/自动化已对齐站内工具注册表+Skill 注册表+循环引擎"},
    ], "checked_at": _now()}


def workbuddy_mcp_template() -> dict:
    return {"mcpServers": {"commercepilot-office": {
        "command": "python", "args": ["-m", "app.office_mcp_server"],
        "env": {"COMMERCEPILOT_DB_PATH": "<站内数据库路径>"}}},
        "note": "模板按 WorkBuddy 连接器官方文档的 mcp.json 形态给出；MCP Server 本体由协调者决定是否上线，本线不自建协议、不爬取。"}


def probe_connector(connector_id: str) -> dict:
    import httpx
    targets = {
        "qwen_bailian": ("DASHSCOPE_API_KEY",
                         "https://dashscope.aliyuncs.com/compatible-mode/v1/models"),
        "doubao_ark": ("ARK_API_KEY", "https://ark.cn-beijing.volces.com/api/v3/models"),
    }
    if connector_id == "workbuddy_open":
        if not _env_present("WORKBUDDY_API_KEY"):
            return {"id": connector_id, "ok": False, "status": "needs_config",
                    "message": "尚未配置 WORKBUDDY_API_KEY，配置后按开放平台文档联调（本线不伪造连通）。"}
        return {"id": connector_id, "ok": False, "status": "configured_not_verified",
                "message": "已检测到密钥配置；WorkBuddy Open API 需按官方文档完成 OAuth 授权后联调，本线未代替授权。"}
    if connector_id not in targets:
        raise ValueError("连接器不存在。")
    env_name, url = targets[connector_id]
    key = os.environ.get(env_name) or os.environ.get("VOLCENGINE_API_KEY", "")
    if not key:
        return {"id": connector_id, "ok": False, "status": "needs_config",
                "message": f"尚未配置 {env_name}，配置后即可探活。"}
    try:
        resp = httpx.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=10)
    except Exception:
        return {"id": connector_id, "ok": False, "status": "network_error",
                "message": "网络不通，请检查网络或稍后重试。"}
    if resp.status_code == 200:
        return {"id": connector_id, "ok": True, "status": "connected",
                "message": "官方模型 API 探活成功（models 列表可达）。"}
    if resp.status_code in (401, 403):
        return {"id": connector_id, "ok": False, "status": "invalid_key",
                "message": "密钥无效或无权限，请核对密钥与开通状态。"}
    return {"id": connector_id, "ok": False, "status": "provider_error",
            "message": f"服务方返回异常（HTTP {resp.status_code}），请稍后重试。"}
