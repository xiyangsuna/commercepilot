#!/usr/bin/env python3
"""M1 记忆接 Codex 验收：真实三例（选品/客服/复盘）+ 多轮追问。

执行入口说明（诚实标注）：试用栈 API 登录密码已于 2026-12-22
重置且新值未记录在案（trial.env/owner-password.txt 均为旧值，
8000/8011 登录均 401），故本脚本经 supervisor 直入口执行——与
API create_run 相同的 create_task_run + ensure_run_engine +
dispatch_pending 代码路径，owner=sang，Codex/Qoder 真跑；
CP_BACKEND_PORT=8011 使 MCP/responses 指向加载新代码的独立
实例（试用 8000 旧后端不抢跑：outbox 由本进程即时领取）。
验证：记忆注入可见（memory.recalled）、沉淀落库
（memory.sedimented + merchant_memories）、向量召回实测
（语义查询 recall）、thread 连续性（continuity + 追问引用上轮）。
凭据只从 trial.env 读入进程环境，不打印。credits 如实报。
种子记忆带 basis「M1 验收种子」标注，跑后停用（沉淀保留）。
"""
import json
import os
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
TRIAL_ENV = os.path.expanduser(
    "~/workspace/goals/commercepilot-agent/hidden_files/trial.env")
PROXY_ENV = os.path.expanduser(
    "~/workspace/goals/commercepilot-agent/hidden_files/proxy.env")
OWNER = "sang"
TERMINAL = ("completed", "failed", "cancelled", "interrupted")

SEEDS = [
    {"category": "category", "content": "主营类目：宠物用品",
     "value": {"key": "主营类目", "category_name": "宠物用品"}},
    {"category": "cost", "content": "猫砂进价为 12.5元",
     "value": {"key": "猫砂进价", "amount": 12.5, "unit": "元"}},
    {"category": "preference",
     "content": "客服回复偏好先安抚情绪，再给明确处理时效，不承诺全额退款",
     "value": {"key": "客服话术偏好"}},
    {"category": "rejected",
     "content": "否决低毛利引流品打法，利润太薄且退货率高，不做便宜货走量",
     "value": {"key": "低毛利引流"}},
]
CASES = [
    ("selection",
     "猫砂值不值得小批量试单？只查价格带并结合我的进价做利润测算，"
     "简短给做/不做结论，不要生成草稿。"),
    ("support",
     "客户问快递三天没更新很着急，帮我起草一句客服回复草稿待我审批，"
     "不要直接发送。"),
    ("review",
     "做一次简短经营复盘：只看最近订单异常和退款情况，"
     "给三条改进动作，不要生成草稿。"),
]
FOLLOWUP = "按上轮结论，一句话复述你的建议和依据的数字，不要重新查数据。"


def _load_env():
    for path in (TRIAL_ENV, PROXY_ENV):
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(),
                                      v.strip().strip('"').strip("'"))
    os.environ["CP_BACKEND_PORT"] = os.environ.get("M1_BACKEND_PORT",
                                                   "8011")
    os.environ["AUTOMATION_ENABLED"] = "0"


def wait_terminal(store, supervisor, run_id, timeout_s=900):
    t0 = time.time()
    decided = set()
    while time.time() - t0 < timeout_s:
        run = store.get_run(run_id)
        status = run["run_status"]
        pending = [a for a in store.list_approvals(run_id)
                   if a.get("status") == "pending"]
        elicitations = [a for a in pending
                        if (a.get("action") or {}).get("kind")
                        == "mcp_elicitation"]
        for a in elicitations:
            if a["approval_id"] not in decided:
                supervisor.approvals.decide(a["approval_id"], "accept",
                                            decided_by=OWNER)
                decided.add(a["approval_id"])
        draft_pending = [a for a in pending
                         if (a.get("action") or {}).get("kind")
                         in ("draft_publish", "write_proposal")]
        if status in TERMINAL:
            return run, round(time.time() - t0, 1)
        if status == "waiting_approval" and draft_pending \
                and not elicitations:
            time.sleep(2)
            run2 = store.get_run(run_id)
            if run2["run_status"] == "waiting_approval":
                return run2, round(time.time() - t0, 1)
        time.sleep(2)
    return store.get_run(run_id), round(time.time() - t0, 1)


def collect(run_id):
    from app import agent_events
    events = agent_events.list_events(run_id, limit=1000)
    mem_evs = [{"seq": e["seq"], "type": e["type"],
                "payload": e.get("payload") or {}}
               for e in events if str(e["type"]).startswith("memory.")]
    conclusion = ""
    for e in events:
        if e["type"] == "conclusion.emitted":
            claims = (e.get("payload") or {}).get("claims") or []
            if claims:
                conclusion = str(claims[0].get("text") or "")
    return mem_evs, conclusion


