# Agent-first P1 控制面：审批执行引擎。依据方案 §8.3 与
# agent-run-protocol「审批绑定动作版本」「工具幂等原子占位」。
#
# 纪律：
# - 批准仅批准特定动作：执行时校验动作范围与 approval.action
#   一致，模型/调用方不得扩大范围（action_override 不符即拒绝）。
# - 批准后重新校验权限、artifact 版本/hash 与业务资源版本；
#   内容变化 409、资源版本变化 412、审批过期 410（并置 expired）。
# - 站内写动作经 tool_executions 原子占位执行（guarded_write）：
#   成功写 action.receipt 与 artifact execution_status=succeeded；
#   失败记 failed 保留待处理；超时无回执记 unknown 不重发。
# - 本引擎只写站内工单/草稿，不对外发送、不自动上架/采购。
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import agent_checkpoint, agent_controls
from . import agent_events as events
from . import agent_run_store as store
from .agent_dto import (
    ApprovalDecision, RunStatus, artifact_hash, content_hash_of,
)

# 业务资源版本解析器注册表：resource_ref 前缀 → fn(resource_ref)->str。
# 集成方按资源类型注册（如 orders: → 订单当前版本哈希）；未注册且
# 调用方未显式传 current_resource_version 时跳过 412 校验（不臆测）。
RESOURCE_VERSION_RESOLVERS: dict[str, Callable[[str], Optional[str]]] = {}


def register_resource_version_resolver(
        prefix: str, fn: Callable[[str], Optional[str]]) -> None:
    RESOURCE_VERSION_RESOLVERS[prefix] = fn


def _order_version(ref: str) -> Optional[str]:
    """订单资源版本：订单状态+更新时间+金额哈希（状态变化即版本变化）。"""
    try:
        from . import db as _db
        from .agent_dto import content_hash_of
        oid = ref.split(":", 1)[-1]
        c = _db.conn()
        row = c.execute(
            "SELECT status, total_amount, updated_at FROM orders WHERE id=?",
            (oid,)).fetchone()
        if not row:
            return None
        return content_hash_of({"status": row[0], "total": row[1],
                                "updated_at": row[2]})[:16]
    except Exception:
        return None


def _ticket_version(ref: str) -> Optional[str]:
    try:
        from . import db as _db
        from .agent_dto import content_hash_of
        tid = ref.split(":", 1)[-1]
        c = _db.conn()
        row = c.execute(
            "SELECT payload_json FROM tickets WHERE id=?", (tid,)).fetchone()
        if not row:
            return None
        return content_hash_of(str(row[0]))[:16]
    except Exception:
        return None


def register_default_resolvers() -> None:
    """注册订单/工单资源版本解析（412 校验生产接线）。"""
    register_resource_version_resolver("order:", _order_version)
    register_resource_version_resolver("orders:", _order_version)
    register_resource_version_resolver("ticket:", _ticket_version)
    register_resource_version_resolver("tickets:", _ticket_version)


def current_resource_version(approval: dict) -> Optional[str]:
    ref = str(approval.get("resource_ref") or "")
    for prefix, fn in RESOURCE_VERSION_RESOLVERS.items():
        if ref.startswith(prefix):
            try:
                return fn(ref)
            except Exception:
                return None
    return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def _actor_name(actor: Any) -> str:
    return agent_controls._actor_name(actor)


def _action_of(approval: dict) -> dict:
    action = approval.get("action")
    if action is None:
        action = approval.get("action_json") or {}
    if isinstance(action, str):
        try:
            action = json.loads(action)
        except Exception:
            action = {}
    return dict(action or {})


def _decision_of(decision_req: Any) -> tuple[str, dict]:
    if decision_req is None:
        return "", {}
    if isinstance(decision_req, dict):
        d = decision_req.get("decision") or ""
        return str(getattr(d, "value", d) or ""), decision_req
    d = getattr(decision_req, "decision", "") or ""
    return str(getattr(d, "value", d) or ""), {}


def _req_field(decision_req: Any, name: str) -> Any:
    if isinstance(decision_req, dict):
        return decision_req.get(name)
    return getattr(decision_req, name, None)


def _is_expired(approval: dict, now: Optional[datetime] = None) -> bool:
    expires = approval.get("expires_at")
    if not expires:
        return False
    return str(expires) < (now or _now()).isoformat()


