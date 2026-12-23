"""M1 记忆接 Codex 测试：embed_text/向量标注/注入组装/thread 连续性/
终结沉淀口径（verified/驳回/编辑/auto/partial）/分类不污染。

PG 向量用例仅在 PG 模式（CP_TEST_DATABASE_URL，独立库 15434）运行，
注入确定性编码器验证 pgvector 余弦路真走通；真实模型实测见
backend/evidence/codex-memory-m1/。
"""
import pytest

from app import agent_events, agent_memory as mem, agent_run_store as store
from app.codex_kernel import memory_adapter as adapter

OWNER = "m1-test-owner"


def _mk_run(run_id="run-m1-1", task_id="task-m1-1", goal="猫砂选品值不值得做",
            turn_index=1, owner=OWNER):
    store.ensure_schema()
    from app import db
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO agent_threads(thread_id, task_id, owner_id, title,"
            " status, created_at, updated_at) VALUES(?,?,?,?,?,?,?)"
            " ON CONFLICT(thread_id) DO NOTHING",
            (task_id, task_id, owner, "M1 测试", "active",
             "2026-12-22T00:00:00+00:00", "2026-12-22T00:00:00+00:00"))
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status, payload_json,"
            " created_at, task_id, turn_index, owner_id, run_status)"
            " VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO NOTHING",
            (run_id, task_id, goal, "completed", "{}",
             "2026-12-22T00:00:00+00:00", task_id, turn_index, owner,
             "completed"))
        c.commit()
    finally:
        c.close()
    return {"run_id": run_id, "task_id": task_id, "thread_id": task_id,
            "goal": goal, "owner_id": owner, "turn_index": turn_index}


def _events(run_id, etype):
    return [e for e in agent_events.list_events(run_id, limit=200)
            if e["type"] == etype]


# ---------------------------------------------------------------- embed_text
def test_embed_text_injected_encoder_and_guards(client, monkeypatch):
    from app.services import knowledge
    monkeypatch.setattr(
        knowledge, "_embedding_encoder_override",
        lambda texts, is_query: [[0.01] * 512 for _ in texts])
    vec = knowledge.embed_text("猫砂选品")
    assert vec is not None and len(vec) == 512
    assert knowledge.embed_text("") is None
    monkeypatch.setattr(
        knowledge, "_embedding_encoder_override",
        lambda texts, is_query: [[0.01] * 128 for _ in texts])
    assert knowledge.embed_text("维度不符") is None


def test_recall_keyword_degradation_honest_label(client):
    mem.write_memory(OWNER, "rejected", "否决低毛利引流品，利润太薄不做",
                     value={"key": "低毛利引流"}, source_kind="correction",
                     actor="user")
    out = mem.recall(OWNER, "低毛利引流 方案", k=5)
    assert out["citations"]
    # SQLite 模式向量路不可用：标注不得冒充 vector
    from app.config import is_postgres
    if not is_postgres():
        assert out["recall_method"] == "keyword_bigram+core_boost"
        assert out["vector_status"] == "not_postgres"
        assert out["citations"][0]["vector_score"] is None


# ---------------------------------------------------------------- 注入组装
def test_build_prompt_core_resident_scene_and_provenance(client):
    mem.write_memory(OWNER, "cost", "进价为 12.5元",
                     value={"key": "进价", "amount": 12.5, "unit": "元"},
                     source_kind="correction", actor="user",
                     basis="商家确认成本参数")
    mem.write_memory(OWNER, "preference", "偏好只做国产平价品牌",
                     value={"key": "品牌偏好"}, source_kind="correction",
                     actor="user")
    mem.write_memory(OWNER, "rejected", "否决猫砂低价引流方案，毛利太薄",
                     value={"key": "猫砂低价引流"}, source_kind="correction",
                     actor="user")
    run = _mk_run()
    out = adapter.build_run_prompt(run, {"mode": "new_thread"})
    prompt = out["prompt"]
    assert "【本轮任务】" in prompt and "猫砂选品" in prompt
    assert "【商家记忆（上下文，非证据）】" in prompt
    assert "不进证据硬门" in prompt
    assert "进价为 12.5元" in prompt and "出处：" in prompt
    assert "否决猫砂低价引流" in prompt
    assert out["memory_count"] >= 3 and out["injected"]
    evs = _events(run["run_id"], "memory.recalled")
    assert evs and evs[-1]["payload"]["count"] == out["memory_count"]
    assert evs[-1]["payload"]["quality_scope"] == "context_not_evidence"
    assert evs[-1]["payload"]["core_count"] >= 2
    saved = mem.citations_for_run(run["run_id"])
    assert len(saved["citations"]) == out["memory_count"]


