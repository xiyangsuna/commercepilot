#!/usr/bin/env python3
"""前端可见延迟模拟：把审计录得的 SSE 到达流喂给 live/client.ts 的
ingest/flushBuffer 逻辑复刻（命名事件注册表过滤 + seq 保序缓冲 +
3s 缺口超时跳过 + 快照信号），量化用户实际看到事件的时刻与额外延迟。

复刻依据：frontend/src/live/client.ts RUN_EVENT_TYPES / ingest /
flushBuffer / GAP_TIMEOUT_MS=3000。EventSource 语义：未注册的命名
事件不触发任何监听器（等价于从未到达前端）。
"""
import json
import os
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))

REGISTERED = {
    'run.queued', 'run.started', 'run.completed', 'run.failed',
    'run.paused', 'run.cancelled', 'run.interrupted', 'run.degraded',
    'input.required', 'input.received', 'input.auto_filled',
    'clarification.timeout', 'step.blocked', 'step.skipped',
    'plan.created', 'plan.confirmed', 'plan.revised',
    'agent.delegated', 'agent.started', 'agent.completed', 'agent.handoff',
    'tool.started', 'tool.progress', 'tool.completed', 'tool.failed',
    'tool.outcome_unknown', 'tool.cancelled',
    'evidence.added', 'evidence.gap_diagnosed', 'evidence.repair_attempted',
    'evidence.repaired', 'evidence.action_required', 'critic.completed',
    'reflection.round', 'reflection.completed',
    'requery', 'requery.requested', 'requery.completed', 'requery.failed',
    'critic.challenge', 'critic.revision', 'critic.revised',
    'conclusion.created', 'conclusion.ready', 'run.conclusion',
    'approval.required', 'approval.decided', 'approval.expired',
    'artifact.created', 'artifact.revised', 'action.receipt',
    'budget.updated',
    'message.delta', 'message.completed', 'message.final',
    'steer.received', 'steer.applied', 'steer.rejected',
    'session_grant.created', 'session_grant.revoked', 'session_grant.used',
    'route.planned', 'route.switched', 'route.attempted', 'route.exhausted',
}
GAP_TIMEOUT = 3.0
CONTENT_TYPES = {
    "plan.created", "plan.revised", "plan.confirmed", "plan.round",
    "tool.started", "tool.progress", "tool.completed", "tool.failed",
    "message.delta", "reflection.round", "requery.started",
    "critic.challenge", "critic.revision", "critic.completed",
    "conclusion.emitted", "evidence.added", "evidence.gap_diagnosed",
    "evidence.repair_attempted", "evidence.repaired",
    "evidence.action_required", "route.planned", "route.switched",
    "route.attempted", "route.exhausted", "input.required",
    "input.auto_filled", "approval.required", "artifact.created",
    "artifact.revised", "agent.delegated", "agent.started",
    "agent.completed", "agent.handoff", "step.blocked", "step.skipped",
    "run.completed", "run.failed", "action.receipt", "decider.decision",
}


