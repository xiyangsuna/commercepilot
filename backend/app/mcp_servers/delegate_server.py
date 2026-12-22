"""delegate server：delegate_qoder 挂靠外部 Agent（P1 方案 §1.5，P1b 按域）。

包装 qoder_sdk_runner.run_model_session + ModelToolBridge：tool_filter
按任务域动态组装（registry.domain_whitelist，客服含 triage 等客服域
工具），委托提示词工具目录与白名单同源生成（registry.
delegate_catalog_text），写动作走 propose+审批只落草稿（bridge 提案
门 + save_draft）。工具执行经 base.execute_catalog 网关单点（与 MCP
直调同口径）。挂死护栏：会话在守护线程执行，墙钟超时（默认 600s，
CP_DELEGATE_WALL_S 可调）触发 degraded partial 诚实收尾并留痕。
"""
from __future__ import annotations

import os
import re
import threading
import uuid
from types import SimpleNamespace

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations

from . import base, registry

DELEGATE_ANNOTATIONS = ToolAnnotations(readOnlyHint=False,
                                       destructiveHint=False)

mcp = FastMCP(
    "commercepilot-delegate",
    instructions=(
        "CommercePilot 外部 Agent 委托通道。delegate_qoder 以 Qoder "
        "自身模型循环执行子任务并返回结构化结果（结论、证据引用、"
        "credits）；草稿只保存不发送，写动作走人工审批。"))


