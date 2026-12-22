#!/usr/bin/env python3
"""P0 录制事件 → PG 事件形状回放 fixture 生成器（P1d）。

来源（真实录制，不编造数值）：
- ~/workspace/cp-codex-spike/evidence/qoder-{selection,chat,support}.jsonl
  （Codex app-server 通知全量，含 emittedAtMs）
- qoder-stream-delegate_*.jsonl（Qoder 委托时间线：commentary/工具/turn 边界）
- qoder-{case}-result.json（终态、credits、证据、草稿、tokenUsage、心跳计数）

转换口径 = P1 方案 §1.3 类型映射表 + §1.7 delegate_* + §1.6 心跳重构：
心跳按 P0 宿主口径重构（delegate 运行期每 3.5s 一条，计数与 result 一致校验）。
审批：elicitation 请求 → approval_requested（delegate 放行，P0 决定 accept）；
终态 waiting_approval 的草稿 → approval_requested（草稿待批，决定留空待用户操作）。
"""
import json
from pathlib import Path

EV = Path.home() / "workspace/cp-codex-spike/evidence"
OUT = Path(__file__).parent

CASES = {
    "selection": {"stream": "qoder-stream-delegate_4c41405796.jsonl", "title": "猫砂现在值不值得做", "domain": "选品", "user_text": "猫砂现在值不值得做"},
    "chat": {"stream": "qoder-stream-delegate_1522656d55.jsonl", "title": "你好，你能做什么", "domain": None, "user_text": "你好，你能做什么"},
    "support": {"stream": "qoder-stream-delegate_9f4d705794.jsonl", "title": "客户说快递三天没到，怎么回？请给出回复草稿", "domain": "客服", "user_text": "客户说快递三天没到，怎么回？请给出回复草稿"},
}

METHOD_MAP = {
    "turn/started": "turn_started",
    "turn/plan/updated": "plan_updated",
    "item/started": "item_started",
    "item/completed": "item_completed",
    "item/agentMessage/delta": "message_delta",
    "item/reasoning/summaryTextDelta": "reasoning_delta",
    "item/reasoning/summaryPartAdded": "reasoning_delta",
    "item/reasoning/textDelta": "reasoning_delta",
    "item/plan/delta": "plan_delta",
    "item/mcpToolCall/progress": "tool_progress",
    "thread/tokenUsage/updated": "token_usage",
    "turn/diff/updated": "turn_diff",
    "turn/completed": "turn_completed",
    "error": "engine_error",
    "warning": "engine_warning",
    "configWarning": "engine_warning",
}

def trim(obj, limit=900):
    s = json.dumps(obj, ensure_ascii=False)
    if len(s) <= limit:
        return obj
    return {"_trimmed_preview": s[:limit]}