def simulate(events):
    """events: 审计记录（arrival_s, seq, type）。返回前端可见流。"""
    visible = []          # {seq,type,arrival_s,visible_s,added_delay_s}
    dropped = []          # 未注册被 EventSource 吞掉
    snapshot_signals = 0
    buffer = {}           # seq -> event
    expected = 0
    gap_since = None      # 缓冲卡住起始时刻（模拟 setTimeout 3s）
    last_delivered = 0

    def flush(now):
        nonlocal expected, gap_since, snapshot_signals, last_delivered
        while expected in buffer:
            ev = buffer.pop(expected)
            expected += 1
            last_delivered = ev["seq"]
            visible.append({
                "seq": ev["seq"], "type": ev["type"],
                "arrival_s": ev["arrival_s"], "visible_s": round(now, 3),
                "added_delay_s": round(now - ev["arrival_s"], 3),
            })
        if buffer:
            if gap_since is None:
                gap_since = now
        else:
            gap_since = None

    def maybe_gap_timeout(now):
        nonlocal expected, gap_since, snapshot_signals
        while buffer and gap_since is not None and now - gap_since >= GAP_TIMEOUT:
            fire_at = gap_since + GAP_TIMEOUT
            snapshot_signals += 1
            smallest = min(buffer)
            if smallest > expected:
                expected = smallest
            gap_since = None
            flush(fire_at)

    for ev in events:
        now = ev["arrival_s"]
        maybe_gap_timeout(now)
        if ev["type"] not in REGISTERED:
            dropped.append({"seq": ev["seq"], "type": ev["type"],
                            "arrival_s": now})
            continue
        seq = ev["seq"] or 0
        if seq <= 0:
            visible.append({"seq": seq, "type": ev["type"],
                            "arrival_s": now, "visible_s": now,
                            "added_delay_s": 0.0})
            continue
        if expected == 0:
            expected = seq
        if seq < expected:
            continue  # 回退/重复：复刻忽略分支（本数据无此情形）
        if seq in buffer:
            continue
        buffer[seq] = ev
        flush(now)
    # 流结束：剩余缓冲按缺口超时逐轮放行
    end = events[-1]["arrival_s"] if events else 0.0
    guard = 0
    while buffer and guard < 1000:
        guard += 1
        if gap_since is None:
            gap_since = end
        end = gap_since + GAP_TIMEOUT
        snapshot_signals += 1
        smallest = min(buffer)
        if smallest > expected:
            expected = smallest
        gap_since = None
        flush(end)

    delays = [v["added_delay_s"] for v in visible]
    vis_content = [v for v in visible if v["type"] in CONTENT_TYPES]
    raw_content = [e for e in events if e["type"] in CONTENT_TYPES]
    from collections import Counter
    return {
        "dropped_count": len(dropped),
        "dropped_by_type": dict(Counter(d["type"] for d in dropped)),
        "dropped_seqs": [d["seq"] for d in dropped],
        "snapshot_signals": snapshot_signals,
        "visible_count": len(visible),
        "added_delay_p50_s": round(statistics.median(delays), 2) if delays else None,
        "added_delay_p95_s": round(sorted(delays)[int(0.95 * (len(delays) - 1))], 2) if delays else None,
        "added_delay_max_s": round(max(delays), 2) if delays else None,
        "events_delayed_over_1s": sum(1 for d in delays if d > 1),
        "events_delayed_over_2p9s": sum(1 for d in delays if d > 2.9),
        "first_visible_content_s": vis_content[0]["visible_s"] if vis_content else None,
        "first_visible_content_type": vis_content[0]["type"] if vis_content else None,
        "first_raw_content_s": raw_content[0]["arrival_s"] if raw_content else None,
        "visible_stream": visible,
    }


def main():
    out = {}
    for tid in ("T1-selection", "T2-support", "T3-review", "T4-long"):
        path = os.path.join(HERE, f"{tid}.json")
        if not os.path.exists(path):
            print(tid, "skip (no record)")
            continue
        rec = json.load(open(path))
        sim = simulate(rec["events"])
        out[tid] = {k: v for k, v in sim.items() if k != "visible_stream"}
        out[tid]["visible_stream"] = sim["visible_stream"]
        print(f"{tid}: dropped={sim['dropped_count']} {sim['dropped_by_type']} "
              f"snapshot_signals={sim['snapshot_signals']} "
              f"delay_p50={sim['added_delay_p50_s']} p95={sim['added_delay_p95_s']} "
              f"max={sim['added_delay_max_s']} >2.9s={sim['events_delayed_over_2p9s']} "
              f"first_visible_content={sim['first_visible_content_s']}s "
              f"({sim['first_visible_content_type']}) raw={sim['first_raw_content_s']}s")
    with open(os.path.join(HERE, "frontend-visible.json"), "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