def _mark_expired(approval: dict, reason: str) -> dict:
    updated = store.update_approval(
        approval["approval_id"] if "approval_id" in approval
        else approval["id"],
        status="expired")
    events.emit(approval["run_id"], "approval.expired",
                {"approval_id": approval.get("approval_id")
                 or approval.get("id"), "reason": reason},
                step_id=approval.get("step_id"))
    return updated


def _artifact_of(approval: dict) -> Optional[dict]:
    aid = approval.get("artifact_id")
    if not aid:
        return None
    return store.get_artifact(aid)


# ------------------------------------------------------------------ 决策校验
def validate_decision(approval: Optional[dict], decision_req: Any, *,
                      artifact: Optional[dict] = None,
                      current_resource_version_value: Optional[str] = None,
                      now: Optional[datetime] = None,
                      ) -> tuple[bool, int, str]:
    """审批决策校验，返回 (ok, http_status, message)。

    - 期望版本/hash 与当前 artifact（或审批绑定值）不符 → 409
      「内容已变化，需要重新确认」；
    - 业务资源版本与审批绑定值不符 → 412；
    - 审批过期 → 410 并置 expired；
    - 已处理审批重复决策 → 409。
    reject/edit 不产生执行，跳过 artifact 漂移与资源版本校验
    （edit 本身产新版本使原批准失效）。
    """
    if approval is None:
        return False, 404, "审批不存在"
    decision, _ = _decision_of(decision_req)
    if approval.get("status") != "pending":
        return False, 409, "该审批已处理，不能重复决策"
    if _is_expired(approval, now):
        _mark_expired(approval, "approval_expired")
        return False, 410, "审批已过期，需要重新确认"
    if artifact is None:
        artifact = _artifact_of(approval)
    expected_version = _req_field(decision_req, "expected_artifact_version")
    expected_hash = _req_field(decision_req, "expected_artifact_hash")
    if expected_version is not None:
        bound = approval.get("artifact_version")
        if bound is not None and int(expected_version) != int(bound):
            return False, 409, "内容已变化，需要重新确认"
        if artifact is not None and int(expected_version) != int(
                artifact.get("version") or 0):
            return False, 409, "内容已变化，需要重新确认"
    if expected_hash:
        if expected_hash != (approval.get("artifact_hash") or ""):
            return False, 409, "内容已变化，需要重新确认"
        if artifact is not None and expected_hash != (
                artifact.get("content_hash") or ""):
            return False, 409, "内容已变化，需要重新确认"
    if decision == ApprovalDecision.approve.value:
        if artifact is not None and approval.get("artifact_version") is not None:
            if (int(artifact.get("version") or 0)
                    != int(approval["artifact_version"])
                    or (artifact.get("content_hash") or "")
                    != (approval.get("artifact_hash") or "")):
                return False, 409, "内容已变化，需要重新确认"
        bound_rv = approval.get("resource_version") or ""
        if bound_rv:
            current_rv = current_resource_version_value
            if current_rv is None:
                current_rv = current_resource_version(approval)
            if current_rv is not None and str(current_rv) != str(bound_rv):
                return False, 412, "业务资源已变化，需要重新确认"
    return True, 200, ""


# ------------------------------------------------------------------ 批准后执行
def _check_actor_permission(run: dict, actor: Any) -> tuple[bool, str]:
    """执行前重校验权限：actor 须为 run 所有者或管理员。"""
    if actor is None or actor == "":
        return True, ""  # 系统内执行线调用，权限已在决策时校验
    if actor == "auto_approval_mode":
        # 免审批档由商家本人预先授权（approval_mode 按 owner 落库），
        # 自动批准即商家授权执行，审计以 decided_by 留痕（M2 实测发现
        # 此前 auto 草稿批准后执行被权限校验挡下 not_requested）
        return True, ""
    owner = run.get("owner_id")
    if isinstance(actor, str):
        if owner is None or actor == str(owner):
            return True, ""
        return False, "执行者不是任务所有者"
    assert_owner = getattr(store, "assert_run_owner", None)
    if callable(assert_owner):
        try:
            assert_owner(run, actor)
            return True, ""
        except PermissionError as exc:
            return False, str(exc)
    name = _actor_name(actor)
    if owner is None or name == str(owner):
        return True, ""
    return False, "执行者不是任务所有者"