def _resolve_run_id(context: str) -> str:
    m = re.search(r"\[run_id=(run_[A-Za-z0-9]+)\]", context or "")
    if m:
        return m.group(1)
    try:
        from .. import db
        from ..codex_kernel import engine_switch
        engine_switch.ensure_schema()
        c = db.conn()
        try:
            r = c.execute(
                "SELECT run_id FROM codex_run_map WHERE engine='codex'"
                " AND status='running' ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            return r[0] if r else ""
        finally:
            c.close()
    except Exception:
        return ""


def _resolve_domain(task: str, context: str) -> str:
    m = re.search(r"\[domain=([a-z]+)\]", context or "")
    if m and m.group(1) in registry.SERVERS + ("general",):
        return m.group(1)
    return registry.domain_for_task(task)


class _DelegateCtx:
    """ModelToolBridge 的 supervisor-_Ctx 契约（生产版，直写 PG）。"""

    def __init__(self, run_id: str, domain: str, whitelist: set,
                 sink=None):
        self.run_id = run_id
        self.domain = domain
        self.plan = SimpleNamespace(scope={"domain": domain})
        self.evidence_local: list[dict] = []
        self.artifacts: list[dict] = []
        self.authorized_tools = set(whitelist)
        self.whitelist = set(whitelist)
        self.sink = sink
        self._last_tool = ""

    def call_tool(self, step_id, tool, args, agent=None,
                  external_tool_call_id=None):
        self._last_tool = tool
        if tool not in self.whitelist:
            return SimpleNamespace(
                ok=False, value=None,
                error=f"工具 {tool} 不在委托白名单内",
                error_kind="not_authorized",
                suggested_action="改用白名单内工具继续，不缩小已核实能力表述",
                fallback_tools=())
        if not base.quota_check(tool, scope=self.run_id or "delegate"):
            return SimpleNamespace(
                ok=False, value=None, error=f"{tool} 已达本轮配额上限",
                error_kind="quota", suggested_action="基于已有证据收尾",
                fallback_tools=())
        # 预算缰绳工具门（P1c）：credits 超限后不再执行新工具，
        # 模型基于已有证据诚实收尾（宿主侧 interrupt 兜底）
        if self.run_id:
            try:
                from ..codex_kernel import moat
                reins = moat.reins_for(self.run_id)
                credits_now = 0.0
                if self.sink is not None:
                    credits_now = float(
                        getattr(self.sink, "_credits_so_far", 0) or 0)
                if reins.on_credits(credits_now):
                    return SimpleNamespace(
                        ok=False, value=None,
                        error="本轮 credits 预算已超限，预算缰绳硬停",
                        error_kind="budget_exceeded",
                        suggested_action="基于已有证据收尾并明示预算缺口",
                        fallback_tools=())
            except Exception:
                pass
        res = base.execute_with_heal(tool, args,
                                     scope=self.run_id or "delegate")
        # 路线策略：失败 streak 换源提示并入 suggested_action 回喂模型
        try:
            from ..codex_kernel import route_policy
            hint = route_policy.record_outcome(
                self.run_id or "delegate", tool, bool(res.ok),
                error_kind=res.error_kind,
                fallback_tools=res.fallback_tools,
                suggested_action=res.suggested_action)
            if not res.ok and hint.get("route_hint"):
                res.suggested_action = (
                    (res.suggested_action + "；" if res.suggested_action
                     else "") + hint["route_hint"])
            if getattr(res, "action_card", None):
                card = res.action_card
                res.suggested_action = (
                    (res.suggested_action + "；" if res.suggested_action
                     else "")
                    + f"行动卡：{card.get('action', '')}"
                    f"（入口：{card.get('entry_label', '')}）")
        except Exception:
            pass
        return res

    def add_evidence(self, step_id, ev):
        if not (ev.get("source") and ev.get("data_time")
                and ev.get("content_hash")):
            return ""
        from .. import agent_run_store as store
        ev2 = dict(ev)
        ev2.setdefault("step_id", step_id)
        eid = store.add_evidence(self.run_id, ev2)
        self.evidence_local.append({
            "id": eid, "source": ev.get("source"),
            "data_time": ev.get("data_time"),
            "content_hash": ev.get("content_hash"),
            "is_demo": bool(ev.get("is_demo"))})
        if self.sink is not None and self._last_tool:
            self.sink.tool_completed("", self._last_tool, [eid], ok=True)
        return eid

    def create_artifact(self, step_id, kind, payload, evidence_ids):
        from .. import agent_run_store as store
        art = store.create_artifact(self.run_id, kind, payload,
                                    evidence_ids=list(evidence_ids or []))
        out = {"id": art["id"], "kind": kind,
               "status": "draft_awaiting_approval",
               "content_hash": art.get("content_hash", ""),
               "version": art.get("version", 1)}
        self.artifacts.append(out)
        return out

    def emit_event(self, etype, payload, step_id=None):
        from .. import agent_events
        agent_events.emit(self.run_id, etype, payload, step_id=step_id,
                          agent_role="delegate_qoder")


def _wall_s() -> float:
    try:
        return float(os.environ.get("CP_DELEGATE_WALL_S", "600") or 600)
    except ValueError:
        return 600.0


def _idle_s() -> float:
    try:
        return float(os.environ.get("CP_DELEGATE_IDLE_S", "180") or 180)
    except ValueError:
        return 180.0


def _delegate_sync(task: str, context: str) -> dict:
    from ..agents.mcp_tool_bridge import ModelToolBridge
    from ..agents.qoder_sdk_runner import run_model_session, sdk_status
    from ..codex_kernel.commentary_bridge import DelegateSink
    from ..codex_kernel.supervisor import get_supervisor

    def _unavailable(reason: str, action: str) -> dict:
        # 委托不可用降级结论（P1c fault-mcp 优化）：带 conclusion 字段
        # 过解析单点，宿主按 partial 降级收尾，不编造结论
        return {
            "status": "needs_config", "message": reason, "credits": 0,
            "conclusion": (
                f"委托通道当前不可用（{reason}），本轮未能执行取证与"
                "生成，未编造任何结论。已尝试路线：delegate_qoder "
                "委托（通道不可用即止）。行动卡："
                f"{action}；恢复后可直接复跑本轮任务。"),
            "evidence_refs": [], "evidence": [], "drafts": [],
            "write_proposals": [], "num_turns": None, "tool_uses": None,
            "degraded_reason": "delegate_unavailable",
            "action_card": {
                "kind": "source_not_connected", "item": "委托通道",
                "why": reason, "action": action,
                "entry_label": "Codex 内核 MCP 开关",
                "attempted_routes": ["delegate_qoder 委托"]},
        }

    st = sdk_status()
    if not st.get("available"):
        return _unavailable(
            f"Qoder 不可用：{st.get('reason')}",
            "检查 Qoder PAT 登录态（trial.env 配置）后重启后端")
    if not base.server_enabled("delegate"):
        return _unavailable(
            "MCP delegate server 当前不可用（逐域开关关闭）",
            "在 Codex 内核 MCP 开关中重新启用 delegate 域")
    run_id = _resolve_run_id(context)
    domain = _resolve_domain(task, context)
    whitelist = registry.domain_whitelist(domain)
    delegate_run_id = f"delegate_{uuid.uuid4().hex[:10]}"
    supervisor = get_supervisor()
    sink = DelegateSink(run_id, touch_fn=supervisor.heartbeat.touch)
    dctx = _DelegateCtx(run_id, domain, whitelist, sink=sink)
    bridge = ModelToolBridge(
        dctx, step_provider=lambda: "delegate_step",
        tool_filter=set(whitelist))
    credits_box: dict = {}

    def _on_credits(credits, payload):
        credits_box["credits"] = credits
        sink._credits_so_far = float(credits or 0)
        if run_id:
            try:
                from ..codex_kernel import moat
                moat.reins_for(run_id).on_credits(float(credits or 0))
            except Exception:
                pass

    # 预算缰绳预置轮次上限（P1c）：credits 仅在会话结束结算，
    # 预算紧时以轮次上限做事前硬停（约 1 credit/轮的 P1b 实测口径），
    # 超限判定在会话后由宿主 reins 完成并 interrupt 后续 turn
    max_turns = 28
    budget_note = ""
    if run_id:
        try:
            from ..codex_kernel import moat
            reins = moat.reins_for(run_id)
            limit = float(reins.limits["credits"])
            remaining = limit - reins.credits_so_far
            if moat.budget_enabled() and remaining <= 0:
                return {
                    "status": "ok", "domain": domain,
                    "whitelist_size": len(whitelist),
                    "degraded_reason": "budget_exceeded: 本轮 credits "
                                       "预算已耗尽，未再发起委托",
                    "conclusion": (
                        "本轮 credits 预算已耗尽，预算缰绳硬停：未再"
                        "发起委托执行，未编造结论。已尝试路线：预算内"
                        "前序委托。行动卡：调高预算上限后可复跑补齐。"),
                    "evidence_refs": [], "evidence": [], "drafts": [],
                    "write_proposals": [], "credits": 0,
                    "num_turns": None, "tool_uses": None,
                    "delegate_run_id": delegate_run_id,
                    "cp_run_id": run_id}
            if moat.budget_enabled() and remaining < max_turns:
                max_turns = max(1, int(remaining))
                budget_note = (f"（预算缰绳：本轮 credits 上限 {limit}，"
                               f"委托轮次上限已收紧为 {max_turns}）")
        except Exception:
            pass

    from ..codex_kernel import route_policy as _rp
    prompt = (
        "你是 CommercePilot 的委托执行 Agent（Qoder 挂靠通道）。完成下面的任务，"
        "只使用可用工具取证；生成类产出用 save_draft 保存草稿（不会直接发送/上架，"
        "发送类动作须人工审批）；不得编造数字，证据不足就明说缺口。"
        "介绍能力时覆盖工具目录全部能力，并区分「已核实接通」与「待配置」。"
        "证据深度要求：下结论前至少完成 3 次成功的工具取证并覆盖至少 "
        "2 个不同数据源（纯能力问答除外）；证据不足 3 条时继续换工具/"
        "换源补查，确实补不到再明说缺口。"
        + _rp.ROUTE_POLICY_PROMPT + budget_note + "\n"
        + registry.delegate_catalog_text(whitelist, domain=domain) + "\n\n"
        f"任务：{task}\n"
        + (f"上下文：{context}\n" if context else "")
        + "完成后用中文给出最终结果（草稿全文 + 依据的证据引用）。")

    summary_box: dict = {}

    def _run_session():
        hang = base.delegate_hang_s()
        if hang > 0:
            import time as _t
            _t.sleep(hang)  # 故障注入：delegate 挂死模拟
        try:
            summary_box["summary"] = run_model_session(
                bridge=bridge, prompt=prompt, sink=sink,
                on_credits=_on_credits, max_turns=max_turns,
                idle_timeout_s=_idle_s(), wall_deadline_s=_wall_s(),
                run_id=delegate_run_id)
        except Exception as e:
            summary_box["error"] = f"{type(e).__name__}: {e}"[:200]

    worker = threading.Thread(target=_run_session, daemon=True,
                              name=f"delegate-{delegate_run_id}")
    worker.start()
    try:
        grace = float(os.environ.get("CP_DELEGATE_JOIN_GRACE_S", "30")
                      or 30)
    except ValueError:
        grace = 30.0
    worker.join(timeout=_wall_s() + grace)
    degraded_reason = ""
    if worker.is_alive():
        # 挂死护栏：墙钟超时诚实收尾，不静默重试（守护线程随进程回收）
        degraded_reason = (f"delegate_timeout: 委托超过墙钟上限 "
                           f"{_wall_s():.0f}s 未返回，已按已收集证据收尾")
        summary = {"final_text": "", "num_turns": None, "tool_uses": None}
        try:
            sink.guardrail("delegate_timeout", degraded_reason)
        except Exception:
            pass
    elif summary_box.get("error"):
        degraded_reason = summary_box["error"]
        summary = {"final_text": "", "num_turns": None, "tool_uses": None}
    else:
        summary = summary_box.get("summary") or {}
    if degraded_reason and "ModelLoopControl: budget" in degraded_reason \
            and budget_note:
        # 预算缰绳预置轮次上限触发：归一为 budget_exceeded 口径，
        # 宿主据此 partial + 预算说明收尾并入账超限记录
        degraded_reason = ("budget_exceeded: 委托轮次上限（预算缰绳"
                           "预置）触发降级收尾")
    credits = summary.get("credits", credits_box.get("credits", 0))
    drafts = [{"id": a["id"], "kind": a["kind"], "status": a["status"]}
              for a in dctx.artifacts]
    proposals = [{"tool": p.get("tool"), "args": p.get("args") or {},
                  "artifact_id": p.get("artifact_id"),
                  "status": "awaiting_approval"}
                 for p in bridge.proposals]
    evidence = [{"id": e["id"], "source": e.get("source"),
                 "data_time": e.get("data_time"),
                 "content_hash": (e.get("content_hash") or "")[:16]}
                for e in dctx.evidence_local]
    sink.completed(credits, drafts, [e["id"] for e in evidence])
    conclusion = summary.get("final_text") or ""
    if degraded_reason and not conclusion:
        ev_lines = "、".join(
            f"{e['id']}({e.get('source')})" for e in evidence) or "无"
        conclusion = (
            f"委托达到轮次/预算/超时上限降级收尾（{degraded_reason}）。"
            f"已收集证据 {len(evidence)} 条：{ev_lines}。"
            + (f"已生成草稿 {len(drafts)} 份待审批。" if drafts else "")
            + "结论深度受限，建议复跑或补齐证据后确认；"
            "未编造未核实数字。")
    return {
        "status": "ok",
        "domain": domain,
        "whitelist_size": len(whitelist),
        "degraded_reason": degraded_reason,
        "conclusion": conclusion,
        "evidence_refs": [e["id"] for e in evidence],
        "evidence": evidence,
        "credits": credits,
        "num_turns": summary.get("num_turns"),
        "tool_uses": summary.get("tool_uses"),
        "drafts": drafts,
        "write_proposals": proposals,
        "stream_summary": sink.summary(),
        "delegate_run_id": delegate_run_id,
        "cp_run_id": run_id,
    }


@mcp.tool(annotations=DELEGATE_ANNOTATIONS)
async def delegate_qoder(task: str, context: str = "",
                         ctx: Context = None) -> str:
    """委托 Qoder Agent 执行子任务（生成类/专项任务）：Qoder 以自身模型循环+工具
    完成任务并返回结构化结果（结论、证据引用、credits 用量）；草稿只保存不发送，
    写动作走人工审批。"""
    import asyncio
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(None, _delegate_sync,
                                            task, context)
    except Exception as e:
        msg = f"delegate_qoder 失败：{type(e).__name__}: {str(e)[:240]}"
        result = {"status": "error", "message": msg, "credits": 0,
                  "conclusion": f"委托执行异常（{msg}），本轮未产出结论，"
                                "未编造内容；已尝试路线：delegate_qoder "
                                "委托。行动卡：查看后端日志后复跑本轮任务。",
                  "evidence_refs": [], "evidence": [], "drafts": [],
                  "write_proposals": [], "degraded_reason": "delegate_error"}
    return base.gate("delegate_qoder", result)
