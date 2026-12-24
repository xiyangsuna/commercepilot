"""审批桥全量（P1b）：ServerRequest/elicitation → 既有审批卡。

- MCP 写工具/delegate 的 elicitation → agent_approvals 审批卡
  （artifact 版本哈希绑定），阻塞等待决定：accept→{action:accept}，
  decline→{action:decline}，cancel→{action:cancel}；accept 前复核
  artifact 哈希未漂移（执行确切版本，漂移则 decline 留痕）。
- command/fileChange/permissions 审批一律自动 decline 并留痕
  （电商场景无合法文件写/命令执行，剥离集下出现即告警）。
- 超时 decline（默认 10 分钟）：turn 以诚实文案收尾，终态必达。
- 防重放：(run_id, elicitation_id, artifact_version_hash) 幂等落库，
  重复决定返回既有结果不重复执行。
- requestUserInput → input.required 选项卡语义（问题+选项+Other），
  推荐值自动填充续跑，应答形状 {answers:{qid:{answers:[...]}}}。
- 两级审批不混淆：delegate elicitation accept 只允许委托执行，
  草稿发布仍需 artifact 审批（decide_draft）。
- 桥故障安全侧：handle 异常一律 decline 应答并标记桥降级（写工具
  降级只落草稿，见 mcp_servers.base）；成功 decide 后恢复健康。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Optional

from . import engine_switch

DECLINE_METHODS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
    "execCommandApproval",
    "applyPatchApproval",
}

DEFAULT_TIMEOUT_S = 600.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApprovalBridge:
    def __init__(self, timeout_s: float = DEFAULT_TIMEOUT_S,
                 on_waiting=None, on_decided=None):
        self.timeout_s = timeout_s
        self.on_waiting = on_waiting      # (run_id) 进入等待审批回调
        self.on_decided = on_decided      # (run_id, decision) 回调
        self._waiters: dict[str, dict] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ 入口
    def handle(self, run_id: str, method: str, params: dict,
               request_id=None) -> dict:
        try:
            return self._handle(run_id, method, params, request_id)
        except Exception as e:
            # 必须应答（未应答无限阻塞 turn）：保守 decline + 桥降级
            try:
                from ..mcp_servers import base
                base.set_bridge_healthy(False)
            except Exception:
                pass
            self._emit(run_id, "approval.auto_declined", {
                "method": method,
                "human_summary": "审批桥异常已保守拒绝，写工具降级只落草稿",
                "error": f"{type(e).__name__}: {str(e)[:160]}"})
            return {"decision": "decline", "action": "decline",
                    "content": None}

    def _handle(self, run_id: str, method: str, params: dict,
                request_id=None) -> dict:
        params = params or {}
        if method in DECLINE_METHODS:
            self._emit(run_id, "approval.auto_declined", {
                "method": method,
                "human_summary": "命令/文件/权限类审批已自动拒绝（电商场景不允许）",
                "params_summary": str(params)[:300]})
            return {"decision": "decline"}
        if method == "mcpServer/elicitation/request":
            return self._elicitation(run_id, params, request_id)
        if method == "item/tool/requestUserInput":
            return self._user_input(run_id, params, request_id)
        # 未知 ServerRequest：必须应答（未应答无限阻塞 turn），保守 decline
        self._emit(run_id, "approval.auto_declined", {
            "method": method, "human_summary": "未知审批通道已保守拒绝"})
        return {"decision": "decline", "action": "decline"}

    # ------------------------------------------------------------ elicitation
    def _elicitation(self, run_id: str, params: dict, request_id) -> dict:
        from .. import agent_run_store as store
        elicitation_id = str(params.get("elicitationId")
                             or params.get("elicitation_id")
                             or request_id
                             or engine_switch.new_elicitation_id())
        meta = params.get("_meta") or params.get("meta") or {}
        artifact_id = params.get("artifact_id") or meta.get("artifact_id")
        tool_name = (params.get("tool") or meta.get("tool")
                     or params.get("serverName") or "mcp_tool")
        message = params.get("message") or "工具请求执行批准"
        artifact_hash = ""
        if artifact_id:
            art = store.get_artifact(artifact_id)
            artifact_hash = (art or {}).get("content_hash") or ""
        existing = engine_switch.get_decision(run_id, elicitation_id,
                                              artifact_hash)
        if existing:
            return self._result_for(existing["decision"])
        action = {
            "kind": "mcp_elicitation", "tool": str(tool_name),
            "tool_name": str(tool_name), "elicitation_id": elicitation_id,
            "message": str(message)[:500],
            "artifact_id": artifact_id,
            "note": "执行级审批：批准仅允许工具执行，草稿发布仍需单独审批",
        }
        # 先注册 waiter 再建卡：消除「卡已可见但 waiter 未注册」时
        # decide() 找不到等待者的竞态（用户极速点击/测试轮询都会命中）
        waiter = {"event": threading.Event(), "decision": None,
                  "approval_id": None,
                  "elicitation_id": elicitation_id,
                  "artifact_hash": artifact_hash, "run_id": run_id}
        with self._lock:
            self._waiters[elicitation_id] = waiter
        approval = store.create_approval(
            run_id, "codex_elicitation", artifact_id, action,
            risk_level="medium")
        approval_id = approval["approval_id"]
        waiter["approval_id"] = approval_id
        with self._lock:
            self._waiters[approval_id] = waiter
        # 前端映射层对齐事件（与既有 approval.required 并行，不替代）
        self._emit(run_id, "approval_requested", {
            "approval_id": approval_id, "artifact_id": artifact_id,
            "artifact_hash": approval.get("artifact_hash") or artifact_hash,
            "artifact_version": approval.get("artifact_version"),
            "kind": "mcp_elicitation", "tool": str(tool_name),
            "message": str(message)[:500],
            "elicitation_id": elicitation_id})
        # 免审批档（session/off）：审计记录照常落卡，立即自动批准
        from . import approval_mode as _am
        if _am.auto_approve(run_id):
            self.decide(approval_id, "accept",
                        decided_by="auto_approval_mode")
        elif self.on_waiting:
            try:
                self.on_waiting(run_id)
            except Exception:
                pass
        decided = waiter["event"].wait(self.timeout_s)
        with self._lock:
            self._waiters.pop(approval_id, None)
            self._waiters.pop(elicitation_id, None)
        if not decided:
            # 超时 decline：卡片过期留痕，turn 诚实收尾
            engine_switch.record_decision(
                run_id, elicitation_id, artifact_hash, approval_id,
                "decline", "system_timeout")
            try:
                store.update_approval(
                    approval_id, status="expired",
                    decided_by="system_timeout", decided_at=_now_iso())
            except Exception:
                pass
            self._emit(run_id, "approval.timeout", {
                "approval_id": approval_id,
                "assumed": "decline", "assumption": "审批超时，未执行",
                "timeout_action": "decline"})
            if self.on_decided:
                self.on_decided(run_id, "decline")
            return {"action": "decline", "content": None}
        decision = waiter["decision"] or "decline"
        if decision == "accept" and artifact_id and artifact_hash:
            # 执行确切版本复核：等待期间 artifact 已变化 → 拒绝执行旧批准
            art_now = store.get_artifact(artifact_id) or {}
            if (art_now.get("content_hash") or "") != artifact_hash:
                self._emit(run_id, "approval.stale_version", {
                    "approval_id": approval_id,
                    "artifact_id": artifact_id,
                    "expected_hash": artifact_hash,
                    "current_hash": art_now.get("content_hash") or "",
                    "human_summary": "草稿内容已变化，批准已失效，未执行"})
                decision = "decline"
        if self.on_decided:
            self.on_decided(run_id, decision)
        return self._result_for(decision)

    @staticmethod
    def _result_for(decision: str) -> dict:
        if decision == "accept":
            return {"action": "accept", "content": {}}
        if decision == "cancel":
            return {"action": "cancel", "content": None}
        return {"action": "decline", "content": None}

    # ------------------------------------------------------------ 决定入口
    def decide(self, approval_id: str, decision: str,
               decided_by: str = "owner") -> dict:
        """审批决定（API 调用）：幂等，重复点击返回既有决定。"""
        if decision not in ("accept", "decline", "cancel"):
            raise ValueError(f"非法决定: {decision}")
        from .. import agent_run_store as store
        approval = store.get_approval(approval_id)
        if approval is None:
            raise KeyError(f"审批不存在: {approval_id}")
        run_id = approval["run_id"]
        action = approval.get("action") or {}
        elicitation_id = str(action.get("elicitation_id") or approval_id)
        artifact_hash = approval.get("artifact_hash") or ""
        first, rec = engine_switch.record_decision(
            run_id, elicitation_id, artifact_hash, approval_id,
            decision, decided_by)
        if not first:
            return {"approval_id": approval_id, "decision": rec["decision"],
                    "replayed": True, "status": approval.get("status")}
        status = {"accept": "approved", "decline": "rejected",
                  "cancel": "cancelled"}[decision]
        store.update_approval(approval_id, status=status,
                              decided_by=decided_by, decided_at=_now_iso())
        with self._lock:
            waiter = self._waiters.get(approval_id) or \
                self._waiters.get(elicitation_id)
        if waiter is not None:
            waiter["decision"] = decision
            waiter["event"].set()  # 先唤醒等待者，再落事件（防慢 IO 拖延）
        try:
            from ..mcp_servers import base
            base.set_bridge_healthy(True)  # 成功决定即桥恢复健康
        except Exception:
            pass
        # 审批回执先行（目标决定后 1s 内可见）：不等决策落账慢 IO，
        # 前端凭 label 立即显示已收到决定、正在继续/已停止。
        _ack = {"accept": "已批准 · 正在继续执行",
                "decline": "已拒绝 · 正在停止该动作",
                "cancel": "已取消 · 正在停止该动作"}[decision]
        self._emit(run_id, "approval_decided", {
            "approval_id": approval_id, "decision": decision,
            "status": status, "decided_by": decided_by,
            "artifact_hash": artifact_hash,
            "elicitation_id": elicitation_id,
            "label": _ack, "ack": True})
        # M2 决策落账：elicitation accept（含 auto 模式）登记决策，
        # 失败隔离计数不阻塞桥应答；decline/cancel 不登记写决策
        # （驳回信号沉淀走 M1 memory_adapter）。
        if decision == "accept":
            try:
                from .. import decision_records
                fresh = store.get_approval(approval_id) or approval
                decision_records.register_from_approval_safe(
                    fresh, decided_by=decided_by, decision="approve",
                    source="codex_elicitation")
            except Exception:
                pass
        return {"approval_id": approval_id, "decision": decision,
                "replayed": False, "status": status}

    def decide_draft(self, approval_id: str, decision: str,
                     decided_by: str = "owner") -> dict:
        """草稿发布审批决定（终态 waiting_approval 的卡）：走既有审批
        执行语义。accept → approve_and_execute（版本/哈希校验后执行
        确切版本）；write_proposal 草稿注入网关执行器，按 artifact
        内确切工具与参数执行（发送类亦然，批准即执行该版本）；
        decline → reject_action（不执行）。"""
        from .. import agent_approvals
        from .. import agent_run_store as store
        if decision == "decline":
            return agent_approvals.reject_action(
                approval_id, decided_by, reason="人工拒绝")
        if decision != "accept":
            raise ValueError(f"非法决定: {decision}")
        approval = store.get_approval(approval_id) or {}
        art = store.get_artifact(approval.get("artifact_id")) \
            if approval.get("artifact_id") else None
        content = (art or {}).get("content") or {}
        if (art or {}).get("kind") == "write_proposal" \
                and content.get("tool"):
            tool = str(content["tool"])
            args = dict(content.get("args") or {})

            def _executor(action, appr, artifact):
                from ..mcp_servers import base
                res = base.execute_catalog(
                    tool, args, scope=appr.get("run_id") or "global",
                    approved=True)
                if not res.ok:
                    raise RuntimeError(
                        f"{tool} 执行失败：{str(res.error)[:200]}")
                value = res.value if isinstance(res.value, dict) else {
                    "value": res.value}
                return {**value, "business_ref": {
                    "type": "write_proposal_executed", "tool": tool,
                    "artifact_id": appr.get("artifact_id")}}

            return agent_approvals.approve_and_execute(
                approval_id, decided_by, executor=_executor)
        return agent_approvals.approve_and_execute(
            approval_id, decided_by)

    # ------------------------------------------------------------ user input
    def _user_input(self, run_id: str, params: dict, request_id) -> dict:
        """requestUserInput → 既有选项卡语义：逐题选项+Other，推荐值
        自动填充续跑（验收线：只有写审批可暂停）。应答形状按
        ToolRequestUserInputResponse：{answers:{qid:{answers:[...]}}}。"""
        questions = params.get("questions") or []
        answers: dict[str, dict] = {}
        cards = []
        for idx, q in enumerate(questions):
            qid = str(q.get("id") or f"q{idx + 1}")
            options = [{"value": o.get("label") or o.get("value"),
                        "label": o.get("label") or o.get("value"),
                        "description": o.get("description") or "",
                        "recommended": bool(o.get("recommended"))}
                       for o in (q.get("options") or [])]
            recommended = next(
                (o["value"] for o in options if o["recommended"]),
                options[0]["value"] if options else "")
            answers[qid] = {"answers": [str(recommended)] if recommended
                            else []}
            cards.append({
                "id": qid, "header": q.get("header") or "",
                "question": q.get("question") or "需要补充信息",
                "options": options, "allow_other": True,
                "is_other": bool(q.get("isOther", True)),
                "recommended_value": recommended})
        q0 = cards[0] if cards else {"question": "需要补充信息",
                                     "options": [],
                                     "recommended_value": ""}
        self._emit(run_id, "input.required", {
            "question": q0["question"], "questions": cards,
            "options": q0["options"], "allow_other": True,
            "recommended_value": q0["recommended_value"],
            "auto_filled": True,
            "auto_fill": {"value": q0["recommended_value"],
                          "reason": "推荐值自动填充，可改"},
            "clarifications": [c["question"] for c in cards],
            "default_assumption": str(q0["recommended_value"]),
            "timeout_s": 120, "deadline_at": "",
            "timeout_action": "auto_fill",
            "touchpoint": {"type": "input", "required": False}})
        return {"answers": answers}

    def _emit(self, run_id: str, etype: str, payload: dict) -> None:
        if not run_id:
            return
        try:
            from .. import agent_events
            agent_events.emit(run_id, etype, payload,
                              agent_role="codex_kernel")
        except Exception:
            pass