def _set_artifact_execution(artifact_id: Optional[str], status: str,
                            business_ref: Any = None) -> None:
    if not artifact_id:
        return
    fn = getattr(store, "update_artifact_status", None)
    if callable(fn):
        ref = business_ref
        if isinstance(ref, (dict, list)):
            ref = json.dumps(ref, ensure_ascii=False)
        fn(artifact_id, execution_status=status, business_ref=ref)


def _set_run_execution(run_id: str, status: str) -> None:
    fn = getattr(store, "update_run_meta", None)
    if callable(fn):
        fn(run_id, execution_status=status)


def _action_tool_name(action: dict) -> str:
    tool = action.get("tool") or action.get("tool_name")
    if tool:
        return str(tool)
    kind = str(action.get("action") or action.get("kind") or "")
    return {
        "create_anomaly_tickets": "orders.create_anomaly_ticket",
        "create_support_ticket": "support.create_ticket",
        "create_ticket": "support.create_ticket",
        "deliver_listing_draft": "listing.deliver_draft",
        "write_station_draft": "station.write_draft",
    }.get(kind, kind or "approved_action")


def _write_anomaly_ticket(target: dict) -> dict:
    from .services.orders import create_anomaly_ticket
    return create_anomaly_ticket(int(target["order_id"]),
                                 target.get("anomaly_type") or "")


def _write_support_ticket(action: dict, artifact: Optional[dict]) -> dict:
    from .services.support import make_ticket
    content = (artifact or {}).get("content")
    draft = None
    text = action.get("text") or action.get("ticket_text") or ""
    if isinstance(content, dict):
        draft = content.get("draft") or content.get("text") or content.get(
            "reply")
        text = text or content.get("ticket_text") or draft or ""
    elif isinstance(content, str):
        draft = content
        text = text or content
    if action.get("new_value") is not None:
        nv = action["new_value"]
        draft = nv if isinstance(nv, str) else draft
        text = text or (nv if isinstance(nv, str) else "")
    if not str(text).strip():
        raise ValueError("工单文本为空，无法创建站内工单")
    ticket = make_ticket(str(text), order_hint=action.get("order_hint"),
                         draft_override=draft, source="agent_run")
    return {"ticket_id": ticket["id"], "status": ticket.get("status"),
            "business_ref": {"type": "ticket", "id": ticket["id"],
                             "deep_link": f"/support/tickets/{ticket['id']}"}}


def _write_station_draft(approval: dict, action: dict,
                         artifact: Optional[dict]) -> dict:
    content = (artifact or {}).get("content")
    if content is None:
        content = action.get("new_value")
    kind = str(action.get("target_kind") or action.get("draft_kind")
               or "station_draft")
    created = store.create_artifact(
        approval["run_id"], kind, content,
        evidence_ids=(artifact or {}).get("evidence_ids") or [],
        business_ref=json.dumps(
            {"type": "station_draft", "source_artifact_id":
             approval.get("artifact_id")}, ensure_ascii=False))
    return {"artifact_id": created.get("artifact_id") or created.get("id"),
            "business_ref": {"type": "station_draft",
                             "id": created.get("artifact_id")
                             or created.get("id")}}


def _write_deliver_listing_draft(approval: dict, action: dict,
                                 artifact: Optional[dict]) -> dict:
    # 闭环 B 交付语义：草稿交付商家确认，不自动上架（与 loops 一致）
    return {"listed": False,
            "note": "草稿已交付商家确认；平台上架须商家手动完成",
            "business_ref": {"type": "listing_draft",
                             "id": approval.get("artifact_id"),
                             "deep_link": "/listing/drafts"}}