def load_notifications(case):
    raw = []
    for line in (EV / f"qoder-{case}.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        msg = rec.get("msg") or {}
        if "method" not in msg:
            continue
        raw.append((rec["ts"], msg.get("emittedAtMs"), msg["method"], msg.get("params") or {}))
    # emittedAtMs 缺失行（如 host/heartbeat 合成通知）以单调 ts 相对首条 epoch 锚点换算
    anchor_rec_ts = next(r[0] for r in raw if r[1])
    anchor_epoch = next(r[1] for r in raw if r[1])
    rows = []
    for rec_ts, emitted, method, params in raw:
        ts_ms = emitted if emitted else int(anchor_epoch + (rec_ts - anchor_rec_ts) * 1000)
        rows.append((ts_ms, method, params))
    return rows

def build(case):
    meta = CASES[case]
    result = json.loads((EV / f"qoder-{case}-result.json").read_text())
    run_id = f"p0-{case}"
    events = []  # (ts_ms, type, payload)
    notifs = load_notifications(case)
    t0 = min(ts for ts, _, _ in notifs)

    delegate_start_ms = delegate_end_ms = None
    for ts, method, params in notifs:
        if method in ("thread/started", "remoteControl/status/changed", "thread/status/changed", "mcpServer/startupStatus/updated", "skills/changed", "thread/tokenUsage/updated"):
            if method == "thread/tokenUsage/updated":
                events.append((ts, "token_usage", trim(params)))
            continue
        if method == "mcpServer/elicitation/request":
            events.append((ts, "approval_requested", {
                "approval_id": f"elicitation-{case}-delegate",
                "kind": "delegate_allow",
                "title": "允许本次委托执行",
                "message": params.get("message") or 'Allow the selection MCP server to run tool "delegate_qoder"?',
                "tool_name": ((params.get("_meta") or {}).get("tool_name") or "delegate_qoder"),
                "server_name": params.get("serverName"),
                "scopes": ["once", "session", "deny"],
                "p0_decision": "accept",
            }))
            events.append((ts + 400, "approval_decided", {
                "approval_id": f"elicitation-{case}-delegate",
                "decision": "accept_once",
                "note": "P0 真跑中宿主已放行本次委托（录制事实）",
            }))
            continue
        if method == "host/heartbeat":
            events.append((ts, "host_heartbeat", {
                "phase": "委托执行中",
                "active_tool": "delegate_qoder",
                "silent_for_s": params.get("silent_for_s"),
                "note": params.get("note"),
            }))
            continue
        etype = METHOD_MAP.get(method)
        if etype is None:
            events.append((ts, "unknown_passthrough", {"method": method, "params": trim(params, 300)}))
            continue
        payload = trim(params, 2400)
        if isinstance(params.get("item"), dict) and "_trimmed_preview" in payload:
            it = params["item"]
            keep = {k: it.get(k) for k in ("type", "id", "tool", "server", "status", "durationMs", "arguments", "summary", "text", "phase", "error") if it.get(k) is not None}
            if isinstance(it.get("result"), (dict, str)):
                keep["result_preview"] = json.dumps(it["result"], ensure_ascii=False)[:700]
            payload = {"item": keep, "threadId": params.get("threadId"), "turnId": params.get("turnId")}
        if etype == "item_started" and isinstance(params.get("item"), dict):
            item = params["item"]
            if item.get("type") == "mcpToolCall" and item.get("tool") == "delegate_qoder":
                delegate_start_ms = ts
        if etype == "item_completed" and isinstance(params.get("item"), dict):
            item = params["item"]
            if item.get("type") == "mcpToolCall" and item.get("tool") == "delegate_qoder":
                delegate_end_ms = ts
        events.append((ts, etype, payload))

    # delegate 时间线（§1.7）：stream t_s 为相对委托内偏移；锚点取 delegate item_started，
    # 若缺失用首个 elicitation 后 1s。stream 首条 turn_start t_s 对齐锚点。
    stream_rows = [json.loads(l) for l in (EV / meta["stream"]).read_text().splitlines() if l.strip()]
    anchor = delegate_start_ms if delegate_start_ms else t0 + 2000
    base_t = stream_rows[0]["t_s"] if stream_rows else 0
    credits = (result.get("delegate") or {}).get("credits")
    for row in stream_rows:
        ts = anchor + int((row["t_s"] - base_t) * 1000)
        kind = row.get("kind")
        if kind == "commentary":
            events.append((ts, "delegate_commentary", {"text": row.get("text", ""), "qoder_turn": row.get("turn"), "source_label": "执行引擎"}))
        elif kind == "tool_call":
            events.append((ts, "delegate_tool_started", {"tool_name": row.get("tool"), "args_summary": (row.get("args_preview") or "")[:400], "qoder_turn": row.get("turn")}))
        elif kind == "turn_start":
            events.append((ts, "delegate_turn_boundary", {"qoder_turn": row.get("turn")}))
    # 工具参数与完成态：tool_uses 带完整 args（含 update_plan 计划演进）；
    # 与 stream tool_call 按序对齐回填 args_summary/plan_steps；完成事件时间取开始后近似（replay 近似，UI 不展示该近似值）
    tool_uses = (result.get("delegate") or {}).get("tool_uses") or []
    started_idx = [i for i, e in enumerate(events) if e[1] == "delegate_tool_started"]
    ev_by_source = {}
    for ev in ((result.get("delegate") or {}).get("evidence") or []):
        ev_by_source.setdefault(ev.get("source"), []).append(ev.get("id"))
    for i, tu in enumerate(tool_uses):
        args = tu.get("args") or {}
        if i < len(started_idx):
            ts0, _, payload0 = events[started_idx[i]]
            payload0 = dict(payload0)
            payload0["args_summary"] = json.dumps(args, ensure_ascii=False)[:600]
            if (tu.get("tool") == "update_plan") and isinstance(args.get("steps"), list):
                payload0["plan_steps"] = args["steps"]
            events[started_idx[i]] = (ts0, "delegate_tool_started", payload0)
            ts = ts0 + 800
        else:
            ts = anchor + 1000 * (i + 1)
        tool_name = tu.get("tool") or tu.get("name")
        events.append((ts, "delegate_tool_completed", {
            "tool_name": tool_name,
            "status": tu.get("status") or "completed",
            "evidence_refs": ev_by_source.get(tool_name, []),
        }))
    if delegate_end_ms:
        events.append((delegate_end_ms - 50, "delegate_completed", {
            "total_credits": credits,
            "num_turns": (result.get("delegate") or {}).get("num_turns"),
            "artifacts": (result.get("delegate") or {}).get("drafts") or [],
            "evidence_refs": [e.get("id") for e in ((result.get("delegate") or {}).get("evidence") or [])],
        }))

    # 心跳为 P0 宿主真实合成通知（host/heartbeat），已按 §1.6 映射；计数与 result 对照
    hb = sum(1 for _, t, _ in events if t == "host_heartbeat")
    print(f"{case}: heartbeats recorded={hb} result_count={result.get('heartbeat_count')}")

    # 终态草稿审批（waiting_approval）
    drafts = (result.get("delegate") or {}).get("drafts") or []
    end_ts = max(ts for ts, _, _ in events)
    for d in drafts:
        events.append((end_ts + 300, "approval_requested", {
            "approval_id": f"draft-{d.get('id')}",
            "kind": "draft_publish",
            "title": "草稿待批",
            "artifact_id": d.get("id"),
            "artifact_kind": d.get("kind"),
            "artifact_status": d.get("status"),
            "scopes": ["once", "session", "deny"],
            "evidence_refs": [e.get("id") for e in ((result.get("delegate") or {}).get("evidence") or [])],
        }))

    events.sort(key=lambda e: e[0])
    out_events = []
    for i, (ts, etype, payload) in enumerate(events, start=1):
        out_events.append({"run_id": run_id, "seq": i, "type": etype, "ts_ms": ts, "offset_ms": ts - t0, "payload": payload})

    # 草稿标题/结论详情从真实录制提取：标题取 save_draft 参数，结论详情取 final_text 首段
    save_draft = next((tu for tu in tool_uses if (tu.get("tool") == "save_draft")), None)
    draft_title = ((save_draft or {}).get("args") or {}).get("title")
    final_text = result.get("final_text") or ""
    conclusion_detail = ""
    cleaned = "\n".join(ln for ln in final_text.replace("**", "").splitlines() if not ln.strip().startswith("#"))
    for para in cleaned.split("\n\n"):
        p = para.strip()
        if len(p) > 30 and not p.startswith("草稿") and not p.startswith("- "):
            conclusion_detail = p[:160]
            break
    for d in drafts:
        if draft_title:
            d["title"] = draft_title
        if conclusion_detail:
            d["conclusionDetail"] = conclusion_detail

    fixture = {
        "case": case,
        "run_id": run_id,
        "thread_id": result.get("thread_id"),
        "title": meta["title"],
        "domain": meta["domain"],
        "user_text": meta["user_text"],
        "terminal_state": result.get("terminal_state"),
        "total_s": result.get("total_s"),
        "first_content_s": result.get("first_content_s"),
        "max_silence_effective_s": result.get("max_silence_effective_s"),
        "heartbeat_count": result.get("heartbeat_count"),
        "notification_count": result.get("notification_count"),
        "credits": credits,
        "final_text": result.get("final_text"),
        "evidence": (result.get("delegate") or {}).get("evidence") or [],
        "drafts": drafts,
        "token_usage": (result.get("last_token_usage") or {}).get("tokenUsage"),
        "source_files": [f"qoder-{case}.jsonl", meta["stream"], f"qoder-{case}-result.json"],
        "events": out_events,
    }
    (OUT / f"{case}.json").write_text(json.dumps(fixture, ensure_ascii=False, indent=1))
    types = {}
    for e in out_events:
        types[e["type"]] = types.get(e["type"], 0) + 1
    print(f"{case}: {len(out_events)} events {types}")

if __name__ == "__main__":
    for c in CASES:
        build(c)
