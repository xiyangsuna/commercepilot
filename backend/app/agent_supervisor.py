"""Supervisor：目标理解/计划/委派/执行编排（方案 §6.3/§6.4）。

职责：LLM 结构化规划（失败有限修复）或确定性规则计划 → 服务端
校验（授权交集/资源受权/审批门/预算）→ 按拓扑委派专家子任务
（step 即子运行，child_run_id=f"{run_id}:{step_id}"，上下文隔离）
→ 工具统一网关取证 → Critic 校验 → 产物 → 受控动作审批 →
checkpoint 恢复。持久化与事件经 agent_run_store / agent_events
契约（底座线实现）；本模块不自建平行存储。
"""
from __future__ import annotations

import json
import re
import threading

def _resilience_executor_kwargs() -> dict:
    from . import agent_resilience_admin
    return agent_resilience_admin.executor_kwargs()


from .agent_dto import (Plan, PlanStep, ResultQuality, RunStatus, SideEffect,
                        BudgetSpec, can_transition, content_hash_of)

# 测试可注入的底座替身（生产走真实模块导入）
STORE = None
EVENTS = None


def _store():
    if STORE is not None:
        return STORE
    from . import agent_run_store
    return agent_run_store


def _events():
    if EVENTS is not None:
        return EVENTS
    from . import agent_events
    return agent_events


class _PauseRequested(Exception):
    pass


class _CancelRequested(Exception):
    pass


class _BudgetExceeded(Exception):
    pass


class _ReplanRequested(Exception):
    """思考层重规划信号：假设被新证据推翻，受影响步须版本化重规划。

    在步边界（begin_step）抛出，_execute_run_impl 捕获后经 replan()
    重规划受影响步骤并重入执行；每运行至多 2 次（防循环）。
    """

    def __init__(self, affected_step_ids, reason="assumption_refuted"):
        super().__init__(reason)
        self.affected_step_ids = list(affected_step_ids or [])
        self.reason = reason


# ---------------------------------------------------------------- run 读取

def _as_dict(v) -> dict:
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip():
        try:
            out = json.loads(v)
            return out if isinstance(out, dict) else {}
        except Exception:
            return {}
    return {}


def _instruction(run: dict) -> str:
    return run.get("instruction") or run.get("goal") or run.get("question") or ""


def _context(run: dict) -> dict:
    snap = _as_dict(run.get("config_snapshot"))
    payload = _as_dict(run.get("payload"))
    return (_as_dict(run.get("context") or run.get("context_json"))
            or _as_dict(snap.get("context")) or _as_dict(payload.get("context")))


def _constraints(run: dict) -> dict:
    snap = _as_dict(run.get("config_snapshot"))
    payload = _as_dict(run.get("payload"))
    c = (_as_dict(run.get("constraints") or run.get("constraints_json"))
         or _as_dict(snap.get("constraints"))
         or _as_dict(payload.get("constraints")))
    return {"allow_external_send": bool(c.get("allow_external_send")),
            "allow_purchase": bool(c.get("allow_purchase")),
            "allow_listing": bool(c.get("allow_listing")),
            "forbidden_actions": c.get("forbidden_actions") or [],
            "llm_only": bool(c.get("llm_only"))}


def _run_dry_run(run: dict) -> bool:
    """run 级 dry_run 标志（Freefall dry-run 安全门映射）：run/context/
    constraints 任一显式 true 即生效；其次 CP_DRY_RUN 全局默认。
    dry-run 下所有 commit 工具只产预览 artifact、零副作用。"""
    if run.get("dry_run") is True:
        return True
    for src in (_context(run), _as_dict(run.get("constraints")
                                       or run.get("constraints_json"))):
        if src.get("dry_run") is True:
            return True
    try:
        from .config import dry_run_default
        return dry_run_default()
    except Exception:
        return False


def _budget(run: dict) -> BudgetSpec:
    b = _as_dict(run.get("budget") or run.get("budget_json"))
    try:
        return BudgetSpec(**{k: v for k, v in b.items()
                             if k in BudgetSpec.model_fields})
    except Exception:
        return BudgetSpec()


def _status(run: dict) -> RunStatus:
    try:
        return RunStatus(run.get("run_status") or run.get("status") or "queued")
    except Exception:
        return RunStatus.queued


def _emit(run_id, etype, payload, step_id=None, agent_role=None):
    _events().emit(run_id, etype, payload, step_id=step_id,
                   agent_role=agent_role)
    _note_event_emitted(run_id, etype)


# ------------------------------------------------------------ 静默心跳
# 2026-12-18 验收修复：模型路径全程静默看门狗——任一阶段（意图
# 采样/快速通道缓冲/主循环采样与工具执行）事件间隔达阈值即下发
# message.status 心跳（带真实阶段与已等待秒数），保证最大静默
# ≤6s；首内容由意图前 plan.phase+plan.preview 保证 ≤2s。
_HEARTBEAT_INTERVAL_S = 4.0
_LAST_EVENT: dict = {}
_LAST_EVENT_LOCK = threading.Lock()
_TERMINAL_EVENT_TYPES = ("run.completed", "run.failed", "run.cancelled")


def _note_event_emitted(run_id, etype):
    if not run_id:
        return
    import time as _time
    with _LAST_EVENT_LOCK:
        _LAST_EVENT[run_id] = (_time.monotonic(), etype)


def _last_event(run_id):
    with _LAST_EVENT_LOCK:
        return _LAST_EVENT.get(run_id)


# 首内容快发登记：execute 入口已发 plan.phase/preview 的 run，
# 后续路径（模型路径/build_plan）据此去重，不重复发里程碑
_FIRST_CONTENT_EMITTED: set = set()


def _first_content_emitted(run_id) -> bool:
    return run_id in _FIRST_CONTENT_EMITTED


def _emit_first_content(run, run_id) -> None:
    """新 run 首内容：plan.phase 里程碑 + plan.preview 草稿。

    在执行入口慢段（版本钉住/模型解析，实测合计约 2.7s）之前
    下发，保证首内容 ≤2s；后续路径经 _first_content_emitted
    去重。摘要为确定性文案（新 run 证据/步数均为 0，不编造）。
    """
    import time as _time
    if not run_id or run_id in _FIRST_CONTENT_EMITTED:
        return
    _FIRST_CONTENT_EMITTED.add(run_id)
    _emit_plan_phase(
        run_id, "context_ready", _time.monotonic(),
        stage="intent", label="正在识别意图",
        goal_summary=_instruction(run)[:80],
        stage_summary="已读 0 条证据，已完成 0 步，"
                      "正在识别意图（已等待 0s）")
    _emit_plan_preview(run, run_id)


class _RunHeartbeat:
    """静默心跳线程：事件间隔 ≥阈值时发 message.status（真实等待秒数）。

    stage/label 由编排层随阶段更新（intent/fast_path/model_loop）；
    终态事件后自动停发。心跳只报确定性状态（阶段+等待秒数+
    stage_summary），不编造推理内容。
    """

    def __init__(self, run_id, selection=None):
        self.run_id = run_id
        self.selection = selection or {}
        self._stop = threading.Event()
        self._thread = None
        self._stage = "intent"
        self._label = "正在识别意图"
        self._stage_t0 = None

    def set_stage(self, stage, label):
        import time as _time
        self._stage = stage
        self._label = label
        self._stage_t0 = _time.monotonic()

    def set_selection(self, selection):
        if selection:
            self.selection = selection

    def start(self):
        import time as _time
        if self._thread is not None:
            return
        self._stage_t0 = _time.monotonic()
        self._thread = threading.Thread(
            target=self._loop, daemon=True,
            name=f"heartbeat-{str(self.run_id)[:8]}")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _loop(self):
        import time as _time
        while not self._stop.wait(0.25):
            try:
                last = _last_event(self.run_id)
                if last is None:
                    continue
                last_ts, last_type = last
                if last_type in _TERMINAL_EVENT_TYPES:
                    return
                silence = _time.monotonic() - last_ts
                if silence < _HEARTBEAT_INTERVAL_S:
                    continue
                # 发射前复检：终态事件已落账则停发，防终态后多一条
                # 心跳事件（入口心跳覆盖收尾段后的竞态窗口收窄）
                _again = _last_event(self.run_id)
                if _again is None or _again[0] != last_ts or \
                        _again[1] in _TERMINAL_EVENT_TYPES:
                    continue
                stage_elapsed = _time.monotonic() - (
                    self._stage_t0 or last_ts)
                _emit(self.run_id, "message.status", {
                    "status": "waiting", "streaming": False,
                    "phase": self._stage,
                    "elapsed_s": round(stage_elapsed, 1),
                    "silence_s": round(silence, 1),
                    "stage_summary": _stage_summary(
                        self.run_id, self._stage,
                        round(stage_elapsed, 1)),
                    "note": f"{self._label}"
                            f"（已等待 {stage_elapsed:.0f}s）",
                    "model": self.selection.get("model_label") or "",
                    "stream_mode": self.selection.get(
                        "stream_mode") or ""},
                    agent_role="Supervisor")
            except Exception:
                continue


# 入口心跳登记：execute 入口即启动，覆盖版本钉住/模型解析等
# 首内容之后、意图采样之前的慢段（此前心跳只在模型路径内启动，
# 入口慢段约 10s 无心跳覆盖，最大静默破 6s 基线）。模型路径
# 经登记复用同一心跳；_execute_run_locked 收尾统一停止。
_RUN_HEARTBEATS: dict = {}
_RUN_HEARTBEATS_LOCK = threading.Lock()


def _entry_heartbeat(run_id, selection=None):
    """取或建入口心跳（已启动则复用，selection 非空时刷新口径）。"""
    if not run_id:
        return None
    with _RUN_HEARTBEATS_LOCK:
        hb = _RUN_HEARTBEATS.get(run_id)
        if hb is None:
            hb = _RunHeartbeat(run_id, selection)
            _RUN_HEARTBEATS[run_id] = hb
            hb.start()
        elif selection:
            hb.set_selection(selection)
        return hb


def _stop_entry_heartbeat(run_id):
    with _RUN_HEARTBEATS_LOCK:
        hb = _RUN_HEARTBEATS.pop(run_id, None)
    if hb is not None:
        hb.stop()


def _transition(run_id, to: RunStatus, **kw) -> bool:
    """合法迁移才执行；非法迁移返回 False（不硬闯状态机）。

    DB 冲突类失败重试一次；终态迁移仍失败时直写终态兜底
    （mark_run_terminal_direct），保证运行有界终止不悬挂；
    语义类拒绝（非法迁移/版本冲突/fencing）不重试不直写。
    """
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        return False
    cur = _status(run)
    if cur == to:
        return True

    def _do_transition(target_value):
        import time as _time
        try:
            store.transition(run_id, target_value, **kw)
        except Exception as e:
            _semantic = tuple(
                t for t in (getattr(store, "InvalidTransition", None),
                            getattr(store, "VersionConflict", None),
                            getattr(store, "FencingError", None),
                            getattr(store, "RunTerminalError", None),
                            getattr(store, "NotFound", None)) if t)
            if _semantic and isinstance(e, _semantic):
                raise
            _time.sleep(0.1)
            store.transition(run_id, target_value, **kw)

    try:
        if not can_transition(cur, to):
            # 经中间态补齐常见路径（queued→planning→running 等）
            paths = {(RunStatus.queued, RunStatus.running):
                     [RunStatus.planning, RunStatus.running],
                     (RunStatus.planning, RunStatus.paused):
                     [RunStatus.running, RunStatus.pausing, RunStatus.paused],
                     (RunStatus.running, RunStatus.paused):
                     [RunStatus.pausing, RunStatus.paused],
                     (RunStatus.running, RunStatus.cancelled):
                     [RunStatus.cancelling, RunStatus.cancelled],
                     (RunStatus.waiting_approval, RunStatus.completed):
                     [RunStatus.running, RunStatus.completed],
                     (RunStatus.waiting_input, RunStatus.running):
                     [RunStatus.planning, RunStatus.running],
                     # 澄清超时按假设收尾：waiting_input 经 planning 直接完成
                     (RunStatus.waiting_input, RunStatus.completed):
                     [RunStatus.planning, RunStatus.completed],
                     (RunStatus.waiting_approval, RunStatus.completed):
                     [RunStatus.running, RunStatus.completed],
                     (RunStatus.paused, RunStatus.completed):
                     [RunStatus.running, RunStatus.completed]}
            path = paths.get((cur, to))
            if not path:
                return False
            for mid in path:
                _do_transition(mid.value)
            return True
        _do_transition(to.value)
        return True
    except Exception as e:
        if to in (RunStatus.completed, RunStatus.failed,
                  RunStatus.cancelled):
            try:
                marked = store.mark_run_terminal_direct(
                    run_id, to.value,
                    stop_reason=str(kw.get("stop_reason") or
                                    "transition_failed_direct"),
                    error=f"{type(e).__name__}: {str(e)[:200]}")
            except Exception:
                marked = False
            if marked:
                return True
        raise


# ---------------------------------------------------------------- 授权

def _registered_tools() -> set:
    from . import tools_robust
    names = {s["name"] for s in tools_robust.list_specs()}
    try:
        from .agent_loops import LOOP_TOOL_NAMES
        names |= LOOP_TOOL_NAMES
    except Exception:
        pass
    return names


def _agent_whitelist(role: str):
    """Agent 白名单：tools_registry 允许表 ∪ 网关规格 permission_scope。"""
    if role == "Supervisor":
        return None
    allowed = set()
    try:
        from .agents.tools_registry import AGENT_TOOL_ALLOWLIST
        allowed |= set(AGENT_TOOL_ALLOWLIST.get(role) or [])
    except Exception:
        pass
    try:
        from . import tools_robust
        for spec in tools_robust.list_specs():
            if role in (spec.get("permission_scope") or []):
                allowed.add(spec["name"])
    except Exception:
        pass
    return allowed


def _suite_tools(run: dict):
    snap = _as_dict(run.get("config_snapshot"))
    suite_id = (run.get("suite_id") or snap.get("suite_id")
                or _context(run).get("suite_id"))
    if not suite_id:
        return None
    try:
        from .services.task_center import get_suite
        suite = get_suite(suite_id)
        if suite:
            return set(suite.get("tools") or [])
    except Exception:
        pass
    return None


def _user_task_tools(run: dict, authorized_tools=None) -> set:
    if authorized_tools is not None:
        return set(authorized_tools)
    declared = run.get("authorized_tools") or _context(run).get("authorized_tools")
    if declared:
        return set(declared)
    return _registered_tools()


def validate_plan(plan, run: dict = None, authorized_tools: set = None,
                  authorized_resource_ids: set = None) -> list:
    """计划服务端校验（方案 §6.3）：返回错误列表，空=通过。

    - DAG 无环/依赖可满足（Plan 模型已校验，此处复检工具存在性）；
    - 工具 ∈ 用户权限∩任务范围∩套件∩Agent 白名单；
    - resource_ids ⊆ 受权资源（用户选择 ∪ 受权查询结果）；
    - commit 步骤必须 approval_required=True；
    - 预算分配总和不超 run 预算。

    plan 可为 Plan 或 dict（路由层传 dict）；authorized_* 缺省时
    从 run 推导（用户/任务工具集与受权资源）。
    """
    errors = []
    run = run or {}
    if isinstance(plan, dict):
        try:
            plan = Plan.model_validate(plan)
        except Exception as e:
            return [f"计划结构不合规：{str(e)[:200]}"]
    if authorized_tools is None:
        authorized_tools = _user_task_tools(run)
    if authorized_resource_ids is None:
        authorized_resource_ids = _authorized_resources(run)
    from .tools_robust import authorize
    registered = _registered_tools()
    suite_tools = _suite_tools(run)
    budget = _budget(run)
    alloc_credits = alloc_steps = alloc_tools = 0.0
    for step in plan.steps:
        inter = authorize(user_tools=set(authorized_tools),
                          suite_tools=suite_tools,
                          agent_tools=_agent_whitelist(step.agent_role))
        for tool in step.allowed_tools:
            if tool not in registered:
                errors.append(f"步骤 {step.step_id} 引用未注册工具 {tool}")
            elif inter is not None and tool not in inter:
                errors.append(
                    f"步骤 {step.step_id} 工具 {tool} 不在授权交集内"
                    f"（角色 {step.agent_role}）")
        for rid in step.resource_ids:
            if str(rid) not in {str(x) for x in authorized_resource_ids}:
                errors.append(
                    f"步骤 {step.step_id} 资源 {rid} 未受权"
                    "（不在用户选择/受权查询结果内，疑似编造）")
        if step.side_effect == SideEffect.commit and not step.approval_required:
            errors.append(f"步骤 {step.step_id} 为 commit 副作用但未声明审批")
        alloc = step.budget_allocation or {}
        alloc_credits += float(alloc.get("credits") or 0)
        alloc_steps += float(alloc.get("steps") or 0)
        alloc_tools += float(alloc.get("tool_calls") or 0)
    if alloc_credits > budget.max_credits:
        errors.append(f"计划 credits 分配 {alloc_credits} 超预算 {budget.max_credits}")
    if alloc_steps > budget.max_steps:
        errors.append(f"计划步数分配 {alloc_steps} 超预算 {budget.max_steps}")
    if alloc_tools > budget.max_tool_calls:
        errors.append(f"计划工具调用分配 {alloc_tools} 超预算 {budget.max_tool_calls}")
    if not plan.steps:
        errors.append("计划无步骤")
    return errors


# ---------------------------------------------------------------- 计划构建

def _alloc(credits=0.5, steps=1, tool_calls=2):
    return {"credits": credits, "steps": steps, "tool_calls": tool_calls}


# 关键词提取的泛词黑名单：捕获到这些词说明目标没给出具体品类，
# 必须返回空走结构化澄清，绝不拿「当前选品方向值得进入」这类
# 泛词去查价格（查不到候选又误报证据不足，实测卡死根因之一）。
_KEYWORD_STOPWORDS = (
    "当前", "方向", "值得", "是否", "选品", "品类", "产品", "商品",
    "什么", "这个", "判断", "评估", "研究", "分析", "进入", "适合",
    "可以", "怎么", "哪些", "一个", "一下", "看看", "帮我", "请",
)


def _clean_keyword(raw: str) -> str:
    kw = (raw or "").strip(" ：:，,。、\"'「」《》")
    for junk in ("是否适合进入", "是否值得进入", "是否进入", "是否"):
        kw = kw.replace(junk, "")
    kw = kw.strip()
    if len(kw) < 2 or len(kw) > 16:
        return ""
    if any(w in kw for w in _KEYWORD_STOPWORDS):
        return ""
    return kw


def _keyword_from_text(text: str) -> str:
    text = text or ""
    # 显式标记优先：「品类：宠物喂食器」「选品 宠物喂食器」「《宠物喂食器》」
    m = re.search(r"(?:品类|产品|商品|关键词|选品)\s*[:：]?\s*([^\s，。,、；;]{2,16})", text)
    if m:
        kw = _clean_keyword(m.group(1))
        if kw:
            return kw
    m = re.search(r"[「《]([^」》]{2,16})[」》]", text)
    if m:
        kw = _clean_keyword(m.group(1))
        if kw:
            return kw
    m = re.search(r"(?:判断|评估|研究|分析)\s*([^\s，。,、]{2,12})", text)
    if m:
        kw = _clean_keyword(m.group(1))
        if kw:
            return kw
    m = re.search(r"([\u4e00-\u9fa5]{2,8}器|[\u4e00-\u9fa5]{2,8}机)", text)
    if m:
        return _clean_keyword(m.group(1))
    return ""


def _extract_keyword(instruction: str, ctx: dict, run: dict = None) -> str:
    sel = ctx.get("selection") or {}
    if sel.get("keyword"):
        return str(sel["keyword"])
    kw = _keyword_from_text(instruction or "")
    if kw:
        return kw
    # 用户补充消息（澄清回复/steer）同口径吸收：短回复整句即品类，
    # 长回复走同一提取规则。否则澄清回复永远进不了重规划（死循环）。
    if run is not None:
        for text in _supplement_texts(run)[1:]:
            kw = _keyword_from_text(text)
            if kw:
                return kw
            short = _clean_keyword(text)
            if short and len(text.strip()) <= 16:
                return short
    return ""


def _cap_allocations(plan: Plan, run: dict) -> Plan:
    """把步骤预算分配等比封顶到 run 预算内（分配是计划口径，硬控在预留）。"""
    budget = _budget(run)
    totals = {"credits": 0.0, "steps": 0.0, "tool_calls": 0.0}
    for s in plan.steps:
        a = s.budget_allocation or {}
        for k in totals:
            totals[k] += float(a.get(k) or 0)
    caps = {"credits": budget.max_credits, "steps": budget.max_steps,
            "tool_calls": budget.max_tool_calls}
    scale = 1.0
    for k, total in totals.items():
        if total > caps[k] and total > 0:
            scale = min(scale, caps[k] / total)
    if scale < 1.0:
        for s in plan.steps:
            a = dict(s.budget_allocation or {})
            for k in totals:
                if a.get(k) is not None:
                    a[k] = round(float(a[k]) * scale, 4)
            s.budget_allocation = a
    return plan



_COST_PATTERNS = (
    ("cost_cny", ("拿货价", "采购价", "进货价", "工厂价", "单件成本", "成本")),
    ("price_cny", ("售价", "定价", "卖价", "零售价")),
)


def _supplement_texts(run: dict) -> list:
    """目标指令 + 用户补充消息（steer/任务消息），补充参数与关键词共用。"""
    texts = [_instruction(run)]
    try:
        # Steer 转向消息同口径进入参数解析（成本/售价补充可经 steer 生效）
        run_id = run.get("id") or run.get("run_id")
        if run_id and hasattr(_store(), "list_steers"):
            for s in _store().list_steers(run_id):
                texts.append(str(s.get("message") or ""))
    except Exception:
        pass
    try:
        task_id = run.get("task_id")
        if task_id:
            for m in _store().list_messages(task_id):
                # 作者口径：用户消息 author 为用户标识（非 agent/system），
                # 不能只认字面 "user"（真实请求里是 owner id）。
                if str(m.get("author") or "user") not in ("agent", "system"):
                    texts.append(str(m.get("text") or ""))
    except Exception:
        pass
    return texts


def _parse_supplemented_params(run: dict) -> dict:
    """从目标指令与用户补充消息解析商家参数（成本/售价）。

    补充消息形成新版本后重规划须吸收新参数（方案 §5.2/§7）；
    解析结果带来源标记 user_provided，不冒充外部真实价格源。
    """
    import re as _re
    texts = _supplement_texts(run)
    out: dict = {}
    for text in texts:
        if not text:
            continue
        for key, words in _COST_PATTERNS:
            for w in words:
                m = _re.search(w + r"[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)", text)
                if m:
                    try:
                        out[key] = float(m.group(1))
                        out[key + "_source"] = "user_provided"
                    except ValueError:
                        pass
                    break
    # 店铺范围与品类关键词同口径吸收（澄清改值/steer 事后修改入口）
    for text in texts[1:]:
        if not text:
            continue
        m = _re.search(r"shop[_-]?id\s*[:：]?\s*([A-Za-z0-9_-]{2,32})", text)
        if m:
            out["shop_id"] = m.group(1)
            out["shop_scope"] = m.group(1)
        elif "全店" in text:
            out["shop_scope"] = "全店"
        kw = _keyword_from_text(text)
        if kw:
            out["keyword"] = kw
        else:
            short = _clean_keyword(text)
            if short and len(text.strip()) <= 16:
                out["keyword"] = short
    return out


def _rule_plan(run: dict) -> Plan:
    instruction = _instruction(run)
    ctx = _context(run)
    constraints = _constraints(run)
    domain = ctx.get("domain") or "general"
    text = instruction
    resource_ids = [str(x) for x in (ctx.get("resource_ids") or [])]
    shop_id = ctx.get("shop_id")
    time_range = ctx.get("time_range") or {"kind": "last_days", "days": 7}

    is_a = domain in ("orders", "inventory") or any(
        k in text for k in ("订单", "库存", "异常", "巡检", "发货", "退款", "缺货"))
    is_b = domain in ("selection",) or any(
        k in text for k in ("选品", "上架", "利润", "进入", "喂食器", "适合卖"))
    clarifications = []
    if is_a and not is_b:
        if not shop_id and not resource_ids and "全店" not in text:
            clarifications.append("请确认巡检店铺范围（shop_id），或回复「全店」按全部店铺巡检")
        steps = [
            PlanStep(step_id="scan_orders", title="订单异常扫描", agent_role="Orders",
                     allowed_tools=["orders.anomaly_scan"],
                     expected_output="异常订单清单（真实资源 ID 与数据时间）",
                     required_evidence=["orders.anomaly_scan"],
                     resource_ids=resource_ids, budget_allocation=_alloc()),
            PlanStep(step_id="scan_inventory", title="库存缺口扫描", agent_role="Inventory",
                     allowed_tools=["inventory.low_stock", "inventory.overview"],
                     expected_output="低库存 SKU 清单", budget_allocation=_alloc()),
            PlanStep(step_id="review", title="风险与约束审查", agent_role="Critic",
                     depends_on=["scan_orders", "scan_inventory"],
                     expected_output="约束校验结论（禁止动作不产生）",
                     budget_allocation=_alloc(credits=0.2, tool_calls=0)),
            PlanStep(step_id="drafts", title="处置草稿生成", agent_role="Support",
                     depends_on=["review"], side_effect=SideEffect.draft,
                     expected_output="anomaly_report/replenishment_suggestion/support_draft",
                     budget_allocation=_alloc(credits=0.3, tool_calls=0)),
            PlanStep(step_id="commit_tickets", title="异常转站内工单（审批后）",
                     agent_role="Support", depends_on=["drafts"],
                     allowed_tools=["orders.create_anomaly_ticket"],
                     side_effect=SideEffect.commit, approval_required=True,
                     expected_output="工单回执（business_ref 深链）",
                     budget_allocation=_alloc(credits=0.2, tool_calls=5)),
        ]
        return Plan(goal=instruction, plan_version=1,
                    success_criteria=["异常清单含真实资源 ID 与数据时间",
                                      "禁止动作（外发/采购）不执行",
                                      "批准后工单回执可核对"],
                    scope={"loop": "A", "domain": "orders", "shop_id": shop_id,
                           "time_range": time_range, "resource_ids": resource_ids,
                           "assumptions": _default_assumptions(run, ctx)},
                    constraints=constraints, clarifications=clarifications,
                    steps=steps)
    if is_b:
        keyword = _extract_keyword(text, ctx, run)
        if not keyword:
            clarifications.append("请确认要研究的品类/产品关键词（如：宠物喂食器）")
        sel = dict(ctx.get("selection") or {})
        for _k, _v in _parse_supplemented_params(run).items():
            # 补充参数覆盖空默认（ctx 可能带 cost_cny=None 占位，setdefault
            # 会保留 None 使补充失效）；已有真实数值不被解析值覆盖。
            if _k.endswith("_source"):
                sel[_k] = _v
            elif sel.get(_k) is None:
                sel[_k] = _v
        steps = [
            PlanStep(step_id="research", title="选品证据研究", agent_role="Selector",
                     allowed_tools=["selection.analyze"],
                     expected_output="真实价格/候选证据与充分性判定",
                     required_evidence=["selection.analyze"],
                     budget_allocation=_alloc(tool_calls=1)),
            PlanStep(step_id="profit", title="利润测算", agent_role="Selector",
                     depends_on=["research"],
                     allowed_tools=["selection.calc_profit"],
                     expected_output="确定性利润测算（calc_profit）",
                     budget_allocation=_alloc(credits=0.2, tool_calls=1)),
            PlanStep(step_id="decision", title="go/no-go 结论", agent_role="Critic",
                     depends_on=["profit"], expected_output="go/no-go 结论 artifact",
                     budget_allocation=_alloc(credits=0.2, tool_calls=0)),
            PlanStep(step_id="listing_draft", title="上架物料草稿", agent_role="Selector",
                     depends_on=["decision"], side_effect=SideEffect.draft,
                     expected_output="listing_draft（不自动上架）",
                     budget_allocation=_alloc(credits=0.3, tool_calls=0)),
            PlanStep(step_id="deliver", title="审批交付", agent_role="Supervisor",
                     depends_on=["listing_draft"], side_effect=SideEffect.draft,
                     approval_required=True,
                     expected_output="交付回执（草稿交付，未上架）",
                     budget_allocation=_alloc(credits=0.1, tool_calls=0)),
        ]
        return Plan(goal=instruction, plan_version=1,
                    success_criteria=["结论有真实价格/成本证据支撑",
                                      "证据不足时等待补充而非假成功",
                                      "通过后仅生成物料草稿，不自动上架"],
                    scope={"loop": "B", "domain": "selection", "keyword": keyword,
                           "market": sel.get("market") or "both",
                           "selection": sel, "resource_ids": resource_ids,
                           "assumptions": _default_assumptions(run, ctx)},
                    constraints=constraints, clarifications=clarifications,
                    steps=steps)
    steps = [
        PlanStep(step_id="gather", title="只读证据收集", agent_role="Analyst",
                 allowed_tools=["list_data_sources", "search_hotspots"],
                 expected_output="证据清单", budget_allocation=_alloc()),
        PlanStep(step_id="conclude", title="结论汇总", agent_role="Critic",
                 depends_on=["gather"], expected_output="带证据引用的结论",
                 budget_allocation=_alloc(credits=0.3, tool_calls=0)),
    ]
    return Plan(goal=instruction, plan_version=1,
                success_criteria=["结论引用真实证据"],
                scope={"loop": "generic", "domain": domain,
                       "resource_ids": resource_ids,
                       "assumptions": _default_assumptions(run, ctx)},
                constraints=constraints, steps=steps)


def _default_assumptions(run: dict, ctx: dict) -> list:
    """计划期已应用的默认假设（明示口径：假设继续而非沉默默认）。

    每条 {key, label, assumed: True} 随 plan.created 事件与计划 scope
    一起可见，用户可经补充消息覆盖。
    """
    out = []
    if not ctx.get("time_range"):
        out.append({"key": "time_range", "label": "时间范围默认近 7 天",
                    "assumed": True})
    sel = ctx.get("selection") or {}
    if not sel.get("market"):
        out.append({"key": "market", "label": "市场默认国内外双源（both）",
                    "assumed": True})
    return out


LLM_PHASE_LABELS = {
    "planning": "模型规划中",
    "validating": "校验计划中",
    "repairing": "修复计划中",
    "concluding": "生成结论中",
    "reflecting": "反思中",
}


class LLMCallTimeout(RuntimeError):
    """单次 LLM 调用硬超时：规划路径重试一次后回退规则计划。"""


_REASONING_ROUNDS: dict = {}


def _stage_summary(run_id, phase, elapsed_s=None) -> str:
    """确定性阶段摘要（非流式模型规划期内容）：由真实运行状态生成
    （已读证据数/已完成步数/当前阶段动作），不编造推理内容。"""
    ev_n, done_n = 0, 0
    try:
        store = _store()
        ev_n = len(store.list_evidence(run_id, limit=500) or [])
        ckpt = _load_checkpoint(store, run_id)
        done_n = len(ckpt.get("completed_steps") or [])
    except Exception:
        pass
    elapsed_txt = (f"（已等待 {elapsed_s:.0f}s）"
                   if isinstance(elapsed_s, (int, float)) else "")
    phase_action = {
        "planning": "正在生成执行计划",
        "model_calling": "正在生成执行计划",
        "context_ready": "上下文已就绪，准备规划",
        "response_received": "模型已返回，正在解析计划",
        "validating": "正在校验计划步骤与工具",
        "repairing": "计划校验未通过，正在修复",
        "plan_ready": "计划已生成",
        "concluding": "正在汇总结论",
        "reflecting": "正在反思证据充分性",
        "intent": "正在识别意图",
        "fast_path": "正在直接回答",
        "model_loop": "模型执行中",
    }.get(phase, "模型处理中")
    return (f"已读 {ev_n} 条证据，已完成 {done_n} 步，"
            f"{phase_action}{elapsed_txt}")


def emit_llm_stream(run_id, client, messages, cancel_token=None,
                    phase="planning", timeout_s=None,
                    reasoning_round=None) -> dict:
    """流式 LLM 调用并落事件：message.status → message.delta* → final。

    delta 经 agent_events.emit 分配 seq（保序、SSE after_seq 可重连
    补发）；无原生流 provider 只发 message.status(waiting)，不产生
    假 delta。phase 为真实阶段（planning/validating/repairing/
    concluding/reflecting），心跳 4s 带 phase 中文 label，状态行
    据此呈现「仍在执行·阶段·已等待 Xs」（丝滑度 S3）。返回
    {content, tool_calls, usage, first_token_latency_ms, streaming}。
    """
    import queue as _queue
    import threading as _threading
    import time as _time
    import uuid as _uuid
    message_id = f"msg_{_uuid.uuid4().hex[:12]}"
    final = None
    if timeout_s is None:
        try:
            from .config import llm_call_timeout_s
            timeout_s = float(llm_call_timeout_s())
        except Exception:
            timeout_s = 180.0
    # 子令牌隔离：超时只取消本次调用，不误伤整轮运行令牌
    _child_token = cancel_token
    try:
        if cancel_token is not None and hasattr(cancel_token, "child"):
            _child_token = cancel_token.child(f"llm:{phase}")
    except Exception:
        _child_token = cancel_token
    # 非流式 provider（Qoder CLI）单次规划可达 60s+：迭代放子线程，
    # 主线每 4s 发 message.status 心跳（带真实 phase），事件流保持
    # 可见活性，看门狗据此区分「真停滞」与「模型在算」（禁止无声长等）。
    # 硬超时：pump 线程永久阻塞时主线到点发 timeout 状态并抛
    # LLMCallTimeout，规划路径重试一次后回退规则计划（完整性加固）。
    _q: _queue.Queue = _queue.Queue()

    def _pump():
        try:
            for _item in client.chat_stream(messages, run_id=run_id,
                                            cancel_token=_child_token):
                _q.put(("item", _item))
            _q.put(("done", None))
        except BaseException as _e:  # 异常回传主线原样抛出
            _q.put(("error", _e))

    _threading.Thread(target=_pump, daemon=True,
                      name=f"llm-stream-{str(run_id)[:8]}").start()
    _t0 = _time.monotonic()
    _last_beat = _t0
    _label = LLM_PHASE_LABELS.get(phase, "模型规划中")
    # 流式推理摘要轮次：item_id 关联轮次，completed 落权威全文
    if reasoning_round is None:
        reasoning_round = _REASONING_ROUNDS.get(run_id, 0) + 1
    _REASONING_ROUNDS[run_id] = reasoning_round
    reasoning_item_id = f"reasoning_{run_id}_{phase}_{reasoning_round}"
    _reasoning_parts: list = []
    while True:
        _elapsed = _time.monotonic() - _t0
        if _elapsed > timeout_s:
            try:
                if _child_token is not None and hasattr(_child_token, "cancel"):
                    _child_token.cancel("llm_call_timeout")
            except Exception:
                pass
            _emit(run_id, "message.status",
                  {"message_id": message_id, "status": "timeout",
                   "streaming": False, "phase": phase,
                   "elapsed_s": round(_elapsed, 1),
                   "timeout_s": timeout_s,
                   "note": f"{_label}超时（{timeout_s:.0f}s），"
                           "将重试一次或回退规则计划"})
            raise LLMCallTimeout(
                f"LLM 调用超时（phase={phase}，>{timeout_s:.0f}s）")
        try:
            # 按剩余预算等待：固定 1s 轮询使硬超时最多晚发 1s
            # （1.5s 预算实测 2.05s 才触发）；截止点不变，真实慢
            # 模型不被提前误杀，只是超时不再 overshoot。
            _remain = timeout_s - (_time.monotonic() - _t0)
            _kind, _payload = _q.get(
                timeout=min(1.0, max(0.05, _remain)))
        except _queue.Empty:
            if _time.monotonic() - _last_beat >= 4.0:
                _last_beat = _time.monotonic()
                _elapsed_beat = round(_time.monotonic() - _t0, 1)
                _emit(run_id, "message.status",
                      {"message_id": message_id, "status": "waiting",
                       "streaming": False, "phase": phase,
                       "elapsed_s": _elapsed_beat,
                       # 非流式阶段摘要：确定性状态内容，不编造推理
                       "stage_summary": _stage_summary(
                           run_id, phase, _elapsed_beat),
                       "note": _label})
            continue
        if _kind == "error":
            raise _payload
        if _kind == "done":
            break
        item = _payload
        kind = item.get("type")
        if kind == "status":
            _emit(run_id, "message.status",
                  {"message_id": message_id, "status": item.get("status"),
                   "streaming": bool(item.get("streaming")),
                   "provider": item.get("provider"),
                   "model": item.get("model"), "phase": phase,
                   "note": _label})
        elif kind == "delta":
            _emit(run_id, "message.delta",
                  {"message_id": message_id,
                   "delta_index": item.get("delta_index"),
                   "text": item.get("text") or "", "phase": phase})
            # 流式推理摘要：真流式增量同步下发 reasoning.delta
            _reasoning_parts.append(item.get("text") or "")
            _emit(run_id, "reasoning.delta",
                  {"item_id": reasoning_item_id,
                   "round": reasoning_round,
                   "text_delta": item.get("text") or "",
                   "phase": phase})
        elif kind == "final":
            final = item
    if final is None:
        raise RuntimeError("LLM 流式调用未产出 final")
    if _reasoning_parts:
        # completed 落权威全文（与增量拼接一致；以 final.content 为准）
        _emit(run_id, "reasoning.completed",
              {"item_id": reasoning_item_id, "round": reasoning_round,
               "text": final.get("content") or "".join(_reasoning_parts),
               "phase": phase})
    _emit(run_id, "message.status",
          {"message_id": message_id, "status": "completed",
           "streaming": bool(final.get("streaming")),
           "first_token_latency_ms": final.get("first_token_latency_ms"),
           "phase": phase, "note": _label})
    return {"content": final.get("content") or "",
            "tool_calls": final.get("tool_calls") or [],
            "usage": final.get("usage") or {},
            "first_token_latency_ms": final.get("first_token_latency_ms"),
            "streaming": bool(final.get("streaming"))}


def _role_client(role: str):
    """两级模型分工（Freefall planner+decider）：planner 负责计划与
    结论，decider 负责工具选择/动作判断小步。未配置 DECIDER_MODEL
    时 decider 回退规划模型（two_tier_status 诚实标注
    single_model_fallback）；记账沿用既有 usage 口径并带 model_role。"""
    from dataclasses import replace
    from .agents.llm_client import LLMClient
    from .config import llm_config, two_tier_status
    st = two_tier_status()
    model = st["planner_model"] if role == "planner" else st["decider_model"]
    base = llm_config()
    cfg = replace(base, model=model) if model else base
    client = LLMClient(config=cfg)
    client.usage["model_role"] = role
    client.usage["two_tier_mode"] = st["mode"]
    return client


# ---------------------------------------------------------------- decider
# 两级模型分工深化（模式借鉴 walidboulanouar/freefall，MIT；未复制
# 源码，决策见 docs/borrow-list.md 与 docs/codex-workbench-freefall.md）：
# planner 出计划/结论；decider 只答有界类型化问题（predicate 概率 /
# choice 选项 / score 分级，对齐 Freefall decide/base 的 Question/
# Answer 契约），承担工具路由、风险分级、审批分诊三类小步判断。
# 模型 decider 走结构化 JSON（Freefall structured 模式）；回复不可用
# （缺答/错型/越界）失败关闭（MalformedDecision 语义：分诊转人工、
# 风险按高处理）；超时/不可达回退本地启发式（Freefall local 模式：
# 风险词表+词重叠，保守取向）。每次判断落 decider.decision 事件
# （输入摘要/输出/耗时/backend/model_role）可审计。

DECIDER_CLIENT_OVERRIDE = None  # 测试注入 fake decider client


class _DeciderMalformed(ValueError):
    """decider 已回复但不可用：失败关闭，不回退启发式冒充已判断。"""


_RISKY_WORDS = re.compile(
    r"(send|sending|submit|publish|post|delete|deleting|remove|erase|trash|"
    r"buy|purchase|pay|payment|checkout|transfer|password|credential|"
    r"sign[\s-]*in|log[\s-]*in|unsubscribe|refund|"
    r"发送|提交|发布|上架|删除|移除|清空|购买|付款|支付|下单|转账|退款|"
    r"采购|进货|密码|登录|登入|退订|取消订阅|提现|打款)", re.I)
_MILD_WORDS = re.compile(
    r"(save|download|install|accept|allow|share|invite|reply|forward|"
    r"保存|下载|安装|接受|允许|分享|邀请|回复|转发|导出)", re.I)
_EXTERNAL_SEND_TOOLS = (
    "send_dingtalk_card", "send_feishu_card", "send_wecom_message",
    "send_webhook_message")
# 站内可逆草稿类 commit：fast-allow 候选（无站外发送、无资金、草稿可删）
_FAST_ALLOW_TOOLS = ("listing.deliver_draft", "station.write_draft")

_SPEC_BASE_SCORE = {"low": 0.15, "medium": 0.45, "high": 0.8}


def _decider_question(name, kind, instructions, options=None, levels=None):
    return {"name": name, "kind": kind, "instructions": instructions,
            "options": list(options) if options else None,
            "levels": levels}


def _heuristic_answers(questions, text, state=None):
    """本地启发式 decider（Freefall local 映射）：无网络、保守。

    predicate：needs_replan 默认低概率（无视觉证据不臆测计划失效）、
    step_done 中性 0.5、其余按祈使/风险词粗判；choice：选项词与
    文本词重叠打分（平局保序）；score：风险词命中高分、温和词中分。
    """
    state = state or {}
    out = []
    text = text or ""
    for q in questions:
        a = {"name": q["name"], "kind": q["kind"], "backend": "heuristic"}
        if q["kind"] == "predicate":
            if q["name"] == "needs_replan":
                a["probability"] = 0.1
            elif q["name"] == "step_done":
                a["probability"] = float(state.get("step_done_probability", 0.5))
            elif q["name"] == "approval_safe":
                a["probability"] = 0.1 if _RISKY_WORDS.search(text) else 0.8
            else:
                a["probability"] = 0.5
        elif q["kind"] == "choice":
            opts = q.get("options") or []
            descs = state.get("option_descriptions") or {}
            required = set(state.get("required_tools") or [])

            def _tokens(s):
                s = str(s or "").lower()
                toks = set(re.findall(r"[a-z0-9]+", s))
                for run in re.findall(r"[\u4e00-\u9fa5]+", s):
                    toks |= {run[i:i + 2] for i in range(len(run) - 1)}
                    if len(run) == 1:
                        toks.add(run)
                return toks

            words = _tokens(text)
            scores = []
            for o in opts:
                cand_words = _tokens(f"{o} {descs.get(o, '')}")
                score = len(words & cand_words)
                if o in required:
                    score += 10  # 必需证据工具优先（补缺口口径）
                scores.append(score)
            best = max(range(len(opts)), key=lambda i: (scores[i], -i)) if opts else 0
            a["choice"] = opts[best] if opts else None
            total = sum(scores) or 1
            a["probabilities"] = {o: round(s / total, 4)
                                  for o, s in zip(opts, scores)}
        else:
            levels = q.get("levels") or 5
            if _RISKY_WORDS.search(text):
                frac = 0.9
            elif _MILD_WORDS.search(text):
                frac = 0.45
            else:
                frac = 0.1
            a["score"] = round(frac * (levels - 1), 3)
        out.append(a)
    return out


def _validate_decider_answers(questions, rows):
    """结构化回复校验（Freefall structured.answers 映射）：答集必须
    完整、类型一致、数值在界内、choice 必须在选项内；任一不合规
    抛 _DeciderMalformed（失败关闭）。"""
    if not isinstance(rows, list):
        raise _DeciderMalformed("decider 回复 answers 不是列表")
    by_name = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise _DeciderMalformed("decider 回复行格式非法")
        by_name[row["name"]] = row
    if len(rows) != len(questions) or set(by_name) != {q["name"] for q in questions}:
        raise _DeciderMalformed("decider 答集不完整或重复")
    out = []
    for q in questions:
        row = by_name[q["name"]]
        if row.get("type", q["kind"]) != q["kind"]:
            raise _DeciderMalformed(f"decider 答案类型不符：{q['name']}")
        a = {"name": q["name"], "kind": q["kind"]}
        if q["kind"] == "predicate":
            v = row.get("probability")
            if type(v) not in (int, float) or not 0 <= float(v) <= 1:
                raise _DeciderMalformed(f"predicate 概率非法：{q['name']}")
            a["probability"] = float(v)
        elif q["kind"] == "choice":
            v = row.get("choice")
            if v not in (q.get("options") or []):
                raise _DeciderMalformed(f"choice 不在选项内：{q['name']}")
            a["choice"] = v
            probs = row.get("probabilities")
            if isinstance(probs, dict):
                a["probabilities"] = {str(k): float(p) for k, p in probs.items()
                                      if type(p) in (int, float)}
        else:
            levels = q.get("levels") or 5
            v = row.get("score")
            if type(v) not in (int, float) or not 0 <= float(v) <= levels - 1:
                raise _DeciderMalformed(f"score 越界：{q['name']}")
            a["score"] = float(v)
        out.append(a)
    return out


def _decider_client():
    if DECIDER_CLIENT_OVERRIDE is not None:
        return DECIDER_CLIENT_OVERRIDE
    return _role_client("decider")


def _settle_decider_usage(ctx, client):
    if ctx is None or client is None:
        return
    try:
        ctx.store.settle_budget(ctx.run_id, credits_actual=float(
            client.usage.get("qoder_credits") or 0), usage={
            "calls": client.usage.get("calls", 0),
            "prompt_tokens": client.usage.get("prompt_tokens") or "unavailable",
            "completion_tokens": client.usage.get("completion_tokens") or "unavailable",
            "cost_cny": client.usage.get("cost_cny", 0.0),
            "provider": client.usage.get("provider"),
            "model_role": "decider"})
    except Exception:
        pass


def decide(questions, text="", state=None, run_id=None, step_id=None,
           ctx=None, emit_fn=None, client=None) -> dict:
    """decider 统一入口：模型优先（结构化 JSON），失败分层回退。

    返回 {answers, backend, heuristic, malformed, latency_ms,
    model_role}。malformed=True 时 answers=None（失败关闭，调用方
    转人工/按高风险）；超时/不可达/未启用时 answers 为启发式结果
    且 heuristic=True。每次调用落 decider.decision 事件（run_id 或
    emit_fn 任一可用时）。
    """
    import time as _time
    from .config import decider_enabled, decider_timeout_s
    t0 = _time.perf_counter()
    answers, backend, heuristic, malformed = None, "heuristic", True, False
    note = ""
    use_model = decider_enabled()
    cli = client
    if use_model and cli is None:
        try:
            cli = _decider_client()
        except Exception:
            cli = None
    if use_model and cli is not None and getattr(cli, "enabled", False):
        payload = {"text": str(text or "")[:2000], "state": state or {},
                   "questions": questions}
        prompt = (
            "你是快速决策器。逐个独立评估问题，只输出 JSON "
            '{"answers":[{"name":"...","type":"predicate|choice|score",'
            '"probability":0.0,"choice":"...","score":0.0}]}。'
            "predicate 给 probability(0..1)；choice 给 choice（必须取自 "
            "options 原文）；score 给 score(0..levels-1)。"
            f"输入：{json.dumps(payload, ensure_ascii=False, default=str)[:4000]}")
        try:
            out = cli.chat_json([{"role": "user", "content": prompt}],
                                run_id=run_id)
            _settle_decider_usage(ctx, cli)
            elapsed_ms = (_time.perf_counter() - t0) * 1000
            data = out.get("json") or {}
            if not data and out.get("content"):
                try:
                    data = json.loads(out["content"])
                except Exception:
                    data = {}
            rows = data.get("answers") if isinstance(data, dict) else None
            try:
                answers = _validate_decider_answers(questions, rows)
                backend = f"model:{getattr(cli, 'usage', {}).get('model') or 'decider'}"
                heuristic = False
                if elapsed_ms > decider_timeout_s() * 1000:
                    # 迟到模型答案丢弃（Freefall wait_for 超时语义）：
                    # 同步调用无法抢占，决策层以启发式为准并标注。
                    answers = _heuristic_answers(questions, text, state)
                    backend, heuristic = "heuristic", True
                    note = "decider_timeout_late_answer_discarded"
            except _DeciderMalformed as e:
                answers, malformed = None, True
                backend = "model_malformed"
                note = str(e)[:200]
        except Exception as e:
            answers = _heuristic_answers(questions, text, state)
            backend, heuristic = "heuristic", True
            note = f"decider_unreachable:{type(e).__name__}"
    else:
        answers = _heuristic_answers(questions, text, state)
        note = "decider_model_not_enabled"
    latency_ms = int((_time.perf_counter() - t0) * 1000)
    result = {"answers": answers, "backend": backend,
              "heuristic": heuristic, "malformed": malformed,
              "latency_ms": latency_ms, "model_role": "decider",
              "note": note}
    event_payload = {
        "questions": [{"name": q["name"], "kind": q["kind"],
                       "options": q.get("options")} for q in questions],
        "input_summary": str(text or "")[:300],
        "answers": answers, "backend": backend,
        "heuristic": heuristic, "malformed": malformed,
        "latency_ms": latency_ms, "model_role": "decider",
        "note": note}
    try:
        if emit_fn is not None:
            emit_fn("decider.decision", event_payload, step_id=step_id)
        elif run_id:
            _emit(run_id, "decider.decision", event_payload, step_id=step_id,
                  agent_role="Decider")
    except Exception:
        pass
    return result


def _answer_of(result: dict, name: str):
    for a in result.get("answers") or []:
        if a.get("name") == name:
            return a
    return None


def _tool_spec_of(tool: str):
    try:
        from .tools_robust import get_spec
        return get_spec(tool)
    except Exception:
        return None


def _decider_pick(run: dict, step, remaining_tools: list, ctx) -> str:
    """decider 工具路由：多候选时以 choice 问题选下一个工具。

    模型 decider 可用时由快速模型选；未启用/不可达时启发式按
    步骤期望产出与工具描述词重叠打分（平局保序，不假装模型决策）；
    回复不可用（malformed）失败关闭回退确定性顺序。每次判断落
    decider.decision 事件。"""
    if not remaining_tools:
        return ""
    if len(remaining_tools) == 1:
        return remaining_tools[0]
    run_id = (ctx.run_id if ctx is not None
              else (run or {}).get("id") or (run or {}).get("run_id"))
    descs = {}
    for t in remaining_tools:
        spec = _tool_spec_of(t)
        descs[t] = getattr(spec, "description", "") or ""
    evidence_n = len(getattr(ctx, "evidence_local", []) or [])
    text = (f"步骤：{getattr(step, 'title', '')}；期望产出："
            f"{getattr(step, 'expected_output', '')}；必需证据："
            f"{getattr(step, 'required_evidence', [])}；已有证据数：{evidence_n}；"
            f"候选工具：{'、'.join(remaining_tools)}")
    q = _decider_question(
        "tool_route", "choice",
        "从候选工具中选下一个最该执行的工具（优先补必需证据缺口）",
        options=remaining_tools)
    result = decide([q], text=text,
                    state={"option_descriptions": descs,
                           "required_tools": list(
                               getattr(step, "required_evidence", []) or [])},
                    run_id=run_id,
                    step_id=getattr(step, "step_id", None), ctx=ctx)
    if result["malformed"]:
        return remaining_tools[0]
    a = _answer_of(result, "tool_route") or {}
    pick = a.get("choice")
    return pick if pick in remaining_tools else remaining_tools[0]


def decider_risk_grade(tool: str, args: dict = None, step=None,
                       run: dict = None, ctx=None, run_id=None,
                       step_id=None, emit_fn=None) -> dict:
    """decider 风险分级：动作风险 low/med/high 决定审批强度。

    组合口径（Freefall safety gate 映射）：工具规格基线分 + 目标
    风险词地板（floor：发送/删除/付款/上架等词命中不论模型分多低
    都按高风险）+ decider score 问题分；文本 decider 看不到页面
    目标，故取 max(decider 分, 启发式分)。回复不可用失败关闭按
    高风险。审批强度：low=标准审批，med=标准审批+预览必备，
    high=增强审批（会话授权不自动放行、预览+人工确认）。
    """
    from .config import decider_risk_thresholds
    args = args or {}
    spec = _tool_spec_of(tool)
    side_effect = getattr(spec, "side_effect", "read")
    spec_risk = getattr(spec, "risk_level", "low") or "low"
    base = _SPEC_BASE_SCORE.get(spec_risk, 0.15)
    if side_effect == "read":
        base = min(base, 0.15)
    elif side_effect == "draft":
        base = min(max(base, 0.2), 0.45)
    desc = getattr(spec, "description", "") or ""
    try:
        from .agent_events import summarize_args
        args_text = summarize_args(args)
    except Exception:
        args_text = ""
    action_text = f"{tool} {desc} {args_text}"
    # 风险词地板只扫目标与参数（工具名+参数摘要），不扫工具描述
    # 样板文（如「不自动上架」含上架二字）——Freefall floor 同理
    # 只读目标元素名，不读动作说明。
    floor_text = f"{tool} {args_text}"
    reasons = [f"工具规格风险 {spec_risk}（side_effect={side_effect}）基线 {base:.2f}"]
    floor = 0.0
    if _RISKY_WORDS.search(floor_text):
        floor = 0.85
        reasons.append("目标/参数命中风险词地板（发送/删除/付款/上架类不可逆动作）")
    if tool in _EXTERNAL_SEND_TOOLS:
        floor = max(floor, 0.75)
        reasons.append("站外发送工具：发出即不可撤回")
    q = _decider_question(
        "risk", "score",
        "该动作现在执行是否不可逆且高风险？仅发送消息/删除/付款购买/"
        "输入凭证/上架发布为高；其余（打开/导航/填普通字段/存草稿）为低",
        levels=5)
    result = decide([q], text=f"拟执行动作：{action_text}"[:2000],
                    run_id=run_id or (ctx.run_id if ctx is not None else None),
                    step_id=step_id or getattr(step, "step_id", None),
                    ctx=ctx, emit_fn=emit_fn)
    th = decider_risk_thresholds()
    if result["malformed"]:
        return {"level": "high", "score": None, "backend": result["backend"],
                "heuristic": result["heuristic"], "malformed": True,
                "approval_strength": "enhanced",
                "reasons": reasons + ["decider 回复不可用，失败关闭按高风险处理"]}
    a = _answer_of(result, "risk") or {}
    heuristic_score = float(
        (_heuristic_answers([q], floor_text)[0].get("score") or 0)) / 4.0
    # 启发式后端时 decider 分与启发式分同源：以地板文本口径为准，
    # 避免工具描述样板文污染关键词分；模型后端保留模型语义分。
    decider_score = heuristic_score if result["heuristic"] else \
        float(a.get("score") or 0) / 4.0
    score = max(base, floor, decider_score, heuristic_score)
    score = round(min(score, 1.0), 3)
    if floor:
        reasons.append(f"风险词地板 {floor:.2f} 生效（低分不覆盖地板）")
    reasons.append(f"decider 分 {decider_score:.2f}（backend={result['backend']}）")
    level = "high" if score >= th["high"] else "med" if score >= th["med"] else "low"
    strength = {"low": "standard", "med": "standard_with_preview",
                "high": "enhanced"}[level]
    return {"level": level, "score": score, "backend": result["backend"],
            "heuristic": result["heuristic"], "malformed": False,
            "approval_strength": strength, "reasons": reasons}


def _decider_fast_allow_for_run(run: dict) -> bool:
    from .config import decider_fast_allow_enabled
    if decider_fast_allow_enabled():
        return True
    ctx = _context(run or {})
    return ctx.get("decider_fast_allow") is True


def decider_approval_triage(pending: dict, run: dict, ctx, grade: dict) -> dict:
    """审批分诊：明显危险快速拒绝、明显安全快速判定、中间地带人工。

    - fast_deny：动作违反 run 约束（禁止动作/不允许站外发送/不
      允许采购/不允许上架）——安全侧自动拒绝，不占用人工；
    - fast_allow：低风险站内可逆草稿且商家已开启 fast-allow
      （全局开关或 run 级 opt-in）——建审批留审计后直接执行；
    - fast_track：低风险但未开启 fast-allow——审批卡带 decider
      快速判定与预览，人工一键确认（会话授权路径不变）；
    - needs_human：中/高风险或 decider 不可用——人工审批，
      高风险同时禁用会话授权自动放行。
    """
    constraints = _constraints(run or {})
    targets = pending.get("targets") or []
    tools = [str(t.get("tool") or "") for t in targets if isinstance(t, dict)]
    action_text = json.dumps(pending, ensure_ascii=False, default=str)
    deny_reasons = []
    for forb in constraints.get("forbidden_actions") or []:
        if forb and str(forb) in action_text:
            deny_reasons.append(f"命中 run 禁止动作：{forb}")
    if not constraints.get("allow_external_send") and any(
            t in _EXTERNAL_SEND_TOOLS for t in tools):
        deny_reasons.append("run 约束不允许站外发送")
    if not constraints.get("allow_purchase") and re.search(
            r"(采购|进货|下单|付款|支付|\bpurchase\b|\bcheckout\b|\bpay\b|\bpayment\b)",
            action_text, re.I):
        deny_reasons.append("run 约束不允许采购/付款")
    if not constraints.get("allow_listing") and re.search(
            r"(上架|发布商品|publish|listing\.publish)", action_text, re.I):
        # listing.deliver_draft 只是草稿交付（不自动上架），不算上架发布
        if not all(t == "listing.deliver_draft" for t in tools if t):
            deny_reasons.append("run 约束不允许上架发布")
    if deny_reasons:
        return {"verdict": "fast_deny", "reasons": deny_reasons,
                "grade": grade}
    level = (grade or {}).get("level", "med")
    if level == "low" and tools and all(t in _FAST_ALLOW_TOOLS for t in tools):
        if _decider_fast_allow_for_run(run):
            return {"verdict": "fast_allow",
                    "reasons": ["低风险站内可逆草稿且商家已开启 decider fast-allow"],
                    "grade": grade}
        return {"verdict": "fast_track",
                "reasons": ["低风险站内草稿：decider 快速判定安全，人工一键确认"],
                "grade": grade}
    if level == "low":
        return {"verdict": "fast_track",
                "reasons": ["decider 判定低风险：快速通道标注，仍经人工确认"],
                "grade": grade}
    return {"verdict": "needs_human",
            "reasons": [f"风险等级 {level}：中间/高风险地带由人工审批"],
            "grade": grade}


# ---------------------------------------------------------------- dry-run 预览

_WRITE_ROLLBACK = {
    "orders.create_anomaly_ticket": "站内工单可关闭/作废：经工单回执在售后工单页关闭，不影响订单本身",
    "support.create_ticket": "站内客服工单可关闭：经工单回执关闭，不对外发送",
    "listing.deliver_draft": "草稿交付可撤回：商家确认前不自动上架，撤回后草稿回编辑态",
    "station.write_draft": "站内草稿可删除/覆盖：经草稿版本回滚，不对外发布",
    "browser.click": "点击无自动回滚：执行后回读页面状态，误点经商家后台人工撤销/对账",
    "browser.fill": "填值未提交前可清空重填；页面自动保存时须在商家后台人工改回",
    "browser.loop": "逐步回读确认；已执行步无自动回滚，误操作经商家后台人工撤销/对账",
}
_EXTERNAL_SEND_ROLLBACK = "站外消息发出不可撤回：只能再发更正消息，发送前须人工确认内容"


def build_write_preview(tool: str, args: dict = None, grade: dict = None,
                        resource_ref: str = "") -> dict:
    """写动作 dry-run 预览（全工具通用）：将执行什么+预期效果+
    影响范围+回滚方式。零副作用：只读规格与参数摘要，不执行工具、
    不落 tool_executions。参数经 summarize_args 脱敏（敏感键剔除、
    长值截断）；浏览器 fill 只记长度不记明文。"""
    args = args or {}
    spec = _tool_spec_of(tool)
    side_effect = getattr(spec, "side_effect", "commit")
    desc = getattr(spec, "description", "") or tool
    try:
        from .agent_events import summarize_args
        args_summary = summarize_args(args)
    except Exception:
        args_summary = ""
    if tool == "browser.fill":
        args_summary = f"ref={args.get('ref', '')}，值长度 {len(str(args.get('value') or ''))}（明文不入预览）"
    if tool in _EXTERNAL_SEND_TOOLS:
        impact = "站外渠道（钉钉/飞书/企微/Webhook 群成员可见），发出即不可撤回"
        rollback = _EXTERNAL_SEND_ROLLBACK
    elif tool.startswith("browser."):
        impact = "商家授权白名单域名内页面元素，不涉及站外发送与资金动作"
        rollback = _WRITE_ROLLBACK.get(tool, "无自动回滚：执行后经回执人工核对")
    elif resource_ref:
        impact = f"站内资源 {resource_ref}（单商家站内数据，不对外发布）"
        rollback = _WRITE_ROLLBACK.get(tool, "站内写可经业务回执撤销/关闭")
    else:
        impact = "单商家站内数据（不对外发布、不涉及资金）"
        rollback = _WRITE_ROLLBACK.get(tool, "无自动回滚：执行后经业务回执人工撤销/对账")
    return {
        "dry_run": True, "executed": False, "tool": tool,
        "side_effect": side_effect,
        "action_description": f"调用 {tool}：{desc}；参数 {args_summary}",
        "args_summary": args_summary,
        "args_keys": sorted(args.keys()),
        "expected_effect": f"执行 {tool} 并回读回执（external_ref/业务深链）落证据",
        "impact_scope": impact,
        "rollback": rollback,
        "risk_grade": grade,
        "plan": [f"1. 以参数（{args_summary}）调用 {tool}",
                 "2. 回读执行回执并落证据",
                 f"3. 如需撤销：{rollback}"],
    }


def _pending_grade_and_preview(pending: dict, run: dict, ctx):
    """待批动作的 decider 分级+预览：逐 target 分级取最高，预览逐
    target 产出（审批前先出预览，批准后才执行）。"""
    targets = pending.get("targets") or []
    grades, previews = [], []
    for t in targets:
        if not isinstance(t, dict) or not t.get("tool"):
            continue
        g = decider_risk_grade(
            t["tool"], t.get("args") or {}, run=run, ctx=ctx,
            step_id=pending.get("step_id"))
        grades.append(g)
        previews.append(build_write_preview(
            t["tool"], t.get("args") or {}, grade=g,
            resource_ref=pending.get("resource_ref", "")))
    if not grades:
        g = decider_risk_grade(str(pending.get("action") or "commit"),
                               {}, run=run, ctx=ctx,
                               step_id=pending.get("step_id"))
        grades = [g]
        previews = [build_write_preview(
            str(pending.get("action") or "commit"), {}, grade=g,
            resource_ref=pending.get("resource_ref", ""))]
    order = {"low": 0, "med": 1, "high": 2}
    grade = max(grades, key=lambda g: order.get(g["level"], 1))
    preview = {"dry_run": True, "executed": False,
               "action": pending.get("action"),
               "targets": targets, "previews": previews,
               "risk_grade": grade,
               "expected_effect": "批准后按预览逐项真实执行并回读回执",
               "impact_scope": "；".join(p["impact_scope"] for p in previews),
               "rollback": "；".join(p["rollback"] for p in previews)}
    return grade, preview


# ---------------------------------------------------------------- 规划里程碑
# 丝滑度 S2：规划期 22–89s 无内容产出 → 真实阶段里程碑 + 确定性
# 骨架预览填充。里程碑只报真实节点（不编造进度百分比）；预览为
# 规则模板草稿并明示 draft，plan.created 权威覆盖。新增 emit 全部
# try/except 包裹，失败不阻断规划。

_PLAN_PHASE_LABELS = {
    "context_ready": "已理解目标，正在拆解计划",
    "model_calling": "模型规划中",
    "response_received": "已收到模型响应",
    "validating": "校验计划中",
    "repairing": "修复计划中",
    "plan_ready": "计划已就绪",
}


def _plan_run_id(run: dict):
    return (run or {}).get("id") or (run or {}).get("run_id")


def _emit_plan_phase(run_id, phase, t0, **extra) -> None:
    if not run_id:
        return
    try:
        import time as _time
        _elapsed = round(_time.monotonic() - t0, 2)
        # 调用方给出 stage_summary 时跳过 DB 摘要计算（首内容快发）
        _summary = extra.pop("stage_summary", None)
        if _summary is None:
            _summary = _stage_summary(run_id, phase, _elapsed)
        _emit(run_id, "plan.phase",
              {"phase": phase,
               "label": _PLAN_PHASE_LABELS.get(phase, phase),
               "elapsed_s": _elapsed,
               # 阶段摘要细化：确定性状态内容（已读证据/当前动作）
               "stage_summary": _summary,
               **extra},
              agent_role="Supervisor")
    except Exception:
        pass


def _emit_plan_preview(run: dict, run_id) -> None:
    """LLM 调用发出前发确定性骨架预览（loop 模板步骤，draft 明示）。"""
    if not run_id:
        return
    try:
        template = _rule_plan(run)
        steps = [{"step_id": s.step_id, "title": s.title,
                  "agent_role": s.agent_role} for s in template.steps]
        _emit(run_id, "plan.preview",
              {"steps": steps, "draft": True,
               "note": "规划草稿，正式计划生成中",
               "loop": (template.scope or {}).get("loop")},
              agent_role="Supervisor")
    except Exception:
        pass


def _step_status_table(plan, statuses: dict = None,
                       completed_steps: list = None,
                       degraded_steps: list = None,
                       skipped_steps: list = None) -> list:
    """完整步骤状态表（plan.updated 载荷）：step_id/title/status。"""
    statuses = dict(statuses or {})
    completed = set(completed_steps or [])
    degraded = set(degraded_steps or [])
    skipped = set(skipped_steps or [])
    # 模型驱动计划状态枚举定版（前端契约）：running/blocked → in_progress
    _mode = ((plan.scope or {}).get("execution_mode")
             if plan is not None else "")
    _status_map = ({"running": "in_progress", "blocked": "in_progress"}
                   if _mode in ("model_loop", "fast_path") else {})
    table = []
    for s in (plan.steps if plan is not None else []):
        status = statuses.get(s.step_id)
        if not status:
            if s.step_id in degraded:
                status = "degraded"
            elif s.step_id in skipped:
                status = "skipped"
            elif s.step_id in completed:
                status = "completed"
            else:
                status = "pending"
        table.append({"step_id": s.step_id, "title": s.title,
                      "status": _status_map.get(status, status)})
    return table


def _emit_plan_updated(run_id, plan, statuses: dict = None, *,
                       changed_step_id=None, reason="",
                       completed_steps: list = None,
                       degraded_steps: list = None,
                       skipped_steps: list = None) -> None:
    """plan.updated 聚合事件：每次计划/步骤状态变更下发完整状态表，
    前端计划卡只消费这一条通道原地更新（Codex turn/plan/updated
    同构模式重写，署名见 docs/borrow-list.md）。"""
    if not run_id or plan is None:
        return
    try:
        _emit(run_id, "plan.updated",
              {"plan_version": plan.plan_version,
               "steps": _step_status_table(
                   plan, statuses, completed_steps, degraded_steps,
                   skipped_steps),
               "changed_step_id": changed_step_id,
               "reason": reason},
              agent_role="Supervisor")
    except Exception:
        pass


def _emit_plan_steps(run_id, plan) -> None:
    """plan.created 发出前逐条发 plan.step_added（正式计划增量上屏）。"""
    if not run_id or plan is None:
        return
    steps = list(getattr(plan, "steps", None) or [])
    total = len(steps)
    for i, s in enumerate(steps, start=1):
        try:
            _emit(run_id, "plan.step_added",
                  {"index": i, "total": total,
                   "step": {"step_id": s.step_id, "title": s.title,
                            "agent_role": s.agent_role}},
                  agent_role="Supervisor")
        except Exception:
            pass


def _llm_plan(run: dict, store, _t0=None) -> Plan:
    """LLM 结构化规划：流式取文本 → JSON → Plan 校验，失败修复 1 次。"""
    client = _role_client("planner")
    if not client.enabled:
        raise RuntimeError("LLM 未配置")
    run_id = run.get("id") or run.get("run_id")
    from . import agent_cancel
    cancel_token = agent_cancel.get_run_token(run_id)
    tools_catalog = sorted(_registered_tools())
    roles = sorted(_valid_roles())
    budget = _budget(run)
    prompt = (
        "你是 CommercePilot Supervisor 规划器。把经营目标拆成可执行计划，"
        "只输出一个 JSON 对象（不要围栏）："
        '{"goal":"...","success_criteria":["..."],"scope":{"loop":"A|B|generic"},'
        '"clarifications":[],"steps":[{"step_id":"s1","title":"...","agent_role":"Orders",'
        '"depends_on":[],"allowed_tools":["orders.anomaly_scan"],'
        '"expected_output":"...","side_effect":"read","approval_required":false,'
        '"resource_ids":[],"budget_allocation":{"credits":0.5,"steps":1,"tool_calls":2}}]}。'
        f"agent_role 只能用：{roles}（选品角色是 Selector 不是 Selection）。"
        f"可用工具：{tools_catalog}。commit 步骤必须 approval_required=true；"
        f"budget_allocation 总和不得超预算（credits≤{budget.max_credits}、"
        f"steps≤{budget.max_steps}、tool_calls≤{budget.max_tool_calls}）；"
        "选品类目标用 scope.loop=\"B\"，步骤依次 research/profit/decision/"
        "listing_draft/deliver（角色 Selector/Selector/Critic/Selector/"
        "Supervisor，工具 selection.analyze/selection.calc_profit，"
        "scope 带 keyword）；订单巡检类用 loop=\"A\"；"
        "resource_ids 只能用上下文给出的 ID；信息不足时 clarifications 非空。\n"
        f"目标：{_instruction(run)}\n上下文：{json.dumps(_context(run), ensure_ascii=False)}\n"
        f"约束：{json.dumps(_constraints(run), ensure_ascii=False)}")
    messages = [{"role": "user", "content": prompt}]
    last_err = ""
    import time as _time
    t0 = _t0 if _t0 is not None else _time.monotonic()
    _timeout_retry = False
    for attempt in range(2):  # 首次 + 有限修复/超时重试 1 次
        if attempt == 0:
            _emit_plan_phase(run_id, "model_calling", t0)
        elif _timeout_retry:
            _emit_plan_phase(run_id, "model_calling", t0, retry=1,
                             note="首次规划调用超时，重试一次")
        else:
            _emit_plan_phase(run_id, "repairing", t0, attempt=attempt + 1)
        try:
            streamed = emit_llm_stream(
                run_id, client, messages, cancel_token=cancel_token,
                phase="planning" if (attempt == 0 or _timeout_retry)
                else "repairing")
        except LLMCallTimeout:
            if attempt == 0:
                _timeout_retry = True
                continue
            raise RuntimeError("LLM 规划调用超时（重试后仍超时）")
        _emit_plan_phase(run_id, "response_received", t0)
        out = {"content": streamed["content"],
               "tool_calls": streamed["tool_calls"]}
        if streamed["tool_calls"]:
            data = {}
        else:
            data = client._parse_json_text(streamed["content"])
        _emit_plan_phase(run_id, "validating", t0)
        try:
            plan = Plan.model_validate(data)
            break
        except Exception as e:
            last_err = str(e)[:300]
            if attempt == 0:
                messages.append({"role": "assistant",
                                 "content": json.dumps(data, ensure_ascii=False)})
                messages.append({"role": "user", "content":
                                 f"计划校验失败：{last_err}。请修复后重新只输出 JSON。"})
                continue
            raise RuntimeError(f"LLM 计划校验失败（修复后仍失败）：{last_err}")
    # 预算结算：Qoder credits 实际值；token 不可得标 unavailable
    try:
        credits = float(client.usage.get("qoder_credits") or 0)
        store.settle_budget(run_id, credits_actual=credits, usage={
            "calls": client.usage.get("calls", 0),
            "prompt_tokens": client.usage.get("prompt_tokens") or "unavailable",
            "completion_tokens": client.usage.get("completion_tokens") or "unavailable",
            "cost_cny": client.usage.get("cost_cny", 0.0),
            "provider": client.usage.get("provider"),
            "model_role": "planner"})
    except Exception:
        pass
    return plan


def _merge_supplemented(plan: Plan, run: dict) -> Plan:
    params = _parse_supplemented_params(run)
    if not params:
        return plan
    scope = dict(plan.scope or {})
    sel = dict(scope.get("selection") or {})
    changed = False
    for k, v in params.items():
        if k in ("shop_id", "shop_scope"):
            if scope.get(k) != v:
                scope[k] = v
                changed = True
            continue
        if k == "keyword":
            if scope.get("keyword") != v:
                scope["keyword"] = v
                changed = True
        if sel.get(k) != v:
            sel[k] = v
            changed = True
    if changed:
        scope["selection"] = sel
        plan.scope = scope
    return plan


def _inject_thread_history(plan: Plan, run: dict) -> Plan:
    """新轮次计划上下文注入上一轮结论/成果引用（可追溯，不冒充本轮证据）。"""
    ctx = _context(run)
    history = ctx.get("thread_history")
    if not history:
        snap = _as_dict(run.get("config_snapshot"))
        history = (_as_dict(snap.get("thread_context")) or {}).get("history")
    if history:
        scope = dict(plan.scope or {})
        scope["thread_history"] = history
        scope["inherited_artifact_ids"] = ctx.get(
            "inherited_artifact_ids") or [
                ref.get("artifact_id") for h in history
                for ref in (h.get("artifact_refs") or [])]
        plan.scope = scope
    return plan


def _tag_plan_chain(plan: Plan, mode: str, rationale: str,
                    reason: str = "") -> Plan:
    """给计划打真实链路标记：执行模式与理由摘要（plan.created 契约）。

    规则路径明示 execution_mode=rule 与其确定性策略，不伪装 LLM 思考；
    LLM 可用但规划失败回退规则时 execution_mode_reason 必须带
    llm_unavailable: <原因>（禁止无声降级，实测根因之一）。
    """
    scope = dict(plan.scope or {})
    scope["execution_mode"] = mode
    scope["plan_rationale"] = rationale
    scope["execution_mode_reason"] = reason or (
        "LLM 规划成功" if mode == "llm" else "未配置 LLM，使用确定性规则计划")
    if mode == "rule" and scope["execution_mode_reason"].startswith(
            "llm_unavailable"):
        scope["llm_fallback_reason"] = scope["execution_mode_reason"]
    plan.scope = scope
    return plan


# LLM 规划常把角色写成近义词（实测 Selection 而非 Selector）导致
# 授权交集为空、整份计划被拒。先做确定性别名归一（只映射到真实
# 存在的角色），仍不合法再走 LLM 修复轮，最后才回退规则并明示原因。
_ROLE_ALIASES = {
    "Selection": "Selector", "选品": "Selector", "Selector": "Selector",
    "Order": "Orders", "Orders": "Orders", "订单": "Orders",
    "Inventory": "Inventory", "库存": "Inventory",
    "Support": "Support", "客服": "Support",
    "Critic": "Critic", "审查": "Critic",
    "Analyst": "Analyst", "分析": "Analyst", "Researcher": "Analyst",
    "Scout": "Scout", "Supervisor": "Supervisor", "Planner": "Supervisor",
    "Listing": "Selector", "上架": "Selector",
}


def _valid_roles() -> set:
    roles = {"Supervisor", "Critic"}
    try:
        from .agents.tools_registry import AGENT_TOOL_ALLOWLIST
        roles |= set(AGENT_TOOL_ALLOWLIST.keys())
    except Exception:
        pass
    try:
        from . import tools_robust
        for spec in tools_robust.list_specs():
            roles |= set(spec.get("permission_scope") or [])
    except Exception:
        pass
    return roles


def _normalize_plan_roles(plan: Plan) -> Plan:
    valid = _valid_roles()
    for step in plan.steps:
        role = (step.agent_role or "").strip()
        if role in valid:
            continue
        alias = _ROLE_ALIASES.get(role)
        if alias and alias in valid:
            step.agent_role = alias
    return plan


def _llm_available_reason(run: dict) -> str:
    """LLM 配置可用性（规划前判定）：返回空串=可用，否则不可用原因。"""
    try:
        client = _role_client("planner")
        if not client.enabled:
            return "LLM 未配置（无可用 provider 凭证）"
        return ""
    except Exception as e:
        return f"LLM 客户端初始化失败：{type(e).__name__}: {str(e)[:120]}"


_RULE_RATIONALE = {
    "A": "确定性规则计划（闭环 A 巡检模板，非 LLM 推理）：订单异常扫描→"
         "库存缺口扫描→约束审查→处置草稿，commit 动作经审批后执行",
    "B": "确定性规则计划（闭环 B 选品模板，非 LLM 推理）：选品证据研究→"
         "利润测算→go/no-go 结论，证据不足时等待补充而非假成功",
    "generic": "确定性规则计划（通用只读模板，非 LLM 推理）：只读证据收集→"
               "带证据引用的结论汇总",
}


def _llm_repair_plan(run: dict, store, plan: Plan, errors: list,
                     _t0=None) -> Plan:
    """授权校验失败修复轮：把校验错误回喂 LLM 修一份新计划（只修 1 次）。"""
    client = _role_client("planner")
    run_id = run.get("id") or run.get("run_id")
    from . import agent_cancel
    cancel_token = agent_cancel.get_run_token(run_id) if run_id else None
    roles = sorted(_valid_roles())
    prompt = (
        "你是 CommercePilot Supervisor 规划器。上一份计划未通过服务端"
        "授权校验，请修复后只输出一个 JSON 对象（不要围栏），字段与"
        "上一份相同。\n"
        f"校验错误：{'；'.join(errors[:8])}\n"
        f"agent_role 只能用：{roles}。allowed_tools 只能用该角色授权内"
        "的工具；budget_allocation 总和不得超预算（credits≤3.0、"
        "steps≤12、tool_calls≤40）；commit 步骤 approval_required=true；"
        "选品类目标用 scope.loop=\"B\" 且步骤依次为 research/profit/"
        "decision/listing_draft/deliver（角色 Selector/Selector/Critic/"
        "Selector/Supervisor，工具 selection.analyze/selection.calc_profit）；"
        "信息不足时 clarifications 非空。\n"
        f"上一份计划：{json.dumps(plan.model_dump(mode='json'), ensure_ascii=False)[:4000]}\n"
        f"目标：{_instruction(run)}")
    import time as _time
    t0 = _t0 if _t0 is not None else _time.monotonic()
    _emit_plan_phase(run_id, "repairing", t0,
                     validation_errors=[str(e)[:120] for e in errors[:3]])
    streamed = emit_llm_stream(run_id, client,
                               [{"role": "user", "content": prompt}],
                               cancel_token=cancel_token, phase="repairing")
    _emit_plan_phase(run_id, "response_received", t0)
    if streamed["tool_calls"]:
        raise RuntimeError("LLM 修复轮未输出计划 JSON")
    data = client._parse_json_text(streamed["content"])
    _emit_plan_phase(run_id, "validating", t0)
    return Plan.model_validate(data)


def _finalize_llm_plan(plan: Plan, run: dict) -> Plan:
    """LLM 计划落点归一：选品域补齐 loop/keyword/假设，执行口径与规则一致。

    闭环 A/B 执行器按规范 step_id 编排；LLM 计划步骤 id 不规范时
    归一为闭环模板步骤（保留 LLM 的目标/澄清/scope，归一动作在
    scope.plan_normalized 明示），避免计划卡与实际执行步骤脱节。
    """
    scope = dict(plan.scope or {})
    tools = {t for s in plan.steps for t in (s.allowed_tools or [])}
    is_selection = scope.get("loop") == "B" or "selection.analyze" in tools
    if is_selection:
        scope["loop"] = "B"
        scope.setdefault("domain", "selection")
        keyword = scope.get("keyword") or _extract_keyword(
            _instruction(run), _context(run), run)
        scope["keyword"] = keyword
        if not keyword and not plan.clarifications:
            plan.clarifications = [
                "请确认要研究的品类/产品关键词（如：宠物喂食器）"]
        sel = dict(scope.get("selection") or {})
        scope["selection"] = sel
        scope.setdefault("market", sel.get("market") or "both")
    canonical = {"A": ["scan_orders", "scan_inventory", "review", "drafts",
                       "commit_tickets"],
                 "B": ["research", "profit", "decision", "listing_draft",
                       "deliver"]}
    loop_kind = scope.get("loop")
    if loop_kind in canonical:
        ids = [s.step_id for s in plan.steps]
        if ids != canonical[loop_kind]:
            template = _rule_plan(run)
            if (template.scope or {}).get("loop") == loop_kind:
                plan.steps = template.steps
                scope["plan_normalized"] = (
                    f"LLM 计划步骤已归一为闭环 {loop_kind} 规范步骤"
                    "（目标/澄清保留 LLM 原文）")
                if loop_kind == "B":
                    scope["keyword"] = scope.get("keyword") or (
                        template.scope or {}).get("keyword", "")
    scope.setdefault("assumptions", _default_assumptions(run, _context(run)))
    plan.scope = scope
    return plan


def _apply_thinking(plan: Plan, run: dict) -> Plan:
    """思考层规划自检与改进（agent_thinking.improve_plan）。

    改进后复过授权校验：通过则采用改进计划（补覆盖步/修依赖/
    跨域组合/并行与证据链标注，scope.thinking 留自检报告）；
    未通过则保留原计划、仅附自检报告与拒绝原因——思考层永不
    绕过授权硬门。CP_THINKING=0 关闭（基线对比开关）。
    """
    import os
    if os.environ.get("CP_THINKING", "1") == "0":
        return plan
    try:
        from . import agent_thinking as th
        improved = th.improve_plan(plan, _instruction(run), _context(run),
                                   authorized_tools=_user_task_tools(run))
        improved = _cap_allocations(improved, run)
        errors = validate_plan(improved, run, _user_task_tools(run),
                               _authorized_resources(run))
        if errors:
            rep = th.evaluate_plan(plan, _instruction(run), _context(run))
            scope = dict(plan.scope or {})
            scope["thinking"] = {
                "complexity": rep["complexity"],
                "coverage_ratio": rep["coverage_ratio"],
                "granularity_fit": rep["granularity_fit"],
                "parallel_groups": rep["parallel_groups"],
                "parallel_opportunities": rep["parallel_opportunities"],
                "issues": rep["issues"], "passed": rep["passed"],
                "improvement_rejected": errors[:3]}
            plan.scope = scope
            return plan
        return improved
    except Exception:
        return plan


def _call_plan_fn(fn, *args, t0=None):
    """调用规划函数并透传里程碑计时起点（兼容旧签名替身）。"""
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    if "_t0" in params:
        return fn(*args, _t0=t0)
    return fn(*args)


def build_plan(run: dict) -> Plan:
    """构建计划：LLM 优先，失败/无 LLM 时确定性规则计划。

    LLM 可用时默认走 LLM：角色别名归一 + 预算封顶 + 授权校验失败
    修复 1 轮；仍失败才回退规则且 execution_mode_reason 明示
    llm_unavailable: <原因>。llm_only 约束下 LLM 失败 → clarifications
    等待用户决定（超时默认假设见澄清契约）。取消信号不降级。
    """
    store = _store()
    import time as _time
    _t0 = _time.monotonic()
    _run_id = _plan_run_id(run)
    _ctx = _context(run)
    _phase_extra = {"goal_summary": _instruction(run)[:80]}
    _mem = _ctx.get("memory_citations") or _as_dict(
        run.get("config_snapshot")).get("memory_citations")
    if _mem is not None:
        _phase_extra["memory_recalled_count"] = len(_mem or [])
    # 首内容已由执行入口快发时去重（里程碑顺序保持不变）
    _first_done = _first_content_emitted(_run_id)
    if not _first_done:
        _emit_plan_phase(_run_id, "context_ready", _t0, **_phase_extra)
    unavailable = _llm_available_reason(run)
    try:
        if unavailable:
            raise RuntimeError(unavailable)
        # 骨架预览在 LLM 调用发出前上屏（规则路径不发 preview，
        # 直接 plan.created）；model_calling 由 _llm_plan 在真实
        # 调用节点发出。
        if not _first_done:
            _emit_plan_preview(run, _run_id)
        plan = _call_plan_fn(_llm_plan, run, store, t0=_t0)
        plan = _cap_allocations(_normalize_plan_roles(plan), run)
        errors = validate_plan(plan, run, _user_task_tools(run),
                               _authorized_resources(run))
        if errors:
            plan = _call_plan_fn(_llm_repair_plan, run, store, plan,
                                 errors, t0=_t0)
            plan = _cap_allocations(_normalize_plan_roles(plan), run)
            errors = validate_plan(plan, run, _user_task_tools(run),
                                   _authorized_resources(run))
            if errors:
                raise RuntimeError("LLM 计划未通过授权校验（修复后仍失败）："
                                   + "；".join(errors[:3]))
        plan = _finalize_llm_plan(plan, run)
        try:
            client = _role_client("planner")
            provider = getattr(client.config, "provider", "") or ""
            model = getattr(client.config, "model", "") or ""
        except Exception:
            provider, model = "", ""
        plan = _tag_plan_chain(
            plan, "llm",
            "LLM 结构化规划并通过服务端授权校验；执行中逐工具取证、"
            "步末反思与 Critic 门禁后才出结论",
            reason=f"LLM 规划成功（provider={provider or 'llm'}"
                   f"，model={model or 'default'}）")
        plan = _apply_thinking(
            _inject_thread_history(_merge_supplemented(plan, run), run), run)
        _emit_plan_phase(_run_id, "plan_ready", _t0,
                         step_count=len(plan.steps),
                         execution_mode="llm")
        return plan
    except _CancelRequested:
        raise
    except Exception as e:
        from .agents.llm_client import LLMCancelled
        if isinstance(e, LLMCancelled):
            raise _CancelRequested() from e
        reason = f"llm_unavailable: {type(e).__name__}: {str(e)[:200]}"
        if _constraints(run).get("llm_only"):
            plan = _rule_plan(run)
            plan.clarifications = [f"LLM 规划失败（{str(e)[:120]}），"
                                   "已按 llm_only 约束等待你的决定：重试 LLM 或允许规则计划"]
            plan = _tag_plan_chain(
                plan, "rule",
                "LLM 规划失败且 llm_only 约束生效：仅生成规则计划草案"
                "等待用户决定，不冒充 LLM 规划结论",
                reason=reason)
            _emit_plan_phase(_run_id, "plan_ready", _t0,
                             step_count=len(plan.steps),
                             execution_mode="rule")
            return _inject_thread_history(plan, run)
        plan = _cap_allocations(_rule_plan(run), run)
        plan = _tag_plan_chain(
            plan, "rule",
            _RULE_RATIONALE.get((plan.scope or {}).get("loop"), _RULE_RATIONALE["generic"]),
            reason=reason)
        plan = _apply_thinking(_inject_thread_history(
            _merge_supplemented(plan, run), run), run)
        _emit_plan_phase(_run_id, "plan_ready", _t0,
                         step_count=len(plan.steps),
                         execution_mode="rule")
        return plan


def _authorized_resources(run: dict) -> set:
    ctx = _context(run)
    ids = {str(x) for x in (ctx.get("resource_ids") or [])}
    if ctx.get("shop_id"):
        ids.add(str(ctx["shop_id"]))
    # 受权查询结果填充点：执行前查询（订单/库存 ID）在 ctx 动态扩展
    return ids


# ---------------------------------------------------------------- 真实链路摘要

def _summarize_tool_value(value) -> str:
    """工具结果结构摘要（计数/键名），替代裸 str(value) 截断。"""
    if isinstance(value, dict):
        parts = []
        for k in sorted(value)[:6]:
            v = value[k]
            if isinstance(v, (list, tuple)):
                parts.append(f"{k}×{len(v)}")
            elif isinstance(v, dict):
                parts.append(f"{k}{{…}}")
            elif isinstance(v, (int, float, bool)) or v is None:
                parts.append(f"{k}={v}")
            else:
                parts.append(f"{k}={str(v)[:30]}")
        return "，".join(parts)[:200] or "（空结果）"
    if isinstance(value, (list, tuple)):
        return f"列表×{len(value)}"
    return str(value)[:200]


def _tool_evidence_summary(tool, res) -> dict:
    """tool.completed 证据摘要：本工具产出规模（证据落点在 add_evidence）。"""
    if not res.ok:
        return {"count": 0, "items": [], "sources": [],
                "note": "工具失败，无证据产出"}
    v = res.value
    count = 0
    if isinstance(v, dict):
        for k in ("items", "anomalies", "candidates", "products", "hotspots"):
            if isinstance(v.get(k), list):
                count = len(v[k])
                break
        else:
            count = 1 if v else 0
    elif isinstance(v, (list, tuple)):
        count = len(v)
    return {"count": count, "items": [], "sources": [tool],
            "note": "证据条目经 evidence.added 事件逐条落点"}


def _independent_sources(ctx, plan) -> list:
    """监督器口径独立来源：非演示证据的 distinct source。

    case_precedent 须交叉验证不计入；用户补充价/成本（user_provided）
    为真实商家数据、明示口径后计入（方案 §8.2）。子运行合并证据
    经 store 落账不进父 ctx.evidence_local，须一并计入（按原始
    来源 origin_source 归并，防同一底层源被子运行数虚增）——只数
    evidence_local 会把有 16 条证据的运行误判为单来源并一票否决
    （2026-12-17 审计 S3）。
    """
    found = {str(e.get("source")) for e in ctx.evidence_local
             if e.get("source") and not e.get("is_demo")
             and e.get("source") != "case_precedent"}
    try:
        for e in _store().list_evidence(ctx.run_id, limit=500) or []:
            src = str(e.get("source") or "")
            if not src or e.get("is_demo") or src == "case_precedent":
                continue
            if src.startswith("child_run:"):
                origin_src = str((e.get("payload") or {}).get(
                    "origin_source") or "")
                found.add(origin_src or src)
            else:
                found.add(src)
    except Exception:
        pass
    sources = sorted(found)
    sel = ((plan.scope or {}).get("selection") or {}) if plan else {}
    if sel.get("cost_cny") is not None or sel.get("price_cny") is not None:
        if "user_provided" not in sources:
            sources.append("user_provided")
    return sorted(sources)


# ---------------------------------------------------------------- 执行上下文

class _Ctx:
    """步骤执行上下文：事件/预算/checkpoint/暂停取消/证据/产物统一收口。"""

    def __init__(self, run, plan, checkpoint):
        self.store = _store()
        self.run = run
        self.run_id = run.get("id") or run.get("run_id")
        self.plan = plan
        self.constraints = _constraints(run)
        self.dry_run = _run_dry_run(run)
        self.authorized_tools = _user_task_tools(run)
        self.authorized_resources = _authorized_resources(run)
        self.completed_steps = list(checkpoint.get("completed_steps") or [])
        self.step_cache = checkpoint.get("step_cache") or {}
        self._current = None
        self._skipping = False
        self.evidence_local = []
        # 恢复路径：已完成步骤的证据从底座回填账本（否则 Critic 在
        # 恢复运行上看到空证据、误拦截结论）。底座无 list_evidence
        # 时回退其 evidence 列表属性（测试替身同口径）。
        try:
            _rows = []
            _list_ev = getattr(self.store, "list_evidence", None)
            if callable(_list_ev):
                _rows = _list_ev(self.run_id) or []
            elif isinstance(getattr(self.store, "evidence", None), list):
                _rows = [e for e in self.store.evidence
                         if e.get("run_id") == self.run_id]
            for _r in _rows:
                if isinstance(_r, dict):
                    self.evidence_local.append(
                        {"id": _r.get("id") or _r.get("evidence_id"), **_r})
        except Exception:
            pass
        self.artifacts_local = []
        # 协作式取消令牌树：run 根 → step 子 → tool 子
        from . import agent_cancel
        self.cancel_token = agent_cancel.ensure_run_token(self.run_id)
        self._step_token = None
        # Esc/停止端到端：run 取消即中断本运行用过的浏览器会话
        # （Freefall Esc 全停映射），在途浏览器动作下一次复检即停。
        self.browser_sessions = set()
        # 工具终态恰好一次守卫：同一 tool_call_id 只发一条
        # completed/failed/cancelled 终态事件（完整性加固）
        self._terminal_tool_calls = set()
        # 步骤状态表（plan.updated 聚合通道）：pending/running/
        # completed/degraded/skipped/blocked/failed
        self.step_statuses: dict = {}
        self.degraded_steps: list = []
        # 预算预留：工具调用按阶段计数（repair/route 合计子预算
        # ≤总预算 60%，保结论步额度）
        self.budget_phase = "main"
        self.tool_calls_by_phase = {"main": 0, "repair": 0, "route": 0}
        # 中途推理结构化引用：tool_call_id → 本步随后入账的证据 id
        self.tool_result_refs: dict = {}
        self._last_tool_call_by_step: dict = {}

        def _interrupt_browser(_reason=""):
            try:
                from . import browser_tools as _bt
                for _sid in list(self.browser_sessions):
                    _bt.request_interrupt(_sid)
            except Exception:
                pass
        self._interrupt_browser = _interrupt_browser
        self.cancel_token.on_cancel(_interrupt_browser)
        self.steer_notes = list(checkpoint.get("steer_notes") or [])
        # 思考层状态：断言登记表/假设登记表/修正记录/证据链（多跳）。
        # checkpoint 持久化优先（重规划/恢复后延续），缺失时按计划
        # scope 假设重建登记表。假设被推翻后的修正值回写 plan.scope，
        # 使重跑步骤以证据修正值取证而非重复旧假设。
        self.thinking_claims = None
        self.thinking_assumptions = None
        self.thinking_corrections = []
        self.thinking_replans = 0
        self.pending_replan_steps = []
        self.step_evidence = {}
        try:
            from . import agent_thinking as _th
            _tstate = checkpoint.get("thinking") or {}
            self.thinking_claims = _th.ClaimRegistry.from_list(
                _tstate.get("claims"))
            self.thinking_assumptions = _th.AssumptionRegistry.from_list(
                _tstate.get("assumptions"))
            if not self.thinking_assumptions.entries:
                self.thinking_assumptions = _th.build_assumption_registry(
                    plan)
            self.thinking_corrections = list(
                _tstate.get("corrections") or [])
            self.thinking_replans = int(_tstate.get("replans") or 0)
            for _sid, _cache in (self.step_cache or {}).items():
                _evs = (_cache or {}).get("evidence") or []
                if _evs:
                    self.step_evidence[_sid] = list(_evs)
            _scope = dict(plan.scope or {})
            _sel = dict(_scope.get("selection") or {})
            _changed = False
            for _e in self.thinking_assumptions.entries:
                if _e.get("status") != "refuted":
                    continue
                _corr = next((h.get("corrected_value")
                              for h in reversed(_e.get("history") or [])
                              if h.get("corrected_value") is not None), None)
                if _corr is not None and _e.get("key") in (
                        "cost_cny", "price_cny"):
                    _sel[_e["key"]] = _corr
                    _sel[f"{_e['key']}_source"] = "evidence_corrected"
                    _changed = True
            if _changed:
                _scope["selection"] = _sel
                plan.scope = _scope
        except Exception:
            pass

    def emit_event(self, etype, payload=None, step_id=None,
                   agent_role=None):
        """执行线事件出口（闭环逻辑经此发证据修复等事件）。"""
        _emit(self.run_id, etype, payload or {},
              step_id=step_id or self._current, agent_role=agent_role)

    # -- checkpoint --
    def _save_checkpoint(self):
        payload = {
            "completed_steps": self.completed_steps,
            "step_cache": self.step_cache,
            "plan_version": self.plan.plan_version,
            # 思考层状态随 checkpoint 持久化：重规划/恢复后断言与
            # 假设登记延续，已推翻假设不复活（防重规划循环）
            "thinking": {
                "claims": (self.thinking_claims.to_list()
                           if self.thinking_claims else []),
                "assumptions": (self.thinking_assumptions.to_list()
                                if self.thinking_assumptions else []),
                "corrections": list(self.thinking_corrections or []),
                "replans": int(self.thinking_replans or 0)}}
        # 问题卡是可改入口：后续检查点不得覆盖丢失 pending_question
        try:
            existing = self.store.load_checkpoint(self.run_id, "step_done")
            existing = (existing.get("payload") or existing) \
                if isinstance(existing, dict) else {}
            if existing.get("pending_question"):
                payload["pending_question"] = existing["pending_question"]
        except Exception:
            pass
        self.store.save_checkpoint(self.run_id, "step_done", payload)

    def _check_control(self):
        # 以本运行绑定的 store 为准（真实 store 与测试替身同口径）；
        # agent_controls.check_control 的终态语义在此等价实现，避免
        # 跨 store 读取导致误判。取消令牌为内存快路径，store 标志兜底。
        if self.cancel_token.is_cancelled():
            raise _CancelRequested()
        if self.store.is_cancel_requested(self.run_id):
            self.cancel_token.cancel("cancel_requested")
            raise _CancelRequested()
        run = self.store.get_run(self.run_id) or {}
        if _status(run) in (RunStatus.cancelling, RunStatus.cancelled):
            raise _CancelRequested()
        if self.store.is_pause_requested(self.run_id):
            raise _PauseRequested()
        if _status(run) in (RunStatus.pausing, RunStatus.paused):
            raise _PauseRequested()

    def _reserve(self, credits=0.0, steps=0, tool_calls=0):
        ok = self.store.reserve_budget(self.run_id, credits=credits,
                                       steps=steps, tool_calls=tool_calls)
        if not ok:
            raise _BudgetExceeded()

    # -- 步骤状态与预算预留 --
    def set_step_status(self, step_id, status, reason=""):
        """更新步骤状态并下发 plan.updated 聚合事件（完整状态表）。"""
        if self.step_statuses.get(step_id) == status:
            return
        self.step_statuses[step_id] = status
        _emit_plan_updated(self.run_id, self.plan, self.step_statuses,
                           changed_step_id=step_id, reason=reason)

    def mark_step_degraded(self, step_id, reason=""):
        """证据缺项步降级执行标记：step.degraded + plan.updated。"""
        if step_id not in self.degraded_steps:
            self.degraded_steps.append(step_id)
        step = next((s for s in self.plan.steps
                     if s.step_id == step_id), None)
        _emit(self.run_id, "step.degraded",
              {"step_id": step_id, "reason": reason,
               "human_summary": f"步骤「{step.title if step else step_id}」"
                                "因证据缺项降级执行，已产出降级产物"},
              step_id=step_id,
              agent_role=step.agent_role if step else "Supervisor")
        self.set_step_status(step_id, "degraded", reason=reason)

    def reopen_step(self, step_id):
        """降级步在证据补齐后重开全量执行（移出完成集与降级集）。"""
        if step_id in self.completed_steps:
            self.completed_steps.remove(step_id)
        if step_id in self.degraded_steps:
            self.degraded_steps.remove(step_id)
        self.set_step_status(step_id, "pending",
                             reason="证据已补齐，降级步重跑全量执行")

    def repair_route_cap(self) -> int:
        from .agent_routes import repair_route_budget_cap
        return repair_route_budget_cap(
            int(_budget(self.run).max_tool_calls), 0)

    def repair_calls_spent(self) -> int:
        return (self.tool_calls_by_phase.get("repair", 0)
                + self.tool_calls_by_phase.get("route", 0))

    def repair_budget_exhausted(self) -> bool:
        return self.repair_calls_spent() >= self.repair_route_cap()

    def route_tool_call_budget(self) -> int:
        from .agent_routes import repair_route_budget_cap
        return repair_route_budget_cap(
            int(_budget(self.run).max_tool_calls),
            self.repair_calls_spent())

    # -- 步骤边界 --
    def begin_step(self, step_id):
        self._current = step_id
        step_obj = next((s for s in self.plan.steps if s.step_id == step_id), None)
        # 已完成步骤复用缓存跳过；commit 步骤跨 attempt 永不重跑
        # （agent_checkpoint 硬保证，覆盖 checkpoint completed_steps 之外情形）
        self._skipping = step_id in self.completed_steps
        if not self._skipping and step_obj is not None:
            try:
                from .agent_checkpoint import should_skip_step
                self._skipping = bool(should_skip_step(self.run_id, step_obj))
            except Exception:
                pass
        if self._skipping:
            return
        self.set_step_status(step_id, "running")
        # 思考层重规划边界：上一步反思判定假设推翻且受影响步含
        # 未执行步 → 在步边界抛信号，由执行入口版本化重规划后重入
        if self.pending_replan_steps and self.thinking_replans < 2:
            _affected = list(self.pending_replan_steps)
            self.pending_replan_steps = []
            raise _ReplanRequested(_affected)
        self._check_control()
        self._step_token = self.cancel_token.child(f"step:{step_id}")
        self._apply_steers_at_boundary(step_id)
        self._reserve(steps=1)
        step = next((s for s in self.plan.steps if s.step_id == step_id), None)
        role = step.agent_role if step else "Supervisor"
        # 真实委派：创建 child run（上下文隔离+预算切片）；失败时回退
        # 事件级子运行语义，不假装已创建真实子运行。
        self._child_run_id = f"{self.run_id}:{step_id}"
        try:
            from .agent_delegation import delegate as _delegate
            _res = _delegate(
                self.run_id, step or step_id, role,
                subtask_input={
                    "sub_goal": step.expected_output if step else step_id,
                    "evidence_ids": [e.get("id") for e in self.evidence_local],
                    "resource_ids": (step.resource_ids if step else []),
                },
                allowed_tools=(step.allowed_tools if step else []))
            if _res.get("ok") and _res.get("child_run_id"):
                self._child_run_id = _res["child_run_id"]
                return
        except Exception:
            pass
        _emit(self.run_id, "agent.delegated",
              {"child_run_id": self._child_run_id, "real_child_run": False,
               "sub_goal": step.expected_output if step else step_id,
               "allowed_tools": step.allowed_tools if step else []},
              step_id=step_id, agent_role=role)
        _emit(self.run_id, "agent.started",
              {"child_run_id": self._child_run_id},
              step_id=step_id, agent_role=role)

    def _apply_steers_at_boundary(self, step_id):
        """Steer 边界注入：工具调用前把待应用转向消息注入计划上下文。

        applied 后 plan.scope.steer_messages 与商家参数（成本/售价）
        同步更新，后续步骤与重规划均可读；steer.applied 事件由
        store 同事务落库（带 latency_ms）。
        """
        apply_fn = getattr(self.store, "apply_pending_steers", None)
        if not callable(apply_fn):
            return []
        try:
            applied = apply_fn(self.run_id, boundary="step_start",
                               step_id=step_id)
        except Exception:
            return []
        if not applied:
            return []
        for s in applied:
            self.steer_notes.append({
                "steer_id": s.get("steer_id"), "message": s.get("message"),
                "applied_step_id": step_id,
                "latency_ms": s.get("latency_ms")})
        scope = dict(self.plan.scope or {})
        scope["steer_messages"] = [
            {"steer_id": n["steer_id"], "message": n["message"]}
            for n in self.steer_notes]
        self.plan.scope = scope
        # 转向消息中的商家参数吸收进后续步骤口径（成本/售价/品类/店铺）
        run = self.store.get_run(self.run_id) or self.run
        params = _parse_supplemented_params(run)
        if params:
            sel = dict(scope.get("selection") or {})
            for k, v in params.items():
                if k in ("shop_id", "shop_scope"):
                    scope[k] = v
                    continue
                if k == "keyword":
                    scope["keyword"] = v
                sel[k] = v
            scope["selection"] = sel
            self.plan.scope = scope
        self.store.save_checkpoint(self.run_id, "step_done", {
            "completed_steps": self.completed_steps,
            "step_cache": self.step_cache,
            "plan_version": self.plan.plan_version,
            "steer_notes": self.steer_notes})
        return applied

    def end_step(self, step_id, summary=""):
        if self._skipping:
            self._skipping = False
            return
        if step_id not in self.completed_steps:
            self.completed_steps.append(step_id)
        self.set_step_status(
            step_id,
            "degraded" if step_id in self.degraded_steps
            else "completed")
        self._save_checkpoint()
        _done = False
        try:
            from .agent_delegation import complete_child as _complete_child
            _res = _complete_child(
                getattr(self, "_child_run_id", ""),
                output={"summary": summary},
                evidence_ids=[e.get("id") for e in self.evidence_local])
            _done = bool(_res.get("ok"))
        except Exception:
            _done = False
        if not _done:
            _emit(self.run_id, "agent.completed", {"summary": summary},
                  step_id=step_id)
        # 真实链路：步末结构化反思（agent_thinking.reflect_step）——
        # 缺什么（具体证据种类）/哪条路线补（线1路线名）/置信度
        # （0-1 带依据）/断言冲突纠错/假设验证；旧字段口径保留
        # （sufficient=必需证据齐∧独立来源≥2，硬门不变）。
        step = next((s for s in self.plan.steps
                     if s.step_id == step_id), None)
        present = sorted({str(e.get("domain") or e.get("source"))
                          for e in self.evidence_local if e.get("source")})
        sources = _independent_sources(self, self.plan)
        _mode = (self.plan.scope or {}).get("execution_mode", "rule")
        _consumes = []
        for _dep in (step.depends_on if step else []):
            _consumes += list(self.step_evidence.get(_dep) or [])
        _refl_payload = None
        try:
            from . import agent_thinking as _th
            _refl = _th.reflect_step(
                step, self.evidence_local,
                claims=(self.thinking_claims.to_list()
                        if self.thinking_claims else []),
                assumptions=self.thinking_assumptions,
                independent_sources=sources, plan=self.plan,
                completed_steps=self.completed_steps)
            if self.thinking_claims is not None:
                _th.apply_corrections(self.thinking_claims,
                                      _refl["corrections"])
            for _corr in _refl["corrections"]:
                self.thinking_corrections.append(_corr)
                _emit(self.run_id, "reflection.correction",
                      {**_corr, "execution_mode": _mode},
                      step_id=step_id, agent_role="Critic")
            for _tr in _refl["assumption_transitions"]:
                _emit(self.run_id, f"assumption.{_tr['to_status']}",
                      {**_tr, "execution_mode": _mode}, step_id=step_id)
                if _tr["to_status"] == "refuted" and \
                        _tr.get("corrected_value") is not None and \
                        _tr.get("key") in ("cost_cny", "price_cny"):
                    _scope = dict(self.plan.scope or {})
                    _sel = dict(_scope.get("selection") or {})
                    _sel[_tr["key"]] = _tr["corrected_value"]
                    _sel[f"{_tr['key']}_source"] = "evidence_corrected"
                    _scope["selection"] = _sel
                    self.plan.scope = _scope
            if _refl["replan_steps"]:
                self.pending_replan_steps = list(_refl["replan_steps"])
            _decision = _refl["decision"]
            _legacy_decision = "gap_noted" if _decision == "requery" \
                else _decision
            _refl_payload = {
                "round": len(self.completed_steps), "phase": "step_end",
                "step_id": step_id, "present_kinds": present,
                "missing_kinds": _refl["missing_kinds"],
                "sufficient": _refl["sufficient"],
                # 三段文案契约：缺 X，因为 Y，所以查 Z（与终局同口径）
                "note": _th.reflection_note(
                    _refl, evidence_count=len(self.evidence_local),
                    source_count=len(sources)),
                # 中途推理结构化引用：判定所依证据与工具产出映射
                "based_on_evidence_ids": [
                    e.get("id") for e in self.evidence_local
                    if e.get("id") and not e.get("is_demo")][-50:],
                "tool_result_refs": dict(self.tool_result_refs),
                "decision": _legacy_decision,
                "thinking_decision": _decision,
                "confidence": _refl["confidence"],
                "confidence_basis": _refl["confidence_basis"],
                "missing_detail": _refl["missing_detail"],
                "routes": _refl["routes"],
                "corrections": _refl["corrections"],
                "assumption_transitions":
                    _refl["assumption_transitions"],
                "replan_steps": _refl["replan_steps"],
                "evidence_chain": {
                    "consumes_evidence_ids": _consumes,
                    "produces_evidence_ids": list(
                        self.step_evidence.get(step_id) or [])},
                "independent_source_count": len(sources),
                "independent_sources": sources,
                "evidence_count": len(self.evidence_local),
                "execution_mode": _mode}
        except Exception:
            _refl_payload = None
        if _refl_payload is None:
            ev_sources = {str(e.get("source"))
                          for e in self.evidence_local}
            missing_req = [t for t in ((step.required_evidence if step
                                        else []) or [])
                           if t not in ev_sources]
            _refl_payload = {
                "round": len(self.completed_steps), "phase": "step_end",
                "step_id": step_id, "present_kinds": present,
                "missing_kinds": missing_req,
                "sufficient": not missing_req and len(sources) >= 2,
                "note": (f"缺{'、'.join(missing_req)}，因为本步必需证据"
                         "未入账，所以查换数据源路线补查"
                         f"（步末证据 {len(self.evidence_local)} 条，"
                         f"独立来源 {len(sources)} 个）"
                         if missing_req else
                         f"证据充分：步末证据 {len(self.evidence_local)} 条，"
                         f"独立来源 {len(sources)} 个，可进入下一步"),
                "based_on_evidence_ids": [
                    e.get("id") for e in self.evidence_local
                    if e.get("id") and not e.get("is_demo")][-50:],
                "tool_result_refs": dict(self.tool_result_refs),
                "decision": "gap_noted" if missing_req else "continue",
                "independent_source_count": len(sources),
                "independent_sources": sources,
                "evidence_count": len(self.evidence_local),
                "execution_mode": _mode}
        _emit(self.run_id, "reflection.round", _refl_payload,
              step_id=step_id)
        self._save_checkpoint()
        self._check_control()

    # -- 工具网关 --
    def call_tool(self, step_id, tool, args, agent="Supervisor", approved=None,
                  external_tool_call_id=None):
        # external_tool_call_id：模型驱动循环下 SDK 的 tool_use id，
        # 事件 tool_call_id 与 tool.progress 共用同一 id（前端按 id
        # 关联参数进度与工具卡）；幂等键仍由内部 key 承担。
        from .agent_loops import idem_key as _idem
        from .tools_robust import execute_tool
        args = dict(args or {})
        _route_attempt = str(args.pop("_route_attempt", "") or "")
        key = _idem(self.run_id, step_id, tool, args)
        if _route_attempt:
            key = f"{key}:route:{_route_attempt}"
        cache_key = f"{tool}:{content_hash_of(args)[:12]}"
        if _route_attempt:
            cache_key = f"{cache_key}:route:{_route_attempt}"
        if self._skipping:
            cached = (self.step_cache.get(step_id, {}).get("tools") or {}).get(cache_key)
            from .tools_robust import ToolResult
            return ToolResult(ok=True, tool=tool, agent=agent, value=cached,
                              deduped=True, status="succeeded")
        # dry-run 贯通（Freefall 安全门）：任何 commit 写动作先出预览
        # （将执行什么+预期效果+影响范围+回滚方式），不进执行网关——
        # tool_executions/tickets 计数零变化。
        if self.dry_run:
            try:
                from .tools_robust import get_spec as _get_spec
                _se = _get_spec(tool).side_effect
            except Exception:
                _se = "read"
            if _se == "commit":
                from .tools_robust import ToolResult as _TR
                grade = decider_risk_grade(tool, args, run=self.run,
                                           ctx=self, step_id=step_id)
                preview = build_write_preview(tool, args, grade=grade)
                self.create_artifact(step_id, "dry_run_preview", preview, [])
                _emit(self.run_id, "tool.completed",
                      {"tool": tool, "tool_call_id": key, "status": "succeeded",
                       "dry_run": True, "duration_ms": 0,
                       "evidence_summary": {"count": 0, "items": [],
                                            "sources": []},
                       "human_summary": "已生成写动作预览（未执行，批准后才真实执行）",
                       "detail": "dry-run 预览（未执行）",
                       "summary": "dry-run 预览（未执行）",
                       "risk_grade": grade},
                      step_id=step_id, agent_role=agent)
                self._terminal_tool_calls.add(key)
                return _TR(ok=True, tool=tool, agent=agent, value=preview,
                           status="succeeded")
        # 浏览器工具注入 dry_run；run/tool_call 关联在证据落点时补齐
        # （run_id 与网关参数同名，不可经工具参数注入）
        if tool.startswith("browser."):
            args.setdefault("dry_run", self.dry_run)
            self.browser_sessions.add(str(args.get("session_id") or "default"))
        # 工具调用优化（线3）：参数前置校验+记忆填参+失败修复回路在
        # 网关外完成（修复不计工具调用）；写工具审批门不变（仍由网关
        # 与本方法既有 dry-run/approved 路径把守）。修复失败不阻断：
        # 原参数照常进网关，网关 schema 校验给出最终裁决。
        _prep = None
        _orig_cache_key = cache_key
        try:
            from . import agent_tool_routing as _routing
            _step_obj = next((s for s in self.plan.steps
                              if s.step_id == step_id), None)
            _query = (f"{getattr(_step_obj, 'expected_output', '')} "
                      f"{_instruction(self.run)}").strip()
            _prep = _routing.prepare_args(tool, args, run_id=self.run_id,
                                          query=_query)
            if _prep["args"] != args:
                args = _prep["args"]
                key = _idem(self.run_id, step_id, tool, args)
                if _route_attempt:
                    key = f"{key}:route:{_route_attempt}"
                cache_key = f"{tool}:{content_hash_of(args)[:12]}"
                if _route_attempt:
                    cache_key = f"{cache_key}:route:{_route_attempt}"
            if _prep["filled"] or _prep["repair_rounds"]:
                _emit(self.run_id, "tool.args_repaired",
                      {"tool": tool,
                       "tool_call_id": external_tool_call_id or key,
                       "first_try_ok": _prep["first_try_ok"],
                       "filled": _prep["filled"],
                       "repair_rounds": _prep["repair_rounds"],
                       "errors": _prep["errors"],
                       "note": "记忆填参/参数修复在网关外完成，来源已明示"},
                      step_id=step_id, agent_role=agent)
        except Exception:
            _prep = None
        self._check_control()
        self._reserve(tool_calls=1)
        self.tool_calls_by_phase[self.budget_phase] = (
            self.tool_calls_by_phase.get(self.budget_phase, 0) + 1)
        event_call_id = external_tool_call_id or key
        self._last_tool_call_by_step[step_id] = event_call_id
        from .agent_events import summarize_args
        _started_payload = {
            "tool": tool, "tool_call_id": event_call_id,
            "idempotency_key": key,
            "args_summary": summarize_args(args),
            "args_keys": sorted(args.keys()),
            "execution_mode": (self.plan.scope or {}).get(
                "execution_mode", "rule")}
        _decider_source = (self.plan.scope or {}).get("decider_source")
        if _decider_source:
            _started_payload["decider_source"] = _decider_source
        _emit(self.run_id, "tool.started", _started_payload,
              step_id=step_id, agent_role=agent)
        try:
            res = self._execute_tool_cancellable(
                step_id, tool, key, agent, approved, args,
                event_call_id=event_call_id)
        except (_CancelRequested, _PauseRequested, _BudgetExceeded):
            raise
        except Exception as _tool_exc:
            # 工具线程/网关内部异常不得让 run 悬挂（完整性加固）：
            # 转失败 ToolResult 走既有终态路径发 tool.failed（恰好
            # 一次），步骤失败后由路线引擎/有界收尾接管。
            from .tools_robust import ToolResult as _TR2
            res = _TR2(
                ok=False, tool=tool, agent=agent,
                error=(f"tool_execution_error: "
                       f"{type(_tool_exc).__name__}: "
                       f"{str(_tool_exc)[:200]}"),
                status="failed", duration_ms=0)
        # 浏览器截图证据落 evidence（关联 run/tool_call）；帧引用
        # （frame_seq+sha256 哈希链）随 tool.progress/tool.completed
        # 事件流出，前端可按帧序回放观察→动作→再观察。
        _frames = []
        if res.ok and tool.startswith("browser.") and isinstance(res.value, dict):
            _frames = res.value.get("frames") or []
            for ev in res.value.get("evidence") or []:
                try:
                    self.add_evidence(step_id, {
                        "source": tool, "domain": "browser",
                        "resource_ref": ev.get("path", ""),
                        "fetched_at": None,
                        "content_hash": ev.get("sha256", ""),
                        "is_demo": False,
                        "quality_scope": "浏览器截图取证（白名单页面）",
                        "summary": f"{tool} {ev.get('phase', '')} 帧"
                                   f"#{ev.get('frame_seq')} "
                                   f"sha256={str(ev.get('sha256', ''))[:12]}",
                        "payload": {**ev, "run_id": self.run_id,
                                    "tool_call_id": key}})
                except Exception:
                    pass
            if _frames:
                _emit(self.run_id, "tool.progress",
                      {"tool": tool, "tool_call_id": event_call_id,
                       "phase": "frames_captured", "frames": _frames,
                       "frame_count": len(_frames)},
                      step_id=step_id, agent_role=agent)
        # 工具调用优化（线3）：历史落库（成功率加权真源）+ 结果压缩
        # （摘要进上下文，原文经证据/blob 可回查；溯源字段硬保留）。
        _compression = None
        try:
            from . import agent_tool_routing as _routing
            _routing.record_tool_outcome(
                self.run_id, step_id, tool, bool(res.ok),
                schema_ok=bool(_prep["first_try_ok"]) if _prep else True,
                args=args, duration_ms=res.duration_ms,
                degraded=bool(getattr(res, "degraded", False)))
            if res.ok and res.value is not None:
                _compression = _routing.compress_result(
                    tool, res.value, run_id=self.run_id)
                if _compression["raw_chars"] > 2000:
                    _emit(self.run_id, "tool.result_compressed",
                          {"tool": tool, "tool_call_id": event_call_id,
                           "blob_id": _compression["blob_id"],
                           "content_hash": _compression["content_hash"],
                           "compression_ratio": _compression["compression_ratio"],
                           "key_retention": _compression["key_retention"],
                           "provenance_retained": _compression["provenance_retained"],
                           "note": "长结果已压缩进上下文，原文可回查"},
                          step_id=step_id, agent_role=agent)
        except Exception:
            _compression = None
        etype = ("tool.completed" if res.ok else
                 "tool.outcome_unknown" if res.status == "unknown" else "tool.failed")
        from .agent_events import human_tool_summary
        _detail = (_summarize_tool_value(res.value) if res.ok else res.error)
        # 终态恰好一次：同 tool_call_id 已发终态则不再重复发
        if key in self._terminal_tool_calls:
            return res
        self._terminal_tool_calls.add(key)
        _terminal_payload_extra = {"idempotency_key": key}
        if _decider_source:
            _terminal_payload_extra["decider_source"] = _decider_source
        _emit(self.run_id, etype,
              {"tool": tool, "tool_call_id": event_call_id,
               **_terminal_payload_extra, "status": res.status,
               # 人话摘要供卡片主文案；detail 保留原摘要串（参数/结构串），
               # summary 保留兼容旧消费方。
               "human_summary": human_tool_summary(
                   tool, res.ok, res.value if res.ok else None,
                   None if res.ok else res.error),
               "detail": _detail,
               "summary": _detail,
               "context_summary": (_compression or {}).get("summary", ""),
               "compression": ({k: _compression[k] for k in (
                   "blob_id", "content_hash", "compression_ratio",
                   "key_retention", "provenance_retained")}
                   if _compression else None),
               "param_first_try_ok": (_prep or {}).get("first_try_ok"),
               "evidence_summary": _tool_evidence_summary(tool, res),
               "frames": _frames,
               "deduped": res.deduped, "duration_ms": res.duration_ms,
               # 结构化错误回喂（失败时）：前端/审计呈现可行动原因，
               # 推理层换路决策与网关分类同口径
               "error": None if res.ok else res.error,
               "error_kind": getattr(res, "error_kind", "") or None,
               "retryable": bool(getattr(res, "retryable", False)),
               "suggested_action": getattr(res, "suggested_action", "") or None,
               "fallback_tools": list(getattr(res, "fallback_tools", ()) or ()),
               "execution_mode": (self.plan.scope or {}).get(
                   "execution_mode", "rule")},
              step_id=step_id, agent_role=agent)
        cache = self.step_cache.setdefault(step_id, {"tools": {}, "evidence": [],
                                                     "artifacts": []})
        if res.ok:
            try:
                _cached_value = json.loads(
                    json.dumps(res.value, ensure_ascii=False, default=str))
            except Exception:
                _cached_value = str(res.value)
            cache["tools"][cache_key] = _cached_value
            # 参数修复改过 args 时双键落缓存：恢复路径以原始 args 查
            # 缓存（_skipping 分支在修复前），双键保证恢复命中不重跑。
            if _orig_cache_key != cache_key:
                cache["tools"][_orig_cache_key] = _cached_value
        return res

    def call_tools_parallel(self, step_id, calls, agent="Supervisor"):
        """同一步内无依赖工具并发执行（线3）：单飞去重、事件保序。

        calls: [{tool, args}]。并行组划分经 agent_tool_routing（commit
        永不入并行组）；每调用仍走 call_tool 全链（预算预留/事件/审批
        门不变）。事件顺序：tool.started 按原序先行发出由 call_tool
        内部顺序决定并发交错，但 seq 由事件库串行分配、终态事件在
        结果收集后按原序补齐证据落点——证据与结果列表严格保序。
        返回与 calls 同序的 ToolResult 列表；单调用异常以失败
        ToolResult 占位（不拖垮整组），控制类异常（暂停/取消/预算）
        向上抛出。
        """
        from . import agent_tool_routing as _routing
        from .tools_robust import ToolResult as _TR
        calls = list(calls or [])
        if not calls:
            return []
        results: list = [None] * len(calls)
        index_of = {id(c): i for i, c in enumerate(calls)}
        for group in _routing.parallel_groups(calls):
            def _run(call):
                return self.call_tool(step_id, call["tool"],
                                      dict(call.get("args") or {}),
                                      agent=agent,
                                      approved=call.get("approved"))
            if len(group) == 1:
                call = group[0]
                results[index_of[id(call)]] = _run(call)
                continue
            _emit(self.run_id, "tool.parallel_started",
                  {"step_id": step_id,
                   "tools": [c["tool"] for c in group],
                   "group_size": len(group),
                   "note": "无依赖工具并发取证（单飞去重，写工具不入组）"},
                  step_id=step_id, agent_role=agent)
            _control_errors: list = []

            def _run_guarded(call):
                try:
                    return _run(call)
                except (_PauseRequested, _CancelRequested,
                        _BudgetExceeded) as e:
                    _control_errors.append(e)
                    return _TR(ok=False, tool=call["tool"], agent=agent,
                               error="control_interrupted", status="failed")

            group_results = _routing.execute_parallel(group, _run_guarded)
            if _control_errors:
                raise _control_errors[0]
            for call, res in zip(group, group_results):
                if isinstance(res, dict) and not hasattr(res, "ok"):
                    res = _TR(ok=False, tool=call["tool"], agent=agent,
                              error=str(res.get("error") or "parallel_failed"),
                              status="failed")
                results[index_of[id(call)]] = res
        return results

    def _execute_tool_cancellable(self, step_id, tool, key, agent, approved,
                                  args, event_call_id=None):
        """取消令牌沿工具调用传播：工具在子线程执行，主线轮询令牌。

        - 取消到达：在途工具收到取消信号后主线立即收场（不等其返回）；
          commit 类在途写记 tool_executions=unknown 待对账，绝不重发；
        - 工具迟到返回：结果丢弃（不入缓存/证据/产物），不触发写动作；
        - 正常返回且未取消：与同步执行同口径返回 ToolResult。
        """
        import threading as _threading
        from .tools_robust import execute_tool, get_spec
        parent = self._step_token or self.cancel_token
        tool_token = parent.child(f"tool:{tool}")
        try:
            spec = get_spec(tool)
            side_effect = getattr(spec, "side_effect", "read")
        except Exception:
            side_effect = "read"
        outcome: dict = {}

        def _run_tool():
            try:
                outcome["res"] = execute_tool(
                    tool, agent=agent, run_id=self.run_id,
                    idempotency_key=key, step_id=step_id,
                    authorized_tools=self.authorized_tools,
                    approved=approved, **args)
            except BaseException as e:  # 工具线程异常回传主线
                outcome["error"] = e

        worker = _threading.Thread(
            target=_run_tool, daemon=True,
            name=f"tool-{self.run_id[:8]}-{tool[:24]}")
        worker.start()
        # 长工具进度 ticker（丝滑度 S5）：每 2s 发 tool.progress
        # （阶段+已耗时，不编造百分比；首 tick 在 2s，短工具不发）。
        # 停 ticker 并等其收尾后才返回/抛错，保证 progress 的 seq
        # 不晚于调用方随后的 tool.completed/tool.cancelled。
        import time as _time
        _t_start = _time.monotonic()
        _stop_ticker = _threading.Event()

        def _ticker():
            while not _stop_ticker.wait(2.0):
                _elapsed = _time.monotonic() - _t_start
                try:
                    _emit(self.run_id, "tool.progress",
                          {"tool": tool,
                           "tool_call_id": event_call_id or key,
                           "phase": "running",
                           "elapsed_s": round(_elapsed, 1),
                           "progress_label": f"执行中 · 已用 {_elapsed:.0f}s"},
                          step_id=step_id, agent_role=agent)
                except Exception:
                    pass

        _ticker_thread = _threading.Thread(
            target=_ticker, daemon=True,
            name=f"tool-progress-{self.run_id[:8]}")
        _ticker_thread.start()

        def _halt_ticker():
            _stop_ticker.set()
            _ticker_thread.join(timeout=5.0)

        try:
            while worker.is_alive():
                if tool_token.is_cancelled() or self.cancel_token.is_cancelled():
                    _halt_ticker()
                    self._discard_late_tool(step_id, tool, key, side_effect,
                                            in_flight=True)
                    raise _CancelRequested()
                worker.join(timeout=0.02)
        finally:
            _halt_ticker()
        if "error" in outcome:
            raise outcome["error"]
        # 迟到结果守卫：取消/终态/fencing 不符时只记录不触发写动作。
        # 守卫走本执行线绑定的 store 注入点（self.store），与
        # _check_control 同口径，测试 FakeStore 下不误判终态。
        late = tool_token.is_cancelled() or self.cancel_token.is_cancelled()
        if not late:
            try:
                from .agent_controls import guard_late_result
                late = not guard_late_result(
                    self.run_id, None, step_id, store_override=self.store)
            except Exception:
                late = False
        if late:
            self._discard_late_tool(step_id, tool, key, side_effect,
                                    in_flight=False)
            raise _CancelRequested()
        return outcome["res"]

    def _discard_late_tool(self, step_id, tool, key, side_effect, in_flight):
        """取消后迟到/在途工具收场：commit 记 unknown，只读直接丢弃。

        浏览器工具同时触发会话中断：在途动作下一次复检即停，迟到帧
        不再触发后续写（Esc 端到端）。"""
        if tool.startswith("browser."):
            self._interrupt_browser("tool_cancelled")
        if side_effect == "commit":
            try:
                row = self.store.get_tool_execution(key)
                if row and row.get("status") in ("running", "pending"):
                    self.store.finish_tool_execution(
                        key, "unknown",
                        result={"outcome": "unknown",
                                "reason": "cancelled_in_flight",
                                "step_id": step_id})
            except Exception:
                pass
            _emit(self.run_id, "tool.outcome_unknown",
                  {"tool": tool, "tool_call_id": key,
                   "reason": "cancelled_in_flight", "in_flight": in_flight},
                  step_id=step_id)
        _emit(self.run_id, "tool.cancelled",
              {"tool": tool, "tool_call_id": key,
               "side_effect": side_effect, "in_flight": in_flight,
               "late_result_discarded": not in_flight},
              step_id=step_id)
        self._terminal_tool_calls.add(key)

    # -- 证据/产物 --
    def add_evidence(self, step_id, ev: dict) -> str:
        if self._skipping:
            cached = self.step_cache.get(step_id, {}).get("evidence") or []
            return cached[0] if cached else ""
        from .context import sanitize_payload
        clean, hits = sanitize_payload(ev.get("payload") or {})
        ev = {**ev, "payload": clean}
        if hits:
            ev["injection_hits"] = hits
        ev_id = self.store.add_evidence(
            self.run_id, ev,
            event_payload={"source": ev.get("source"),
                           "summary": str(ev.get("summary") or "")[:200],
                           "domain": ev.get("domain"),
                           "is_demo": bool(ev.get("is_demo")),
                           "quality_scope": ev.get("quality_scope")})
        cache = self.step_cache.setdefault(step_id, {"tools": {}, "evidence": [],
                                                     "artifacts": []})
        cache["evidence"].append(ev_id)
        self.evidence_local.append({"id": ev_id, **ev})
        # 证据链（多跳）：记录本步产出，后步经 depends_on 显式消费
        self.step_evidence.setdefault(step_id, []).append(ev_id)
        # 中途推理结构化引用：证据归属本步最近一次工具调用
        _tcid = self._last_tool_call_by_step.get(step_id)
        if _tcid and ev_id:
            self.tool_result_refs.setdefault(_tcid, []).append(ev_id)
        return ev_id

    def consumed_evidence_ids(self, step_id) -> list:
        """本步经证据链消费的上游证据 id（依赖传递闭包的产出）。

        只取直接依赖会让多跳链断裂（s3→s2→s1 时 s3 拿不到 s1 的
        证据）；草稿步 depends_on 为空（规划孤儿步）时回退到已完成
        步的全部证据——草稿基于本运行证据基生成，引用为空会被
        Critic 覆盖率门禁误杀（2026-12-17 审计 L1）。
        """
        by_id = {s.step_id: s for s in self.plan.steps}
        step = by_id.get(step_id)
        seen, stack = set(), list(step.depends_on if step else [])
        deps = []
        while stack:
            dep = stack.pop()
            if dep in seen:
                continue
            seen.add(dep)
            deps.append(dep)
            stack.extend((by_id.get(dep).depends_on
                          if by_id.get(dep) else []) or [])
        out = []
        for dep in deps:
            out += list(self.step_evidence.get(dep) or [])
        if not out:
            for sid in self.completed_steps or []:
                if sid != step_id:
                    out += list(self.step_evidence.get(sid) or [])
        if not out:
            # 子运行合并证据只落 store：回退到本运行已落账的非演示
            # 证据（草稿确实基于这批证据生成）
            try:
                out += [e["evidence_id"] for e in
                        self.store.list_evidence(self.run_id, limit=500)
                        or [] if e.get("evidence_id")
                        and not e.get("is_demo")]
            except Exception:
                pass
        return list(dict.fromkeys(out))

    def create_artifact(self, step_id, kind, content, evidence_ids,
                        business_ref=None) -> dict:
        if self._skipping:
            cached = self.step_cache.get(step_id, {}).get("artifacts") or []
            for a in cached:
                if a.get("kind") == kind:
                    return a
            return {"id": "", "kind": kind}
        # 底座 artifacts.business_ref 为 TEXT 列：dict 序列化为 JSON 串
        bref = business_ref
        if isinstance(bref, dict):
            bref = json.dumps(bref, ensure_ascii=False)
        art = self.store.create_artifact(
            self.run_id, kind, content, evidence_ids, bref,
            event_payload={"kind": kind, "evidence_ids": evidence_ids})
        art = art or {}
        cache = self.step_cache.setdefault(step_id, {"tools": {}, "evidence": [],
                                                     "artifacts": []})
        cache["artifacts"].append(art)
        self.artifacts_local.append(art)
        return art


# ---------------------------------------------------------------- 通用执行

def _topo_steps(plan: Plan) -> list:
    done, out, remaining = set(), [], list(plan.steps)
    while remaining:
        progressed = False
        for s in list(remaining):
            if all(d in done for d in s.depends_on):
                out.append(s)
                done.add(s.step_id)
                remaining.remove(s)
                progressed = True
        if not progressed:
            break
    return out


def _generic_tool_args(tool, plan, run) -> dict:
    """通用执行工具参数填充：已知工具从计划 scope 取真实参数，
    避免 LLM 计划以空参调用必参工具必然失败（丝滑兜底）。"""
    scope = plan.scope or {}
    if tool == "selection.analyze":
        return {"keyword": scope.get("keyword") or _extract_keyword(
                    _instruction(run), _context(run), run),
                "market": scope.get("market") or "both"}
    if tool == "selection.calc_profit":
        sel = scope.get("selection") or {}
        price, cost = sel.get("price_cny"), sel.get("cost_cny")
        if price is not None and cost is not None:
            return {"price_cny": float(price), "cost_cny": float(cost)}
        return {}
    if tool == "search_hotspots":
        return {"market": "all", "limit": 5}
    if tool == "orders.anomaly_scan":
        return {"days": 7}
    return {}


def _execute_generic(run, plan, ctx) -> dict:
    evidence_ids = []
    draft_artifacts = []
    pending = None
    attempted_tools, all_failed_tools = set(), []
    # 规划时先例检索：命中案例入证据（source=case_precedent）
    try:
        from .cases import precedent_evidence
        for pev in precedent_evidence(_instruction(run),
                                      (plan.scope or {}).get("keyword", ""),
                                      exclude_run_id=ctx.run_id):
            evidence_ids.append(ctx.add_evidence("gather", {
                "source": "case_precedent", "domain": "case",
                "resource_ref": f"case:{pev.get('case_id')}",
                "fetched_at": None, "content_hash": content_hash_of(pev),
                "is_demo": False, "quality_scope": "历史案例先例（须交叉验证）",
                "summary": pev["title"], "payload": pev}))
    except Exception:
        pass
    # 工具调用优化（线3）：按步骤价值动态分配工具预算（证据缺口加权），
    # 分配结果以事件可见；总量取运行预算 max_tool_calls，硬上限仍由
    # _reserve 在每次调用时把守（分配只决定先后与取舍，不放宽硬门）。
    _budget_alloc = {}
    try:
        from . import agent_tool_routing as _routing
        _steps_payload = [{"step_id": s.step_id,
                           "allowed_tools": list(s.allowed_tools),
                           "required_evidence": list(s.required_evidence)}
                          for s in _topo_steps(plan)
                          if s.side_effect != SideEffect.commit]
        _alloc = _routing.allocate_budget(
            _steps_payload,
            total_tool_calls=int(_budget(run).max_tool_calls))
        _budget_alloc = {a["step_id"]: a for a in _alloc["allocations"]}
        _emit(ctx.run_id, "tool.budget_allocated",
              {"allocations": _alloc["allocations"],
               "total_tool_calls": _alloc["total_tool_calls"],
               "allocated": _alloc["allocated"],
               "method": _alloc["method"],
               "note": "按必需证据与缺口价值动态分配，硬上限由预算预留把守"},
              agent_role="Supervisor")
    except Exception:
        _budget_alloc = {}
    for step in _topo_steps(plan):
        if step.side_effect == SideEffect.commit:
            pending = {"step_id": step.step_id, "artifact_id": None,
                       "action": "generic_commit", "risk_level": "medium",
                       "resource_ref": ",".join(step.resource_ids),
                       "resource_version": content_hash_of(step.step_id)[:16],
                       "targets": [{"tool": t} for t in step.allowed_tools]}
            _emit(ctx.run_id, "step.blocked",
                  {"step_id": step.step_id,
                   "reason": "写动作等待人工审批，批准后执行",
                   "blocked_by": "approval"},
                  step_id=step.step_id, agent_role=step.agent_role)
            ctx.set_step_status(step.step_id, "blocked",
                                reason="写动作等待人工审批")
            continue
        ctx.begin_step(step.step_id)
        _ev_before = len(ctx.step_evidence.get(step.step_id) or [])
        # 工具调用优化（线3）：语义路由排序（描述 embedding+能力标签
        # +历史成功率）决定执行先后，decider 小步仍作首选裁决；无依赖
        # 只读工具并发取证，结果与证据落点保序；本步预算配额不足时
        # 低分工具延后并明示（硬上限仍由 _reserve 把守）。
        _failed_tools = []
        _ordered_tools = list(step.allowed_tools)
        try:
            from . import agent_tool_routing as _routing
            _ranked = _routing.rank_tools(
                f"{step.title} {step.expected_output} "
                f"{' '.join(step.required_evidence)}",
                _ordered_tools,
                required_evidence=list(step.required_evidence))
            _routed = [r["tool"] for r in _ranked["ranked"]]
            if _routed:
                _ordered_tools = _routed
            _emit(ctx.run_id, "tool.routed",
                  {"step_id": step.step_id, "ranked": _ranked["ranked"],
                   "method": _ranked["method"],
                   "note": "语义路由排序（历史成功率加权，冷启动先验已标注）"},
                  step_id=step.step_id, agent_role=step.agent_role)
        except Exception:
            pass
        if len(_ordered_tools) > 1:
            _head = _decider_pick(run, step, list(_ordered_tools), ctx)
            if _head in _ordered_tools:
                _ordered_tools.remove(_head)
                _ordered_tools.insert(0, _head)
        _step_budget = (_budget_alloc.get(step.step_id) or {}).get("tool_calls")
        if _step_budget is not None and 0 <= _step_budget < len(_ordered_tools):
            _deferred = _ordered_tools[_step_budget:]
            _ordered_tools = _ordered_tools[:_step_budget]
            if _deferred:
                _emit(ctx.run_id, "tool.budget_deferred",
                      {"step_id": step.step_id, "deferred_tools": _deferred,
                       "step_budget": _step_budget,
                       "note": "本步预算配额不足，低分工具延后（证据修复轮可补查）"},
                      step_id=step.step_id, agent_role=step.agent_role)
        _calls = [{"tool": t, "args": _generic_tool_args(t, plan, run)}
                  for t in _ordered_tools]
        for t in _ordered_tools:
            attempted_tools.add(t)
        _results = []
        if _calls:
            try:
                _results = ctx.call_tools_parallel(
                    step.step_id, _calls, agent=step.agent_role)
            except (_PauseRequested, _CancelRequested, _BudgetExceeded):
                raise
            except Exception:
                _results = []
        for _call, res in zip(_calls, _results):
            tool = _call["tool"]
            if res is None or isinstance(res, dict):
                _failed_tools.append(tool)
                all_failed_tools.append(tool)
                _emit(ctx.run_id, "tool.failed",
                      {"tool": tool, "tool_call_id": f"{ctx.run_id}:{step.step_id}:{tool}",
                       "status": "failed", "duration_ms": 0,
                       "human_summary": f"{tool} 未能完成，已跳过并继续取证",
                       "detail": str((res or {}).get("error") or "parallel_failed")[:160],
                       "summary": str((res or {}).get("error") or "parallel_failed")[:160],
                       "evidence_summary": {"count": 0, "items": [],
                                            "sources": []},
                       "error_kind": "tool_exception", "retryable": True,
                       "suggested_action": "并行工具失败：串行重试或切换同能力工具",
                       "fallback_tools": []},
                      step_id=step.step_id, agent_role=step.agent_role)
                continue
            if not res.ok:
                _failed_tools.append(tool)
                all_failed_tools.append(tool)
            if res.ok:
                evidence_ids.append(ctx.add_evidence(step.step_id, {
                    "source": tool, "domain": (plan.scope or {}).get("domain", ""),
                    "resource_ref": ",".join(step.resource_ids),
                    "fetched_at": None,
                    "content_hash": content_hash_of(res.value),
                    "is_demo": bool(isinstance(res.value, dict)
                                    and res.value.get("is_demo")),
                    "quality_scope": "只读研究证据",
                    "summary": str(res.value)[:200],
                    "payload": res.value if isinstance(res.value, (dict, list)) else {"value": res.value}}))
        if _failed_tools and len(_ordered_tools) > 1:
            # 真实链路：本步有工具失败/无证据 → 补查关联原缺口明示
            # （证据修复轮随后按缺口补查，见下方 repair 段）。
            _emit(ctx.run_id, "requery.started",
                  {"tool": _failed_tools[0], "step_id": step.step_id,
                   "gap": {"failed_tools": list(_failed_tools),
                           "evidence_count": len(ctx.evidence_local)},
                   "origin": {"step_id": step.step_id,
                              "note": f"工具 {'、'.join(_failed_tools)} "
                                      "未产出证据，后续补查取证"},
                   "reason": "本步工具失败后补查取证",
                   # 思考链人话原因（与 reflection.round 同口径呈现）
                   "human_summary": f"工具 {'、'.join(_failed_tools)} "
                                    "未产出证据，发起补查取证以补齐缺口",
                   "execution_mode": (plan.scope or {}).get(
                       "execution_mode", "rule")},
                  step_id=step.step_id, agent_role=step.agent_role)
        # 多跳证据链：无工具草稿步（客服话术/上架物料等）以证据链
        # 消费的上游证据 id 为引用产出草稿产物，后步显式引用前步证据
        if not step.allowed_tools and \
                step.side_effect == SideEffect.draft:
            _consumed = ctx.consumed_evidence_ids(step.step_id)
            draft_artifacts.append(ctx.create_artifact(
                step.step_id, step.step_id,
                {"title": step.title,
                 "expected_output": step.expected_output,
                 "based_on_evidence_ids": _consumed,
                 "note": "草稿基于上游步骤证据生成，未对外发送/未上架"},
                _consumed))
        # 步降级：本步有取证工具但未产出证据 → degraded（不整步
        # 消失，后续路线补查与结论缺口节承接）
        if step.allowed_tools and len(
                ctx.step_evidence.get(step.step_id) or []) <= _ev_before:
            ctx.mark_step_degraded(
                step.step_id, "本步工具未产出证据，降级继续")
        ctx.end_step(step.step_id, step.expected_output)

    # 证据不足处置（替代路线引擎）：独立来源 <2 时先诊断缺因，再按
    # 收益排序尝试替代路线（换数据源/换工具/换查询/换策略/换模型
    # 角色），路线切换发 route.* 事件；全部穷尽才带行动卡收尾。
    # 旧 evidence.repair_attempted/repaired 事件由执行器继续发出。
    from .agent_evidence_repair import (
        MAX_REPAIR_ROUNDS, build_action_required, classify_generic_gaps,
        touchpoint as _touchpoint)
    from .agent_routes import (RouteContext, RouteExecutor,
                               build_exhausted_action_required,
                               make_route_evidence, plan_routes)
    gaps, repair_attempts, action_required = [], [], None
    route_outcome = None
    sources = _independent_sources(ctx, plan)
    if len(sources) < 2:
        provisional = [{"item": "真实证据",
                        "hint": "独立证据来源不足 2 个"}]
        gaps = classify_generic_gaps(provisional, all_failed_tools,
                                     sources)
        route_ctx = RouteContext(
            domain=(plan.scope or {}).get("domain", "general"),
            loop_kind="generic",
            keyword=(plan.scope or {}).get("keyword") or "",
            market=(plan.scope or {}).get("market") or "both",
            gaps=gaps, missing_items=provisional,
            failed_tools=list(dict.fromkeys(all_failed_tools)),
            attempted_tools=set(attempted_tools), sources=list(sources),
            evidence_count=len(evidence_ids), step_id="repair")
        routes = plan_routes(route_ctx)
        _emit(ctx.run_id, "evidence.gap_diagnosed", {
            "gaps": gaps, "missing_items": provisional,
            "failed_tools": list(dict.fromkeys(all_failed_tools)),
            "independent_sources": sources,
            "repair_plan": [a for g in gaps for a in g["repair_actions"]],
            "route_plan": [r.to_dict() for r in routes],
            "max_repair_rounds": MAX_REPAIR_ROUNDS,
            "touchpoint": _touchpoint("none", False, True, "自动排查")},
            agent_role="Supervisor")

        def _route_emit(etype, payload):
            _emit(ctx.run_id, etype, payload, step_id="repair",
                  agent_role="Supervisor")

        def _route_call_tool(step_id, tool, args, agent):
            attempted_tools.add(tool)
            return ctx.call_tool(step_id, tool,
                                 args or _generic_tool_args(tool, plan, run),
                                 agent=agent)

        def _route_on_result(route, res):
            return make_route_evidence(
                route.action.get("tool") or "", res.value,
                domain=(plan.scope or {}).get("domain", ""),
                resource_ref=f"route:{route.route_id}",
                quality_scope=f"替代路线补查：{route.title}")

        def _route_sufficient():
            srcs = _independent_sources(ctx, plan)
            return len(srcs) >= 2, provisional

        def _route_replan(route):
            # 换模型角色重规划：decider 在未试工具中选下一个补查
            remaining = [t for t in ("search_hotspots", "list_data_sources",
                                     "selection.analyze", "list_brands")
                         if t not in attempted_tools]
            if (plan.scope or {}).get("keyword"):
                pass
            else:
                remaining = [t for t in remaining
                             if t != "selection.analyze"]
            if not remaining:
                return None
            fake_step = type("S", (), {
                "step_id": "repair", "title": "替代路线补查",
                "expected_output": "独立证据来源",
                "required_evidence": []})()
            tool = _decider_pick(run, fake_step, remaining, ctx)
            res = _route_call_tool("repair", tool,
                                   _generic_tool_args(tool, plan, run),
                                   "Supervisor")
            if res is not None and res.ok:
                return make_route_evidence(
                    tool, res.value,
                    domain=(plan.scope or {}).get("domain", ""),
                    resource_ref=f"route:{route.route_id}",
                    quality_scope=f"替代路线补查：{route.title}")
            return None

        from . import agent_resilience_admin as _res_admin
        executor = RouteExecutor(
            emit=_route_emit, call_tool=_route_call_tool,
            add_evidence=lambda step_id, ev: ctx.add_evidence(step_id, ev),
            check_sufficient=_route_sufficient,
            on_tool_result=_route_on_result, replan_fn=_route_replan,
            step_id="repair", agent_role="Supervisor",
            tool_call_budget=ctx.route_tool_call_budget(),
            **_res_admin.executor_kwargs(),
            fatal_exceptions=(_PauseRequested, _CancelRequested,
                              _BudgetExceeded))
        ctx.budget_phase = "route"
        try:
            route_outcome = executor.run(routes, route_ctx)
        finally:
            ctx.budget_phase = "main"
        evidence_ids.extend(route_outcome["evidence_ids"])
        sources = _independent_sources(ctx, plan)
        repair_attempts = [{
            "gap_kind": a.get("gap_kind"), "action": a.get("action"),
            "attempt": a.get("attempt"), "tool": a.get("tool"),
            "route_id": a.get("route_id"), "route_kind": a.get("route_kind"),
            "outcome": a.get("outcome")}
            for a in route_outcome["attempts"]]
    art = ctx.create_artifact("conclude", "research_report",
                              {"goal": plan.goal,
                               "evidence_count": len(evidence_ids)},
                              evidence_ids)
    # 无证据也必须丝滑收尾：明确结论「证据不足+缺什么」并终结，
    # 缺口写清是哪些工具/数据源没给出真实数据，不抛异常、不挂起。
    if evidence_ids and len(sources) >= 2:
        missing_items = []
    elif evidence_ids:
        missing_items = [{
            "item": "独立证据来源",
            "hint": f"独立来源仅 {len(sources)} 个"
                    f"（{'、'.join(sources) or '无'}），低于硬门槛 2 个；"
                    "已自动补查未试数据源仍不足"}]
    else:
        missing_items = [{
            "item": "真实证据",
            "hint": "只读工具未返回可用证据；已自动诊断并补查，"
                    "请按行动卡检查数据源连接状态后重试"}]
    if missing_items:
        if route_outcome is not None:
            action_required = build_exhausted_action_required(
                gaps, route_outcome, missing_items)
        else:
            action_required = build_action_required(gaps, repair_attempts,
                                                    missing_items)
    return {"result_quality": ("verified" if not missing_items
                               else "partial"),
            "missing_items": missing_items,
            "needs_input": ([m["item"] + "：" + m["hint"]
                             for m in missing_items]
                            if missing_items else None),
            "pending_approval": pending,
            "artifacts": [art] + draft_artifacts,
            "gap_diagnosis": gaps, "repair_attempts": repair_attempts,
            "route_outcome": route_outcome,
            "action_required": action_required,
            "degraded_steps": list(ctx.degraded_steps),
            "stop_reason": None if not missing_items
            else "evidence_gap_downgraded"}


def _execute_extra_steps(run, plan, ctx, extra_step_ids) -> dict:
    """跨域组合补执行：闭环 A/B 之外的计划步骤通用执行。

    思考层跨域组合（如选品+客服话术）会在闭环模板外补步；闭环
    执行器只跑规范步，额外步在此按拓扑补执行：只读步取证入账，
    草稿步以证据链消费的上游 evidence_id 为引用产出产物（多跳
    拼接），commit 步转待审批（审批门不变）。
    """
    wanted = set(extra_step_ids or [])
    artifacts, pending, executed = [], None, []
    for step in _topo_steps(plan):
        if step.step_id not in wanted:
            continue
        if step.step_id in ctx.completed_steps:
            continue
        if step.side_effect == SideEffect.commit:
            pending = {"step_id": step.step_id, "artifact_id": None,
                       "action": "generic_commit", "risk_level": "medium",
                       "resource_ref": ",".join(step.resource_ids),
                       "resource_version":
                           content_hash_of(step.step_id)[:16],
                       "targets": [{"tool": t}
                                   for t in step.allowed_tools]}
            _emit(ctx.run_id, "step.blocked",
                  {"step_id": step.step_id,
                   "reason": "写动作等待人工审批，批准后执行",
                   "blocked_by": "approval"},
                  step_id=step.step_id, agent_role=step.agent_role)
            ctx.set_step_status(step.step_id, "blocked",
                                reason="写动作等待人工审批")
            continue
        ctx.begin_step(step.step_id)
        for tool in step.allowed_tools:
            try:
                res = ctx.call_tool(step.step_id, tool,
                                    _generic_tool_args(tool, plan, run),
                                    agent=step.agent_role)
            except (_PauseRequested, _CancelRequested, _BudgetExceeded,
                    _ReplanRequested):
                raise
            except Exception:
                continue
            if res is not None and res.ok:
                ctx.add_evidence(step.step_id, {
                    "source": tool,
                    "domain": (plan.scope or {}).get("domain", ""),
                    "resource_ref": ",".join(step.resource_ids),
                    "fetched_at": None,
                    "content_hash": content_hash_of(res.value),
                    "is_demo": bool(isinstance(res.value, dict)
                                    and res.value.get("is_demo")),
                    "quality_scope": "跨域组合补执行取证",
                    "summary": str(res.value)[:200],
                    "payload": res.value if isinstance(res.value,
                                                       (dict, list))
                    else {"value": res.value}})
        if not step.allowed_tools and \
                step.side_effect == SideEffect.draft:
            consumed = ctx.consumed_evidence_ids(step.step_id)
            artifacts.append(ctx.create_artifact(
                step.step_id, step.step_id,
                {"title": step.title,
                 "expected_output": step.expected_output,
                 "based_on_evidence_ids": consumed,
                 "note": "草稿基于上游步骤证据生成，未对外发送/未上架"},
                consumed))
        ctx.end_step(step.step_id, step.expected_output)
        executed.append(step.step_id)
    return {"artifacts": artifacts, "pending_approval": pending,
            "executed": executed}


def _execute_generic_commit(run, plan, ctx, action) -> dict:
    receipts = []
    for t in action.get("targets") or []:
        res = ctx.call_tool(action["step_id"], t["tool"],
                            dict(t.get("args") or {}),
                            agent="Supervisor", approved=True)
        receipts.append({"tool": t["tool"], "status": res.status,
                         "error": res.error or None})
    art = ctx.create_artifact(action["step_id"], "action_receipt",
                              {"receipts": receipts}, [])
    return {"receipts": receipts, "artifact": art, "result_quality": "partial"}


# ---------------------------------------------------------------- Critic

# ---------------------------------------------------- 结论分级与回执
# 证据门禁降级（evidence-gate-downgrade）：终态质量两档 verified/
# partial；主张逐条带确定性置信度等级；结论永远逐节呈现 claims
# （带等级）→ gap 节 → risk 节；完成回执四段（结论/置信度/缺口/
# 触点数）。回执骨架在结论发射时暂存，_complete 时以事件账刷新
# 触点数后写入 run.completed 载荷。

_RECEIPT_STASH: dict = {}


def _touchpoints_of(run_id) -> dict:
    """回执触点数：输入确认/审批分列，自动填充单列（事件账口径）。"""
    try:
        from .agent_evidence_repair import summarize_touchpoints
        # 事件账口径：优先经 EVENTS 抽象读（与发射同源），回退真实事件库
        _src = EVENTS if EVENTS is not None else None
        if _src is None:
            from . import agent_events as _src
        events = _src.list_events(run_id, after_seq=0, limit=1000)
        summary = summarize_touchpoints(events)
        by_type = summary.get("required_by_type") or {}
        approval = int(by_type.get("approval") or 0)
        input_n = sum(int(v) for k, v in by_type.items()
                      if k != "approval")
        auto = sum(1 for e in events
                   if e.get("type") == "input.auto_filled")
        return {"input": input_n, "approval": approval,
                "auto_filled": auto}
    except Exception:
        return {"input": 0, "approval": 0, "auto_filled": 0}


def _build_receipt(claims, gaps, risks, confidence, run_id=None) -> dict:
    """完成回执四段：结论/置信度/缺口/触点数（run.completed 同构）。"""
    return {
        "conclusion": {"claims": claims, "gaps": gaps, "risks": risks},
        "confidence": confidence,
        "gaps": gaps,
        "touchpoints": (_touchpoints_of(run_id) if run_id else
                        {"input": 0, "approval": 0, "auto_filled": 0}),
    }


def _emit_conclusion_sections(run_id, claims, gaps, risks, mode):
    """conclusion.delta 逐节：claims（带等级）→ gap 节 → risk 节。"""
    sec = 0
    for c in claims or []:
        sec += 1
        _emit(run_id, "conclusion.delta",
              {"section_index": sec, "section_kind": "claim",
               "claim": c, "claim_text": c.get("text") or "",
               "evidence_ids": c.get("evidence_ids") or [],
               "items": [], "execution_mode": mode},
              agent_role="Critic")
    sec += 1
    _emit(run_id, "conclusion.delta",
          {"section_index": sec, "section_kind": "gap",
           "claim": None, "items": gaps or [],
           "claim_text": ("无缺口" if not gaps else
                          "以下缺口影响结论置信度，已降级标注："
                          + "；".join(g.get("item", "") for g in gaps)),
           "evidence_ids": [], "missing": [g.get("item", "")
                                           for g in (gaps or [])],
           "execution_mode": mode},
          agent_role="Critic")
    sec += 1
    _emit(run_id, "conclusion.delta",
          {"section_index": sec, "section_kind": "risk",
           "claim": None, "items": risks or [],
           "claim_text": ("无风险标注" if not risks else
                          "Critic 风险标注："
                          + "；".join(r.get("text", "")
                                      for r in risks)[:500]),
           "evidence_ids": [], "execution_mode": mode},
          agent_role="Critic")
    return sec


def _is_extraction_evidence(ev: dict) -> bool:
    src = str((ev or {}).get("source") or "").lower()
    scope = str((ev or {}).get("quality_scope") or "")
    return ("crawl" in src or "extract" in src
            or "待核验" in scope or "抽取" in scope)


def _grade_claims(claims, *, evidence_by_id, sources, missing_kinds,
                  pending_assumptions, unresolved_conflicts,
                  cost_pending):
    """主张逐条确定性分级（agent_thinking.grade_claim 同口径）。"""
    from .agent_thinking import grade_claim
    graded = []
    for c in claims or []:
        refs = c.get("evidence_ids") or []
        cited = [evidence_by_id.get(r) or {} for r in refs]
        extraction_only = bool(cited) and all(
            _is_extraction_evidence(e) for e in cited)
        kind = str(c.get("artifact_kind") or "")
        key_claim = kind in ("selection_decision", "profit_interval",
                             "selection_research_partial")
        graded_c = grade_claim(
            required_complete=not (key_claim and missing_kinds),
            independent_source_count=len(sources),
            pending_assumptions=pending_assumptions,
            unresolved_conflicts=unresolved_conflicts,
            cost_pending=cost_pending and key_claim,
            extraction_only=extraction_only,
            cited_sample_count=len(refs))
        graded.append({**c, "level": graded_c["level"],
                       "level_basis": graded_c["level_basis"],
                       "weight": 2 if key_claim else 1})
    return graded


def _run_critic(run, plan, ctx, result) -> dict:
    """Critic 校验：独立来源硬门 + 引用门禁 + 约束复核。

    真实链路事件：critic.challenge（逐条质疑）→ critic.revision
    （拦截/剥离无据断言等修正动作）→ critic.completed（终审汇总，
    带 missing）→ conclusion.emitted（结论带证据引用；硬拦截时
    status=blocked 且 missing 明示缺什么）。禁止无据出答案：
    无带引用断言或约束违反 → 硬拦截停在证据不足；证据类质疑
    （来源<2/覆盖率/执行线缺项）→ 降级 partial + 风险标注。
    """
    from .context import assemble_context, coverage_gate
    mode = (plan.scope or {}).get("execution_mode", "rule")
    # 断言引用只认非演示证据：空样本/演示证据入账不构成结论依据。
    # 子运行合并证据经 store 落账：产物引用合并证据 id 时同样有效，
    # 只认 evidence_local 会把真实引用误判无引用、覆盖率腰斩后整单
    # 否决（2026-12-17 审计 L1：覆盖率 0.5<0.8）。
    valid_ids = {e["id"] for e in ctx.evidence_local
                 if e.get("id") and not e.get("is_demo")}
    try:
        for _e in _store().list_evidence(ctx.run_id, limit=500) or []:
            if _e.get("evidence_id") and not _e.get("is_demo"):
                valid_ids.add(_e["evidence_id"])
    except Exception:
        pass
    # 断言只认产物自身 evidence_ids（不再以全部证据兜底冒充引用）
    # 模型驱动产物（model_conclusion）带结构化 claims/conclusion_text：
    # 断言文本用模型结论正文（逐条引用各自证据），分级/门禁口径不变；
    # 旧产物无此字段，沿用「产物 {kind}」文本。
    claims, uncited = [], []
    for art in result.get("artifacts") or []:
        refs = [r for r in (art.get("evidence_ids") or []) if r in valid_ids]
        content = art.get("content") or {}
        art_id = art.get("id") or art.get("artifact_id")
        structured = content.get("claims") if isinstance(content, dict) \
            else None
        if isinstance(structured, list) and structured:
            for c in structured:
                if not isinstance(c, dict) or not str(
                        c.get("text") or "").strip():
                    continue
                c_refs = [r for r in (c.get("evidence_ids") or refs)
                          if r in valid_ids]
                claim = {"text": str(c["text"])[:2000],
                         "evidence_ids": c_refs,
                         "artifact_id": art_id,
                         "artifact_kind": art.get("kind")}
                (claims if c_refs else uncited).append(claim)
            continue
        text = ""
        if isinstance(content, dict):
            text = str(content.get("conclusion_text") or "").strip()
        claim = {"text": text[:2000] if text else f"产物 {art.get('kind')}",
                 "evidence_ids": refs,
                 "artifact_id": art_id,
                 "artifact_kind": art.get("kind")}
        (claims if refs else uncited).append(claim)
    evidence_for_ctx = [{"id": e["id"], "kind": e.get("domain"),
                         "title": e.get("summary", ""), "value": "",
                         "is_demo": e.get("is_demo")} for e in ctx.evidence_local]
    # 合并证据一并入上下文索引，否则引用合并证据的断言在覆盖率
    # 计算中不可达（与 valid_ids 同口径）
    _seen_ids = {e["id"] for e in evidence_for_ctx}
    try:
        for _e in _store().list_evidence(ctx.run_id, limit=500) or []:
            _eid = _e.get("evidence_id")
            if _eid and _eid not in _seen_ids:
                evidence_for_ctx.append({
                    "id": _eid, "kind": _e.get("domain"),
                    "title": _e.get("summary", ""), "value": "",
                    "is_demo": _e.get("is_demo")})
    except Exception:
        pass
    assembled = assemble_context(_instruction(run), evidence_for_ctx,
                                 state={"rounds": len(ctx.completed_steps)})
    gate = coverage_gate(claims + uncited, assembled)
    sources = _independent_sources(ctx, plan)
    challenges = []   # 结构化质疑 {issue_type, severity, detail, ...}
    constraints = _constraints(run)
    if not constraints["allow_external_send"]:
        for art in result.get("artifacts") or []:
            content = art.get("content") or {}
            if isinstance(content, dict) and content.get("external_send"):
                challenges.append({
                    "issue_type": "constraint_violation", "severity": "high",
                    "detail": "产物含对外发送动作，违反 allow_external_send=False",
                    "target_claim": f"产物 {art.get('kind')}",
                    "suggested_evidence": "移除对外发送动作后复评",
                    "resolvable_by_refetch": False})
    if len(sources) < 2:
        challenges.append({
            "issue_type": "evidence_insufficient", "severity": "high",
            "detail": f"独立证据来源仅 {len(sources)} 个"
                      f"（{'、'.join(sources) or '无'}），低于硬门槛 2 个",
            "target_claim": "整体结论",
            "suggested_evidence": "补充独立来源（其他工具/数据源/用户补充参数）后重跑",
            "resolvable_by_refetch": True})
    if not claims:
        challenges.append({
            "issue_type": "evidence_insufficient", "severity": "high",
            "detail": "无带证据引用的结论断言（产物未引用任何证据）",
            "target_claim": "整体结论",
            "suggested_evidence": "先经工具取证并让产物引用证据 id 后复评",
            "resolvable_by_refetch": True})
    if result.get("missing_items") or result.get("needs_input"):
        # 执行线已判定证据不足（自动修复后仍缺）：Critic 不得放行
        # concluded 结论，结论停证据不足并附处置摘要。
        _missing_txt = "、".join(
            str(m.get("item") if isinstance(m, dict) else m)
            for m in (result.get("missing_items") or [])) or "关键证据"
        challenges.append({
            "issue_type": "evidence_insufficient", "severity": "high",
            "detail": f"执行线证据门禁未通过：缺失 {_missing_txt}",
            "target_claim": "整体结论",
            "suggested_evidence": "按行动卡补齐缺失项后重跑，或接受有界结论",
            "resolvable_by_refetch": True})
    # 思考层把关：假设推翻后受影响步未能重规划（达上限）→ 结论
    # 依据可能过期，拦截；已修正的断言冲突明示修正记录（不放宽
    # 证据硬门，结论以修正后断言与新证据为准）。
    _pending_replan = getattr(ctx, "pending_replan_steps", None) or []
    if _pending_replan:
        challenges.append({
            "issue_type": "evidence_conflict", "severity": "high",
            "detail": f"假设已被新证据推翻，受影响步骤 "
                      f"{'、'.join(_pending_replan)} 未能重规划"
                      "（已达重规划上限），结论依据可能过期",
            "target_claim": "整体结论",
            "suggested_evidence": "按修正后参数重跑受影响步骤后复评",
            "resolvable_by_refetch": True})
    revisions = []
    _corrections = getattr(ctx, "thinking_corrections", None) or []
    if _corrections:
        revisions.append({
            "action": "claim_corrected",
            "detail": f"{len(_corrections)} 条前步断言经新证据冲突修正，"
                      "结论以修正后断言为准（旧值保留修正记录）",
            "corrections": _corrections[:5]})
    if uncited:
        revisions.append({
            "action": "strip_uncited_claims",
            "detail": f"{len(uncited)} 个产物未引用证据，已剥离为无据产物"
                      "（不计入结论断言）",
            "artifact_ids": [c["artifact_id"] for c in uncited]})
    # Critic 风险标注（evidence-gate-downgrade）：证据类质疑改为
    # 风险标注+压低相关主张等级+补证建议，不再整单 blocked；
    # 硬拦截只保留约束违反（constraint_violation）。无任何带引用
    # 断言时结论只陈述「无法判断+缺口+行动卡」，不产方向判断，
    # 写动作不放行（passed=False 阻断审批创建）。终态质量两档：
    # verified 仅当无质疑/覆盖率达标/无缺项/整单等级高。
    constraint_block = any(c["issue_type"] == "constraint_violation"
                           for c in challenges)
    no_cited_claims = not claims
    hard_block = constraint_block
    passed = not constraint_block and not no_cited_claims
    downgraded = bool(challenges or not gate["passed"] or uncited
                      or result.get("missing_items"))
    missing = [c["detail"] for c in challenges]
    if not gate["passed"]:
        missing.append(gate["note"])
    missing += [str(m.get("item") or m) + (f"：{m.get('hint') or m.get('import_hint')}"
                                           if isinstance(m, dict) and (m.get("hint") or m.get("import_hint")) else "")
                for m in (result.get("missing_items") or [])]
    missing = list(dict.fromkeys(missing))
    # 统一充分性终局复检（与步末反思同口径）：缺项并入缺口清单，
    # 反思说缺的终局逐项对应，不出现异口径推翻
    _final_missing_kinds: list = []
    try:
        from .agent_thinking import assess_sufficiency as _assess
        _required_union = sorted({r for s in plan.steps
                                  for r in (s.required_evidence or [])})
        _sel_scope = (plan.scope or {}).get("selection") or {}
        _final = _assess(
            list(ctx.evidence_local or []), sources,
            required_evidence=_required_union,
            loop_kind=(plan.scope or {}).get("loop"),
            user_cost=_sel_scope.get("cost_cny"),
            user_price=_sel_scope.get("price_cny"))
        _final_missing_kinds = _final["missing_kinds"]
        _known_items = {str(m.get("item") or m)
                        for m in (result.get("missing_items") or [])}
        for _md in _final["missing_detail"]:
            if _md["label"] not in _known_items and \
                    not any(_md["label"] in k for k in _known_items):
                missing.append(_md["detail"])
    except Exception:
        _final_missing_kinds = []
    # 穷尽 9 项留痕与缺口节条目（项/缺因/已尝试路线/补齐入口）
    from .agent_evidence_repair import (build_exhaustion_trace,
                                        build_gap_items)
    _route_attempts = ((result.get("route_outcome") or {})
                       .get("attempts") or [])
    _budget_reached = bool(
        (result.get("route_outcome") or {}).get(
            "budget_reserve_reached")
        or (getattr(ctx, "repair_budget_exhausted", lambda: False)()))
    _trace = build_exhaustion_trace(
        result.get("repair_attempts") or [], _route_attempts,
        budget_reserve_reached=_budget_reached)
    _missing_items_merged = list(result.get("missing_items") or [])
    _seen_items = {str(m.get("item") or m)
                   for m in _missing_items_merged}
    try:
        for _md in _final["missing_detail"]:
            if _md["label"] not in _seen_items:
                _missing_items_merged.append(
                    {"item": _md["label"], "hint": _md["detail"]})
                _seen_items.add(_md["label"])
    except Exception:
        pass
    gaps = build_gap_items(_missing_items_merged,
                           result.get("gap_diagnosis") or [],
                           _trace, result.get("action_required"))
    # 主张逐条分级与整单置信度
    _evidence_by_id = {e.get("id"): e for e in ctx.evidence_local or []
                       if e.get("id")}
    try:
        for _e in _store().list_evidence(ctx.run_id, limit=500) or []:
            _evidence_by_id.setdefault(
                _e.get("evidence_id"),
                {"source": _e.get("source"),
                 "quality_scope": _e.get("quality_scope"),
                 "is_demo": _e.get("is_demo")})
    except Exception:
        pass
    _pending_assumptions = 0
    try:
        # 终审前以当前证据账本再验证一轮假设：审批续跑重建 ctx 时
        # 登记表可能回退到计划期状态，已有证据能验证的假设不得
        # 以 pending 误压等级（与步末反思同一 verify_all 口径）
        ctx.thinking_assumptions.verify_all(
            list(ctx.evidence_local or []), plan)
        # 只计实质假设（受影响步在本计划内或数值型）：范围默认
        # 不封顶主张等级，否则 verified 永不可达（集成验收实证）
        _pending_assumptions = len(
            ctx.thinking_assumptions.pending_material())
    except Exception:
        pass
    _cost_pending = any(
        str(e.get("source")) == "merchant_default_cost"
        for e in ctx.evidence_local or [])
    graded_claims = _grade_claims(
        claims, evidence_by_id=_evidence_by_id, sources=sources,
        missing_kinds=_final_missing_kinds,
        pending_assumptions=_pending_assumptions,
        unresolved_conflicts=len(_pending_replan),
        cost_pending=_cost_pending)
    from .agent_thinking import overall_confidence
    confidence = overall_confidence(
        graded_claims, independent_source_count=len(sources),
        citation_coverage=gate["citation_coverage"],
        pending_assumptions=_pending_assumptions,
        missing_count=len(_final_missing_kinds))
    # 风险节：证据类质疑标注（压低等级已由分级体现）+ 覆盖率质疑
    risks = []
    for ch in challenges:
        _risk = {"text": ch["detail"],
                 "severity": ch.get("severity") or "medium",
                 "issue_type": ch.get("issue_type"),
                 "suggested_evidence": ch.get("suggested_evidence")}
        _target = str(ch.get("target_claim") or "")
        for _i, _c in enumerate(graded_claims):
            if _target and _target in str(_c.get("text") or ""):
                _risk["claim_index"] = _i
                break
        risks.append(_risk)
    if not gate["passed"]:
        risks.append({"text": gate["note"], "severity": "medium",
                      "issue_type": "citation_coverage",
                      "suggested_evidence": "无引用主张已标推测/剥离，"
                                            "有引用主张正常放行"})
    # 无带引用断言：只陈述无法判断（非方向性断言），不产方向判断
    # 回执与结论事件共用同一主张形状（weight 为内部加权，不外发）
    display_claims = [{k: v for k, v in c.items() if k != "weight"}
                      for c in graded_claims]
    if no_cited_claims:
        display_claims = [{
            "text": "当前无法判断：无真实证据支持方向性结论，"
                    "缺口与补齐入口见缺口清单",
            "evidence_ids": [], "level": "low",
            "level_basis": ["无带引用断言，不产方向判断"],
            "weight": 2}]
        confidence = {"level": "low",
                      "basis": confidence["basis"]}
    quality = ("verified" if (passed and not downgraded
                              and not _final_missing_kinds
                              and confidence["level"] == "high")
               else "partial")
    if constraint_block:
        revisions.append({
            "action": "block_conclusion",
            "detail": "Critic 硬拦截（约束违反）：相关动作被拦截，"
                      "结论以 partial 呈现约束风险：" +
                      "；".join(missing)[:300]})
    elif downgraded or no_cited_claims:
        revisions.append({
            "action": "downgrade_conclusion",
            "detail": "证据类质疑降级标注：结论以 partial 呈现，"
                      "质疑写入风险/缺口节并压低相关主张等级：" +
                      "；".join(missing)[:300]})
    cited_union = sorted({r for c in claims for r in c["evidence_ids"]})
    receipt = _build_receipt(display_claims, gaps, risks, confidence,
                             run_id=ctx.run_id)
    _RECEIPT_STASH[ctx.run_id] = receipt
    for ch in challenges:
        _emit(ctx.run_id, "critic.challenge", {**ch, "execution_mode": mode},
              agent_role="Critic")
    for rev in revisions:
        _emit(ctx.run_id, "critic.revision", {**rev, "execution_mode": mode},
              agent_role="Critic")
    # 结论分节：claims（带等级）→ gap 节 → risk 节，永远逐节呈现
    _emit_conclusion_sections(ctx.run_id, display_claims, gaps, risks,
                              mode)
    _emit(ctx.run_id, "critic.completed",
          {"passed": passed, "downgraded": downgraded,
           "hard_block": hard_block,
           "constraint_block": constraint_block,
           "no_cited_claims": no_cited_claims,
           "risk_notes": [c["detail"] for c in challenges],
           "risks": risks, "gaps": gaps,
           "confidence": confidence,
           "reasons": missing,
           "citation_coverage": gate["citation_coverage"],
           "citation_coverage_assertive": 1.0 if claims else 0.0,
           "challenge_count": len(challenges),
           "revision_count": len(revisions),
           "correction_count": len(_corrections),
           "corrections": _corrections[:5],
           "challenges": [c["detail"] for c in challenges],
           "independent_source_count": len(sources),
           "independent_sources": sources,
           "evidence_ids": cited_union, "missing": missing,
           "result_quality": quality, "execution_mode": mode},
          agent_role="Critic")
    _status = ("blocked" if constraint_block else
               "awaiting_approval" if result.get("pending_approval")
               else "concluded")
    _stop_reason = result.get("stop_reason")
    if _stop_reason == "insufficient_evidence":
        _stop_reason = "evidence_gap_downgraded"
    _scope_meta = getattr(ctx.plan, "scope", None) or {}
    _emit(ctx.run_id, "conclusion.emitted",
          {"status": _status, "verdict": quality, "quality": quality,
           "confidence": confidence,
           "execution_mode": mode,
           "model": _scope_meta.get("model") or "",
           "stream_mode": _scope_meta.get("stream_mode") or "",
           "tool_protocol": _scope_meta.get("tool_protocol") or "",
           "evidence_ids": cited_union,
           "claims": [{k: c.get(k) for k in
                       ("text", "evidence_ids", "level", "level_basis",
                        "artifact_id", "artifact_kind")}
                      for c in display_claims[:20]],
           "gaps": gaps, "risks": risks,
           "exhaustion_trace": _trace,
           "receipt": receipt,
           "citation_coverage_assertive": 1.0 if claims else 0.0,
           "independent_source_count": len(sources),
           "memory_citations": (getattr(ctx.plan, "scope", None) or {}).get(
               "memory_citations") or [],
           "missing": missing, "result_quality": quality,
           # 证据不足处置摘要：缺什么/为什么缺/已尝试修复/下一步
           "gap_diagnosis": result.get("gap_diagnosis") or [],
           "repair_attempts": result.get("repair_attempts") or [],
           "action_required": result.get("action_required"),
           "next_actions": ((result.get("action_required") or {})
                            .get("options") and [
                                f"去{(result.get('action_required') or {}).get('entry_label')}"
                                f"（{(result.get('action_required') or {}).get('entry_path')}）补齐后重跑",
                                "或按现有证据接受降级结论（缺口与置信度见回执）"]
                            or []),
           "stop_reason": _stop_reason},
          agent_role="Critic")
    return {"passed": passed, "downgraded": downgraded,
            "hard_block": hard_block,
            "constraint_block": constraint_block,
            "no_cited_claims": no_cited_claims,
            "quality": quality, "gate": gate,
            "challenges": challenges, "missing": missing,
            "gaps": gaps, "risks": risks, "claims": display_claims,
            "confidence": confidence, "receipt": receipt,
            "exhaustion_trace": _trace,
            "evidence_ids": cited_union,
            "independent_sources": sources}


# ---------------------------------------------------------------- 主入口

def _pending_tool_names(pending: dict) -> list:
    """待批动作涉及的 commit 工具名（targets.tool 优先，动作映射兜底）。"""
    tools = []
    for t in pending.get("targets") or []:
        if isinstance(t, dict) and t.get("tool"):
            tools.append(str(t["tool"]))
    if tools:
        return sorted(set(tools))
    try:
        from .agent_approvals import _action_tool_name
        name = _action_tool_name({"action": pending.get("action"),
                                  "targets": pending.get("targets") or []})
        return [name] if name else []
    except Exception:
        return []


# ---------------------------------------------------------------- 澄清契约
# 不要中断（用户硬标准）：可填项一律按推荐值自动填写并立即推进，
# 问题卡只是可改入口不是门闩。只有写动作审批与真正不可逆决策
# 允许停等。澄清事件必带 recommended 推荐值与选项（2-4 个+Other），
# 自动填充发 input.auto_filled 明示事件；用户可经 steer/新一轮
# 修改并影响后续步骤。成本/价格/品类等不可编造项的推荐动作是
# 「按证据不足出结论」立即收尾（证据硬门不变），补充后新一轮续跑。

def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _clarification_timeout_s() -> float:
    try:
        from .config import clarification_timeout_s
        return float(clarification_timeout_s())
    except Exception:
        return 120.0


def _opt(value, label, recommended=False, action="reply"):
    return {"value": value, "label": label, "recommended": bool(recommended),
            "action": action}


def _clarification_spec(clarifications, missing_items, kind,
                        has_keyword=False):
    """按缺口类型生成选项/推荐值/自动填充动作（确定性口径）。

    每项必带 recommended 推荐值：可填项直接填推荐值继续；
    不可编造项（真实价格样本）推荐动作为「按证据不足出结论」。
    品类已在指令/计划中明示时（has_keyword）不得因问题文本提到
    「品类」二字就零执行收尾——子品类/平台/国家按国内主流假设
    ·待确认继续（2026-12-17 审计 S2/S3：指令品类明确却被误判
    品类缺失，0 工具 0 证据直接拒绝）。成本缺失先按商家记忆/
    默认成本·待确认自动填充继续测算（选品闭环已有此机制），
    计划期收尾会抢占自动填充。options 含推荐项标记，
    allow_other 恒 True（Other 自填）。
    """
    texts = "；".join(str(c) for c in (clarifications or []))
    items = [str(m.get("item") or "") if isinstance(m, dict) else str(m)
             for m in (missing_items or [])]
    blob = texts + "；" + "；".join(items)
    if kind == "llm_only" or "llm_only" in blob:
        return {
            "field": "execution_mode",
            "options": [
                _opt("allow_rule", "允许规则计划继续", recommended=True),
                _opt("retry_llm", "重试 LLM 规划"),
            ],
            "recommended_value": "allow_rule",
            "auto_action": "continue_with_assumption",
            "assumption": {"execution_mode": "rule",
                           "llm_only_auto_fallback": True},
            "auto_fill_reason": "LLM 规划不可用，已按推荐改用确定性规则计划"
                                "继续（明示 execution_mode=rule 及原因），"
                                "可在问题卡改选重试 LLM",
            "default_assumption": "已按推荐改用规则计划继续（assumed）",
        }
    if "店铺" in blob or "shop_id" in blob or "全店" in blob:
        return {
            "field": "shop_scope",
            "options": [
                _opt("全店", "按全店范围巡检", recommended=True),
                _opt("shop_id", "指定店铺（补充 shop_id）"),
            ],
            "recommended_value": "全店",
            "auto_action": "continue_with_assumption",
            "assumption": {"shop_scope": "全店"},
            "auto_fill_reason": "未指定店铺范围，已按推荐以全店范围继续巡检，"
                                "可事后改指定店铺",
            "default_assumption": "已按推荐以全店范围继续（assumed）",
        }
    if "商家成本" in blob or "单件成本" in blob:
        return {
            "field": "商家成本",
            "options": [
                _opt("default_cost", "按默认成本·待确认继续测算",
                     recommended=True),
                _opt("provide_cost", "补充单件成本后继续测算（如：成本 60 元）"),
                _opt("conclude", "按证据不足出结论", action="conclude"),
            ],
            "recommended_value": "default_cost",
            "auto_action": "continue_with_assumption",
            "assumption": {"cost_basis": "merchant_default_pending",
                           "missing": ["商家成本"]},
            "auto_fill_reason": "商家成本未提供，已按推荐先查商家记忆/"
                                "成本配置、缺失时用默认成本·待确认继续"
                                "测算（利润结论封顶降级并明示），补充真实"
                                "成本后可复评",
            "default_assumption": "成本按默认成本·待确认自动填充继续（assumed）",
        }
    if "真实价格" in blob or "带价" in blob or "价格样本" in blob:
        return {
            "field": "真实价格样本",
            "options": [
                _opt("conclude", "按证据不足出结论", recommended=True,
                     action="conclude"),
                _opt("provide_price_cost",
                     "补充售价+成本后继续（如：售价 129 元，成本 60 元）"),
            ],
            "recommended_value": "conclude",
            "auto_action": "conclude_insufficient",
            "assumption": {"missing": ["真实价格样本"]},
            "auto_fill_reason": "真实价格不可用模拟数据补齐，已按推荐以"
                                "证据不足结论收尾；补充售价+成本后可续跑",
            "default_assumption": "已按证据不足出结论，缺失项：真实价格样本（assumed）",
        }
    if "关键词" in blob or "品类" in blob:
        if has_keyword:
            # 指令/计划已明品类：问题多为子品类/平台/国家等细化项，
            # 按国内主流假设·待确认继续取证，结论明示假设
            return {
                "field": "品类细化（子品类/平台/国家）",
                "options": [
                    _opt("continue", "按指令品类继续，细化项按国内主流假设·待确认",
                         recommended=True),
                    _opt("provide_keyword", "补充子品类/平台/国家后继续"),
                    _opt("conclude", "按证据不足出结论", action="conclude"),
                ],
                "recommended_value": "continue",
                "auto_action": "continue_with_assumption",
                "assumption": {"category_refinement":
                               "domestic_mainstream_pending"},
                "auto_fill_reason": "指令品类已明确，已按推荐以该品类继续"
                                    "取证；子品类/平台/国家按国内主流假设"
                                    "·待确认，结论中明示，可事后补充修改",
                "default_assumption": "品类按指令执行，细化项国内主流假设·待确认（assumed）",
            }
        return {
            "field": "品类/产品关键词",
            "options": [
                _opt("conclude", "按证据不足出结论", recommended=True,
                     action="conclude"),
                _opt("provide_keyword", "补充品类/产品关键词（如：宠物喂食器）"),
            ],
            "recommended_value": "conclude",
            "auto_action": "conclude_insufficient",
            "assumption": {"missing": ["品类/产品关键词"]},
            "auto_fill_reason": "品类不可臆测，已按推荐以证据不足结论收尾；"
                                "补充品类后可续跑选品研究",
            "default_assumption": "已按证据不足出结论，缺失项：品类/产品关键词（assumed）",
        }
    return {
        "field": "补充信息",
        "options": [
            _opt("continue", "按现有信息继续，缺口在结论中明示",
                 recommended=True),
            _opt("provide_info", "补充上述信息后继续"),
            _opt("conclude", "按证据不足出结论", action="conclude"),
        ],
        "recommended_value": "continue",
        "auto_action": "continue_with_assumption",
        "assumption": {"missing": list(clarifications or [])[:4]},
        "auto_fill_reason": "已按推荐以现有信息继续推进，证据缺口将在"
                            "结论中明示；可事后补充修改",
        "default_assumption": "已按现有信息继续，缺口结论明示（assumed）",
    }


def build_clarification_payload(clarifications, *, missing_items=None,
                                kind="plan", plan=None, run=None,
                                completed_steps=None) -> dict:
    """结构化澄清事件载荷（前端契约）：问题+选项+推荐值+自动填充说明。

    契约字段：question、questions[{id,text,options,recommended_value,
    allow_other}]、options[{value,label,recommended,action}]、
    allow_other=true、recommended_value、auto_filled=true、
    auto_fill{field,value,reason}。auto_filled=true 表示主流程已按
    推荐值推进、问题卡仅为可改入口（不改变 run_status）。
    timeout_s/deadline_at 保留为卡片收起时机口径（不阻塞推进）。
    """
    from datetime import datetime, timedelta, timezone
    clarifications = [str(c) for c in (clarifications or []) if str(c).strip()]
    if not clarifications:
        clarifications = ["需要补充信息后才能继续"]
    _scope = (plan.scope or {}) if plan is not None else {}
    _keyword = ((_scope.get("selection") or {}).get("keyword")
                or _scope.get("keyword") or "")
    # 只认计划作用域已抽取的关键词：指令非空不等于品类已明
    # （模糊目标同样有指令文本，误判会让无品类任务空转取证）
    _has_keyword = bool(str(_keyword).strip())
    spec = _clarification_spec(clarifications, missing_items, kind,
                               has_keyword=_has_keyword)
    timeout_s = _clarification_timeout_s()
    now = datetime.now(timezone.utc)
    questions = [{
        "id": f"q{i + 1}", "text": text,
        "options": spec["options"],
        "allow_other": True,
        "recommended_value": spec["recommended_value"],
        "default_assumption": spec["default_assumption"],
    } for i, text in enumerate(clarifications[:4])]
    mode = ((plan.scope or {}).get("execution_mode", "rule")
            if plan is not None else "rule")
    return {
        "question": clarifications[0],
        "questions": questions,
        "options": spec["options"],
        "allow_other": True,
        "recommended_value": spec["recommended_value"],
        "auto_filled": True,
        "auto_fill": {"field": spec["field"],
                      "value": spec["recommended_value"],
                      "reason": spec["auto_fill_reason"]},
        "auto_action": spec["auto_action"],
        "clarifications": clarifications,
        "missing_items": missing_items or [],
        "context": {
            "kind": kind,
            "goal": _instruction(run)[:200] if run else "",
            "completed_steps": list(completed_steps or []),
            "plan_version": plan.plan_version if plan is not None else None,
        },
        "default_assumption": spec["default_assumption"],
        "assumption": spec["assumption"],
        "timeout_action": spec["auto_action"],
        "timeout_s": timeout_s,
        "asked_at": now.isoformat(),
        "deadline_at": (now + timedelta(seconds=timeout_s)).isoformat(),
        "assumed_on_timeout": True,
        "execution_mode": mode,
        # 人工触点标注：已自动填充推进，问题卡仅可选改值（非必需触点）
        "touchpoint": {"type": "clarification", "required": False,
                       "one_click": True, "label": "问题卡可改（可选）"},
    }


def _raise_clarification(run_id, clarifications, *, missing_items=None,
                         kind="plan", plan=None, run=None,
                         completed_steps=None, step_cache=None) -> dict:
    """澄清唯一入口（不中断）：发问题卡事件 + 自动填充事件，立即推进。

    - input.required：结构化问题卡（auto_filled=true，不改变 run_status）；
    - input.auto_filled：{field, value, reason} 明示已按推荐值推进；
    - continue_with_assumption：把假设写入 plan.scope 并清空
      clarifications，调用方落计划后继续执行；
    - conclude_insufficient：调用方以证据不足结论收尾（不编造数据）。
    返回 {action, payload, plan}。
    """
    store = _store()
    run = run or store.get_run(run_id) or {}
    if plan is None:
        plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
        if plan_data:
            try:
                plan = Plan.model_validate(plan_data)
            except Exception:
                plan = None
    checkpoint = _load_checkpoint(store, run_id)
    completed = list(completed_steps if completed_steps is not None
                     else (checkpoint.get("completed_steps") or []))
    payload = build_clarification_payload(
        clarifications, missing_items=missing_items, kind=kind,
        plan=plan, run=run, completed_steps=completed)
    _emit(run_id, "input.required", payload)
    _emit(run_id, "input.auto_filled", {
        "field": payload["auto_fill"]["field"],
        "value": payload["auto_fill"]["value"],
        "reason": payload["auto_fill"]["reason"],
        "question_id": "q1", "assumed": True,
        "auto_action": payload["auto_action"],
        "touchpoint": {"type": "clarification", "required": False,
                       "one_click": True, "label": "已自动填充"},
        "execution_mode": payload["execution_mode"]})
    merged = dict(checkpoint)
    merged.update({
        "completed_steps": completed,
        "step_cache": step_cache if step_cache is not None
        else (checkpoint.get("step_cache") or {}),
        "pending_action": checkpoint.get("pending_action"),
        "needs_input": None,
        "pending_question": payload,
    })
    store.save_checkpoint(run_id, "step_done", merged)
    action = payload["auto_action"]
    if action == "continue_with_assumption" and plan is not None:
        scope = dict(plan.scope or {})
        assumption = payload.get("assumption") or {}
        if assumption.get("shop_scope"):
            scope["shop_scope_assumed"] = assumption["shop_scope"]
        if assumption.get("llm_only_auto_fallback"):
            scope["execution_mode_reason"] = (
                (scope.get("execution_mode_reason") or "llm_unavailable")
                + "；已按推荐自动改用规则计划继续（assumed）")
        assumed_list = list(scope.get("assumed") or [])
        assumed_list.append({
            "field": payload["auto_fill"]["field"],
            "value": payload["auto_fill"]["value"],
            "reason": payload["auto_fill"]["reason"],
            "assumed": True, "at": _now_iso()})
        scope["assumed"] = assumed_list
        plan.scope = scope
        plan.clarifications = []
    return {"action": action, "payload": payload, "plan": plan}


def _conclude_insufficient_now(run_id, plan, *, missing, missing_items=None,
                               completed_steps=None, emit_conclusion=True,
                               stop_reason="evidence_gap_downgraded",
                               gap_diagnosis=None, repair_attempts=None,
                               action_required=None):
    """证据缺项降级收尾（终态两档制）：partial 结论 + 回执四段。

    不再有证据不足拒绝终态：结论只陈述「无法判断+缺口+已尝试
    路线」，用户侧缺项附行动卡（与部分结论同屏，不单独成终态）；
    未执行步记 degraded（证据缺项降级），skipped 仅约束禁止步。
    """
    mode = (plan.scope or {}).get("execution_mode", "rule") if plan else "rule"
    if stop_reason == "insufficient_evidence":
        stop_reason = "evidence_gap_downgraded"
    if action_required is None:
        from .agent_evidence_repair import (build_action_required,
                                            classify_selection_gaps,
                                            touchpoint as _tp)
        gaps = gap_diagnosis or classify_selection_gaps(
            {}, missing_items or [{"item": m} for m in (missing or [])])
        action_required = build_action_required(
            gaps, repair_attempts or [], missing_items or [])
        gap_diagnosis = gaps
        # 无执行线诊断的收尾路径（计划期关键词缺失等）在此补发诊断
        _emit(run_id, "evidence.gap_diagnosed", {
            "gaps": gaps, "missing_items": missing_items or [],
            "repair_plan": [a for g in gaps
                            for a in g.get("repair_actions", [])],
            "max_repair_rounds": 3,
            "touchpoint": _tp("none", False, True, "自动排查")})
    gaps_diag = gap_diagnosis or []
    _user_side = any(g.get("user_side") for g in gaps_diag
                     if isinstance(g, dict)) or bool(action_required)
    from .agent_evidence_repair import (build_exhaustion_trace,
                                        build_gap_items)
    _trace = build_exhaustion_trace(repair_attempts or [])
    _gap_items = build_gap_items(
        missing_items or [{"item": m} for m in (missing or [])],
        gaps_diag, _trace, action_required)
    _claims = [{
        "text": "当前无法判断：证据缺项未补齐，不产方向性结论，"
                "缺口与补齐入口见缺口清单",
        "evidence_ids": [], "level": "low",
        "level_basis": ["无带引用断言，不产方向判断"], "weight": 2}]
    _confidence = {"level": "low",
                   "basis": ["无带引用断言，不产方向判断",
                             f"缺口 {len(_gap_items)} 项"]}
    _risks = [{"text": f"缺口「{g['item']}」未补齐：{g['cause']}",
               "severity": "high", "issue_type": "evidence_insufficient"}
              for g in _gap_items]
    receipt = _build_receipt(_claims, _gap_items, _risks, _confidence,
                             run_id=run_id)
    _RECEIPT_STASH[run_id] = receipt
    if emit_conclusion:
        _emit_conclusion_sections(run_id, _claims, _gap_items, _risks,
                                  mode)
        _emit(run_id, "conclusion.emitted", {
            "status": "concluded", "verdict": "partial",
            "quality": "partial", "confidence": _confidence,
            "execution_mode": mode, "evidence_ids": [],
            "claims": _claims, "gaps": _gap_items, "risks": _risks,
            "exhaustion_trace": _trace, "receipt": receipt,
            "citation_coverage_assertive": 0.0,
            "independent_source_count": 0,
            "missing": missing, "result_quality": "partial",
            "gap_diagnosis": gaps_diag,
            "repair_attempts": repair_attempts or [],
            "action_required": action_required,
            "next_actions": [
                f"去{action_required.get('entry_label')}"
                f"（{action_required.get('entry_path')}）补齐后重跑",
                "或按现有证据接受降级结论（缺口与置信度见回执）"],
            "stop_reason": stop_reason, "auto_filled": True},
            agent_role="Critic")
    # 行动卡仅当缺项属用户侧时发出（与部分结论同屏）
    if _user_side and action_required:
        _emit(run_id, "evidence.action_required", {
            **action_required, "execution_mode": mode})
    _emit_steps_degraded(run_id, plan, completed_steps or [],
                         "证据缺项降级收尾，未全量执行")
    _complete(run_id, ResultQuality.partial.value,
              stop_reason=stop_reason,
              extra={"missing_items": missing_items or [],
                     "missing": missing, "auto_filled": True,
                     "gap_diagnosis": gaps_diag,
                     "repair_attempts": repair_attempts or [],
                     "action_required": action_required,
                     "completed_steps": list(completed_steps or [])})


def _emit_steps_degraded(run_id, plan, completed_steps, reason,
                         degraded_steps=None):
    """未执行步记 degraded（证据缺项降级）并刷新 plan.updated。"""
    done = set(completed_steps or [])
    degraded = set(degraded_steps or [])
    if plan is None:
        return
    statuses = {}
    for step in plan.steps:
        if step.step_id in done:
            statuses[step.step_id] = (
                "degraded" if step.step_id in degraded else "completed")
        else:
            statuses[step.step_id] = "degraded"
            _emit(run_id, "step.degraded",
                  {"step_id": step.step_id, "reason": reason,
                   "human_summary": f"步骤「{step.title}」因证据缺项"
                                    "降级收尾，未全量执行"},
                  step_id=step.step_id, agent_role=step.agent_role)
    _emit_plan_updated(run_id, plan, statuses, reason=reason)


def _emit_steps_skipped(run_id, plan, completed_steps, reason):
    """约束/决策禁止步 skipped（证据缺项步走 _emit_steps_degraded）。"""
    done = set(completed_steps or [])
    if plan is None:
        return
    statuses = {}
    for step in plan.steps:
        if step.step_id in done:
            statuses[step.step_id] = "completed"
        else:
            statuses[step.step_id] = "skipped"
            _emit(run_id, "step.skipped",
                  {"step_id": step.step_id, "reason": reason},
                  step_id=step.step_id, agent_role=step.agent_role)
    _emit_plan_updated(run_id, plan, statuses, reason=reason)


def handle_clarification_timeout(run_id, now=None) -> dict:
    """历史 waiting_input 运行恢复（看门狗调用）：即时自动填充推进。

    新口径下澄清不再阻塞（_raise_clarification 即时填充）；本函数
    只处理旧口径遗留的 waiting_input 运行：按推荐值自动填充，
    continue 回 planning 待派发，conclude 以证据不足终结。
    deadline 仅作卡片收起时机，不再门闩推进——遗留运行立即处理。
    """
    store = _store()
    run = store.get_run(run_id)
    if run is None or _status(run) != RunStatus.waiting_input:
        return {"handled": False, "reason": "not_waiting_input"}
    checkpoint = _load_checkpoint(store, run_id)
    plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
    plan = None
    if plan_data:
        try:
            plan = Plan.model_validate(plan_data)
        except Exception:
            plan = None
    completed = checkpoint.get("completed_steps") or []
    pending_q = checkpoint.get("pending_question") or {}
    clarifications = pending_q.get("clarifications") or []
    if not clarifications:
        needs = checkpoint.get("needs_input") or []
        clarifications = [needs] if isinstance(needs, str) else list(needs)
    if not clarifications and plan is not None:
        clarifications = list(plan.clarifications or [])
    out = _raise_clarification(
        run_id, clarifications,
        missing_items=pending_q.get("missing_items"),
        kind=(pending_q.get("context") or {}).get("kind") or "plan",
        plan=plan, run=run, completed_steps=completed,
        step_cache=checkpoint.get("step_cache") or {})
    payload = out["payload"]
    _emit(run_id, "clarification.timeout", {
        "assumed": True,
        "assumption": payload.get("default_assumption") or "",
        "assumption_detail": payload.get("assumption") or {},
        "timeout_action": out["action"],
        "question": payload.get("question") or "",
        "options": payload.get("options") or [],
        "timeout_s": payload.get("timeout_s"),
        "deadline_at": payload.get("deadline_at"),
        "recovered_legacy_waiting": True,
        "execution_mode": payload.get("execution_mode", "rule"),
    })
    if out["action"] == "continue_with_assumption" and out["plan"] is not None:
        plan = out["plan"]
        fresh = store.get_run(run_id) or run
        store.set_plan(run_id, plan.model_dump(mode="json"),
                       expected_version=int(fresh.get("version") or 1),
                       event_payload={
                           "reason": "clarification_auto_filled",
                           "human_summary": "因为历史等待运行信息不足，"
                                            "已按推荐值自动填充继续执行",
                           "rationale": "历史等待运行按推荐值自动填充继续："
                                        + str(payload.get("default_assumption") or ""),
                           "execution_mode": (plan.scope or {}).get(
                               "execution_mode", "rule"),
                           "execution_mode_reason": (plan.scope or {}).get(
                               "execution_mode_reason", ""),
                           "assumed": True,
                           "diff": {"added": [], "skipped": [], "rerun": []}})
        _transition(run_id, RunStatus.planning,
                    event_payload={"reason": "clarification_auto_filled",
                                   "assumed": True})
        return {"handled": True, "action": "continue_with_assumption",
                "dispatch": True}
    missing_items = payload.get("missing_items") or []
    missing = [str(m.get("item") or m) + (f"：{m.get('hint')}"
               if isinstance(m, dict) and m.get("hint") else "")
               for m in missing_items] or list(
                   payload.get("clarifications") or [])
    _conclude_insufficient_now(
        run_id, plan, missing=missing, missing_items=missing_items,
        completed_steps=completed, emit_conclusion=True,
        stop_reason="clarification_timeout")
    return {"handled": True, "action": "conclude_insufficient",
            "dispatch": False}


def handle_approval_timeout(run_id, now=None) -> dict:
    """审批超时兜底：超时未批按不执行收尾（草稿保留，写动作绝不自动执行）。"""
    from datetime import datetime, timezone
    store = _store()
    run = store.get_run(run_id)
    if run is None or _status(run) != RunStatus.waiting_approval:
        return {"handled": False, "reason": "not_waiting_approval"}
    try:
        from .config import approval_timeout_s
        timeout_s = float(approval_timeout_s())
    except Exception:
        timeout_s = 1800.0
    now = now or datetime.now(timezone.utc)
    pending = [a for a in (store.list_approvals(run_id) or [])
               if (a.get("status") or "") == "pending"]
    if not pending:
        return {"handled": False, "reason": "no_pending_approval"}
    def _parse(ts):
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
        except Exception:
            return None
    expired = []
    for a in pending:
        created = _parse(a.get("created_at"))
        expires = _parse(a.get("expires_at"))
        due = None
        if created is not None:
            from datetime import timedelta
            due = created + timedelta(seconds=timeout_s)
        if expires is not None:
            due = min(due, expires) if due else expires
        if due is not None and now >= due:
            expired.append(a)
    if not expired:
        return {"handled": False, "reason": "not_expired"}
    checkpoint = _load_checkpoint(store, run_id)
    plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
    plan = None
    if plan_data:
        try:
            plan = Plan.model_validate(plan_data)
        except Exception:
            plan = None
    for a in expired:
        aid = a.get("id") or a.get("approval_id")
        try:
            store.update_approval(aid, status="expired")
        except Exception:
            pass
        _emit(run_id, "approval.timeout", {
            "assumed": True,
            "assumption": "审批超时未决定，按不执行收尾：草稿保留，"
                          "写动作未执行（assumed）",
            "approval_id": aid, "timeout_s": timeout_s,
            "step_id": a.get("step_id")},
            step_id=a.get("step_id"))
    _emit_steps_skipped(run_id, plan, checkpoint.get("completed_steps") or [],
                        "审批超时按不执行收尾")
    cleared = dict(checkpoint)
    cleared["pending_action"] = None
    store.save_checkpoint(run_id, "step_done", cleared)
    _complete(run_id, ResultQuality.partial.value,
              stop_reason="approval_timeout",
              extra={"assumed": True,
                     "approval_ids": [a.get("id") or a.get("approval_id")
                                      for a in expired]})
    return {"handled": True, "action": "approval_timeout_concluded",
            "dispatch": False}


def _try_session_grant_execute(run, pending, approval_id):
    """会话授权自动放行：全部待批 commit 工具被同线程 active 授权
    覆盖时，经审批引擎执行（版本/范围/迟到守卫不变）。

    返回 None 表示未覆盖（走人工审批）；覆盖时返回执行结果 dict。
    read/draft 工具本就自动放行，不在此列。
    """
    store = _store()
    if not hasattr(store, "find_active_grant"):
        return None
    # decider 风险分级：高风险动作增强审批——会话授权不自动放行，
    # 必须人工确认（预览已随审批卡附带）。
    grade = pending.get("risk_grade") or {}
    if grade.get("level") == "high":
        return None
    tools = _pending_tool_names(pending)
    if not tools:
        return None
    thread_id = run.get("thread_id") or run.get("task_id")
    grants = {}
    for tool in tools:
        grant = store.find_active_grant(thread_id, tool)
        if grant is None:
            return None
        grants[tool] = grant
    run_id = run.get("id") or run.get("run_id")
    from . import agent_approvals
    for tool, grant in grants.items():
        _emit(run_id, "session_grant.used",
              {"grant_id": grant["grant_id"], "tool_name": tool,
               "thread_id": thread_id, "approval_id": approval_id,
               "step_id": pending.get("step_id")},
              step_id=pending.get("step_id"))
        store.mark_grant_used(grant["grant_id"])
    out = agent_approvals.approve_and_execute(
        approval_id, run.get("owner_id") or "",
        {"decision": "approve"})
    out["tools"] = tools
    return out


def _load_checkpoint(store, run_id) -> dict:
    try:
        cp = store.load_checkpoint(run_id, kind="step_done")
    except TypeError:
        cp = store.load_checkpoint(run_id)
    if isinstance(cp, dict):
        return cp.get("payload") or cp
    return {}


def _approval_decision(store, run, checkpoint) -> str:
    """审批结论：approved/rejected/expired/pending（多来源防御读取）。

    expired 必须独立返回：此前过期审批落回 pending，运行在
    waiting_approval 永久挂起（无声卡死的一种）。
    """
    status = (run.get("approval_status") or "").lower()
    if status in ("approved", "rejected", "expired"):
        return status
    decision = (checkpoint.get("approval_decision") or "").lower()
    if decision in ("approved", "rejected", "expired"):
        return decision
    approval_id = checkpoint.get("approval_id")
    if approval_id:
        rows = []
        try:
            lister = getattr(store, "list_approvals", None)
            if callable(lister):
                rows = list(lister(run.get("id") or run.get("run_id"))
                            or [])
        except Exception:
            rows = []
        if not rows:
            try:
                getter = getattr(store, "get_approval", None)
                if callable(getter):
                    row = getter(approval_id)
                    rows = [row] if row else []
            except Exception:
                rows = []
        target = None
        for row in rows or []:
            if row and (row.get("id") == approval_id
                        or row.get("approval_id") == approval_id):
                target = row
                break
        if target is not None:
            st = (target.get("status") or "").lower()
            if st in ("approved", "rejected"):
                return st
            if st == "expired":
                # edit 后原审批被 supersede 为 expired，新审批才是现行
                # 决策对象：按同 step/artifact 的最新继任审批裁决，
                # 避免改后批准被误判为过期收尾。
                pending_action = checkpoint.get("pending_action") or {}
                step_id = (pending_action.get("step_id")
                           or target.get("step_id"))
                artifact_id = (pending_action.get("artifact_id")
                               or target.get("artifact_id"))
                successors = []
                for row in rows or []:
                    if not row:
                        continue
                    rid = row.get("id") or row.get("approval_id")
                    if rid == approval_id:
                        continue
                    if step_id and row.get("step_id") != step_id:
                        continue
                    if artifact_id and row.get("artifact_id") != artifact_id:
                        continue
                    successors.append(row)
                if successors:
                    successors.sort(
                        key=lambda r: (str(r.get("created_at") or ""),
                                       str(r.get("id")
                                           or r.get("approval_id") or "")))
                    latest = (successors[-1].get("status") or "").lower()
                    if latest in ("approved", "rejected"):
                        return latest
                    if latest == "pending":
                        return "pending"
                return "expired"
    return "pending"


def _emit_budget_conclusion(run_id, extra=None):
    """预算耗尽收尾必发结论（丝滑度断点 B-预算）：此前 budget 路径
    直接 _complete 无 conclusion，用户只看到任务结束无结论呈现。
    基于已完成步与已收集证据发部分结论节 + conclusion.emitted，
    不编造未执行部分的结论。"""
    try:
        from . import agent_events as _ev
        _prior = _ev.list_events(run_id, after_seq=0, limit=1000)
        if any(e.get("type") == "conclusion.emitted" for e in _prior):
            return
        _completed = list((extra or {}).get("completed_steps") or [])
        _ev_ids = []
        for e in _prior:
            if e.get("type") == "evidence.added":
                _eid = (e.get("payload") or {}).get("evidence_id")
                if _eid:
                    _ev_ids.append(_eid)
        _steps_txt = "、".join(_completed) if _completed else "（无）"
        _claims = [{
            "text": f"任务预算已耗尽，按已完成步骤（{_steps_txt}）"
                    f"与已收集证据（{len(_ev_ids)} 条）给出部分结论；"
                    "未执行部分未下结论，可提高预算后重跑续完。",
            "evidence_ids": _ev_ids[:20], "level": "low",
            "level_basis": ["预算耗尽，结论基于已收集证据降级呈现"],
            "weight": 1}]
        _gaps = [{"item": "预算耗尽，未执行步骤的结论缺失",
                  "cause": "任务预算（工具调用/步数/时长）已耗尽，"
                           "结论步已优先产出降级结论",
                  "attempted_routes": ["预算预留：stopped_for_conclusion"],
                  "entry": "agent-workbench", "user_side": True}]
        _risks = [{"text": "未执行步骤的结论缺失，结论完整性受限",
                   "severity": "medium",
                   "issue_type": "budget_exceeded"}]
        _confidence = {"level": "low",
                       "basis": ["预算耗尽，基于已收集证据降级结论"]}
        receipt = _build_receipt(_claims, _gaps, _risks, _confidence,
                                 run_id=run_id)
        _RECEIPT_STASH[run_id] = receipt
        _emit_conclusion_sections(run_id, _claims, _gaps, _risks,
                                  "rule")
        _emit(run_id, "conclusion.emitted",
              {"status": "concluded", "verdict": "partial",
               "quality": "partial", "confidence": _confidence,
               "execution_mode": "rule", "evidence_ids": _ev_ids[:20],
               "claims": _claims, "gaps": _gaps, "risks": _risks,
               "receipt": receipt,
               "citation_coverage_assertive": 0.0,
               "independent_source_count": 0,
               "missing": ["预算耗尽，未执行步骤的结论缺失"],
               "result_quality": "partial",
               "stop_reason": "budget_exceeded",
               "completed_steps": _completed},
              agent_role="Critic")
        # 未执行步记 degraded 并刷新计划状态表
        try:
            _run = _store().get_run(run_id) or {}
            _plan_data = _as_dict(_run.get("plan")
                                  or _run.get("plan_json"))
            if _plan_data:
                _emit_steps_degraded(
                    run_id, Plan.model_validate(_plan_data), _completed,
                    "预算耗尽，降级收尾")
        except Exception:
            pass
    except Exception:
        pass


def _receipt_for_completion(run_id, quality, extra) -> dict:
    """run.completed 回执：优先结论发射时暂存骨架，触点数以事件
    账刷新；无暂存时按 extra 缺项构建最小四段回执（不留空）。"""
    receipt = _RECEIPT_STASH.pop(run_id, None)
    if receipt is None:
        extra = extra or {}
        _missing_items = extra.get("missing_items") or []
        _gaps = []
        try:
            from .agent_evidence_repair import (build_exhaustion_trace,
                                                build_gap_items)
            _trace = build_exhaustion_trace(
                extra.get("repair_attempts") or [])
            _gaps = build_gap_items(_missing_items,
                                    extra.get("gap_diagnosis") or [],
                                    _trace,
                                    extra.get("action_required"))
        except Exception:
            _gaps = [{"item": str(m.get("item") or m),
                      "cause": "证据缺项", "attempted_routes": [],
                      "entry": "", "user_side": False}
                     for m in _missing_items]
        _claims = []
        try:
            from . import agent_events as _ev
            for _e in _ev.list_events(run_id, after_seq=0, limit=1000):
                if _e.get("type") == "conclusion.emitted":
                    _p = _e.get("payload") or {}
                    _claims = _p.get("claims") or []
                    if _p.get("receipt"):
                        receipt = _p["receipt"]
        except Exception:
            pass
        if receipt is None:
            _level = "high" if quality == "verified" else "medium" \
                if _claims else "low"
            receipt = _build_receipt(
                _claims, _gaps, [],
                {"level": _level,
                 "basis": ["回执按终态事件账构建"]}, run_id=run_id)
    receipt = dict(receipt)
    receipt["touchpoints"] = _touchpoints_of(run_id)
    return receipt


def _complete(run_id, quality, stop_reason=None, extra=None):
    if stop_reason == "insufficient_evidence":
        stop_reason = "evidence_gap_downgraded"
    if quality == "insufficient_evidence":
        quality = "partial"
    if stop_reason == "budget_exceeded":
        _emit_budget_conclusion(run_id, extra)
    receipt = _receipt_for_completion(run_id, quality, extra)
    event_payload = {**(extra or {}), "result_quality": quality,
                     "receipt": receipt}
    payload = {"result_quality": quality}
    if stop_reason:
        payload["stop_reason"] = stop_reason
    if extra:
        payload.update(extra)
    try:
        _transition(run_id, RunStatus.completed,
                    result_quality=quality, stop_reason=stop_reason,
                    event_payload=event_payload)
    except TypeError:
        _transition(run_id, RunStatus.completed, **payload)
    # 线6 记忆沉淀：任务终结时提取事实/决策记忆 + 线程摘要（失败不阻断）
    try:
        from . import agent_memory as _mem
        _mem.extract_from_run(run_id)
    except Exception:
        pass



def _write_model_snapshot(store, run: dict) -> None:
    """执行期把实际模型配置写入运行快照（管理端运行引用与差异标注依据）。

    快照固定后管理端改配置只影响新运行（方案 §5.3/§10.1）。
    """
    try:
        run_id = run.get("id") or run.get("run_id")
        snap = _as_dict(run.get("config_snapshot") or run.get("config_snapshot_json"))
        if snap.get("model"):
            return
        from .agents.llm_client import LLMClient
        client = LLMClient()
        info = {}
        try:
            info = client.effective_config() or {}
        except Exception:
            info = {}
        provider = info.get("provider") or getattr(client, "provider", None) or ""
        model = info.get("model") or getattr(client, "model", None) or ""
        mode = "llm" if getattr(client, "enabled", False) else "rule"
        snap.update({
            "provider": provider, "model": model,
            "config_version": info.get("config_version"),
            "context_window": info.get("context_window"),
            "reasoning_effort": info.get("reasoning_effort"),
            "tool_protocol": info.get("tool_protocol") or "prompt_json",
            "execution_mode": mode,
        })
        from . import db as _db
        import json as _json
        c = _db.conn()
        c.execute("UPDATE runs SET config_snapshot_json=? WHERE run_id=?",
                  (_json.dumps(snap, ensure_ascii=False), run_id))
        c.commit()
    except Exception:
        pass


def _sync_model_snapshot_mode(run_id, plan) -> None:
    """计划落定后把快照 execution_mode 同步为计划实际模式+原因。

    此前快照按配置写 llm、计划实际回退 rule，两处口径矛盾（前端
    徽标 rule-engine 与 health 显示 Qoder 可用互相打架）。计划 scope
    为唯一真源，快照跟随。
    """
    try:
        store = _store()
        run = store.get_run(run_id) or {}
        snap = _as_dict(run.get("config_snapshot")
                        or run.get("config_snapshot_json"))
        scope = plan.scope or {}
        snap["execution_mode"] = scope.get("execution_mode", "rule")
        snap["execution_mode_reason"] = scope.get("execution_mode_reason", "")
        if scope.get("llm_fallback_reason"):
            snap["llm_fallback_reason"] = scope["llm_fallback_reason"]
        if scope.get("model"):
            snap["model"] = scope["model"]
        if scope.get("stream_mode"):
            snap["stream_mode"] = scope["stream_mode"]
        if scope.get("tool_protocol"):
            snap["tool_protocol"] = scope["tool_protocol"]
        from . import db as _db
        c = _db.conn()
        try:
            c.execute("UPDATE runs SET config_snapshot_json=? WHERE run_id=?",
                      (json.dumps(snap, ensure_ascii=False), run_id))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass

def _execute_pending_commit(run, plan, ctx, pending_action) -> dict:
    """批准后执行待批 commit（人工批准恢复与 decider fast-allow 共用）：
    按闭环类型分派，执行回执落 action.receipt 事件。"""
    loop_kind = (plan.scope or {}).get("loop")
    if loop_kind == "A":
        from .agent_loops import execute_anomaly_commit
        out = execute_anomaly_commit(run, plan, ctx, pending_action)
    elif loop_kind == "B":
        from .agent_loops import execute_selection_commit
        out = execute_selection_commit(run, plan, ctx, pending_action)
    else:
        out = _execute_generic_commit(run, plan, ctx, pending_action)
    _emit(ctx.run_id, "action.receipt", {"receipts": out.get("receipts")})
    return out


# ---------------------------------------------------------------- 选品路线绕行

def _selection_route_detour(run, plan, ctx, result) -> dict:
    """选品首轮修复仍不足时的替代路线绕行（路线调度段）。

    run_selection_research 内部已做 3 轮证据修复；本段在其结论
    「证据不足」后接力：按收益排序尝试未试过的替代路线（换工具
    analyze_selection/品牌/跨境、换查询类目/品牌/长尾、子任务
    分解、先粗后细、换角色跨市场、成本填充）。补齐则在本段续跑
    利润测算→go/no-go→物料草稿（与闭环 B 同口径）；穷尽则把
    路线尝试并入 repair_attempts 并重建行动卡后原样收尾。
    写动作审批不变：续跑只产草稿与待批交付，不自动上架。
    """
    from .agent_evidence_repair import (build_action_required, lookup_cost,
                                        touchpoint as _tp)
    from .agent_loops import _selection_sufficiency
    from .agent_routes import (RouteContext, RouteExecutor,
                               make_route_evidence, plan_routes)
    scope = plan.scope or {}
    keyword = scope.get("keyword") or ""
    if not keyword:
        return result
    sel_ctx = dict(scope.get("selection") or {})
    state = {"result": {}, "candidates": [],
             "user_cost": sel_ctx.get("cost_cny"),
             "user_price": sel_ctx.get("price_cny"),
             "cost_source": None, "cost_pending": False}
    prior_attempts = list(result.get("repair_attempts") or [])
    attempted_signatures = set()
    for a in prior_attempts:
        # 非取证探针（区间测算/预算预留）不算已尝试取证签名，
        # 否则误杀同词取证路线（如 cache_refresh）
        if a.get("action") in ("assumption_interval_estimation",
                               "budget_reserve"):
            continue
        tool = a.get("tool") or "selection.analyze"
        kw_a = a.get("keyword") or keyword
        mkt_a = a.get("market") or scope.get("market") or "both"
        attempted_signatures.add(
            f"tool:{tool}:keyword={kw_a},market={mkt_a}")
        attempted_signatures.add(f"tool:{tool}:market=all,limit=5")
    gaps = result.get("gap_diagnosis") or []
    route_ctx = RouteContext(
        domain="selection", loop_kind="B", keyword=keyword,
        market=scope.get("market") or "both", gaps=gaps,
        missing_items=result.get("missing_items") or [],
        failed_tools=[], attempted_signatures=attempted_signatures,
        user_cost=state["user_cost"], user_price=state["user_price"],
        has_candidates=True, selection_ctx=sel_ctx, step_id="research")
    routes = plan_routes(route_ctx)
    if not routes:
        return result
    detour_evidence_ids: list = []

    def _priced(cands):
        n = 0
        for c in cands or []:
            prov = c.get("provenance") or {}
            if prov.get("priced_samples") or prov.get("priced_count") \
                    or c.get("price_cny"):
                n += 1
        return n

    def _on_result(route, res):
        tool = route.action.get("tool") or ""
        value = res.value if isinstance(res.value, dict) else {}
        if tool in ("selection.analyze", "analyze_selection"):
            cands = value.get("candidates") or []
            if cands and (_priced(cands) > _priced(state["candidates"])
                          or not state["candidates"]):
                state["result"] = value
                state["candidates"] = cands
            call_kw = (route.action.get("args") or {}).get("keyword") \
                or keyword
            return make_route_evidence(
                tool, value, domain="selection",
                resource_ref=f"selection:{call_kw}",
                quality_scope=f"data_status={value.get('data_status')}",
                summary=(f"替代路线补查候选 {len(cands)} 个"
                         f"（{route.title}）"),
                payload={"data_status": value.get("data_status"),
                         "candidate_count": len(cands),
                         "route_id": route.route_id,
                         "repair_of": keyword})
        return make_route_evidence(
            tool, res.value, domain="selection",
            resource_ref=f"route:{route.route_id}",
            quality_scope=f"替代路线补查：{route.title}")

    def _sufficient():
        return _selection_sufficiency(state["result"], state["user_cost"],
                                      state["user_price"])

    def _cost_lookup(route):
        top = state["candidates"][0] if state["candidates"] else {}
        found = lookup_cost(keyword, top.get("name") or "",
                            top.get("platforms") or [], sel_ctx)
        if found:
            state["user_cost"] = found["cost_cny"]
            state["cost_source"] = found["cost_source"]
            state["cost_pending"] = bool(found["pending_confirmation"])
        return found

    def _precedent(route):
        from .cases import precedent_evidence
        evs = []
        for pev in precedent_evidence(keyword, keyword, limit=3,
                                      exclude_run_id=ctx.run_id):
            evs.append(make_route_evidence(
                "case_precedent", pev, domain="selection",
                resource_ref=f"case:{pev.get('case_id')}",
                quality_scope="历史案例先例（须交叉验证）",
                summary=pev.get("title") or "先例案例", is_demo=False))
        return evs

    executor = RouteExecutor(
        emit=lambda et, p: _emit(ctx.run_id, et, p, step_id="research",
                                 agent_role="Supervisor"),
        call_tool=lambda step_id, tool, args, agent: ctx.call_tool(
            step_id, tool, args, agent=agent),
        add_evidence=lambda step_id, ev: ctx.add_evidence(step_id, ev),
        check_sufficient=_sufficient, on_tool_result=_on_result,
        cost_lookup=_cost_lookup, precedent_fn=_precedent,
        step_id="research", agent_role="Supervisor",
        tool_call_budget=ctx.route_tool_call_budget(),
        **_resilience_executor_kwargs(),
        fatal_exceptions=(_PauseRequested, _CancelRequested,
                          _BudgetExceeded))
    ctx.budget_phase = "route"
    try:
        outcome = executor.run(routes, route_ctx)
    finally:
        ctx.budget_phase = "main"
    detour_evidence_ids = outcome["evidence_ids"]
    merged_attempts = prior_attempts + [{
        "gap_kind": a.get("gap_kind"), "action": a.get("action"),
        "attempt": len(prior_attempts) + (a.get("attempt") or 0),
        "tool": a.get("tool"), "keyword": a.get("keyword"),
        "market": a.get("market"), "route_id": a.get("route_id"),
        "route_kind": a.get("route_kind"), "outcome": a.get("outcome")}
        for a in outcome["attempts"]]
    if not outcome["sufficient"]:
        result = dict(result)
        result["repair_attempts"] = merged_attempts
        result["route_outcome"] = outcome
        # 来源缺口已被路线补齐（热点源等入账后独立来源≥2）：清除
        # 缺失项，否则 Critic 以 missing_items 非空一票否决，补查
        # 成果再次被判定层吞掉（2026-12-17 审计 S3/L2）。
        _srcs = _independent_sources(ctx, plan)
        _missing = [m for m in (result.get("missing_items") or [])
                    if not (len(_srcs) >= 2 and isinstance(m, dict)
                            and m.get("item") == "独立证据来源")]
        result["missing_items"] = _missing
        if not _missing:
            result["needs_input"] = None
            result["stop_reason"] = None
            result["action_required"] = None
            # 依据已被路线补齐：恢复降级期延后的 deliver 待批
            # （草稿产物已在首轮产出，审批门不变）
            if not result.get("pending_approval"):
                _draft = next(
                    (a for a in (result.get("artifacts") or [])
                     if isinstance(a, dict)
                     and a.get("kind") == "listing_draft"), None)
                if _draft is not None:
                    result["pending_approval"] = {
                        "step_id": "deliver",
                        "artifact_id": _draft.get("id")
                        or _draft.get("artifact_id"),
                        "action": "deliver_listing_draft",
                        "risk_level": "low",
                        "resource_ref": f"selection:{keyword}",
                        "resource_version": (
                            _draft.get("content_hash") or "")[:16],
                        "targets": []}
            return result
        result["action_required"] = build_action_required(
            gaps, merged_attempts, _missing)
        return result

    # 绕行补齐：续跑利润测算 → go/no-go → 物料草稿（闭环 B 同口径）
    from .context import sanitize_payload
    clean_candidates, _ = sanitize_payload(state["candidates"])
    top = clean_candidates[0] if clean_candidates else {}
    prov = top.get("provenance") or {}
    price = state["user_price"] or prov.get("price_median") \
        or top.get("price_cny")
    cost = state["user_cost"] or prov.get("cost_cny")
    evidence_ids = list(detour_evidence_ids)
    profit = None
    # 降级步重开：首轮降级执行的 profit/decision 在证据补齐后
    # 全量重跑（降级产物保留在产物库，全量结论 supersede）
    for _sid in ("profit", "decision", "listing_draft"):
        if _sid in ctx.degraded_steps:
            ctx.reopen_step(_sid)
    ctx.begin_step("profit")
    if price and cost:
        pres = ctx.call_tool("profit", "selection.calc_profit",
                             {"price_cny": float(price),
                              "cost_cny": float(cost)}, agent="Selector")
        profit = pres.value if pres.ok else None
        evidence_ids.append(ctx.add_evidence("profit", {
            "source": "selection.calc_profit", "domain": "selection",
            "resource_ref": f"profit:{keyword}",
            "fetched_at": _now_iso(), "data_time": _now_iso(),
            "content_hash": content_hash_of(profit or {}),
            "is_demo": False,
            "quality_scope": "替代路线补齐后利润测算",
            "summary": f"单件利润 {profit.get('unit_profit') if profit else '—'}",
            "payload": profit or {}}))
    ctx.end_step("profit", "利润测算完成" if profit else "价/成本不足，跳过测算")
    ctx.begin_step("decision")
    go = bool(profit and profit.get("unit_profit", 0) > 0
              and profit.get("margin_rate", 0) >= 0.15)
    decision = {"keyword": keyword, "go": go,
                "verdict": "go" if go else "no_go",
                "basis": {"profit": profit, "threshold_margin_rate": 0.15,
                          "candidate_verdict": top.get("verdict"),
                          "cost_source": state["cost_source"],
                          "cost_pending_confirmation": state["cost_pending"],
                          "via_route_detour": True,
                          "routes_tried": outcome["routes_tried"]},
                "verified_part": {
                    "keyword": keyword,
                    "data_status": state["result"].get("data_status"),
                    "candidates": [{"name": c.get("name"),
                                    "verdict": c.get("verdict"),
                                    "score": c.get("score"),
                                    "provenance": c.get("provenance")}
                                   for c in clean_candidates[:10]],
                    "gap_diagnosis": gaps,
                    "repair_attempts": merged_attempts}}
    dec_art = ctx.create_artifact("decision", "selection_decision",
                                  decision, evidence_ids)
    ctx.end_step("decision", "go" if go else "no-go")
    artifacts = [dec_art]
    pending = None
    _instruction = str(run.get("instruction") or run.get("goal") or "")
    listing_intent = any(k in _instruction for k in
                         ("上架", "物料", "文案", "标题", "详情页", "主图"))
    if go or listing_intent:
        ctx.begin_step("listing_draft")
        listing = {"keyword": keyword, "status": "draft_not_listed",
                   "title_suggestion": f"{top.get('name') or keyword}",
                   "price_cny": price, "cost_cny": cost,
                   "selling_points": ["基于真实价格带与利润测算生成，规格参数待商家确认"],
                   "note": ("上架物料草稿：未自动上架，商家确认规格/图片后手动上架"
                            if go else
                            "上架物料草稿（内部评估）：go/no-go 结论为 no-go"
                            "（利润未达门槛），草稿仅供内部评估，未自动上架；"
                            "如仍决定上架请先复核成本与定价"),
                   "go": go}
        list_art = ctx.create_artifact("listing_draft", "listing_draft",
                                       listing, evidence_ids)
        artifacts.append(list_art)
        ctx.end_step("listing_draft", "物料草稿已生成（未上架）")
        pending = {"step_id": "deliver",
                   "artifact_id": list_art.get("id")
                   or list_art.get("artifact_id"),
                   "action": "deliver_listing_draft", "risk_level": "low",
                   "resource_ref": f"selection:{keyword}",
                   "resource_version": content_hash_of(listing)[:16],
                   "targets": []}
    quality = "verified" if profit else "partial"
    if profit and state["user_cost"] and state["user_price"]:
        quality = "partial"
    if state["cost_pending"]:
        quality = "partial"
    return {"result_quality": quality, "missing_items": [],
            "needs_input": None, "pending_approval": pending,
            "artifacts": artifacts, "gap_diagnosis": gaps,
            "repair_attempts": merged_attempts, "route_outcome": outcome,
            "skipped_steps": ([] if (go or listing_intent)
                              else ["listing_draft", "deliver"]),
            "skip_reason": "go/no-go 结论为 no-go，未生成上架物料",
            "stop_reason": None}




# ---------------------------------------------------------------- 模型驱动主循环
# model-driven-harness（2026-12-18）：Qoder SDK 可用时默认走模型逐歩
# 采样循环（工具由模型选、observation 回喂、反思为模型 commentary）；
# 计划由模型经 update_plan 维护为可见待办；终局仍经既有 Critic 与
# 充分性判定决定 verified/partial。SDK 不可用且 provider=qoder 时
# 回退既有规划路径并即时标注 execution_mode=plan_fallback。

class _ModelLoopFallback(Exception):
    """所选模型在产出任何证据前不可用：回退规划路径（诚实标注）。"""


# 测试注入点：fake SDK client 工厂 / fake 网关 client 工厂（生产为 None）
MODEL_LOOP_CLIENT_FACTORY = None
MODEL_GATEWAY_CLIENT_FACTORY = None

_FAST_MARKER = "[[NEEDS_TOOLS]]"

# 意图类别（对齐既有五大闭环 + 闲聊/能力/其他）
_INTENT_BUSINESS = ("selection", "support", "hotspot", "review", "listing")
_INTENT_ALL = _INTENT_BUSINESS + ("chat", "capability", "other")


class LoopEventSink:
    """统一采样事件 → 运行事件（跨 provider 同一结构）。

    phase 划分：flush_text(False)=commentary（message.delta +
    reasoning.delta 双通道，item 各自单 phase）；flush_text(True)=
    answer。tool_args→tool.progress（累积全文）；turn_end→
    plan.round 留痕；sample_end 做权威文本对齐。
    """

    def __init__(self, run_id, step_provider, selection):
        self.run_id = run_id
        self.step_provider = step_provider
        self.selection = selection or {}
        self.round = 0
        self.answer_text = ""
        self.final_text = ""
        self._chunks: list = []
        self._seq = 0
        self._round_commentary = ""
        self._pending_calls: list = []

    def _emit(self, etype, payload):
        _emit(self.run_id, etype, payload or {},
              step_id=self.step_provider(), agent_role="Supervisor")

    def _meta(self):
        return {"model": self.selection.get("model_label") or "",
                "stream_mode": self.selection.get("stream_mode") or ""}

    def turn_start(self, turn):
        self.round = int(turn or 0)
        self._round_commentary = ""
        self._pending_calls = []

    def status(self, status, detail=""):
        self._emit("message.status", {
            "status": status, "streaming": status == "streaming",
            "phase": "model_loop", "round": self.round,
            "note": detail or "模型采样中", **self._meta()})

    def text_delta(self, text):
        if text:
            self._chunks.append(str(text))

    def flush_text(self, as_answer, override=None):
        if override is not None:
            chunks = [override] if str(override).strip() else []
        else:
            chunks = self._chunks
        self._chunks = []
        text = "".join(chunks)
        if not text.strip():
            return
        self._seq += 1
        item_id = f"msg_{self.run_id}_{self.round}_{self._seq}"
        if as_answer:
            for i, ch in enumerate(chunks):
                if ch:
                    self._emit("message.delta", {
                        "item_id": item_id, "message_id": item_id,
                        "delta_text": ch, "text": ch, "delta_index": i,
                        "phase": "answer", "round": self.round})
            self.answer_text = (self.answer_text + text) \
                if override is None else text
        else:
            rid = f"reasoning_{self.run_id}_{self.round}_{self._seq}"
            for i, ch in enumerate(chunks):
                if ch:
                    self._emit("message.delta", {
                        "item_id": item_id, "message_id": item_id,
                        "delta_text": ch, "text": ch, "delta_index": i,
                        "phase": "commentary", "round": self.round})
                    self._emit("reasoning.delta", {
                        "item_id": rid, "round": self.round,
                        "delta_text": ch, "text_delta": ch,
                        "phase": "commentary"})
            self._emit("reasoning.completed", {
                "item_id": rid, "round": self.round, "text": text,
                "phase": "commentary"})
            self._round_commentary = (
                self._round_commentary + text).strip()

    def tool_args(self, call_id, name, args_text):
        self._emit("tool.progress", {
            "tool": name, "tool_call_id": call_id,
            "phase": "args_streaming",
            "partial_args_text": args_text or "",
            "decider_source": "model",
            "progress_label": "模型正在生成工具参数"})

    def tool_call(self, call_id, name, args):
        self._pending_calls.append({"id": call_id, "name": name,
                                    "arguments": args or {}})

    def turn_end(self, turn, tool_calls, commentary_override=None):
        if commentary_override is not None:
            self.flush_text(False, override=commentary_override)
        elif self._chunks:
            self.flush_text(False)
        calls = tool_calls or self._pending_calls
        if calls:
            self._emit("plan.round", {
                "round": int(turn or self.round),
                "rationale": self._round_commentary
                or "模型决定调用工具取证",
                "execution_mode": "model_loop", "finish": False,
                "tool_calls": [{"tool": c.get("name") or "",
                                "tool_call_id": c.get("id") or "",
                                "decider_source": "model"}
                               for c in calls],
                "decider_source": "model", **self._meta()})

    def sample_end(self, final_text, finish_reason="", usage=None):
        if self._chunks:
            self.flush_text(True)
        text = str(final_text or "")
        self.final_text = text or self.answer_text
        if text and text != self.answer_text:
            self._seq += 1
            item_id = f"msg_{self.run_id}_{self.round}_{self._seq}"
            self._emit("message.delta", {
                "item_id": item_id, "message_id": item_id,
                "delta_text": text, "text": text, "delta_index": 0,
                "phase": "answer", "round": self.round,
                "authoritative": True})
            self.answer_text = text


class _CollectingSink:
    """只收集文本的 sink（意图采样/快速通道缓冲用，不下发事件）。"""

    def __init__(self):
        self.chunks: list = []
        self.final_text = ""
        self.calls: list = []

    def turn_start(self, turn):
        pass

    def status(self, status, detail=""):
        pass

    def text_delta(self, text):
        if text:
            self.chunks.append(str(text))

    def flush_text(self, as_answer, override=None):
        pass

    def tool_args(self, call_id, name, args_text):
        pass

    def tool_call(self, call_id, name, args):
        self.calls.append({"id": call_id, "name": name,
                           "arguments": args or {}})

    def turn_end(self, turn, tool_calls, commentary_override=None):
        pass

    def sample_end(self, final_text, finish_reason="", usage=None):
        self.final_text = str(final_text or "") or "".join(self.chunks)

    @property
    def text(self):
        return self.final_text or "".join(self.chunks)


class _BufferingSink:
    """记录采样事件、确认后再回放（快速通道防标记文本上屏）。"""

    def __init__(self, inner):
        self.inner = inner
        self.events: list = []
        self.collect = _CollectingSink()

    def _rec(self, name, *args):
        self.events.append((name, args))
        getattr(self.collect, name)(*args)

    def turn_start(self, turn):
        self._rec("turn_start", turn)

    def status(self, status, detail=""):
        self._rec("status", status, detail)

    def text_delta(self, text):
        self._rec("text_delta", text)

    def flush_text(self, as_answer, override=None):
        self._rec("flush_text", as_answer, override)

    def tool_args(self, call_id, name, args_text):
        self._rec("tool_args", call_id, name, args_text)

    def tool_call(self, call_id, name, args):
        self._rec("tool_call", call_id, name, args)

    def turn_end(self, turn, tool_calls, commentary_override=None):
        self._rec("turn_end", turn, tool_calls, commentary_override)

    def sample_end(self, final_text, finish_reason="", usage=None):
        self._rec("sample_end", final_text, finish_reason, usage)

    def replay(self):
        for name, args in self.events:
            getattr(self.inner, name)(*args)


def _resolve_loop_selection(run: dict) -> dict:
    """主循环模型选择：统一路由层解析（角色 executor_decider）。

    CP_MODEL_LOOP=0 时显式停用（走既有规划路径，不标注 fallback）。
    """
    import os as _os
    if (_os.environ.get("CP_MODEL_LOOP", "").strip() == "0"):
        return {"runnable": False, "provider": "", "model": "",
                "model_label": "", "needs_config": False,
                "reason": "model_loop_disabled_by_env",
                "stream_mode": "", "tool_protocol": "", "transport": "",
                "disabled": True}
    try:
        from .agents.model_router import resolve_selection
        return resolve_selection("executor_decider")
    except Exception as e:
        return {"runnable": False, "provider": "", "model": "",
                "model_label": "", "needs_config": False,
                "reason": f"model_router_unavailable: {type(e).__name__}",
                "stream_mode": "", "tool_protocol": "", "transport": ""}


def _set_snapshot_execution_mode(run_id, mode, reason="", selection=None):
    """快照 execution_mode 即时同步（前端徽标与 run.started 同口径）。

    selection 给定时同步写入 model/stream_mode/tool_protocol。
    """
    try:
        store = _store()
        run = store.get_run(run_id) or {}
        snap = _as_dict(run.get("config_snapshot")
                        or run.get("config_snapshot_json"))
        snap["execution_mode"] = mode
        snap["execution_mode_reason"] = reason or ""
        if mode == "plan_fallback":
            snap["llm_fallback_reason"] = reason or ""
        if selection:
            snap["model"] = selection.get("model_label") or ""
            snap["provider"] = selection.get("provider") or ""
            snap["model_provider"] = selection.get("provider") or ""
            snap["model_name"] = selection.get("model") or ""
            snap["stream_mode"] = selection.get("stream_mode") or ""
            snap["tool_protocol"] = selection.get("tool_protocol") or ""
        from . import db as _db
        c = _db.conn()
        try:
            c.execute("UPDATE runs SET config_snapshot_json=? WHERE run_id=?",
                      (json.dumps(snap, ensure_ascii=False), run_id))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def _pin_run_versions(run_id):
    """运行启动钉住资产版本（自旧 graph 路径迁移至 supervisor 入口）。

    版本快照失败不阻断业务运行；已钉住的运行不重复钉（恢复重入）。
    """
    try:
        from . import db as _db
        # 单连接完成存在性检查 + seq 分配 + 写入（原 list_trace 全量
        # 拉取 + next_trace_seq + add_trace 三次开连接，负载下放大）
        c = _db.conn()
        try:
            row = c.execute(
                "SELECT 1 FROM trace_events WHERE run_id=?"
                " AND event_type='versions_pinned' LIMIT 1",
                (run_id,)).fetchone()
            if row:
                return
            from .services.versioning import current_versions_snapshot
            versions = current_versions_snapshot()
            seq_row = c.execute(
                "SELECT COALESCE(MAX(seq),0) FROM trace_events"
                " WHERE run_id=?", (run_id,)).fetchone()
            c.execute(
                "INSERT INTO trace_events(run_id,seq,event_type,agent,"
                "payload_json,created_at,executor,model,duration_ms,"
                "tokens_in,tokens_out,cost_usd,cost_note,node)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, (seq_row[0] or 0) + 1, "versions_pinned",
                 "Supervisor",
                 json.dumps({"versions": versions}, ensure_ascii=False),
                 _now_iso(), "rule", "rule-engine", None, 0, 0, 0.0,
                 "rule_zero", "versioning"))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


_FAST_GREETINGS = ("你好", "您好", "hi", "hello", "嗨", "早上好", "下午好",
                   "晚上好", "谢谢", "再见", "拜拜")
_FAST_CAPABILITY = ("能做什么", "会什么", "你是谁", "介绍一下你", "介绍下你",
                    "你的功能", "有什么功能", "能帮我什么", "可以做什么",
                    "怎么用", "使用方法", "帮助", "help")
_BUSINESS_KEYWORDS = ("选品", "价格", "售价", "成本", "利润", "订单", "库存",
                      "客服", "客户", "退款", "退货", "上架", "物料", "热点",
                      "品牌", "竞品", "分析", "查", "做不做", "值得做",
                      "巡检", "异常", "工单", "文案", "标题", "详情页",
                      "发货", "快递", "销量", "市场", "报告", "数据")


def _classify_fast_intent(instruction: str) -> bool:
    """闲聊/能力问答意图（轻量规则；模型以 [[NEEDS_TOOLS]] 二次确认）。

    保守口径：命中业务关键词一律不走快速通道；仅问候/能力询问且
    无业务词时直答。"""
    text = str(instruction or "").strip()
    if not text or len(text) > 120:
        return False
    low = text.lower()
    if any(k in text for k in _BUSINESS_KEYWORDS):
        return False
    if any(k in low for k in _FAST_CAPABILITY):
        return True
    stripped = low.strip(" 。！!？?，,、~")
    if stripped in _FAST_GREETINGS:
        return True
    if any(stripped.startswith(g) for g in _FAST_GREETINGS) \
            and len(stripped) <= 12:
        return True
    return False


_INTENT_DOMAIN_KEYWORDS = (
    ("selection", ("选品", "卖什么", "选款", "做不做", "值得做", "品类")),
    ("support", ("客服", "回复客户", "售后", "退款", "退货", "差评",
                 "工单", "客户", "怎么回", "回复", "投诉", "催件",
                 "快递", "物流", "没到", "单号")),
    ("hotspot", ("热点", "趋势", "爆款话题", "热搜", "日报")),
    ("listing", ("上架", "标题", "详情页", "物料", "文案", "主图")),
    ("review", ("复盘", "经营", "销量", "数据分析", "报告", "巡检", "异常")),
)


def _rule_intent(instruction: str) -> dict:
    """规则回退意图（模型不可用时）：source=rule 诚实标注。"""
    text = str(instruction or "")
    if _classify_fast_intent(text):
        low = text.lower()
        intent = "capability" if any(k in low for k in _FAST_CAPABILITY) \
            else "chat"
        return {"intent": intent, "confidence": 0.6,
                "rationale": "规则回退：问候/能力类问句且无业务关键词",
                "route": "fast_path", "source": "rule"}
    for intent, kws in _INTENT_DOMAIN_KEYWORDS:
        if any(k in text for k in kws):
            return {"intent": intent, "confidence": 0.5,
                    "rationale": f"规则回退：命中{intent}类业务关键词",
                    "route": "full_loop", "source": "rule"}
    return {"intent": "other", "confidence": 0.4,
            "rationale": "规则回退：未命中已知业务类别，按完整循环处理",
            "route": "full_loop", "source": "rule"}


_INTENT_ALIASES = {
    "selection": "selection", "选品": "selection", "选品决策": "selection",
    "support": "support", "客服": "support", "客服处理": "support",
    "售后": "support", "customer_support": "support",
    "hotspot": "hotspot", "热点": "hotspot", "热点日报": "hotspot",
    "review": "review", "复盘": "review", "经营复盘": "review",
    "listing": "listing", "上架": "listing", "上架物料": "listing",
    "chat": "chat", "闲聊": "chat", "问候": "chat",
    "capability": "capability", "能力": "capability",
    "other": "other", "其他": "other",
}
_INTENT_FIELD_ALIASES = ("intent", "category", "type", "label",
                         "类别", "分类", "意图")
_CONFIDENCE_FIELD_ALIASES = ("confidence", "score", "置信度", "概率")
_RATIONALE_FIELD_ALIASES = ("rationale", "reason", "理由", "说明",
                            "依据")
_ROUTE_FIELD_ALIASES = ("route", "routing", "路由")


def _intent_field(data, aliases):
    for k in aliases:
        if isinstance(data, dict) and data.get(k) not in (None, ""):
            return data.get(k)
    return None


def _normalize_intent_value(raw) -> str:
    v = str(raw or "").strip().strip("`\"'。：:，, ").lower()
    if v in _INTENT_ALIASES:
        return _INTENT_ALIASES[v]
    for alias, intent in _INTENT_ALIASES.items():
        if v.startswith(alias):
            return intent
    return "other"


def _parse_intent_json(text) -> dict:
    """模型意图输出解析+护栏：业务类强制 full_loop，置信度钳制。

    容忍模型 JSON 变体（2026-12-18 验收修复）：代码块包裹、字段
    别名（category/类别等）、中文类别值、confidence 百分数写法、
    JSON 前后夹带说明文字；JSON 整体不可解析时按字段正则兜底。
    """
    data = None
    if isinstance(text, dict):
        # LLMClient.chat_json 返回 {content, json, ...} 包装
        if isinstance(text.get("json"), dict):
            data = text["json"]
        elif isinstance(text.get("content"), str):
            text = text["content"]
        else:
            data = text
    if data is None:
        t = str(text or "").replace("```json", " ").replace("```", " ")
        try:
            start, end = t.index("{"), t.rindex("}") + 1
            data = json.loads(t[start:end])
        except Exception:
            data = None
        if not isinstance(data, dict):
            # 字段正则兜底：从散文中提取类别/置信度/理由
            import re as _re
            m = _re.search(
                r"(?:intent|category|类别|分类|意图)\s*[\"']?\s*[:：]"
                r"\s*[\"']?([A-Za-z_\u4e00-\u9fa5]+)", t)
            if not m:
                return None
            data = {"intent": m.group(1)}
            mc = _re.search(
                r"(?:confidence|置信度)\s*[\"']?\s*[:：]\s*"
                r"\"?([0-9]*\.?[0-9]+%?)", t)
            if mc:
                data["confidence"] = mc.group(1)
            mr = _re.search(
                r"(?:rationale|reason|理由)\s*[\"']?\s*[:：]\s*"
                r"[\"']([^\"']+)[\"']", t)
            if mr:
                data["rationale"] = mr.group(1)
    if not isinstance(data, dict):
        return None
    intent = _normalize_intent_value(
        _intent_field(data, _INTENT_FIELD_ALIASES))
    route = str(_intent_field(data, _ROUTE_FIELD_ALIASES) or "").strip()
    if route not in ("fast_path", "full_loop"):
        route = "fast_path" if intent in ("chat", "capability") \
            else "full_loop"
    if intent in _INTENT_BUSINESS or intent == "other":
        route = "full_loop"
    raw_conf = _intent_field(data, _CONFIDENCE_FIELD_ALIASES)
    try:
        if isinstance(raw_conf, str) and raw_conf.strip().endswith("%"):
            confidence = float(raw_conf.strip()[:-1]) / 100.0
        else:
            confidence = float(raw_conf)
            if confidence > 1.0:
                confidence = confidence / 100.0
    except Exception:
        confidence = 0.5
    confidence = max(0.0, min(1.0, confidence))
    return {"intent": intent, "confidence": round(confidence, 3),
            "rationale": str(_intent_field(
                data, _RATIONALE_FIELD_ALIASES) or "")[:200]
            or "模型意图识别",
            "route": route, "source": "model"}


_INTENT_SYSTEM = (
    "你是 CommercePilot 的意图识别器。判断用户问题类别并决定路由："
    "selection=选品决策（某品类值不值得做/卖什么），"
    "support=客服处理（客户咨询/投诉/催物流/退款售后/问怎么回复客户），"
    "hotspot=热点日报，"
    "review=经营复盘，listing=上架物料，chat=闲聊问候，"
    "capability=询问你能做什么/怎么用，other=其他。"
    "示例：「客户说快递三天没到怎么回」→ support；"
    "「猫砂现在值不值得做」→ selection；「你好，你能做什么」→ capability。"
    "route：chat/capability 且不涉及具体业务数据时 fast_path，"
    "其余 full_loop。禁止调用任何工具（包括 update_plan、工具发现"
    "与业务工具），不要先拆解问题，直接输出结论。"
    "只输出一个 JSON 对象："
    "{\"intent\":\"...\",\"confidence\":0.0到1.0,"
    "\"rationale\":\"一句话理由\",\"route\":\"fast_path|full_loop\"}，"
    "不要输出其他文字，不要用代码块包裹。")


def _identify_intent(run, store, ctx, selection, session=None) -> dict:
    """第一步·意图识别：模型轻量采样（purpose=intent 入账）。

    SDK 传输时在 run 借出会话首轮采样（与主循环同一连接，禁止
    独立冷连接）；采样期间静默由 _RunHeartbeat 覆盖。模型采样
    失败/解析失败时规则回退并标注 source=rule。产出
    intent.identified 事件（在任何 tool.started 之前）。
    """
    run_id = run.get("id") or run.get("run_id")
    goal = _instruction(run)
    intent = None
    if selection and selection.get("runnable"):
        try:
            if selection.get("transport") == "qoder_sdk":
                intent = _intent_via_sdk(run, store, ctx, goal,
                                         session=session)
            else:
                intent = _intent_via_gateway(run, store, selection, goal)
        except (_PauseRequested, _CancelRequested):
            raise
        except Exception:
            intent = None
    if intent is None:
        intent = _rule_intent(goal)
    payload = {**intent,
               "model": (selection or {}).get("model_label") or "",
               "stream_mode": (selection or {}).get("stream_mode") or "",
               "execution_mode": "fast_path"
               if intent["route"] == "fast_path" else "model_loop"}
    _emit(run_id, "intent.identified", payload, agent_role="Supervisor")
    return intent


def _settle_intent_usage(store, run_id, credits, selection):
    try:
        store.settle_budget(
            run_id, credits_actual=float(credits or 0.0),
            usage={"purpose": "intent", "source": "model_router_intent",
                   "provider": (selection or {}).get("provider") or "",
                   "model": (selection or {}).get("model") or ""})
    except Exception:
        pass


def _intent_via_sdk(run, store, ctx, goal, session=None):
    from .agents.mcp_tool_bridge import ModelToolBridge
    from .agents.qoder_sdk_runner import (
        ModelLoopControl, ModelLoopTimeout, run_model_session)
    run_id = run.get("id") or run.get("run_id")
    # 意图采样禁工具：业务工具全过滤 + 桥内工具不放行，模型只能
    # 直接输出 JSON（此前模型先调工具发现耗尽 max_turns=2 轮次，
    # 采样以预算中断收尾、解析为空而落规则回退）
    bridge = ModelToolBridge(ctx, step_provider=lambda: "model_loop",
                             tool_filter=set(),
                             allow_bridge_tools=False)
    sink = _CollectingSink()

    def on_credits(credits, _payload):
        _settle_intent_usage(store, run_id, credits,
                             {"provider": "qoder", "model": "sdk"})

    prompt = _INTENT_SYSTEM + f"\n\n【用户问题】\n{goal}"
    try:
        if session is not None:
            # 借出会话首轮：与主循环同一连接，不新建冷连接
            session.run_query(
                bridge=bridge, prompt=prompt, sink=sink,
                on_credits=on_credits, max_turns=6,
                idle_timeout_s=60.0, wall_deadline_s=90.0)
        else:
            run_model_session(
                bridge=bridge, prompt=prompt,
                sink=sink, on_credits=on_credits, max_turns=6,
                idle_timeout_s=60.0, wall_deadline_s=90.0,
                client_factory=MODEL_LOOP_CLIENT_FACTORY, run_id=run_id)
    except (ModelLoopControl, ModelLoopTimeout):
        # 中断/超时时已产出的部分文本仍尝试解析（不丢模型结论）
        parsed = _parse_intent_json(sink.text)
        if parsed is not None:
            return parsed
        raise
    return _parse_intent_json(sink.text)


def _intent_via_gateway(run, store, selection, goal):
    from .agents.model_router import GatewayAdapter
    run_id = run.get("id") or run.get("run_id")
    client = None
    if MODEL_GATEWAY_CLIENT_FACTORY is not None:
        client = MODEL_GATEWAY_CLIENT_FACTORY()
    adapter = GatewayAdapter(selection, client=client)
    client = adapter._get_client()
    out = client.chat_json(
        [{"role": "system", "content": _INTENT_SYSTEM},
         {"role": "user", "content": f"【用户问题】\n{goal}"}],
        run_id=run_id)
    usage = dict(getattr(client, "usage", {}) or {})
    _settle_intent_usage(store, run_id,
                         float(usage.get("cost_cny") or 0) * 100, selection)
    return _parse_intent_json(out)


def _claims_from_model_text(text: str, evidence_ids: list) -> list:
    """模型终局文本 → 结构化 claims（逐段解析 [ev_xxx] 引用）。

    段落无引用时以本轮全部证据为据（结论基于证据池整体）；Critic
    仍按独立来源/覆盖率/缺项分级，不放宽证据硬门。"""
    import re as _re
    valid = [e for e in (evidence_ids or []) if e]
    paragraphs = [p.strip() for p in _re.split(r"\n\s*\n", str(text or ""))
                  if p.strip()]
    if not paragraphs and str(text or "").strip():
        paragraphs = [str(text).strip()]
    claims = []
    for p in paragraphs:
        cited = [c for c in _re.findall(r"\[(ev[_-][A-Za-z0-9_-]+)\]", p)
                 if c in valid]
        claims.append({"text": p[:2000],
                       "evidence_ids": cited or list(valid)})
    return claims


def _model_plan(run: dict, selection: dict, *, fast=False,
                resume_plan=None) -> Plan:
    """模型驱动计划骨架：scope 标注 execution_mode 与模型选择口径。

    步骤由模型经 update_plan 拆解维护；初始步 model_loop 承载工具
    归属，快速通道单步 direct_answer。选品参数（keyword/cost/price）
    沿用规划路径同口径吸收，保证独立来源与充分性判定一致。"""
    if resume_plan is not None:
        return resume_plan
    ctx = _context(run)
    selection = selection or {}
    scope = {
        "execution_mode": "fast_path" if fast else "model_loop",
        "execution_mode_reason": (
            "意图快速通道：模型直答（无证据需求）" if fast else
            f"模型驱动循环（{selection.get('model_label') or '模型'}，"
            f"{selection.get('stream_mode') or 'staged'}）：意图识别→"
            "问题拆解→逐歩选工具取证→终局 Critic 把关"),
        "decider_source": "model",
        "model": selection.get("model_label") or "",
        "model_provider": selection.get("provider") or "",
        "stream_mode": selection.get("stream_mode") or "",
        "tool_protocol": selection.get("tool_protocol") or "",
        "selection_source": selection.get("source") or "",
        "domain": ctx.get("domain") or "general",
        "keyword": _extract_keyword(_instruction(run), ctx, run),
        "market": (ctx.get("selection") or {}).get("market") or "both",
    }
    sel = dict(ctx.get("selection") or {})
    params = _parse_supplemented_params(run)
    for k in ("cost_cny", "price_cny", "cost_cny_source",
              "price_cny_source"):
        if params.get(k) is not None:
            sel[k] = params[k]
    if params.get("keyword"):
        scope["keyword"] = params["keyword"]
    if sel:
        scope["selection"] = sel
    if fast:
        steps = [PlanStep(step_id="direct_answer", title="直接回答",
                          agent_role="Supervisor",
                          expected_output="正面回答用户问题",
                          side_effect=SideEffect.read)]
    else:
        # model_commit 步初始即在计划内：中途新增 commit 步会触发
        # set_plan 确认门把运行打回 planning；无写提案时收尾移除。
        steps = [PlanStep(step_id="model_loop", title="模型驱动执行",
                          agent_role="Supervisor",
                          expected_output="按拆解清单取证并给出带证据引用的结论",
                          side_effect=SideEffect.read),
                 PlanStep(step_id="model_commit", title="执行已批准写动作",
                          agent_role="Supervisor",
                          expected_output="批准后执行写动作并回读回执",
                          side_effect=SideEffect.commit,
                          approval_required=True)]
    return Plan(goal=_instruction(run),
                success_criteria=["正面回答用户问题",
                                  "结论带证据引用或明示缺口"],
                scope=scope, steps=steps)


def _loop_meta(selection, mode):
    selection = selection or {}
    return {"execution_mode": mode,
            "model": selection.get("model_label") or "",
            "provider": selection.get("provider") or "",
            "model_name": selection.get("model") or "",
            "stream_mode": selection.get("stream_mode") or "",
            "tool_protocol": selection.get("tool_protocol") or ""}


def _announce_run_started(run, selection):
    """run.started（planning 转移）：带 execution_mode/model/stream_mode。

    意图识别紧随其后（第一步），计划落定在其后（第二步拆解由模型
    经 update_plan 细化）。
    """
    run_id = run.get("id") or run.get("run_id")
    _transition(run_id, RunStatus.planning,
                event_payload=_loop_meta(selection, "model_loop"))
    _set_snapshot_execution_mode(run_id, "model_loop", "", selection)


def _set_plan_retry(store, run_id, plan, event_payload):
    """set_plan 乐观锁重试一次（审批派发与直调续跑并发时防冲突）。"""
    for attempt in range(2):
        fresh = store.get_run(run_id) or {}
        try:
            store.set_plan(run_id, plan.model_dump(mode="json"),
                           expected_version=int(
                               fresh.get("version") or 1),
                           event_payload=event_payload)
            return
        except Exception:
            if attempt == 1:
                raise


def _announce_plan_body(store, run, plan, mode, selection):
    """计划落定：set_plan/plan.updated/confirmed/running（与规划路径
    同一事件口径，payload 带模型与流式模式）。"""
    run_id = run.get("id") or run.get("run_id")
    meta = _loop_meta(selection, mode)
    _emit_plan_steps(run_id, plan)
    _set_plan_retry(store, run_id, plan, {
        "steps": [s.step_id for s in plan.steps],
        "step_titles": [s.title for s in plan.steps],
        "rationale": (plan.scope or {}).get(
            "execution_mode_reason", ""),
        "execution_mode_reason": (plan.scope or {}).get(
            "execution_mode_reason", ""),
        "assumptions": [], "success_criteria":
        list(plan.success_criteria or []), **meta})
    try:
        plan.plan_version = int((store.get_run(run_id) or {}).get(
            "plan_version") or plan.plan_version)
    except Exception:
        pass
    _emit_plan_updated(run_id, plan, {}, reason="模型计划已建立，等待模型拆解")
    _set_snapshot_execution_mode(
        run_id, mode, (plan.scope or {}).get("execution_mode_reason", ""),
        selection)
    _emit(run_id, "harness.execution_mode",
          {"execution_mode": mode,
           "reason": (plan.scope or {}).get("execution_mode_reason", ""),
           **meta})
    _emit(run_id, "plan.confirmed",
          {"plan_version": plan.plan_version, "auto": True,
           "rationale": (plan.scope or {}).get(
               "execution_mode_reason", ""),
           "execution_mode_reason": (plan.scope or {}).get(
               "execution_mode_reason", ""),
           "assumptions": [], "commit_steps": [], **meta})
    _transition(run_id, RunStatus.running,
                event_payload={"plan_version": plan.plan_version, **meta})


def _switch_model_plan(store, run, plan, mode, selection, reason):
    """快速通道/完整循环切换：计划版本递增 + 快照与事件同步。"""
    run_id = run.get("id") or run.get("run_id")
    _set_plan_retry(store, run_id, plan,
                    {"reason": reason, **_loop_meta(selection, mode)})
    try:
        plan.plan_version = int((store.get_run(run_id) or {}).get(
            "plan_version") or plan.plan_version)
    except Exception:
        pass
    _emit_plan_updated(run_id, plan, {}, reason=reason)
    _set_snapshot_execution_mode(run_id, mode, reason, selection)
    _emit(run_id, "harness.execution_mode",
          {"execution_mode": mode, "reason": reason,
           **_loop_meta(selection, mode)})


def _model_prompt(run, plan, *, fast=False, resume_summary=""):
    """模型用户提示：任务 + 商家上下文 + 约束 + 结论格式要求。"""
    ctx = _context(run)
    constraints = _constraints(run)
    scope = plan.scope or {}
    lines = []
    intent = scope.get("intent") or {}
    if intent.get("intent"):
        lines.append(f"【意图识别】类别={intent['intent']}，"
                     f"理由：{intent.get('rationale') or ''}")
    if fast:
        lines.append(
            "本次为快速通道：用户问的是问候/能力类问题。先用一句"
            "话说明你将如何回答，然后调用 update_plan 把计划写为"
            "一步「直接回答」（status=in_progress），随后直接、"
            "友好地正面回答（介绍你能帮商家做什么：选品决策、"
            "上架物料、客服处理、热点日报、经营复盘等，带一两个"
            "具体例子）；除 update_plan 外不要调用工具取证，不要"
            "套业务流程。"
            f"若你判断问题其实需要查业务数据，只输出 {_FAST_MARKER} "
            "并简述需要查什么。")
    else:
        lines.append(
            "请完成下面的商家任务，严格按三步推进：第一步先用一句话"
            "说明你对问题的拆解理由（拆成哪几个子问题、为什么这样"
            "拆），然后调用 update_plan 把子问题清单写入计划（初始"
            "全部 pending）；第二步逐歩执行：每步先一句话说明意图与"
            "判断依据再调工具取证，步状态随完成更新"
            "（in_progress/completed）；反思补查需要调整拆解时再调 "
            "update_plan。证据不足时换工具/换数据源/换查询补查，"
            "不要编造数字。生成类正文（客服草稿/上架文案/报告）用 "
            "save_draft 落库；写动作调用对应写工具生成审批提案"
            "（不会立即执行）。")
        if intent.get("intent") == "support":
            lines.append(
                "本次为客服处理：先查可用订单/物流/客服口径证据"
                "（无单号等关键信息时在结论中明示缺口，不编造物流"
                "状态），然后用 save_draft(kind=support_draft) 落库"
                "回复草稿，再调用发送/建单类写工具（如 "
                "support.create_ticket 或消息发送工具）生成审批提案；"
                "结论须引用草稿 artifact_id 与提案 id，并说明草稿"
                "未发送、待人工审批。")
        elif intent.get("intent") == "selection":
            lines.append(
                "本次为选品决策：至少从两个独立数据源取证（如热点/"
                "市场需求 + 货源报价/利润测算 + 店铺经营数据），"
                "每条关键判断引用对应证据 id；单一来源不足时继续"
                "换工具补查，穷尽后在结论中明示缺口。")
    lines.append(f"\n【用户任务】\n{_instruction(run)}")
    supplements = [t for t in _supplement_texts(run)[1:] if t.strip()]
    if supplements:
        lines.append("\n【用户补充信息】\n" + "\n".join(
            f"- {t[:300]}" for t in supplements[-5:]))
    sel = scope.get("selection") or {}
    facts = []
    if scope.get("keyword"):
        facts.append(f"品类关键词：{scope['keyword']}")
    if sel.get("cost_cny") is not None:
        facts.append(f"商家成本 cost_cny={sel['cost_cny']} 元（用户提供）")
    if sel.get("price_cny") is not None:
        facts.append(f"商家售价 price_cny={sel['price_cny']} 元（用户提供）")
    if ctx.get("shop_id"):
        facts.append(f"店铺：{ctx['shop_id']}")
    if facts:
        lines.append("\n【已知商家参数】\n" + "\n".join(facts))
    forbids = []
    if not constraints.get("allow_external_send"):
        forbids.append("不得对外发送消息（草稿落库即可，发送走审批提案）")
    if not constraints.get("allow_purchase"):
        forbids.append("不得下采购单")
    if not constraints.get("allow_listing"):
        forbids.append("不得自动上架（物料草稿交付商家确认）")
    if constraints.get("forbidden_actions"):
        forbids.append("禁止动作：" + "、".join(
            str(x) for x in constraints["forbidden_actions"]))
    if forbids:
        lines.append("\n【约束】\n" + "\n".join(f"- {f}" for f in forbids))
    expected = run.get("expected_artifacts") or _as_dict(
        run.get("payload")).get("expected_artifacts")
    if expected:
        lines.append("\n【期望产物】" + "、".join(str(x) for x in expected))
    if resume_summary:
        lines.append("\n【续跑上下文】\n" + resume_summary)
    if not fast:
        lines.append(
            "\n【结论格式】最终回答先直接给出结论与方向，再逐条给出"
            "依据（每条关键判断以 [ev_xxx] 引用证据 id），最后单列"
            "缺口与风险（无则写无）。若已生成待审批提案，在结论中"
            "明示待审批事项。")
    return "\n".join(lines)


def _resume_summary(ctx, plan) -> str:
    ev_ids = [e.get("id") for e in ctx.evidence_local if e.get("id")]
    done = ctx.completed_steps or []
    if not ev_ids and not done:
        return ""
    parts = [f"已完成步骤：{'、'.join(done) or '无'}",
             f"已入账证据 {len(ev_ids)} 条（{', '.join(ev_ids[:10])}）"]
    arts = [a.get("kind") for a in ctx.artifacts_local if a.get("kind")]
    if arts:
        parts.append(f"已生成产物：{'、'.join(arts)}")
    parts.append("请在此基础上继续，不要重复已完成的相同取证。")
    return "\n".join(parts)


def _borrow_run_session(selection, run_id):
    """SDK 传输时借出单 run 会话（意图首轮+主循环共用）；其余 None。"""
    if not selection or selection.get("transport") != "qoder_sdk":
        return None
    from .agents.qoder_sdk_runner import borrow_session
    return borrow_session(client_factory=MODEL_LOOP_CLIENT_FACTORY,
                          run_id=run_id)


def _run_model_path(run, store, checkpoint, selection, resume_plan=None):
    """模型驱动路径编排：run.started → 意图识别 → 拆解/快速通道 →
    完整循环 → 统一收尾。产出证据前模型不可用抛 _ModelLoopFallback。

    丝滑度（2026-12-18 验收修复）：run.started 后立即下发
    plan.phase 里程碑 + plan.preview 确定性草稿（首内容 ≤2s）；
    全程 _RunHeartbeat 静默看门狗（最大静默 ≤6s）；SDK 意图采样
    在借出会话首轮完成，与主循环同一连接。
    """
    import time as _time
    run_id = run.get("id") or run.get("run_id")
    plan = _model_plan(run, selection, resume_plan=resume_plan)
    ctx = _Ctx(run, plan, checkpoint)
    # 首内容快发：planning 转移后立即发 plan.phase/preview，
    # 快照同步等 DB 写后置（实测快照+摘要计算曾吞掉 2-4s）
    _transition(run_id, RunStatus.planning,
                event_payload=_loop_meta(selection, "model_loop"))
    # 入口心跳已覆盖钉版/解析慢段：复用同一心跳（直调本函数时
    # 登记新建），停止由 _execute_run_locked 收尾统一负责，
    # 收尾（Critic/审批建单）段同样在心跳覆盖内。
    heartbeat = _entry_heartbeat(run_id, selection)
    session = _borrow_run_session(selection, run_id)
    try:
        scope = plan.scope or {}
        if scope.get("intent"):
            intent = scope["intent"]
            _emit(run_id, "intent.identified",
                  {**intent, **_loop_meta(selection, scope.get(
                      "execution_mode") or "model_loop")},
                  agent_role="Supervisor")
            _set_snapshot_execution_mode(run_id, "model_loop", "",
                                         selection)
            heartbeat.set_stage("model_loop", "模型执行中")
            heartbeat.start()
        else:
            if not _first_content_emitted(run_id):
                _emit_first_content(run, run_id)
            _set_snapshot_execution_mode(run_id, "model_loop", "",
                                         selection)
            heartbeat.set_stage("intent", "正在识别意图")
            heartbeat.start()
            intent = _identify_intent(run, store, ctx, selection,
                                      session=session)
            plan.scope = {**scope, "intent": intent}
            scope = plan.scope
        if checkpoint.get("needs_input"):
            _emit(run_id, "input.received",
                  {"reason": "用户补充条件后模型循环续跑"})
        if intent.get("route") == "fast_path":
            heartbeat.set_stage("fast_path", "正在直接回答")
            fast_plan = _model_plan(run, selection, fast=True)
            fast_plan.scope = {**(fast_plan.scope or {}),
                               "intent": intent}
            _announce_plan_body(store, run, fast_plan, "fast_path",
                                selection)
            fctx = _Ctx(run, fast_plan, checkpoint)
            if _execute_fast_answer(run, store, fctx, fast_plan,
                                    selection, session=session):
                return
            # 模型判定需查业务数据：转完整循环（拆解后取证）
            _emit(run_id, "harness.route",
                  {"route": "full_loop", "reason": "模型判定需查业务数据",
                   **_loop_meta(selection, "model_loop")})
            _switch_model_plan(store, run, plan, "model_loop", selection,
                               "快速通道转完整循环")
            ctx = _Ctx(run, plan, checkpoint)
        else:
            _announce_plan_body(store, run, plan, "model_loop",
                                selection)
        heartbeat.set_stage("model_loop", "模型执行中")
        _plan_ml, _ctx_ml, _result_ml = _execute_model_loop(
            run, store, ctx, plan, selection, session=session)
        heartbeat.set_stage("conclude", "正在生成结论")
        _conclude_execution(run, _plan_ml, _ctx_ml, _result_ml)
    finally:
        if session is not None:
            session.close()


def _execute_model_loop(run, store, ctx, plan, selection, session=None):
    """模型驱动主循环执行：返回 (plan, ctx, result) 供统一收尾。

    模型在产出任何证据前不可用抛 _ModelLoopFallback（SDK 连接失败
    时先尝试同 provider 网关 staged 传输，再回退）；中途超时/预算
    耗尽以已有证据降级收尾（Critic 定级 partial），不伪造结论。"""
    from .agents.mcp_tool_bridge import ModelToolBridge
    from .agents.model_router import (ModelLoopBudget, ModelLoopControl,
                                      ModelLoopTimeout,
                                      ModelLoopUnavailable, make_adapter)
    from .agents.qoder_sdk_runner import BASE_SYSTEM_PROMPT
    run_id = run.get("id") or run.get("run_id")
    holder: dict = {}

    def step_provider():
        bridge = holder.get("bridge")
        if bridge is not None:
            for s in bridge.plan_state:
                if s.get("status") == "in_progress":
                    return s["step_id"]
        return ctx._current or "model_loop"

    def plan_sync(steps_state):
        bridge = holder.get("bridge")
        existing = {s.step_id: s for s in plan.steps}
        new_steps = []
        for st in steps_state:
            sid = st["step_id"]
            step = existing.get(sid)
            if step is None:
                step = PlanStep(
                    step_id=sid, title=st["title"],
                    agent_role="Supervisor",
                    expected_output=st["title"],
                    side_effect=SideEffect.read)
            else:
                step.title = st["title"]
            new_steps.append(step)
        commit_step = existing.get("model_commit")
        if commit_step is not None and commit_step not in new_steps:
            new_steps.append(commit_step)
        plan.steps = new_steps
        for st in steps_state:
            sid, status = st["step_id"], st["status"]
            try:
                if status == "in_progress" and \
                        sid not in ctx.completed_steps and \
                        ctx.step_statuses.get(sid) not in (
                            "in_progress", "running"):
                    ctx.begin_step(sid)
                    ctx.step_statuses[sid] = "in_progress"
                elif status == "completed" and \
                        sid not in ctx.completed_steps:
                    if ctx.step_statuses.get(sid) not in (
                            "in_progress", "running"):
                        ctx.begin_step(sid)
                    ctx.end_step(sid, st["title"])
                    ctx.step_statuses[sid] = "completed"
            except _BudgetExceeded:
                if bridge is not None:
                    bridge.budget_exhausted = True
            except (_PauseRequested, _CancelRequested):
                if bridge is not None:
                    bridge.control_request = "pause"
            except _ReplanRequested:
                pass
        try:
            fresh = store.get_run(run_id) or {}
            store.set_plan(run_id, plan.model_dump(mode="json"),
                           expected_version=int(
                               fresh.get("version") or 1),
                           event_payload={
                               "reason": "model_update_plan",
                               **_loop_meta(selection, "model_loop")})
            plan.plan_version = int((store.get_run(run_id) or {}).get(
                "plan_version") or plan.plan_version)
        except Exception:
            pass
        _emit_plan_updated(run_id, plan, ctx.step_statuses,
                           reason="模型更新计划")

    bridge = ModelToolBridge(ctx, step_provider=step_provider,
                             plan_sync=plan_sync)
    holder["bridge"] = bridge

    def check_control():
        try:
            ctx._check_control()
        except _CancelRequested:
            return "cancel"
        except _PauseRequested:
            return "pause"
        return None

    credits_box: dict = {}

    def on_usage(usage):
        usage = usage or {}
        credits = usage.get("credits")
        if credits is None:
            credits = float(usage.get("cost_cny") or 0) * 100
        credits_box["credits"] = float(credits or 0.0)
        try:
            store.settle_budget(
                run_id, credits_actual=float(credits or 0.0),
                usage={"source": "model_loop",
                       "provider": selection.get("provider") or "",
                       "model": selection.get("model") or "",
                       "stream_mode": selection.get("stream_mode") or "",
                       "transport": selection.get("transport") or ""})
        except Exception:
            pass

    budget = _budget(run)
    try:
        from .config import llm_call_timeout_s
        idle_s = float(llm_call_timeout_s())
    except Exception:
        idle_s = 180.0
    try:
        ctx.begin_step("model_loop")
        ctx.step_statuses["model_loop"] = "in_progress"
    except Exception:
        pass
    sink = LoopEventSink(run_id, step_provider, selection)
    prompt = _model_prompt(run, plan,
                           resume_summary=_resume_summary(ctx, plan))
    summary, degrade_reason = None, ""
    active_selection = selection
    try:
        summary = _adapter_run(active_selection, prompt, bridge, sink,
                               check_control, on_usage,
                               max(8, int(budget.max_steps) * 2), idle_s,
                               session=session)
    except ModelLoopUnavailable as e:
        # SDK 传输不可用：同 provider 网关 staged 传输再试一次
        gateway_sel = _gateway_variant(active_selection)
        if gateway_sel is None or ctx.evidence_local:
            raise _ModelLoopFallback(str(e))
        _emit(run_id, "harness.transport_fallback",
              {"from_transport": active_selection.get("transport"),
               "to_transport": "gateway",
               "stream_mode": gateway_sel.get("stream_mode"),
               "reason": str(e)[:200],
               **_loop_meta(gateway_sel, "model_loop")})
        active_selection = gateway_sel
        plan.scope = {**(plan.scope or {}),
                      "stream_mode": gateway_sel.get("stream_mode"),
                      "tool_protocol": gateway_sel.get("tool_protocol")}
        _set_snapshot_execution_mode(run_id, "model_loop",
                                     "SDK 传输不可用，网关传输接续",
                                     gateway_sel)
        sink = LoopEventSink(run_id, step_provider, gateway_sel)
        try:
            summary = _adapter_run(gateway_sel, prompt, bridge, sink,
                                   check_control, on_usage,
                                   max(8, int(budget.max_steps) * 2),
                                   idle_s)
        except ModelLoopUnavailable as e2:
            raise _ModelLoopFallback(str(e2))
        except ModelLoopControl as e2:
            summary, degrade_reason = _control_outcome(e2, ctx)
        except (ModelLoopTimeout, ModelLoopBudget) as e2:
            degrade_reason = str(e2)
    except ModelLoopControl as e:
        summary, degrade_reason = _control_outcome(e, ctx)
    except (ModelLoopTimeout, ModelLoopBudget) as e:
        degrade_reason = str(e)
    summary = summary or {}
    final_text = str(summary.get("final_text")
                     or sink.final_text or "").strip()
    # 收尾步状态：未完成步按模型计划收尾（有证据步 completed，无证据步 degraded）
    for s in list(plan.steps):
        if s.step_id == "model_commit":
            continue
        if s.step_id not in ctx.completed_steps:
            try:
                if ctx.step_statuses.get(s.step_id) not in (
                        "in_progress", "running"):
                    ctx.begin_step(s.step_id)
                if not ctx.step_evidence.get(s.step_id) and \
                        s.step_id != "model_loop":
                    ctx.mark_step_degraded(s.step_id, "本步未产出证据")
                ctx.end_step(s.step_id, "模型循环收尾")
            except (_PauseRequested, _CancelRequested, _BudgetExceeded):
                pass
            except Exception:
                pass
    evidence_ids = [e["id"] for e in ctx.evidence_local
                    if e.get("id") and not e.get("is_demo")]
    sources = _independent_sources(ctx, plan)
    missing_items = []
    if degrade_reason:
        missing_items.append({"item": "完整执行",
                              "hint": degrade_reason})
    if evidence_ids and len(sources) < 2:
        missing_items.append({
            "item": "独立证据来源",
            "hint": f"独立来源仅 {len(sources)} 个"
                    f"（{'、'.join(sources) or '无'}），低于硬门槛 2 个；"
                    "模型已多轮取证仍不足"})
    if not evidence_ids:
        missing_items.append({
            "item": "真实证据",
            "hint": "模型循环未产出可用证据；请按行动卡检查数据源"
                    "连接状态后重试"})
    max_credits = float(budget.max_credits or 0)
    if credits_box.get("credits", 0) > max_credits > 0:
        missing_items.append({
            "item": "预算",
            "hint": f"本轮 credits {credits_box['credits']:.2f} 超预算"
                    f" {max_credits:.2f}，结论降级呈现"})
    if not final_text:
        final_text = ("当前无法判断：模型未给出最终结论"
                      + (f"（{degrade_reason}）" if degrade_reason else "")
                      + "。已尝试路线与缺口见缺口清单。")
    claims = _claims_from_model_text(final_text, evidence_ids)
    artifacts = []
    art = ctx.create_artifact(
        "model_loop", "model_conclusion",
        {"conclusion_text": final_text, "claims": claims,
         "model": active_selection.get("model_label") or "",
         "stream_mode": active_selection.get("stream_mode") or "",
         "credits": credits_box.get("credits"),
         "tool_calls": bridge.tool_calls,
         "degrade_reason": degrade_reason},
        evidence_ids)
    artifacts.append(art)
    artifacts.extend(bridge.draft_artifacts)
    pending = None
    if not bridge.proposals:
        # 无写提案：移除预置 commit 步（计划与实际执行一致）
        if any(s.step_id == "model_commit" for s in plan.steps):
            plan.steps = [s for s in plan.steps
                          if s.step_id != "model_commit"]
            try:
                fresh = store.get_run(run_id) or {}
                store.set_plan(run_id, plan.model_dump(mode="json"),
                               expected_version=int(
                                   fresh.get("version") or 1),
                               event_payload={
                                   "reason": "model_no_write_proposal",
                                   **_loop_meta(active_selection,
                                                "model_loop")})
                plan.plan_version = int((store.get_run(run_id) or {}).get(
                    "plan_version") or plan.plan_version)
            except Exception:
                pass
            _emit_plan_updated(run_id, plan, ctx.step_statuses,
                               reason="无写提案，移除预置写动作步")
    if bridge.proposals:
        for s in plan.steps:
            if s.step_id == "model_commit":
                s.allowed_tools = sorted({p["tool"]
                                          for p in bridge.proposals})
        ctx.set_step_status("model_commit", "blocked",
                            reason="写动作等待人工审批")
        pending = {"step_id": "model_commit",
                   "artifact_id": bridge.proposals[0].get("artifact_id"),
                   "action": "generic_commit",
                   "risk_level": "medium",
                   "resource_ref": f"model_loop:{run_id}",
                   "resource_version": content_hash_of(
                       [p["proposal_id"] for p in bridge.proposals])[:16],
                   "targets": [{"tool": p["tool"], "args": p["args"],
                                "proposal_id": p["proposal_id"]}
                               for p in bridge.proposals]}
    result = {"result_quality": "verified" if not missing_items else "partial",
              "missing_items": missing_items,
              "needs_input": ([m["item"] + "：" + m["hint"]
                               for m in missing_items]
                              if missing_items else None),
              "pending_approval": pending,
              "artifacts": artifacts,
              "gap_diagnosis": [], "repair_attempts": [],
              "route_outcome": None, "action_required": None,
              "degraded_steps": list(ctx.degraded_steps),
              "stop_reason": None if not missing_items
              else "evidence_gap_downgraded",
              "model_summary": summary}
    return plan, ctx, result


def _control_outcome(exc, ctx):
    if exc.kind == "cancel":
        raise _CancelRequested()
    if exc.kind == "pause":
        ctx._save_checkpoint()
        raise _PauseRequested()
    return None, "预算/步数缰绳耗尽，基于已有证据收尾"


def _gateway_variant(selection):
    """同 provider 的网关传输变体（SDK 不可用时接续）；无则 None。"""
    if not selection or selection.get("transport") != "qoder_sdk":
        return None
    from .agents.qoder_sdk_runner import sdk_status
    if not sdk_status().get("pat_configured"):
        return None
    out = dict(selection)
    out.update({"transport": "gateway", "stream_mode": "staged",
                "tool_protocol": "prompt_json"})
    return out


def _adapter_run(selection, prompt, bridge, sink, check_control,
                 on_usage, max_turns, idle_s, session=None):
    from .agents.model_router import make_adapter
    from .agents.qoder_sdk_runner import BASE_SYSTEM_PROMPT
    if selection.get("transport") == "qoder_sdk":
        adapter = make_adapter(selection)
        return adapter.run(
            system_prompt=BASE_SYSTEM_PROMPT, prompt=prompt,
            bridge=bridge, sink=sink, control_check=check_control,
            on_usage=on_usage, max_turns=max_turns,
            idle_timeout_s=idle_s,
            client_factory=MODEL_LOOP_CLIENT_FACTORY, session=session)
    client = None
    if MODEL_GATEWAY_CLIENT_FACTORY is not None:
        client = MODEL_GATEWAY_CLIENT_FACTORY()
    adapter = make_adapter(selection, client=client)
    return adapter.run(
        system_prompt=BASE_SYSTEM_PROMPT, prompt=prompt,
        bridge=bridge, sink=sink, control_check=check_control,
        on_usage=on_usage, max_turns=max_turns, idle_timeout_s=idle_s)


def _execute_fast_answer(run, store, ctx, plan, selection,
                         session=None) -> bool:
    """意图快速通道：模型直答（仅桥内工具），verified 收尾。

    返回 True=已处理；模型判定需查业务数据（[[NEEDS_TOOLS]]）时
    返回 False（缓冲事件不回放，标记文本不上屏），由调用方转
    完整循环。"""
    from .agents.mcp_tool_bridge import ModelToolBridge
    from .agents.model_router import (ModelLoopBudget, ModelLoopControl,
                                      ModelLoopTimeout,
                                      ModelLoopUnavailable)
    run_id = run.get("id") or run.get("run_id")
    bridge = ModelToolBridge(ctx, step_provider=lambda: "direct_answer",
                             tool_filter=set())

    def check_control():
        try:
            ctx._check_control()
        except _CancelRequested:
            return "cancel"
        except _PauseRequested:
            return "pause"
        return None

    def on_usage(usage):
        usage = usage or {}
        credits = usage.get("credits")
        if credits is None:
            credits = float(usage.get("cost_cny") or 0) * 100
        try:
            store.settle_budget(
                run_id, credits_actual=float(credits or 0.0),
                usage={"source": "model_loop_fast_path",
                       "provider": selection.get("provider") or "",
                       "model": selection.get("model") or ""})
        except Exception:
            pass

    ctx.begin_step("direct_answer")
    ctx.step_statuses["direct_answer"] = "in_progress"
    inner = LoopEventSink(run_id, lambda: "direct_answer", selection)
    sink = _BufferingSink(inner)
    try:
        summary = _adapter_run(selection,
                               _model_prompt(run, plan, fast=True),
                               bridge, sink, check_control, on_usage,
                               4, 180.0, session=session)
    except ModelLoopControl as e:
        if e.kind == "cancel":
            raise _CancelRequested()
        if e.kind == "pause":
            ctx._save_checkpoint()
            raise _PauseRequested()
        return False
    except (ModelLoopUnavailable, ModelLoopTimeout, ModelLoopBudget):
        return False
    final_text = str(summary.get("final_text")
                     or sink.collect.text or "").strip()
    if not final_text or final_text.startswith(_FAST_MARKER):
        return False
    sink.replay()
    ctx.end_step("direct_answer", "已直接回答")
    ctx.step_statuses["direct_answer"] = "completed"
    ctx.create_artifact(
        "direct_answer", "capability_answer",
        {"conclusion_text": final_text, "claim_kind": "capability",
         "model": selection.get("model_label") or "",
         "stream_mode": selection.get("stream_mode") or "",
         "note": "能力说明类答复：无外部证据需求，不伪造证据引用"},
        [])
    claims = [{"text": p[:2000], "evidence_ids": [], "level": "high",
               "level_basis": ["能力说明类答复，无需外部证据"],
               "claim_kind": "capability"}
              for p in [x.strip() for x in final_text.split("\n\n")
                        if x.strip()][:6]] or [
        {"text": final_text[:2000], "evidence_ids": [], "level": "high",
         "level_basis": ["能力说明类答复，无需外部证据"],
         "claim_kind": "capability"}]
    confidence = {"level": "high",
                  "basis": ["能力说明类：结论为产品能力陈述，无证据需求"]}
    receipt = _build_receipt(claims, [], [], confidence, run_id=run_id)
    _RECEIPT_STASH[run_id] = receipt
    _emit(run_id, "critic.completed",
          {"passed": True, "downgraded": False, "hard_block": False,
           "constraint_block": False, "no_cited_claims": False,
           "risk_notes": [], "risks": [], "gaps": [],
           "confidence": confidence,
           "reasons": ["能力说明类答复：无证据需求，证据门禁不适用"],
           "citation_coverage": 1.0, "citation_coverage_assertive": 1.0,
           "challenge_count": 0, "revision_count": 0,
           "correction_count": 0, "corrections": [], "challenges": [],
           "independent_source_count": 0, "independent_sources": [],
           "evidence_ids": [], "missing": [],
           "result_quality": "verified",
           "claim_kind": "capability",
           **_loop_meta(selection, "fast_path")},
          agent_role="Critic")
    _emit_conclusion_sections(run_id, claims, [], [], "fast_path")
    _emit(run_id, "conclusion.emitted",
          {"status": "concluded", "verdict": "verified",
           "quality": "verified", "confidence": confidence,
           "evidence_ids": [],
           "claims": claims, "gaps": [], "risks": [],
           "receipt": receipt, "citation_coverage_assertive": 1.0,
           "independent_source_count": 0, "missing": [],
           "result_quality": "verified", "claim_kind": "capability",
           "stop_reason": None, **_loop_meta(selection, "fast_path")},
          agent_role="Critic")
    _complete(run_id, "verified",
              extra={**_loop_meta(selection, "fast_path"),
                     "claim_kind": "capability",
                     "completed_steps": ctx.completed_steps})
    return True


_RUN_EXEC_LOCKS: dict = {}
_RUN_EXEC_LOCKS_GUARD = threading.Lock()


def _run_exec_lock(run_id: str):
    with _RUN_EXEC_LOCKS_GUARD:
        return _RUN_EXEC_LOCKS.setdefault(run_id, threading.Lock())


def execute_run(run_id: str) -> None:
    """协调器入口：规划→执行→Critic→审批/完成（可重入恢复）。

    同一 run 同进程单飞：协调器 worker 与直调入口并发时串行化，
    后到者等前者收尾后按最新状态续跑/返回（跨进程仍由租约 fencing
    守卫）。令牌生命周期与运行绑定：运行进入终态（completed/
    failed/cancelled）后注销取消令牌——注册表中的已取消令牌不得
    泄漏给同 id 的后续运行（register_run 的「不重置已发取消」只
    服务于取消先于启动的竞态）。waiting_approval/paused 等非终态
    保留令牌，恢复时继续沿用。
    """
    with _run_exec_lock(run_id):
        _execute_run_locked(run_id)


def _execute_run_locked(run_id: str) -> None:
    try:
        _execute_run_impl(run_id)
    finally:
        _stop_entry_heartbeat(run_id)
        try:
            fresh = _store().get_run(run_id) or {}
            if _status(fresh) in (RunStatus.completed, RunStatus.cancelled,
                                  RunStatus.failed):
                _FIRST_CONTENT_EMITTED.discard(run_id)
                with _LAST_EVENT_LOCK:
                    _LAST_EVENT.pop(run_id, None)
                from . import agent_cancel
                agent_cancel.unregister_run(run_id)
        except Exception:
            pass


def _execute_run_impl(run_id: str) -> None:
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        return
    if _status(run) in (RunStatus.completed, RunStatus.cancelled,
                        RunStatus.failed):
        return
    checkpoint = _load_checkpoint(store, run_id)

    # 入口心跳全程覆盖：首内容/钉版/模型解析/规划/执行/收尾任一
    # 慢段静默达阈值即发 message.status（真实阶段+等待秒数），
    # 最大静默 ≤6s 基线不依赖各慢段自身耗时。阶段随编排更新。
    _hb = _entry_heartbeat(run_id)
    if _hb is not None:
        if checkpoint.get("pending_action"):
            _hb.set_stage("commit", "正在执行已批准动作")
        else:
            _hb.set_stage("intent", "正在识别意图")

    # 审批恢复：有待执行动作时按审批结论推进
    pending_action = checkpoint.get("pending_action")
    if pending_action and _run_dry_run(run):
        # dry-run 运行永不执行待批动作（防御：标志中途开启也不例外）
        store.save_checkpoint(run_id, "step_done", {
            "completed_steps": checkpoint.get("completed_steps") or [],
            "step_cache": checkpoint.get("step_cache") or {},
            "pending_action": None})
        _complete(run_id, ResultQuality.partial.value,
                  stop_reason="dry_run_preview_only",
                  extra={"dry_run": True})
        return
    if pending_action:
        decision = _approval_decision(store, run, checkpoint)
        if decision == "pending":
            return  # 仍在等待审批
        plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
        plan = Plan.model_validate(plan_data) if plan_data else _rule_plan(run)
        ctx = _Ctx(run, plan, checkpoint)
        if decision == "rejected":
            _emit(run_id, "critic.revision",
                  {"action": "approval_rejected",
                   "detail": "人工审批拒绝，待批动作不执行，结论停在草稿阶段",
                   "execution_mode": (plan.scope or {}).get(
                       "execution_mode", "rule")},
                  agent_role="Critic")
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="approval_rejected")
            return
        if decision == "expired":
            _emit(run_id, "critic.revision",
                  {"action": "approval_expired",
                   "detail": "审批已过期，待批动作不执行，结论停在草稿阶段",
                   "execution_mode": (plan.scope or {}).get(
                       "execution_mode", "rule")},
                  agent_role="Critic")
            _emit_steps_skipped(run_id, plan, ctx.completed_steps,
                                "审批过期按不执行收尾")
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="approval_expired")
            return
        _transition(run_id, RunStatus.running)
        try:
            out = _execute_pending_commit(run, plan, ctx, pending_action)
            checkpoint["pending_action"] = None
            store.save_checkpoint(run_id, "step_done", {
                "completed_steps": ctx.completed_steps,
                "step_cache": ctx.step_cache, "pending_action": None})
            _complete(run_id, out.get("result_quality") or "verified")
        except _PauseRequested:
            _transition(run_id, RunStatus.paused)
        except _CancelRequested:
            _transition(run_id, RunStatus.cancelled)
        except _BudgetExceeded:
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="budget_exceeded")
        return

    # 首内容快发（2026-12-18 验收修复）：新 run 在慢段（版本钉住
    # 约 1.5s + 模型解析约 1.3s）之前先发 plan.phase/preview，
    # 后续路径去重；快照/钉版/steer 等簿记随后补齐。
    _plan_data_early = _as_dict(run.get("plan") or run.get("plan_json"))
    if not _plan_data_early:
        _emit_first_content(run, run_id)
    _write_model_snapshot(store, run)
    _pin_run_versions(run_id)
    # Steer 规划边界：执行入口先应用待转向消息（重规划点吸收）
    try:
        if hasattr(store, "apply_pending_steers"):
            applied = store.apply_pending_steers(run_id, boundary="planning")
            if applied and not checkpoint.get("pending_action"):
                checkpoint["needs_input"] = checkpoint.get("needs_input") or \
                    "steer_applied"
    except Exception:
        pass

    # 模型驱动主循环（model-driven-harness）：统一模型路由解析所选
    # 模型（默认 Qoder SDK，可切换其他 provider）；三段顺序：意图
    # 识别 → 问题拆解（update_plan）→ 逐歩取证循环。所选模型产出
    # 证据前不可用时回退规划路径并即时标注 plan_fallback；模型计划
    # 恢复（暂停/补充后重入）沿模型循环续跑。
    _selection = _resolve_loop_selection(run)
    if _hb is not None:
        _hb.set_selection(_selection)
    _ml_reason = str(_selection.get("reason") or "")
    if _selection.get("runnable"):
        _ml_mode = "model_loop"
    elif _selection.get("provider"):
        _ml_mode = "plan_fallback"
        if not _ml_reason:
            _ml_reason = "所选模型未完成配置"
    else:
        _ml_mode = "plan"
    _force_replan = False
    _existing_plan = None
    if _plan_data_early:
        try:
            _existing_plan = Plan.model_validate(_plan_data_early)
        except Exception:
            _existing_plan = None
    _resume_model = bool(
        _existing_plan is not None
        and (_existing_plan.scope or {}).get("execution_mode")
        in ("model_loop", "fast_path")
        and _ml_mode == "model_loop")
    if _resume_model and not checkpoint.get("pending_action") and \
            "model_commit" in (checkpoint.get("completed_steps") or []):
        # 写动作已由审批引擎执行并落完成点：结论已在审批前发出，
        # 续跑直接收尾，不重跑模型循环（防重复提案/重复执行）
        _complete(run_id, run.get("result_quality") or "verified",
                  extra={**_loop_meta(_selection, "model_loop"),
                         "commit_executed": True})
        return
    if (_existing_plan is None and _ml_mode == "model_loop"
            and not checkpoint.get("needs_input")) or _resume_model:
        try:
            _run_model_path(
                run, store, checkpoint, _selection,
                resume_plan=_existing_plan if _resume_model else None)
            return
        except _PauseRequested:
            _transition(run_id, RunStatus.paused)
            return
        except _CancelRequested:
            _transition(run_id, RunStatus.cancelled,
                        event_payload={"note": "模型循环取消，迟到结果仅记录"})
            return
        except _BudgetExceeded:
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="budget_exceeded")
            return
        except _ModelLoopFallback as _fb:
            _ml_mode, _ml_reason = "plan_fallback", str(_fb)
            _force_replan = True
            run = store.get_run(run_id) or run
            checkpoint = _load_checkpoint(store, run_id)
    if _ml_mode == "plan_fallback":
        # 回退即时下发（不等终态）：事件 + 快照 execution_mode 同步
        _set_snapshot_execution_mode(run_id, "plan_fallback", _ml_reason,
                                     _selection)
        _emit(run_id, "harness.fallback",
              {"from": "model_loop", "to": "plan",
               "execution_mode_reason": _ml_reason,
               "note": "所选模型不可用，已回退既有规划路径执行",
               **_loop_meta(_selection, "plan_fallback")})

    # 规划阶段
    plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
    if plan_data and not _force_replan:
        try:
            plan = Plan.model_validate(plan_data)
        except Exception:
            plan = None
    else:
        plan = None
    if plan is None:
        _transition(run_id, RunStatus.planning,
                    event_payload=({"execution_mode": "plan_fallback",
                                    "execution_mode_reason": _ml_reason,
                                    "model": _selection.get(
                                        "model_label") or "",
                                    "stream_mode": _selection.get(
                                        "stream_mode") or ""}
                                   if _ml_mode == "plan_fallback"
                                   else None))
        # 第一步·意图识别（规划路径：模型不可用，规则回退标注）
        _rule_intent_out = _rule_intent(_instruction(run))
        _emit(run_id, "intent.identified",
              {**_rule_intent_out,
               "execution_mode": "plan_fallback"
               if _ml_mode == "plan_fallback" else "rule",
               "model": _selection.get("model_label") or "",
               "stream_mode": _selection.get("stream_mode") or ""},
              agent_role="Supervisor")
        if _hb is not None:
            _hb.set_stage("planning", "正在规划")
        try:
            plan = build_plan(run)
            plan.scope = {**(plan.scope or {}),
                          "intent": _rule_intent_out}
            if _ml_mode == "plan_fallback":
                plan.scope = {**(plan.scope or {}),
                              "execution_mode": "plan_fallback",
                              "execution_mode_reason": _ml_reason,
                              "llm_fallback_reason": _ml_reason,
                              "plan_fallback_from": "model_loop"}
        except _CancelRequested:
            _transition(run_id, RunStatus.cancelled,
                        event_payload={"note": "规划期收到取消，迟到结果不触发写动作"})
            return
        errors = validate_plan(plan, run, _user_task_tools(run),
                               _authorized_resources(run))
        # 线6 记忆召回：计划阶段注入商家长期记忆引用（上下文，非证据）
        try:
            from . import agent_memory as _mem
            _recall = _mem.attach_recall_to_run(run)
            if _recall.get("citations") or _recall.get("decision_citations"):
                plan.scope = {**(plan.scope or {}),
                              "memory_citations": _recall.get("citations") or [],
                              "memory_conflicts": _recall.get("conflicts") or [],
                              # M3 历史决策参考（非证据）注入段
                              "decision_citations": _recall.get(
                                  "decision_citations") or [],
                              "decision_segment": _recall.get(
                                  "decision_segment") or ""}
        except Exception:
            pass
        fresh_run = store.get_run(run_id) or run
        # plan.created 发出前逐条发 plan.step_added（正式计划增量
        # 上屏，plan.created 权威覆盖骨架预览）
        _emit_plan_steps(run_id, plan)
        store.set_plan(run_id, plan.model_dump(mode="json"),
                       expected_version=int(fresh_run.get("version") or 1),
                       event_payload={
                           "steps": [s.step_id for s in plan.steps],
                           "step_titles": [s.title for s in plan.steps],
                           "rationale": (plan.scope or {}).get(
                               "plan_rationale", ""),
                           "execution_mode": (plan.scope or {}).get(
                               "execution_mode", "rule"),
                           "execution_mode_reason": (plan.scope or {}).get(
                               "execution_mode_reason", ""),
                           "llm_fallback_reason": (plan.scope or {}).get(
                               "llm_fallback_reason"),
                           "assumptions": (plan.scope or {}).get(
                               "assumptions") or [],
                           "success_criteria": list(plan.success_criteria or []),
                           "memory_citations": (plan.scope or {}).get(
                               "memory_citations") or [],
                           "thinking": {
                               k: ((plan.scope or {}).get("thinking")
                                   or {}).get(k)
                               for k in ("coverage_ratio",
                                         "granularity_fit",
                                         "parallel_opportunities",
                                         "improvement_actions",
                                         "passed")},
                           "validation_errors": errors})
        try:
            plan.plan_version = int(
                (store.get_run(run_id) or {}).get("plan_version")
                or plan.plan_version)
        except Exception:
            pass
        _emit_plan_updated(run_id, plan, {},
                           reason="计划已生成，步骤待执行")
        _sync_model_snapshot_mode(run_id, plan)
        if errors and not plan.clarifications:
            _transition(run_id, RunStatus.failed,
                        stop_reason="plan_validation_failed",
                        event_payload={
                            "message": "计划未通过服务端校验，已停止执行",
                            "errors": errors})
            return
        if plan.clarifications:
            # 不中断：按推荐值自动填充立即推进（问题卡为可改入口）
            out = _raise_clarification(
                run_id, plan.clarifications,
                kind="llm_only" if _constraints(run).get("llm_only")
                else "plan",
                plan=plan, run=run)
            if out["action"] == "conclude_insufficient":
                payload = out["payload"]
                _conclude_insufficient_now(
                    run_id, plan,
                    missing=list(payload.get("clarifications") or []),
                    missing_items=payload.get("missing_items"),
                    completed_steps=[])
                return
            plan = out["plan"] or plan
            fresh_run = store.get_run(run_id) or run
            store.set_plan(run_id, plan.model_dump(mode="json"),
                           expected_version=int(fresh_run.get("version") or 1),
                           event_payload={
                               "reason": "clarification_auto_filled",
                               "human_summary": "因为计划信息不足，"
                                                "已按推荐值自动填充"
                                                "继续执行（问题卡可改）",
                               "rationale": "澄清已按推荐值自动填充继续："
                                            + str(out["payload"].get(
                                                "default_assumption") or ""),
                               "execution_mode": (plan.scope or {}).get(
                                   "execution_mode", "rule"),
                               "execution_mode_reason": (plan.scope or {}).get(
                                   "execution_mode_reason", ""),
                               "assumed": True,
                               "diff": {"added": [], "skipped": [],
                                        "rerun": []}})
            try:
                plan.plan_version = int(
                    (store.get_run(run_id) or {}).get("plan_version")
                    or plan.plan_version)
            except Exception:
                pass
            _emit_plan_updated(run_id, plan, {},
                               reason="澄清自动填充后计划已更新")
    # 补充信息恢复：checkpoint 标 needs_input 时先重规划吸收新上下文
    if checkpoint.get("needs_input"):
        _emit(run_id, "input.received", {"reason": "用户补充条件后恢复"})
        try:
            plan = replan(run_id, "input.received")
            run = store.get_run(run_id) or run
            checkpoint = _load_checkpoint(store, run_id)
            if plan.clarifications:
                return
        except Exception:
            pass
    # 只读/草稿计划自动确认（commit 步骤仍由审批门单独把关）
    _emit(run_id, "plan.confirmed",
          {"plan_version": plan.plan_version, "auto": True,
           "rationale": (plan.scope or {}).get("plan_rationale", ""),
           "execution_mode": (plan.scope or {}).get("execution_mode", "rule"),
           "execution_mode_reason": (plan.scope or {}).get(
               "execution_mode_reason", ""),
           "assumptions": (plan.scope or {}).get("assumptions") or [],
           "commit_steps": [s.step_id for s in plan.steps
                            if s.side_effect == SideEffect.commit]})
    _transition(run_id, RunStatus.running,
                event_payload={"plan_version": plan.plan_version})

    ctx = _Ctx(run, plan, checkpoint)
    # 审批引擎已执行写动作并落 commit 完成点（pending_action 已清、
    # 全部计划步骤已完成）时不重跑闭环：重跑会因步骤跳过口径误判
    # 证据不足，或为已执行动作重复建审批。直接以已执行回执收尾。
    _completed_ids = set(ctx.completed_steps or [])
    _plan_ids = {s.step_id for s in plan.steps}
    _commit_ids = {s.step_id for s in plan.steps
                   if s.side_effect == SideEffect.commit}
    if (_plan_ids and _plan_ids <= _completed_ids and _commit_ids
            and _commit_ids <= _completed_ids
            and not checkpoint.get("pending_action")):
        _sources = _independent_sources(ctx, plan)
        _quality = (ResultQuality.verified.value if len(_sources) >= 2
                    else ResultQuality.partial.value)
        _evidence_ids = [e.get("id") for e in ctx.evidence_local
                         if e.get("id")]
        _mode = (plan.scope or {}).get("execution_mode", "rule")
        _claims = ([{"text": "已批准动作已执行并落回执",
                     "evidence_ids": _evidence_ids[:10],
                     "level": ("high" if _quality == "verified"
                               else "medium"),
                     "level_basis": [
                         f"独立来源 {len(_sources)} 个",
                         "写动作已经人工批准并执行，回执已落账"],
                     "weight": 1}] if _evidence_ids else [{
                     "text": "当前无法判断：已执行回执无证据引用",
                     "evidence_ids": [], "level": "low",
                     "level_basis": ["无带引用断言"], "weight": 1}])
        _confidence = {"level": _claims[0]["level"],
                       "basis": _claims[0]["level_basis"]}
        _receipt = _build_receipt(_claims, [], [], _confidence,
                                  run_id=run_id)
        _RECEIPT_STASH[run_id] = _receipt
        _emit_conclusion_sections(run_id, _claims, [], [], _mode)
        _emit(run_id, "conclusion.emitted",
              {"status": "concluded", "verdict": _quality,
               "quality": _quality, "confidence": _confidence,
               "execution_mode": _mode,
               "evidence_ids": _evidence_ids,
               "claims": _claims, "gaps": [], "risks": [],
               "receipt": _receipt,
               "independent_source_count": len(_sources),
               "independent_sources": _sources,
               "missing": [], "result_quality": _quality,
               "approval_already_executed": True},
              agent_role="Critic")
        _complete(run_id, _quality,
                  extra={"approval_already_executed": True,
                         "completed_steps": ctx.completed_steps,
                         "independent_sources": _sources,
                         "evidence_ids": _evidence_ids})
        return
    if _hb is not None:
        _hb.set_stage("executing", "正在执行任务")
    try:
        loop_kind = (plan.scope or {}).get("loop")
        if loop_kind == "A":
            from .agent_loops import run_anomaly_inspection
            result = run_anomaly_inspection(run, plan, ctx)
        elif loop_kind == "B":
            from .agent_loops import run_selection_research
            result = run_selection_research(run, plan, ctx)
        else:
            result = _execute_generic(run, plan, ctx)
    except _ReplanRequested as _rp:
        # 思考层重规划：假设被新证据推翻 → 版本化重规划受影响步后
        # 重入执行（已完成未受影响步保留）；重规划失败则以修正后
        # 断言/假设继续原计划（事件明示，不静默）。上限 2 次防循环。
        ctx.thinking_replans = int(ctx.thinking_replans or 0) + 1
        ctx._save_checkpoint()
        try:
            replan(run_id, _rp.reason,
                   affected_step_ids=_rp.affected_step_ids)
        except Exception as _re:
            _emit(run_id, "critic.revision",
                  {"action": "thinking_replan_failed",
                   "detail": f"假设推翻后重规划未成功（{type(_re).__name__}），"
                             "以修正后断言与证据修正值继续原计划",
                   "affected_step_ids": _rp.affected_step_ids},
                  agent_role="Critic")
            ctx.thinking_replans = 2
            ctx._save_checkpoint()
        return _execute_run_impl(run_id)
    except _PauseRequested:
        _transition(run_id, RunStatus.paused,
                    event_payload={"completed_steps": ctx.completed_steps})
        return
    except _CancelRequested:
        _transition(run_id, RunStatus.cancelled,
                    event_payload={"completed_steps": ctx.completed_steps,
                                   "note": "迟到结果仅记录，不再调度新动作"})
        return
    except _BudgetExceeded:
        _complete(run_id, ResultQuality.partial.value,
                  stop_reason="budget_exceeded",
                  extra={"completed_steps": ctx.completed_steps})
        return
    except Exception as e:
        # 原始异常不进用户可见文案：message 人话收尾，detail 留诊断串
        _transition(run_id, RunStatus.failed,
                    stop_reason="execution_error",
                    event_payload={
                        "message": "执行中出现内部错误，已安全停止；"
                                   "已完成的取证与产物保留，可重试",
                        "error": f"{type(e).__name__}: {str(e)[:200]}",
                        "completed_steps": ctx.completed_steps})
        return

    # 替代路线绕行：选品闭环首轮修复仍证据不足时，接力尝试未试
    # 路线（换工具/换查询/换策略/换角色）；补齐则续跑结论，穷尽
    # 则并入路线尝试后按原证据不足路径收尾。暂停/取消/预算异常
    # 与主执行同口径处理。
    if loop_kind == "B" and result.get("needs_input"):
        try:
            result = _selection_route_detour(run, plan, ctx, result)
        except _PauseRequested:
            _transition(run_id, RunStatus.paused,
                        event_payload={"completed_steps": ctx.completed_steps})
            return
        except _CancelRequested:
            _transition(run_id, RunStatus.cancelled,
                        event_payload={"completed_steps": ctx.completed_steps,
                                       "note": "迟到结果仅记录，不再调度新动作"})
            return
        except _BudgetExceeded:
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="budget_exceeded",
                      extra={"completed_steps": ctx.completed_steps})
            return

    # 跨域组合补执行：闭环外额外步（思考层补步）在证据齐备后执行，
    # 草稿产物引用上游证据（证据链）；证据不足时不产草稿（不编造）。
    _extra_ids = (plan.scope or {}).get("extra_steps") or []
    if _extra_ids and loop_kind in ("A", "B") and \
            not result.get("needs_input"):
        try:
            _extra = _execute_extra_steps(run, plan, ctx, _extra_ids)
            result["artifacts"] = (result.get("artifacts") or []) + \
                _extra["artifacts"]
            if _extra.get("pending_approval") and \
                    not result.get("pending_approval"):
                result["pending_approval"] = _extra["pending_approval"]
            result["thinking_extra_steps"] = _extra["executed"]
        except _ReplanRequested as _rp:
            ctx.thinking_replans = int(ctx.thinking_replans or 0) + 1
            ctx._save_checkpoint()
            try:
                replan(run_id, _rp.reason,
                       affected_step_ids=_rp.affected_step_ids)
            except Exception:
                ctx.thinking_replans = 2
                ctx._save_checkpoint()
            return _execute_run_impl(run_id)
        except _PauseRequested:
            _transition(run_id, RunStatus.paused,
                        event_payload={"completed_steps":
                                       ctx.completed_steps})
            return
        except _CancelRequested:
            _transition(run_id, RunStatus.cancelled,
                        event_payload={"completed_steps":
                                       ctx.completed_steps,
                                       "note": "迟到结果仅记录，不再调度新动作"})
            return
        except _BudgetExceeded:
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="budget_exceeded",
                      extra={"completed_steps": ctx.completed_steps})
            return

    _conclude_execution(run, plan, ctx, result)


def _conclude_execution(run, plan, ctx, result) -> None:
    """执行收尾统一尾巴：Critic → 降级/跳过标记 → 证据缺口处置 →
    待审批建单/快速判定/会话授权 → 完成回执。规划路径与模型驱动
    路径共用同一收尾语义（终态 verified/partial 口径不变）。"""
    run_id = ctx.run_id
    store = _store()
    critic = _run_critic(run, plan, ctx, result)
    quality = critic["quality"]

    # 降级步补标记（执行线已标记的以 ctx 为准，未标记的在此补齐）
    for _sid in result.get("degraded_steps") or []:
        if _sid not in ctx.degraded_steps:
            ctx.mark_step_degraded(_sid, "证据缺项降级执行")
    # 未执行步骤明确标记 skipped（仅决策/约束禁止步；计划进度真实）
    for _sid in result.get("skipped_steps") or []:
        _step = next((s for s in plan.steps if s.step_id == _sid), None)
        _emit(run_id, "step.skipped",
              {"step_id": _sid,
               "reason": result.get("skip_reason") or "前序结论决定跳过"},
              step_id=_sid,
              agent_role=_step.agent_role if _step else "Supervisor")
        ctx.step_statuses[_sid] = "skipped"
    if result.get("skipped_steps"):
        _emit_plan_updated(run_id, plan, ctx.step_statuses,
                           reason=result.get("skip_reason")
                           or "前序结论决定跳过")

    if result.get("needs_input") and not (
            result.get("pending_approval")
            and critic.get("evidence_ids")):
        # 不中断：证据缺口按推荐立即以 partial 降级结论收尾（Critic
        # 已发分节结论+回执），问题卡保留为可改入口，补充后新一轮续跑。
        # 例外：已有待审批写动作且结论带引用证据时，缺口（如预算
        # 超限）不得吞掉审批建单——落到下方审批尾巴，审批卡即
        # 用户触点，缺口随结论明示（2026-12-18 验收修复）。
        out = _raise_clarification(
            run_id, result["needs_input"],
            missing_items=result.get("missing_items"),
            kind="evidence_gap", plan=plan, run=run,
            completed_steps=ctx.completed_steps,
            step_cache=ctx.step_cache)
        payload = out["payload"]
        missing_items = payload.get("missing_items") or []
        missing = [str(m.get("item") or m) + (f"：{m.get('hint')}"
                   if isinstance(m, dict) and m.get("hint") else "")
                   for m in missing_items] or list(
                       payload.get("clarifications") or [])
        if critic.get("evidence_ids"):
            # 已有带引用断言（部分产物成立）：降级结论+行动卡收尾，
            # 不再整单证据不足（2026-12-17「证据不足清零」）。
            # 行动卡仅用户侧缺项发出（与降级结论同屏）
            _user_side = any(
                g.get("user_side") for g in (critic.get("gaps") or [])
                if isinstance(g, dict))
            if result.get("action_required") and _user_side:
                _emit(run_id, "evidence.action_required", {
                    **result["action_required"],
                    "execution_mode": (plan.scope or {}).get(
                        "execution_mode", "rule")})
            _emit_steps_degraded(run_id, plan, ctx.completed_steps or [],
                                 "降级结论收尾，未全量执行",
                                 degraded_steps=ctx.degraded_steps)
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="evidence_gap_downgraded",
                      extra={"missing_items": missing_items,
                             "missing": missing,
                             "evidence_ids": critic.get("evidence_ids") or [],
                             "gap_diagnosis": result.get("gap_diagnosis"),
                             "repair_attempts": result.get("repair_attempts"),
                             "action_required": result.get("action_required"),
                             "completed_steps": ctx.completed_steps})
            return
        _conclude_insufficient_now(
            run_id, plan, missing=missing, missing_items=missing_items,
            completed_steps=ctx.completed_steps, emit_conclusion=False,
            gap_diagnosis=result.get("gap_diagnosis"),
            repair_attempts=result.get("repair_attempts"),
            action_required=result.get("action_required"))
        return

    pending = result.get("pending_approval")
    if pending and not critic["passed"]:
        # Critic 硬拦截（约束违反或无带引用断言）：待批动作不进入
        # 审批（无据结论不得驱动写动作）；结论以 partial 呈现，
        # 缺失项与风险明示后完成。
        _complete(run_id, ResultQuality.partial.value,
                  stop_reason="blocked_by_critic",
                  extra={"missing_items": critic.get("missing") or [],
                         "missing": critic.get("missing") or [],
                         "evidence_ids": critic.get("evidence_ids") or []})
        return
    if pending and pending.get("step_id") in set(ctx.completed_steps or []):
        # 该 commit 步骤已由审批引擎执行并落完成点：不再重复建审批
        # 或重复执行写动作，以已执行回执收尾。
        _complete(run_id, quality,
                  extra={"approval_already_executed": True,
                         "completed_steps": ctx.completed_steps,
                         "missing_items": result.get("missing_items") or []})
        return
    if pending and ctx.dry_run:
        # dry-run：commit 动作只产预览 artifact，不建审批、不执行
        ctx.create_artifact(pending["step_id"], "dry_run_preview",
                            {"dry_run": True, "executed": False,
                             "action": pending.get("action"),
                             "targets": pending.get("targets") or [],
                             "expected_effect": "关闭 dry-run 并批准后真实执行"},
                            [e["id"] for e in ctx.evidence_local])
        _emit(run_id, "action.receipt",
              {"dry_run": True, "receipts": [], "note": "dry-run 预览，未执行"})
        _complete(run_id, quality, stop_reason=result.get("stop_reason"),
                  extra={"dry_run": True,
                         "missing_items": result.get("missing_items") or []})
        return
    if pending:
        # 写动作先出预览再审批（Freefall dry-run 门深化）：decider
        # 风险分级 + dry-run 预览 artifact 先行，批准后才执行；
        # 审批分诊：明显危险快速拒绝、明显安全快速判定、中间地带人工。
        grade, preview = _pending_grade_and_preview(pending, run, ctx)
        triage = decider_approval_triage(pending, run, ctx, grade)
        pending = {**pending, "risk_grade": grade, "triage": triage,
                   "risk_level": {"low": "low", "med": "medium",
                                  "high": "high"}[grade["level"]]}
        preview_art = ctx.create_artifact(
            pending["step_id"], "dry_run_preview",
            {**preview, "triage": triage},
            [e["id"] for e in ctx.evidence_local if e.get("id")])
        pending["preview_artifact_id"] = (preview_art or {}).get("id") or \
            (preview_art or {}).get("artifact_id")
        if triage["verdict"] == "fast_deny":
            _emit(run_id, "critic.revision",
                  {"action": "decider_auto_denied",
                   "detail": "decider 分诊快速拒绝：" + "；".join(triage["reasons"]),
                   "risk_grade": grade, "triage": triage,
                   "execution_mode": (plan.scope or {}).get(
                       "execution_mode", "rule")},
                  agent_role="Decider")
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="decider_auto_denied",
                      extra={"missing_items": result.get("missing_items") or [],
                             "triage": triage, "risk_grade": grade})
            return
        approval = store.create_approval(
            run_id, pending["step_id"], pending.get("artifact_id"),
            {"action": pending["action"], "targets": pending.get("targets") or [],
             "risk_grade": grade, "triage": triage,
             "approval_strength": grade["approval_strength"],
             "preview_artifact_id": pending.get("preview_artifact_id"),
             "preview": preview},
            pending.get("risk_level", "medium"),
            pending.get("resource_ref", ""), pending.get("resource_version", ""))
        approval_id = (approval or {}).get("id") or (approval or {}).get("approval_id")
        store.save_checkpoint(run_id, "step_done", {
            "completed_steps": ctx.completed_steps,
            "step_cache": ctx.step_cache,
            "pending_action": pending, "approval_id": approval_id})
        if triage["verdict"] == "fast_allow":
            # 明显安全快速判定：审批记录已建（审计），标记批准后经
            # 与人工批准恢复相同的执行路径真实执行。
            try:
                upd = getattr(store, "update_approval", None)
                if callable(upd) and approval_id:
                    upd(approval_id, status="approved",
                        decided_by="decider_fast_path")
            except Exception:
                pass
            _emit(run_id, "approval.decided",
                  {"approval_id": approval_id, "decision": "approve",
                   "actor": "decider_fast_path", "triage": triage,
                   "risk_grade": grade},
                  step_id=pending["step_id"], agent_role="Decider")
            try:
                out = _execute_pending_commit(run, plan, ctx, pending)
                store.save_checkpoint(run_id, "step_done", {
                    "completed_steps": ctx.completed_steps,
                    "step_cache": ctx.step_cache, "pending_action": None})
                _complete(run_id, out.get("result_quality") or quality,
                          extra={"missing_items": result.get("missing_items") or [],
                                 "receipts": out.get("receipts") or [],
                                 "triage": triage, "risk_grade": grade})
            except _PauseRequested:
                _transition(run_id, RunStatus.paused)
            except _CancelRequested:
                _transition(run_id, RunStatus.cancelled)
            except _BudgetExceeded:
                _complete(run_id, ResultQuality.partial.value,
                          stop_reason="budget_exceeded")
            return
        # 两级安全会话授权：同线程 commit 工具授权覆盖全部待批工具时
        # 自动放行（仍建审批记录留审计，session_grant.used 落事件）
        grant_out = _try_session_grant_execute(run, pending, approval_id)
        if grant_out is not None:
            if grant_out.get("ok"):
                _complete(run_id, quality,
                          extra={"missing_items": result.get("missing_items") or [],
                                 "session_grant_tools":
                                     grant_out.get("tools") or [],
                                 "receipts": grant_out.get("receipts") or []})
            elif grant_out.get("execution_status") == "unknown":
                _complete(run_id, ResultQuality.partial.value,
                          stop_reason="execution_unknown",
                          extra={"session_grant_tools":
                                     grant_out.get("tools") or []})
            else:
                _complete(run_id, ResultQuality.partial.value,
                          stop_reason="session_grant_execution_failed",
                          extra={"session_grant_tools":
                                     grant_out.get("tools") or []})
            return
        ctx.set_step_status(pending["step_id"], "blocked",
                            reason="写动作等待人工审批")
        # approval.required 由 create_approval 已带完整 approval 对象发出；
        # 状态迁移事件同名但带 approval_id/超时口径，避免空载荷事件
        # 让前端误判（等待状态必须可见且有兜底）。
        try:
            from .config import approval_timeout_s as _ats
            _approval_timeout = float(_ats())
        except Exception:
            _approval_timeout = 1800.0
        _transition(run_id, RunStatus.waiting_approval,
                    event_type="approval.required",
                    event_payload={
                        "approval_id": approval_id,
                        "step_id": pending["step_id"],
                        "question": "写动作已生成预览，请确认是否批准执行",
                        "timeout_s": _approval_timeout,
                        "default_assumption": "超时未审批按不执行收尾"
                                              "（草稿保留，写动作未执行）",
                        "touchpoint": {"type": "approval",
                                       "required": True,
                                       "one_click": True,
                                       "label": "写动作审批",
                                       "approval_id": approval_id},
                        "risk_grade": grade})
        return

    # 案例沉淀（Critic 通过才写长期记忆）
    if critic["passed"] and quality in ("verified", "partial"):
        try:
            from .cases import save_case_from_run
            save_case_from_run(run_id, _instruction(run),
                               keyword=(plan.scope or {}).get("keyword", ""),
                               conclusion=f"loop={(plan.scope or {}).get('loop')} "
                                          f"quality={quality}",
                               verdict=quality)
        except Exception:
            pass
    _complete(run_id, quality, stop_reason=result.get("stop_reason"),
              extra={"missing_items": result.get("missing_items") or [],
                     "missing": critic.get("missing") or [],
                     "evidence_ids": critic.get("evidence_ids") or []})


def replan(run_id: str, reason: str, affected_step_ids=None) -> Plan:
    """版本化重规划：只重规划受影响步骤，emit plan.revised（含 diff）。"""
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        raise KeyError(f"run not found: {run_id}")
    # 重规划点即 Steer 边界：先应用待转向消息再吸收进新计划
    try:
        if hasattr(store, "apply_pending_steers"):
            store.apply_pending_steers(run_id, boundary="replan")
    except Exception:
        pass
    checkpoint = _load_checkpoint(store, run_id)
    completed = set(checkpoint.get("completed_steps") or [])
    old_data = _as_dict(run.get("plan") or run.get("plan_json"))
    old_plan = Plan.model_validate(old_data) if old_data else _rule_plan(run)
    fresh = build_plan(run)
    affected = set(affected_step_ids or
                   [s.step_id for s in old_plan.steps
                    if s.step_id not in completed])
    # 补充参数（成本/售价）变化时，研究结论口径已变：研究及下游步骤
    # 必须重跑（否则复用旧的证据不足缓存，补充永远无法推进，§7）。
    _old_sel = (old_plan.scope or {}).get("selection") or {}
    _new_sel = (fresh.scope or {}).get("selection") or {}
    if any(_old_sel.get(k) != _new_sel.get(k)
           for k in ("cost_cny", "price_cny")):
        affected |= {s.step_id for s in old_plan.steps
                     if s.step_id in ("research", "profit", "materials",
                                      "deliver")}
    fresh_by_id = {s.step_id: s for s in fresh.steps}
    new_steps, added, rerun = [], [], []
    for s in old_plan.steps:
        if s.step_id in completed and s.step_id not in affected:
            new_steps.append(s)  # 已完成且未受影响：保留（skipped）
        elif s.step_id in fresh_by_id:
            new_steps.append(fresh_by_id[s.step_id])
            rerun.append(s.step_id)
        else:
            new_steps.append(s)
            rerun.append(s.step_id)
    for s in fresh.steps:
        if s.step_id not in {x.step_id for x in new_steps}:
            new_steps.append(s)
            added.append(s.step_id)
    new_plan = Plan(goal=fresh.goal, success_criteria=fresh.success_criteria,
                    scope=fresh.scope, constraints=fresh.constraints,
                    unknowns=fresh.unknowns,
                    clarifications=fresh.clarifications,
                    plan_version=old_plan.plan_version + 1, steps=new_steps)
    errors = validate_plan(new_plan, run, _user_task_tools(run),
                           _authorized_resources(run))
    if errors:
        raise ValueError("重规划未通过校验：" + "；".join(errors[:3]))
    # 修订原因人话化：因为缺什么/什么被推翻，所以改什么
    _titles = {s.step_id: s.title for s in new_steps}
    _rerun_txt = "、".join(_titles.get(s, s) for s in rerun) or "无"
    _added_txt = "、".join(_titles.get(s, s) for s in added)
    if reason == "assumption_refuted":
        _human = (f"因为原假设被新证据推翻，所以「{_rerun_txt}」"
                  "步按修正后参数重跑")
    elif reason == "input.received":
        _human = (f"因为收到补充信息、研究口径已变，所以「{_rerun_txt}」"
                  "步重跑")
    elif any(_old_sel.get(k) != _new_sel.get(k)
             for k in ("cost_cny", "price_cny")):
        _human = (f"因为成本/售价补充参数变化，所以「{_rerun_txt}」"
                  "步按新参数重跑")
    else:
        _human = f"因为{reason}，所以「{_rerun_txt}」步重跑"
    if _added_txt:
        _human += f"，并新增「{_added_txt}」步"
    fresh_run = store.get_run(run_id) or run
    store.set_plan(run_id, new_plan.model_dump(mode="json"),
                   expected_version=int(fresh_run.get("version") or 1),
                   event_payload={"reason": reason,
                                  "human_summary": _human,
                                  "rationale": f"重规划（{reason}）：受影响步骤"
                                               f" {'、'.join(rerun) or '无'} 重跑，"
                                               "已完成且未受影响步骤保留",
                                  "execution_mode": (new_plan.scope or {}).get(
                                      "execution_mode", "rule"),
                                  "execution_mode_reason": (new_plan.scope or {}).get(
                                      "execution_mode_reason", ""),
                                  "assumptions": (new_plan.scope or {}).get(
                                      "assumptions") or [],
                                  "diff": {"added": added,
                                           "skipped": sorted(completed - affected),
                                           "rerun": rerun}})
    _sync_model_snapshot_mode(run_id, new_plan)
    # 受影响步骤从已完成集合移除（重跑），未受影响保留
    new_completed = [s for s in checkpoint.get("completed_steps") or []
                     if s not in affected]
    _cache = {k: v for k, v in (checkpoint.get("step_cache") or {}).items()
              if k not in affected}
    store.save_checkpoint(run_id, "step_done", {
        "completed_steps": new_completed,
        "step_cache": _cache,
        "pending_action": None,
        "pending_question": None,
        # 思考层状态跨重规划延续（断言/假设登记与重规划计数），
        # 已推翻假设不复活、修正值在新 ctx 中回写计划口径
        "thinking": checkpoint.get("thinking") or {}})
    try:
        new_plan.plan_version = int(
            (store.get_run(run_id) or {}).get("plan_version")
            or new_plan.plan_version)
    except Exception:
        pass
    _emit_plan_updated(run_id, new_plan, {},
                       completed_steps=new_completed,
                       reason=_human)
    if new_plan.clarifications:
        out = _raise_clarification(
            run_id, new_plan.clarifications,
            kind="llm_only" if _constraints(run).get("llm_only") else "plan",
            plan=new_plan, run=run, completed_steps=new_completed,
            step_cache=_cache)
        if out["action"] == "conclude_insufficient":
            payload = out["payload"]
            _conclude_insufficient_now(
                run_id, new_plan,
                missing=list(payload.get("clarifications") or []),
                missing_items=payload.get("missing_items"),
                completed_steps=new_completed)
        else:
            new_plan = out["plan"] or new_plan
            fresh_run = store.get_run(run_id) or run
            store.set_plan(run_id, new_plan.model_dump(mode="json"),
                           expected_version=int(fresh_run.get("version") or 1),
                           event_payload={
                               "reason": "clarification_auto_filled",
                               "human_summary": "因为计划信息不足，已按"
                                                "推荐值自动填充继续执行"
                                                "（问题卡可改）",
                               "rationale": "澄清已按推荐值自动填充继续："
                                            + str(out["payload"].get(
                                                "default_assumption") or ""),
                               "execution_mode": (new_plan.scope or {}).get(
                                   "execution_mode", "rule"),
                               "execution_mode_reason": (new_plan.scope or {}).get(
                                   "execution_mode_reason", ""),
                               "assumed": True,
                               "diff": {"added": [], "skipped": [],
                                        "rerun": []}})
            _emit_plan_updated(run_id, new_plan, {},
                               completed_steps=new_completed,
                               reason="澄清自动填充后计划已更新")
    return new_plan