def _default_writer(approval: dict, action: dict,
                    artifact: Optional[dict]) -> Callable[[], Any]:
    kind = str(action.get("action") or action.get("kind") or "")
    tool = _action_tool_name(action)
    if kind == "create_anomaly_tickets" or tool == "orders.create_anomaly_ticket":
        targets = action.get("targets") or [
            {"order_id": oid} for oid in action.get("order_ids") or []]
        if not targets:
            raise ValueError("审批动作缺少工单目标（targets/order_ids）")
        return ("multi", targets)
    if kind in ("create_support_ticket", "create_ticket") \
            or tool == "support.create_ticket":
        return lambda: _write_support_ticket(action, artifact)
    if kind == "deliver_listing_draft" or tool == "listing.deliver_draft":
        return lambda: _write_deliver_listing_draft(approval, action,
                                                    artifact)
    if kind in ("write_station_draft", "station_draft") \
            or tool == "station.write_draft":
        return lambda: _write_station_draft(approval, action, artifact)
    # 通用写动作（模型驱动提案/通用 commit）：targets 逐个经工具网关
    # 以 approved=True 真实执行；幂等键与 supervisor call_tool 同口径
    # （agent_loops.idem_key），审批引擎与续跑路径不双执行。
    targets = action.get("targets") or []
    if targets and all(isinstance(t, dict) and t.get("tool")
                       for t in targets):
        def _generic_writer():
            from .agent_loops import idem_key
            from .tools_robust import execute_tool
            run_id = approval.get("run_id")
            step_id = approval.get("step_id") or ""
            receipts = []
            for t in targets:
                targs = dict(t.get("args") or {})
                res = execute_tool(
                    t["tool"], agent="Supervisor", run_id=run_id,
                    step_id=step_id, approved=True,
                    idempotency_key=idem_key(run_id, step_id,
                                             t["tool"], targs),
                    **targs)
                receipts.append({"tool": t["tool"],
                                 "status": res.status,
                                 "error": res.error or None})
                if not res.ok:
                    raise RuntimeError(
                        f"写工具 {t['tool']} 执行失败："
                        f"{str(res.error)[:200]}")
            return {"receipts": receipts,
                    "business_ref": {"type": "generic_commit",
                                     "tools": [t["tool"]
                                               for t in targets]}}
        return _generic_writer
    return None


