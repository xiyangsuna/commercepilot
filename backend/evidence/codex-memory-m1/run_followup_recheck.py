#!/usr/bin/env python3
"""M1 追问复验：首轮追问因上轮 ev_ref 被 Critic 打回且重做丢上下文
而失败，修复（注入去 ev_ref + 重做带上下文段）后同线程再追问一轮。"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from run_three_cases import (FOLLOWUP, OWNER, _load_env, collect,
                             wait_terminal)

TASK_ID = "task_350fbd0103554241"  # 首轮选品线程


def main():
    _load_env()
    backend = os.path.dirname(os.path.dirname(HERE))
    os.chdir(backend)
    sys.path.insert(0, backend)
    from app import agent_coordinator, agent_events
    from app import agent_run_store as store
    from app.agent_dto import CreateTurnRequest
    from app.codex_kernel import approval_mode, engine_switch
    from app.codex_kernel.supervisor import get_supervisor
    supervisor = get_supervisor()
    _tid, run_id, turn_index = store.create_turn(
        OWNER, TASK_ID,
        CreateTurnRequest(instruction=FOLLOWUP, engine="codex"))
    engine_switch.ensure_run_engine(run_id, TASK_ID, OWNER, "codex")
    approval_mode.register_run_mode(run_id, OWNER, "per_item")
    agent_coordinator.dispatch_pending()
    run, elapsed = wait_terminal(store, supervisor, run_id)
    # 沉淀事件在终态后落，轮询等齐再采集
    for _ in range(15):
        evs, conclusion = collect(run_id)
        if any(e["type"] == "memory.sedimented" for e in evs):
            break
        time.sleep(1)
    cmap = engine_switch.get_run_map(run_id) or {}
    result = {
        "instruction": FOLLOWUP, "run_id": run_id, "task_id": TASK_ID,
        "turn_index": turn_index, "run_status": run.get("run_status"),
        "result_quality": run.get("result_quality"),
        "credits": float(cmap.get("credits") or 0),
        "elapsed_s": elapsed,
        "conclusion_excerpt": conclusion[:600],
        "memory_events": evs,
        "critic_rejected_count": sum(
            1 for e in agent_events.list_events(run_id, limit=1000)
            if e["type"] == "critic_rejected"),
    }
    out = os.path.join(HERE, "followup-recheck.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(result["run_status"], result["result_quality"],
          "credits", result["credits"],
          "critic_rejected", result["critic_rejected_count"])
    print("conclusion:", conclusion[:300])


if __name__ == "__main__":
    main()