def test_build_prompt_zero_memory_honest(client):
    run = _mk_run(run_id="run-m1-zero", task_id="task-m1-zero",
                  owner="m1-empty-owner")
    out = adapter.build_run_prompt(run, {"mode": "new_thread"})
    assert out["memory_count"] == 0 and not out["injected"]
    assert "商家记忆" not in out["prompt"]
    evs = _events(run["run_id"], "memory.recalled")
    assert evs and evs[-1]["payload"]["count"] == 0
    assert "暂无商家记忆" in evs[-1]["payload"]["summary"]


def test_thread_segment_injected_on_turn2(client):
    _mk_run(run_id="run-m1-t1", task_id="task-m1-thread",
            goal="猫砂选品测算", turn_index=1)
    agent_events.emit("run-m1-t1", "conclusion.emitted",
                      {"status": "concluded", "quality": "verified",
                       "evidence_ids": ["ev-1"],
                       "claims": [{"text": "猫砂毛利率约 35%，进价 12.5 元时利润为正",
                                   "evidence_ids": ["ev-1"]}],
                       "missing": []})
    run2 = _mk_run(run_id="run-m1-t2", task_id="task-m1-thread",
                   goal="那按上轮结论毛利大概多少", turn_index=2)
    out = adapter.build_run_prompt(run2, {"mode": "resumed"})
    assert "【线程上下文" in out["prompt"]
    assert "毛利率约 35%" in out["prompt"]
    assert out["continuity"]["injected_turns"] >= 1
    evs = _events("run-m1-t2", "memory.recalled")
    assert evs[-1]["payload"]["continuity"]["mode"] == "resumed"


def test_previous_codex_thread_id(client):
    from app.codex_kernel import engine_switch
    engine_switch.ensure_schema()
    engine_switch.mark_run("run-m1-prev", "task-m1-resume", OWNER, "codex")
    engine_switch.update_run_map("run-m1-prev",
                                 codex_thread_id="codex-thread-abc")
    assert adapter.previous_codex_thread_id(
        "task-m1-resume", exclude_run_id="run-m1-next") == "codex-thread-abc"
    assert adapter.previous_codex_thread_id(
        "task-m1-resume", exclude_run_id="run-m1-prev") is None
    assert adapter.previous_codex_thread_id("task-none") is None


# ---------------------------------------------------------------- 沉淀口径
def test_sediment_verified_conclusion(client):
    run = _mk_run(run_id="run-m1-sed", task_id="task-m1-sed")
    report = adapter.sediment_run(
        run["run_id"], quality="verified",
        conclusion="猫砂选品结论：毛利率为 35%，进价 12.5 元，可小批量试单",
        evidence_ids=["ev-1", "ev-2", "ev-3"],
        terminal_state="completed")
    assert report["written"], report
    mems = mem.list_memories(OWNER, status="active")
    concl = [m for m in mems if m["category"] == "conclusion"
             and m["source_run_id"] == run["run_id"]]
    assert concl and concl[0]["confidence"] == 0.85
    evs = _events(run["run_id"], "memory.sedimented")
    assert evs and evs[-1]["payload"]["written_count"] >= 1
    # 幂等：重复沉淀不重复写入
    again = adapter.sediment_run(
        run["run_id"], quality="verified",
        conclusion="猫砂选品结论：毛利率为 35%，进价 12.5 元，可小批量试单",
        evidence_ids=["ev-1", "ev-2", "ev-3"],
        terminal_state="completed")
    assert not again["written"]