def execute_approved_action(approval_id: str, actor: Any = "", *,
                            action_override: Optional[dict] = None,
                            current_resource_version_value: Optional[str] = None,
                            executor: Optional[Callable[..., Any]] = None,
                            attempt_nonce: str = "") -> dict:
    """批准后执行特定动作：重校验权限/版本/范围 → 原子占位执行
    站内写 → 回执。executor(action, approval, artifact) 为集成/
    测试注入点；缺省走站内工单/草稿最小路径。

    返回 dict：ok/executed/execution_status/receipts/business_ref/
    http_status/message。unknown 不重发；failed 保留待处理（审批
    不被消费，重试须显式 attempt_nonce 产生新幂等键）。
    """
    approval = store.get_approval(approval_id)
    if approval is None:
        raise store.NotFound(f"审批不存在: {approval_id}")
    run_id = approval["run_id"]
    step_id = approval.get("step_id") or ""
    base = {"approval_id": approval_id, "run_id": run_id,
            "step_id": step_id, "artifact_id": approval.get("artifact_id")}
    if approval.get("status") != "approved":
        return {**base, "ok": False, "executed": False,
                "execution_status": "not_requested", "http_status": 409,
                "message": f"审批状态 {approval.get('status')} 不能执行"}
    run = store.get_run(run_id)
    if run is None:
        raise store.NotFound(f"运行不存在: {run_id}")
    # 迟到/取消守卫：取消后不得触发写动作
    if not agent_controls.guard_late_result(run_id, None, step_id):
        return {**base, "ok": False, "executed": False,
                "execution_status": run.get("execution_status"),
                "http_status": 409,
                "message": "运行已取消或收尾，迟到批准不触发写动作"}
    ok_perm, perm_msg = _check_actor_permission(run, actor)
    if not ok_perm:
        return {**base, "ok": False, "executed": False,
                "execution_status": "not_requested", "http_status": 403,
                "message": perm_msg or "无执行权限"}
    action = _action_of(approval)
    if action_override is not None and (
            content_hash_of(action_override) != content_hash_of(action)):
        return {**base, "ok": False, "executed": False,
                "execution_status": "not_requested", "http_status": 409,
                "message": "执行动作超出批准范围，批准仅批准特定动作"}
    artifact = _artifact_of(approval)
    if artifact is not None and approval.get("artifact_version") is not None:
        if (int(artifact.get("version") or 0)
                != int(approval["artifact_version"])
                or (artifact.get("content_hash") or "")
                != (approval.get("artifact_hash") or "")):
            _mark_expired(approval, "content_changed")
            return {**base, "ok": False, "executed": False,
                    "execution_status": "not_requested", "http_status": 409,
                    "message": "内容已变化，需要重新确认"}
    bound_rv = approval.get("resource_version") or ""
    if bound_rv:
        current_rv = current_resource_version_value
        if current_rv is None:
            current_rv = current_resource_version(approval)
        if current_rv is not None and str(current_rv) != str(bound_rv):
            _mark_expired(approval, "resource_changed")
            return {**base, "ok": False, "executed": False,
                    "execution_status": "not_requested", "http_status": 412,
                    "message": "业务资源已变化，需要重新确认"}

    tool_name = _action_tool_name(action)
    art_hash = approval.get("artifact_hash") or artifact_hash(
        (artifact or {}).get("content"))
    if executor is not None:
        writer = lambda: executor(action, approval, artifact)  # noqa: E731
    else:
        writer = _default_writer(approval, action, artifact)
    if writer is None:
        _set_artifact_execution(approval.get("artifact_id"), "failed")
        _set_run_execution(run_id, "failed")
        return {**base, "ok": False, "executed": False,
                "execution_status": "failed", "http_status": 422,
                "message": f"不支持的审批动作类型: {tool_name}，已保留待处理"}

    receipts: list[dict] = []
    if isinstance(writer, tuple) and writer and writer[0] == "multi":
        targets = writer[1]
        statuses = []
        for target in targets:
            args = {"order_id": target.get("order_id"),
                    "anomaly_type": target.get("anomaly_type") or ""}
            key = agent_controls.idempotency_key_for(
                run_id, step_id, tool_name, args, art_hash)
            if attempt_nonce:
                key += f":{attempt_nonce}"
            out = agent_controls.guarded_write(
                key, lambda t=target: _write_anomaly_ticket(t),
                run_id, step_id, tool_name,
                agent_controls.args_hash_of(args))
            statuses.append(out["status"])
            value = out.get("result") or {}
            receipts.append({
                "order_id": target.get("order_id"),
                "status": out["status"],
                "ticket_id": value.get("ticket_id")
                if isinstance(value, dict) else None,
                "business_ref": {"type": "ticket",
                                 "id": value.get("ticket_id")
                                 if isinstance(value, dict) else None,
                                 "deep_link": "/support/tickets/"
                                 f"{value.get('ticket_id')}"
                                 if isinstance(value, dict)
                                 and value.get("ticket_id") else None},
                "error": out.get("error"),
            })
        if all(s == "succeeded" for s in statuses):
            final_status = "succeeded"
        elif any(s == "unknown" for s in statuses):
            final_status = "unknown"
        elif any(s == "running" for s in statuses):
            final_status = "unknown"
        else:
            final_status = "failed"
        business_ref = {"type": "ticket_batch", "receipts": receipts}
        executed = True
    else:
        args = {"action": action, "artifact_id": approval.get("artifact_id")}
        key = agent_controls.idempotency_key_for(
            run_id, step_id, tool_name, args, art_hash)
        if attempt_nonce:
            key += f":{attempt_nonce}"
        out = agent_controls.guarded_write(
            key, writer, run_id, step_id, tool_name,
            agent_controls.args_hash_of(args))
        final_status = out["status"]
        if final_status == "running":
            final_status = "unknown"
        executed = bool(out.get("executed"))
        value = out.get("result")
        business_ref = (value.get("business_ref")
                        if isinstance(value, dict) else None) or {
            "type": "approved_action", "tool": tool_name,
            "external_ref": out.get("external_ref")}
        receipts = [{"status": final_status, "result": value,
                     "business_ref": business_ref,
                     "error": out.get("error")}]

    if final_status == "succeeded":
        _set_artifact_execution(approval.get("artifact_id"), "succeeded",
                                business_ref)
        _set_run_execution(run_id, "succeeded")
        events.emit(run_id, "action.receipt",
                    {"approval_id": approval_id,
                     "artifact_id": approval.get("artifact_id"),
                     "receipts": receipts, "business_ref": business_ref,
                     "actor": _actor_name(actor), "external_send": False},
                    step_id=step_id)
        # 落 commit 完成点并清 pending_action，防执行线重复执行
        agent_checkpoint.mark_step_completed(
            run_id, step_id, side_effect="commit",
            step_output={"receipts": receipts})
        point_payload = (agent_checkpoint.restore_point(run_id)
                         or {}).get("payload") or {}
        if point_payload.get("pending_action") is not None:
            agent_checkpoint.save_run_checkpoint(run_id, "step_done", {
                **point_payload, "pending_action": None})
        return {**base, "ok": True, "executed": executed,
                "execution_status": "succeeded", "http_status": 200,
                "message": "", "receipts": receipts,
                "business_ref": business_ref}
    if final_status == "unknown":
        _set_artifact_execution(approval.get("artifact_id"), "unknown",
                                business_ref)
        _set_run_execution(run_id, "unknown")
        return {**base, "ok": False, "executed": executed,
                "execution_status": "unknown", "http_status": 202,
                "message": "写动作结果未知，已记录 unknown，不自动重发；"
                           "须先查询外部状态或人工核对",
                "receipts": receipts, "business_ref": business_ref}
    _set_artifact_execution(approval.get("artifact_id"), "failed",
                            business_ref)
    _set_run_execution(run_id, "failed")
    events.emit(run_id, "tool.failed",
                {"approval_id": approval_id, "tool": tool_name,
                 "receipts": receipts, "actor": _actor_name(actor)},
                step_id=step_id)
    return {**base, "ok": False, "executed": executed,
            "execution_status": "failed", "http_status": 200,
            "message": "写动作执行失败，已保留待处理",
            "receipts": receipts, "business_ref": business_ref}