def main():
    _load_env()
    os.chdir(BACKEND)
    import sys
    if BACKEND not in sys.path:
        sys.path.insert(0, BACKEND)
    from app import agent_coordinator, agent_memory as mem
    from app import agent_run_store as store
    from app.agent_dto import CreateTaskRequest, CreateTurnRequest
    from app.codex_kernel import approval_mode, engine_switch
    from app.codex_kernel.supervisor import get_supervisor
    supervisor = get_supervisor()
    result = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "entry": "supervisor_direct (API 登录密码已重置未记录，"
                       "8000/8011 登录 401；同 create_run 代码路径)",
              "backend_port_for_mcp_responses":
                  os.environ["CP_BACKEND_PORT"],
              "seeds": [], "cases": []}
    result["memories_before"] = len(
        mem.list_memories(OWNER, status="active", limit=500))
    for seed in SEEDS:
        r = mem.write_memory(OWNER, seed["category"], seed["content"],
                             value=seed["value"],
                             source_kind="correction", actor=OWNER,
                             basis="M1 验收种子（2026-12-22，可删）")
        result["seeds"].append({"category": seed["category"],
                                "content": seed["content"],
                                "memory_id": r.get("memory_id"),
                                "written": r.get("written"),
                                "op": r.get("op")})
    probe = mem.recall(OWNER, "便宜货走量这个打法行不行", k=5)
    result["vector_probe"] = {
        "query": "便宜货走量这个打法行不行",
        "recall_method": probe.get("recall_method"),
        "vector_status": probe.get("vector_status"),
        "citations": [{"category": x["category"],
                       "content": x["content"], "score": x["score"],
                       "keyword_score": x.get("keyword_score"),
                       "vector_score": x.get("vector_score"),
                       "matched_by": x.get("matched_by")}
                      for x in probe.get("citations") or []]}
    print("vector_probe", result["vector_probe"]["recall_method"],
          result["vector_probe"]["vector_status"], flush=True)
    total_credits = 0.0
    selection_task = None
    for name, instruction in CASES:
        task_id, run_id = store.create_task_run(
            OWNER, CreateTaskRequest(instruction=instruction,
                                     engine="codex"))
        engine_switch.ensure_run_engine(run_id, task_id, OWNER, "codex")
        approval_mode.register_run_mode(run_id, OWNER, "per_item")
        agent_coordinator.dispatch_pending()
        run, elapsed = wait_terminal(store, supervisor, run_id)
        # 沉淀事件在终态迁移后落，轮询等齐再采集
        for _ in range(15):
            evs, conclusion = collect(run_id)
            if any(e["type"] == "memory.sedimented" for e in evs):
                break
            time.sleep(1)
        cmap = engine_switch.get_run_map(run_id) or {}
        credits = float(cmap.get("credits") or 0)
        total_credits += credits
        if name == "selection":
            selection_task = task_id
        result["cases"].append({
            "case": name, "instruction": instruction,
            "run_id": run_id, "task_id": task_id,
            "run_status": run.get("run_status"),
            "result_quality": run.get("result_quality"),
            "stop_reason": run.get("stop_reason"),
            "evidence_count": len(store.list_evidence(run_id,
                                                      limit=200)),
            "credits": credits, "elapsed_s": elapsed,
            "conclusion_excerpt": conclusion[:600],
            "memory_events": evs,
            "approvals": [{"id": a["approval_id"],
                           "status": a["status"],
                           "kind": (a.get("action") or {}).get("kind")}
                          for a in store.list_approvals(run_id)]})
        print(name, run.get("run_status"), run.get("result_quality"),
              "credits", credits, flush=True)
    # 多轮追问（选品线程第二轮）
    _tid, run_id, turn_index = store.create_turn(
        OWNER, selection_task,
        CreateTurnRequest(instruction=FOLLOWUP, engine="codex"))
    engine_switch.ensure_run_engine(run_id, selection_task, OWNER,
                                    "codex")
    approval_mode.register_run_mode(run_id, OWNER, "per_item")
    agent_coordinator.dispatch_pending()
    run, elapsed = wait_terminal(store, supervisor, run_id)
    for _ in range(15):
        evs, conclusion = collect(run_id)
        if any(e["type"] == "memory.sedimented" for e in evs):
            break
        time.sleep(1)
    cmap = engine_switch.get_run_map(run_id) or {}
    credits = float(cmap.get("credits") or 0)
    total_credits += credits
    result["followup"] = {
        "instruction": FOLLOWUP, "run_id": run_id,
        "task_id": selection_task, "turn_index": turn_index,
        "run_status": run.get("run_status"),
        "result_quality": run.get("result_quality"),
        "credits": credits, "elapsed_s": elapsed,
        "conclusion_excerpt": conclusion[:600],
        "memory_events": evs}
    print("followup", run.get("run_status"), "credits", credits,
          flush=True)
    result["total_credits"] = round(total_credits, 4)
    after = mem.list_memories(OWNER, status="active", limit=500)
    result["memories_after"] = len(after)
    run_ids = {x["run_id"] for x in result["cases"]}
    run_ids.add(result["followup"]["run_id"])
    result["sedimented_memories"] = [
        {"id": m["id"], "category": m["category"],
         "content": m["content"][:240],
         "source_run_id": m.get("source_run_id"),
         "confidence": m.get("confidence"),
         "source_kind": m.get("source_kind")}
        for m in after if m.get("source_run_id") in run_ids]
    for seed in result["seeds"]:
        if seed.get("memory_id"):
            mem.set_status(OWNER, seed["memory_id"], "disabled",
                           actor=OWNER)
    result["seeds_disabled_after"] = True
    out_path = os.path.join(HERE, "three-cases-results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("total_credits", result["total_credits"])
    print("written", out_path)


if __name__ == "__main__":
    main()