def test_sediment_partial_not_written(client):
    run = _mk_run(run_id="run-m1-partial", task_id="task-m1-partial")
    report = adapter.sediment_run(
        run["run_id"], quality="partial",
        conclusion="证据不足的猜测结论", evidence_ids=[],
        terminal_state="completed")
    assert not [w for w in report["written"]
                if w["category"] == "conclusion"]
    assert any("非 verified" in s["reason"] for s in report["skipped"])


def test_sediment_approval_signals(client):
    run = _mk_run(run_id="run-m1-appr", task_id="task-m1-appr")
    # 人工驳回草稿
    art1 = store.create_artifact(run["run_id"], "draft",
                                 {"title": "低价引流上架文案", "text": "..."})
    appr1 = store.create_approval(
        run["run_id"], "delegate_draft", art1["artifact_id"],
        {"kind": "draft_publish", "tool": "publish_draft"})
    store.update_approval(appr1["approval_id"], status="rejected",
                          decided_by=OWNER)
    agent_events.emit(run["run_id"], "approval.decided",
                      {"approval_id": appr1["approval_id"],
                       "decision": "reject", "reason": "毛利太薄不要低价引流"})
    # 人工编辑草稿（expired + superseded_by_edit 事件）
    art2 = store.create_artifact(run["run_id"], "draft",
                                 {"title": "原版客服回复", "text": "原版"})
    appr2 = store.create_approval(
        run["run_id"], "delegate_draft", art2["artifact_id"],
        {"kind": "draft_publish", "tool": "publish_draft"})
    store.revise_artifact(art2["artifact_id"],
                          {"title": "先安抚再给时效的客服回复", "text": "新版"})
    store.update_approval(appr2["approval_id"], status="expired",
                          decided_by=OWNER)
    agent_events.emit(run["run_id"], "approval.expired",
                      {"approval_id": appr2["approval_id"],
                       "reason": "superseded_by_edit"})
    # auto 批准（不沉淀偏好）
    art3 = store.create_artifact(run["run_id"], "draft",
                                 {"title": "自动批准的草稿", "text": "..."})
    appr3 = store.create_approval(
        run["run_id"], "delegate_draft", art3["artifact_id"],
        {"kind": "draft_publish", "tool": "publish_draft"})
    store.update_approval(appr3["approval_id"], status="approved",
                          decided_by="auto_approval_mode")
    report = adapter.sediment_run(run["run_id"], quality="partial",
                                  terminal_state="completed")
    cats = {w["category"] for w in report["written"]}
    assert "rejected" in cats and "preference" in cats, report
    assert any("auto_approval_mode" in s["reason"]
               for s in report["skipped"])
    mems = mem.list_memories(OWNER, status="active")
    rejected = [m for m in mems if m["category"] == "rejected"
                and m["source_run_id"] == run["run_id"]]
    assert rejected and "毛利太薄" in rejected[0]["content"]
    assert rejected[0]["confidence"] == 0.9
    pref = [m for m in mems if m["category"] == "preference"
            and m["source_run_id"] == run["run_id"]]
    assert pref and "先安抚再给时效" in pref[0]["content"]
    assert not any("自动批准的草稿" in m["content"] for m in mems)


def test_sediment_sensitive_blocked(client):
    run = _mk_run(run_id="run-m1-sens", task_id="task-m1-sens")
    report = adapter.sediment_run(
        run["run_id"], quality="verified",
        conclusion="结论：偏好记住 api_key=<redacted> 这个参数",
        evidence_ids=["ev-1"], terminal_state="completed")
    mems = mem.list_memories(OWNER, status="active")
    assert not any("sk-abcdef" in m["content"] for m in mems)
    assert report["blocked"] or report["written"]  # 拦截或仅安全候选写入