def approve_and_execute(approval_id: str, actor: Any,
                        decision_req: Any = None, **execute_kwargs) -> dict:
    """校验→批准→执行的便捷入口（路由层可直接调用）。"""
    approval = store.get_approval(approval_id)
    if approval is None:
        raise store.NotFound(f"审批不存在: {approval_id}")
    ok, status, message = validate_decision(
        approval, decision_req or {"decision": "approve"})
    if not ok:
        return {"ok": False, "executed": False, "http_status": status,
                "message": message, "approval_id": approval_id,
                "run_id": approval["run_id"]}
    store.update_approval(approval_id, status="approved",
                          decided_by=_actor_name(actor),
                          decided_at=_now_iso())
    aid = approval.get("artifact_id")
    if aid and callable(getattr(store, "update_artifact_status", None)):
        store.update_artifact_status(aid, approval_status="approved",
                                     execution_status="pending")
    events.emit(approval["run_id"], "approval.decided",
                {"approval_id": approval_id, "decision": "approve",
                 "actor": _actor_name(actor)},
                step_id=approval.get("step_id"))
    result = execute_approved_action(approval_id, actor, **execute_kwargs)
    # M2 决策落账：审批通过的写决策 100% 登记（含 auto 模式标注，
    # actor=auto_approval_mode 时 approval.mode=auto）；失败隔离计数，
    # 不阻塞执行主链路。approval_id 唯一幂等防重放双登记。
    try:
        from . import decision_records
        fresh = store.get_approval(approval_id) or approval
        decision_records.register_from_approval_safe(
            fresh, decided_by=_actor_name(actor), decision="approve",
            execution_status=result.get("execution_status"),
            source="draft_approval")
    except Exception:
        pass
    return result


# ------------------------------------------------------------------ 驳回/编辑/过期
def reject_action(approval_id: str, actor: Any, reason: str = "") -> dict:
    """驳回：审批置 rejected，运行回 planning 重规划并派发。"""
    approval = store.get_approval(approval_id)
    if approval is None:
        raise store.NotFound(f"审批不存在: {approval_id}")
    if approval.get("status") != "pending":
        return {"ok": False, "http_status": 409,
                "message": "该审批已处理，不能重复决策",
                "approval_id": approval_id, "run_id": approval["run_id"]}
    approval = store.update_approval(
        approval_id, status="rejected", decided_by=_actor_name(actor),
        decided_at=_now_iso())
    aid = approval.get("artifact_id")
    if aid and callable(getattr(store, "update_artifact_status", None)):
        store.update_artifact_status(aid, approval_status="rejected")
    run_id = approval["run_id"]
    run = store.get_run(run_id)
    replanning = False
    if run and run.get("run_status") == RunStatus.waiting_approval.value:
        run = store.transition(
            run_id, RunStatus.planning, approval_status="rejected",
            event_type="approval.decided",
            event_payload={"approval_id": approval_id,
                           "decision": "reject", "reason": reason,
                           "actor": _actor_name(actor)})
        agent_controls._dispatch(run)
        replanning = True
    else:
        events.emit(run_id, "approval.decided",
                    {"approval_id": approval_id, "decision": "reject",
                     "reason": reason, "actor": _actor_name(actor)},
                    step_id=approval.get("step_id"))
        if callable(getattr(store, "update_run_meta", None)):
            store.update_run_meta(run_id, approval_status="rejected")
        run = store.get_run(run_id)
    return {"ok": True, "approval": approval, "run_id": run_id,
            "run_status": (run or {}).get("run_status"),
            "approval_status": "rejected", "replanning": replanning}


def edit_action(approval_id: str, actor: Any, edited_content: Any,
                reason: str = "") -> dict:
    """编辑：产新 artifact 版本，原批准失效并生成新审批，
    运行保持/回到 waiting_approval。"""
    approval = store.get_approval(approval_id)
    if approval is None:
        raise store.NotFound(f"审批不存在: {approval_id}")
    if approval.get("status") not in ("pending", "approved"):
        return {"ok": False, "http_status": 409,
                "message": "该审批已处理，不能编辑",
                "approval_id": approval_id, "run_id": approval["run_id"]}
    aid = approval.get("artifact_id")
    if not aid:
        return {"ok": False, "http_status": 422,
                "message": "该审批没有可编辑的产物",
                "approval_id": approval_id, "run_id": approval["run_id"]}
    run_id = approval["run_id"]
    store.update_approval(approval_id, status="expired",
                          decided_by=_actor_name(actor),
                          decided_at=_now_iso())
    events.emit(run_id, "approval.expired",
                {"approval_id": approval_id,
                 "reason": "superseded_by_edit", "detail": reason},
                step_id=approval.get("step_id"))
    new_artifact = store.revise_artifact(aid, edited_content)
    new_approval = store.create_approval(
        run_id, approval.get("step_id"), aid, _action_of(approval),
        risk_level=approval.get("risk_level") or "medium",
        resource_ref=approval.get("resource_ref") or "",
        resource_version=approval.get("resource_version") or "")
    run = store.get_run(run_id)
    if run and run.get("run_status") == RunStatus.running.value:
        run = store.transition(run_id, RunStatus.waiting_approval,
                               approval_status="pending",
                               event_type="approval.required",
                               event_payload={
                                   "approval_id": new_approval.get(
                                       "approval_id")
                                   or new_approval.get("id")})
    return {"ok": True, "approval": new_approval,
            "superseded_approval_id": approval_id,
            "artifact": new_artifact, "run_id": run_id,
            "run_status": (store.get_run(run_id) or {}).get("run_status"),
            "approval_status": "pending"}


# ------------------------------------------------------------ 批 7 D7/D9
# 决策记录统一落点：plan 确认（confirm_plan）与 waiting_input 答复
# （input_reply）以 action 类型双写 agent_approvals（agent_messages /
# plan 事件保留原流水与响应形态）。waiting_input 往返计数同落此表。

WAITING_INPUT_MAX_ROUNDS = 3


def waiting_input_max_rounds() -> int:
    """waiting_input 追问上限（D9）：默认 3，env 可配置调大/调小。"""
    import os
    try:
        return max(1, int(os.environ.get(
            "CP_WAITING_INPUT_MAX_ROUNDS", WAITING_INPUT_MAX_ROUNDS)))
    except ValueError:
        return WAITING_INPUT_MAX_ROUNDS