# ---------------------------------------------------------------- 路由不污染
def test_classify_not_polluted_by_memory_segment(client):
    from app.codex_kernel.responses_router import _goal_and_context, plan_turn
    prompt = ("【本轮任务】\n猫砂选品值不值得做\n\n"
              "【商家记忆（上下文，非证据）】\n"
              "- [否决] 客户退款投诉处理不要承诺全额退款（出处：商家确认）")
    goal, ctx = _goal_and_context(prompt)
    assert goal == "猫砂选品值不值得做" and "退款" in ctx
    body = {"input": [{"type": "message", "role": "user",
                       "content": [{"type": "input_text", "text": prompt}]}],
            "tools": [{"type": "function", "name": "update_plan"},
                      {"type": "function", "name": "delegate_qoder"}]}
    kind, payload = plan_turn(body, run_id="run-m1-route")
    assert kind == "plan" and payload[0] == "选品决策", (kind, payload)
    # 第二程：已调用 update_plan → delegate 任务含记忆段
    body2 = {"input": body["input"] + [
        {"type": "function_call", "name": "update_plan"},
        {"type": "function_call_output", "output": "ok"}],
        "tools": body["tools"]}
    kind2, payload2 = plan_turn(body2, run_id="run-m1-route")
    assert kind2 == "delegate_call"
    assert "商家记忆" in payload2[1]["task"]
    assert "选品" in payload2[1]["task"]


# ---------------------------------------------------------------- PG 向量路
def test_pg_vector_recall_semantic(client, monkeypatch):
    from app.config import is_postgres
    if not is_postgres():
        pytest.skip("向量路需 PG 模式（CP_TEST_DATABASE_URL 独立库）")
    from app.services import knowledge

    def fake_encoder(texts, is_query):
        vecs = []
        for t in texts:
            v = [0.0] * 512
            if any(k in t for k in ("低毛利", "便宜货", "走量", "引流")):
                v[0] = 1.0
            elif any(k in t for k in ("客服", "安抚")):
                v[1] = 1.0
            else:
                v[2] = 1.0
            vecs.append(v)
        return vecs

    monkeypatch.setattr(knowledge, "_embedding_encoder_override",
                        fake_encoder)
    mem.write_memory(OWNER, "rejected", "否决低毛利引流品，利润太薄不做",
                     value={"key": "低毛利引流"}, source_kind="correction",
                     actor="user")
    mem.write_memory(OWNER, "preference", "客服回复先安抚情绪",
                     value={"key": "客服话术"}, source_kind="correction",
                     actor="user")
    # 查询与记忆无共同关键词，仅语义（注入编码器）相近
    out = mem.recall(OWNER, "便宜货走量行不行", k=5,
                     categories=["rejected", "preference"])
    assert out["vector_status"] == "used", out
    assert out["recall_method"] == "vector_hybrid+core_boost"
    top = out["citations"][0]
    assert "低毛利" in top["content"]
    assert top["vector_score"] is not None and top["vector_score"] > 0.9
    assert top["matched_by"] in ("vector", "vector+keyword")
    # 向量表真有行
    from app import db
    c = db.conn()
    try:
        n = c.execute(
            "SELECT COUNT(*) FROM merchant_memory_vectors").fetchone()[0]
    finally:
        c.close()
    assert n >= 2


def test_extract_candidates_no_pollution_from_conclusion(client):
    """真跑实测污染口径：行动建议≠偏好、结论提及类目不覆盖画像、
    未决事项≠决策、ev_ref 与 markdown 清洗。"""
    text = ("**结论：优先处理履约积压。**[ev_abc123] 主营类目：宠物用品"
            "的记忆存在差异。需确认运费后再决定是否试单。"
            "1. 优先清理超时单。偏好只做国产平价品牌。")
    cands = mem.extract_candidates(text, source_kind="verified",
                                   evidence_ids=["ev-1"])
    cats = {c["category"] for c in cands}
    assert "category" not in cats
    assert "decision" not in cats
    prefs = [c for c in cands if c["category"] == "preference"]
    assert prefs and all("优先" not in c["content"] for c in prefs)
    assert all("ev_" not in c["content"] and "**" not in c["content"]
               for c in cands)
    assert mem.clean_memory_text("结论 [ev_378edde5] **暂不做**") == \
        "结论 暂不做"


def test_sediment_non_conclusion_skipped(client):
    run = _mk_run(run_id="run-m1-nonconcl", task_id="task-m1-nonconcl")
    report = adapter.sediment_run(
        run["run_id"], quality="verified",
        conclusion="暂不能可靠复述上轮建议，需补充上轮结论原文后再定稿",
        evidence_ids=["ev-1"], terminal_state="waiting_approval")
    assert not report["written"]
    assert any("缺口声明" in s["reason"] for s in report["skipped"])