def record_run_decision(run_id: str, action_type: str, *,
                        decision: str = "approved",
                        decided_by: Any = "",
                        step_id: Optional[str] = None,
                        payload: Optional[dict] = None) -> Optional[dict]:
    """把一次非草稿类决策（confirm_plan / input_reply 等）落 approvals。

    以已决策终态直接落账（status=approved/rejected 等由 decision
    给出），decided_by/decided_at 与草稿审批同口径。create_approval
    的副作用（runs.approval_status 置 pending + approval.required
    事件）在此收口恢复：无其他 pending 审批时还原 run 的
    approval_status，避免决策记录污染草稿审批状态口径。
    """
    if not run_id:
        return None
    run = store.get_run(run_id)
    if run is None:
        return None
    prev_status = run.get("approval_status")
    action = {"action": action_type, "kind": action_type,
              "decision": decision, **dict(payload or {})}
    approval = store.create_approval(run_id, step_id or "", None, action,
                                     risk_level="low")
    if not approval:
        return None
    aid = approval.get("id") or approval.get("approval_id")
    status = "approved" if decision in ("approved", "confirm", "reply",
                                        "approve") else str(decision)
    out = store.update_approval(aid, status=status,
                                decided_by=_actor_name(decided_by),
                                decided_at=_now_iso())
    try:
        pending = [a for a in store.list_approvals(run_id) or []
                   if (a.get("status") or "") == "pending"]
        if not pending:
            store.update_run_meta(run_id, approval_status=prev_status)
    except Exception:
        pass
    return out


def waiting_input_rounds(run_id: str) -> int:
    """waiting_input 往返计数：input_reply 类 approvals 记录条数。"""
    if not run_id:
        return 0
    n = 0
    for a in store.list_approvals(run_id) or []:
        action = _action_of(a)
        if str(action.get("kind") or action.get("action") or "") == "input_reply":
            n += 1
    return n


def record_input_reply(run_id: str, *, decided_by: Any = "",
                       message_id: str = "", text: str = "") -> dict:
    """waiting_input 答复落 approvals 并返回最新往返计数（D7+D9）。"""
    approval = record_run_decision(
        run_id, "input_reply", decision="reply", decided_by=decided_by,
        payload={"message_id": message_id, "text": str(text or "")[:500]})
    rounds = waiting_input_rounds(run_id)
    return {"approval": approval, "rounds": rounds,
            "max_rounds": waiting_input_max_rounds(),
            "exhausted": rounds >= waiting_input_max_rounds()}


def _stale_candidates(run_id: Optional[str]) -> list[dict]:
    if run_id:
        return list(store.list_approvals(run_id) or [])
    lister = getattr(store, "list_all_approvals", None)
    if callable(lister):
        return list(lister() or [])
    # 真实 store 无全局列表接口：直查 agent_approvals 表（只读 id 列表，
    # 状态更新仍走 store.update_approval）。
    try:
        from . import db
        c = db.conn()
        try:
            rows = c.execute(
                "SELECT id FROM agent_approvals WHERE status='pending'"
                " AND expires_at IS NOT NULL AND expires_at < ?",
                (_now_iso(),)).fetchall()
        finally:
            c.close()
        out = []
        for r in rows:
            approval = store.get_approval(r[0])
            if approval:
                out.append(approval)
        return out
    except Exception:
        return []


def expire_stale_approvals(run_id: Optional[str] = None,
                           now: Optional[datetime] = None) -> int:
    """过期扫描：pending 且已过期的审批置 expired；运行在
    waiting_approval 时回 planning 重规划（过期批准不可执行）。"""
    count = 0
    for approval in _stale_candidates(run_id):
        if approval.get("status") != "pending":
            continue
        if not _is_expired(approval, now):
            continue
        _mark_expired(approval, "approval_expired")
        count += 1
        rid = approval["run_id"]
        run = store.get_run(rid)
        if run and run.get("run_status") == RunStatus.waiting_approval.value:
            run = store.transition(
                rid, RunStatus.planning, approval_status="expired",
                event_type="approval.expired",
                event_payload={"approval_id": approval.get("approval_id")
                               or approval.get("id"),
                               "reason": "approval_expired"})
            agent_controls._dispatch(run)
        elif callable(getattr(store, "update_run_meta", None)):
            store.update_run_meta(rid, approval_status="expired")
    return count


__all__ = [
    "validate_decision", "execute_approved_action", "approve_and_execute",
    "reject_action", "edit_action", "expire_stale_approvals",
    "register_resource_version_resolver", "current_resource_version",
]
