"""自主循环 Agent 引擎（deep2-loop）：LangGraph 管骨架，循环管推理。

架构（决策记录 docs/architecture-loop-decision.md）：
- LangGraph 只做编排骨架（流水线阶段流转/interrupt 审批/checkpointer，
  本模块不改流水线）；开放推理（深度分析/热点解读/客服对话）由本
  循环引擎承担：规划 → 工具取证 → 反思证据充分性 → 不足继续查 →
  产出结论。引擎以 run_loop_task（服务）与 loop_node（LangGraph
  节点签名）两种形式可被骨架调用。
- LoopEngine 取舍：自研循环调度现有工具注册表（tools_registry）与
  链条取证工具，不基于 OpenAI Agents SDK Runner 扩展。Runner 是
  黑盒循环（仅 max_turns），无法做逐轮证据增量反思、成本缰绳与
  trace 粒度控制；且现有 LLMExecutor 已实际绕开 SDK Runner、走
  LLMClient.chat_json 自研工具循环（OpenAISDKExecutor 仅为别名），
  本引擎把该已验证模式泛化为带反思与缰绳的正式循环。

四道缰绳（硬约束，触发即停并明示 stop_reason）：
1. 步数预算：max_steps 可配置，默认 12（一轮取证 = 一步）。
2. 成本上限：LLM 用量逐轮落成本台账（llm_usage 事件），累计达
   max_cost_cny（默认取 LLM 配置）即停，stop_reason=cost_cap。
3. 证据增量检查：证据指纹去重，连续两轮无新证据即停，
   stop_reason=no_new_evidence。
4. Critic 终审门禁：结论不过 Critic 不放行——深度分析复用链条
   run_critic+synthesize 硬门槛（只读调用 analysis_chain），
   热点/客服复用 critic.critique + 任务硬检查；不过门禁结论降为
   「证据不足」并逐项列明原因（status=blocked_by_critic）。

规划器：LLMPlanner（LLMClient 工具调用协议）/ RulePlanner（按
证据缺口优先级固定策略迭代取证）。无 key 时规则版循环，产出
标注 mode=rule，不假装 LLM 推理；LLM 规划失败降级规则规划并
明示 degraded。反思（证据充分性判定）由引擎确定性计算：规划器
提议工具，引擎以证据账本裁决是否继续/停止。

可观测：每轮（计划/工具调用/证据增量/反思/预算）写 trace_events
（observability），loop_runs 表持久化轮次与结论供轮询与回放。
"""
import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .. import db
from ..config import llm_config

DEFAULT_MAX_STEPS = 12
NO_EVIDENCE_PATIENCE = 2

TASK_KINDS = ("analysis", "hotspot", "support")
TASK_LABELS = {"analysis": "深度分析（自主循环）", "hotspot": "热点解读（自主循环）",
               "support": "客服对话（自主循环）", "custom": "自定义循环"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _jsonable(obj):
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


# ---------------------------------------------------------------- 配置与状态
@dataclass
class LoopConfig:
    max_steps: int = DEFAULT_MAX_STEPS
    max_cost_cny: float = None          # None → 取 llm_config().max_cost_cny
    no_evidence_patience: int = NO_EVIDENCE_PATIENCE
    mode: str = "auto"                  # auto | llm | rule
    max_wall_seconds: float = None      # None → env CP_LOOP_MAX_WALL_S（默认 600）

    def wall_cap_s(self) -> float:
        if self.max_wall_seconds is not None:
            return float(self.max_wall_seconds)
        try:
            return max(30.0, float(os.environ.get("CP_LOOP_MAX_WALL_S", "600")))
        except ValueError:
            return 600.0

    def cost_cap(self) -> float:
        return float(self.max_cost_cny) if self.max_cost_cny is not None \
            else float(llm_config().max_cost_cny)


def evidence_fingerprint(ev: dict) -> str:
    """证据指纹：同内容证据（重复样本）只计一次增量，防虚增。"""
    payload = {"kind": ev.get("kind"), "title": ev.get("title"),
               "source": ev.get("source"), "platform": ev.get("platform"),
               "url": ev.get("url"), "key_numbers": ev.get("key_numbers") or {}}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def make_evidence(seq, kind, title, source, platform="", url="", fetched_at=None,
                  is_demo=False, sample_count=None, key_numbers=None, tool="",
                  detail=None, independent=True, truth_tier=None, provenance=None):
    """构造与链条 gather 同构的证据条目（供 Critic/合成直接消费）。

    真实性等级与溯源经 evidence_truth 标注，与链条 _ev 同口径：
    网页抽取证据为 web_extracted，结论硬门在 synthesize 统一判定。
    """
    from ..sources import evidence_truth as _truth
    return _truth.annotate_evidence(
        {"id": f"ev-l{seq}", "kind": kind, "title": title, "source": source,
         "platform": platform, "url": url, "fetched_at": fetched_at or _now(),
         "is_demo": bool(is_demo), "sample_count": sample_count,
         "key_numbers": key_numbers or {}, "tool": tool,
         "sub_question_ids": [], "detail": detail or {},
         "independent": bool(independent)},
        truth_tier=truth_tier, provenance=provenance)


@dataclass
class ToolOutcome:
    ok: bool
    evidence: list = field(default_factory=list)
    ctx_updates: dict = field(default_factory=dict)
    summary: str = ""
    error: str = ""
    duration_ms: int = 0
    value: object = None
    # 结构化错误回喂（tools_robust.classify_error 口径）：推理层据此
    # 改参重试/换工具/换路线；失败时随工具结果一并回填模型上下文。
    error_kind: str = ""
    retryable: bool = False
    suggested_action: str = ""
    fallback_tools: tuple = ()

    def error_detail(self) -> dict:
        if self.ok and not self.error_kind:
            return {}
        return {"error_kind": self.error_kind or "tool_exception",
                "error": self.error, "retryable": bool(self.retryable),
                "suggested_action": self.suggested_action,
                "fallback_tools": list(self.fallback_tools)}


@dataclass
class LoopTool:
    name: str
    description: str
    kinds: tuple                 # 可补的证据种类（反思口径）
    fn: object                   # fn(state, **args) -> ToolOutcome
    params_schema: dict = field(default_factory=lambda: {"type": "object", "properties": {}})
    prerequisites: object = None  # fn(state) -> bool；None 表示无前置
    # decider 风险分级口径（Freefall 两级分工）：循环工具默认只读取证；
    # 未来 commit 类循环工具须显式声明，decider 高风险时拦截执行。
    side_effect: str = "read"    # read | draft | commit
    risk_level: str = "low"      # low | medium | high


class LoopState:
    def __init__(self, run_id, task_kind, question, payload):
        self.run_id = run_id
        self.task_kind = task_kind
        self.question = question
        self.payload = payload or {}
        self.evidence = []
        self.fingerprints = set()
        self.ctx = {}
        self.rounds = []
        self.steps = 0
        self.cost_cny = 0.0
        self.tool_calls_total = 0
        self.tools_run = {}          # name -> 执行次数
        self.tool_zero_counts = {}   # name -> 连续零增量次数（达耐心值后耗尽）
        self.tools_exhausted = set()  # 连续零增量达耐心值的工具
        self.ev_seq = 0
        self.llm_claims = []
        self.planner_note = ""
        self.degraded = False
        self.degrade_reason = ""
        self.mode = "rule"
        self.missing_evidence = []
        # 真实链路事件账本：无论是否接统一根 Run 都完整记录
        # （计划/工具/反思/补查/Critic/结论），供回放、指标与回归断言；
        # 接 root_run_id 时同步经 agent_events 落库（seq 保序）。
        self.chain_events = []
        self.chain_started_at = None   # monotonic 起点（首工具延迟口径）

    def next_ev_seq(self):
        self.ev_seq += 1
        return self.ev_seq

    def add_evidence(self, items):
        """写入证据并返回新指纹增量（重复证据不计增量、不重复入账）。"""
        delta = 0
        added_ids = []
        for ev in items or []:
            fp = evidence_fingerprint(ev)
            if fp in self.fingerprints:
                continue
            self.fingerprints.add(fp)
            self.evidence.append(ev)
            added_ids.append(ev["id"])
            delta += 1
        return delta, added_ids

    def independent_sources(self):
        return sorted({e["source"] for e in self.evidence
                       if e.get("independent") and not e.get("is_demo") and e.get("source")})


# ---------------------------------------------------------------- 反思
# 证据种类 → 反思口径种类（与链条 EVIDENCE_NEEDED_BY_KIND 对齐）
EV_KIND_TO_NEEDED = {
    "product": {"product", "demand"}, "price": {"price"},
    "selection": {"demand"}, "distribution": {"price"},
    "breakdown": {"brand", "review"}, "hotspot": {"hotspot"},
    "trend": {"trend"}, "brand": {"brand"}, "playbook": {"playbook"},
    "risk": {"risk", "support"}, "cost": {"profit"},
    "triage": {"triage"}, "draft": {"draft"}, "source": {"source"},
}


@dataclass
class Reflection:
    present_kinds: list
    missing_kinds: list
    sufficient: bool
    note: str
    gate_forecast: dict = field(default_factory=dict)

    def as_dict(self):
        return {"present_kinds": self.present_kinds,
                "missing_kinds": self.missing_kinds,
                "sufficient": self.sufficient, "note": self.note,
                "gate_forecast": self.gate_forecast}


def _present_kinds(state):
    present = set()
    for e in state.evidence:
        present |= EV_KIND_TO_NEEDED.get(e.get("kind"), {e.get("kind")})
    return present


def _tool_can_run(state, tool):
    if tool.name in state.tools_exhausted:
        return False
    if tool.prerequisites is not None:
        try:
            return bool(tool.prerequisites(state))
        except Exception:
            return False
    return True


def make_reflect_fn(needed_kinds, tools, extra_check=None):
    """通用反思：缺口 = 需补种类 - 已有种类；充分 = 无缺口或无工具可补。

    extra_check(state) -> (blockers:list, note:str)：任务级硬条件
    （如带价样本/独立来源），有 blockers 且仍有工具可改善时不充分。
    """
    def reflect(state):
        present = _present_kinds(state)
        missing = sorted(set(needed_kinds) - present)
        fillable = [t.name for t in tools
                    if _tool_can_run(state, t) and set(t.kinds) & set(missing)]
        blockers, extra_note = [], ""
        if extra_check is not None:
            blockers, extra_note = extra_check(state, tools)
        sufficient = not fillable and not blockers
        parts = []
        if missing:
            parts.append(f"缺证据种类：{'、'.join(missing)}"
                         + (f"（可补工具：{'、'.join(fillable)}）" if fillable else "（无工具可补）"))
        else:
            parts.append("证据种类齐备")
        if extra_note:
            parts.append(extra_note)
        forecast = {"independent_source_count": len(state.independent_sources()),
                    "independent_sources": state.independent_sources(),
                    "evidence_count": len(state.evidence),
                    "blockers": blockers}
        return Reflection(sorted(present), missing, sufficient,
                          "；".join(parts), forecast)
    return reflect


# ---------------------------------------------------------------- 规划器
@dataclass
class PlanAction:
    finish: bool
    tool_calls: list = field(default_factory=list)   # [(name, args)]
    rationale: str = ""
    claims: list = field(default_factory=list)
    conclusion_text: str = ""


class PlannerDegraded(Exception):
    """LLM 规划失败，引擎降级规则规划。"""


class RulePlanner:
    """规则版循环规划：按工具优先级补证据缺口（固定策略迭代取证）。

    诚实口径：这是确定性策略，不是 LLM 推理；产出标注 mode=rule。
    """
    mode = "rule"

    def __init__(self, tools, priority=None, escalation=None):
        self.tools = {t.name: t for t in tools}
        self.priority = priority or [t.name for t in tools]
        # escalation(state) -> tool_name|None：硬条件未达时的扩查工具
        self.escalation = escalation

    def cost_cny(self):
        return 0.0

    def plan(self, state, reflection):
        if reflection.sufficient:
            return PlanAction(finish=True, rationale="反思判定证据充分（规则策略）")
        missing = set(reflection.missing_kinds)
        # 优先未跑/有增量的工具；零增量过的工具排后（避免原地重复取证）
        ordered = sorted(self.priority,
                         key=lambda n: (1 if state.tool_zero_counts.get(n) else 0,
                                        self.priority.index(n)))
        for name in ordered:
            tool = self.tools.get(name)
            if tool is None or not _tool_can_run(state, tool):
                continue
            if set(tool.kinds) & missing:
                return PlanAction(
                    finish=False, tool_calls=[(name, {})],
                    rationale=f"补证据缺口 {'、'.join(sorted(set(tool.kinds) & missing))}（规则策略）")
        if self.escalation is not None:
            esc = self.escalation(state)
            if esc and esc in self.tools and _tool_can_run(state, self.tools[esc]):
                return PlanAction(finish=False, tool_calls=[(esc, {})],
                                  rationale="硬门槛预判未达，扩查取证（规则策略）")
        return PlanAction(finish=True, rationale="无可补缺口的工具，结束取证（规则策略）")


class LLMPlanner:
    """LLM 规划：经 LLMClient 工具调用协议逐轮决策。

    每轮把证据账本摘要（已有/缺失种类、样本与来源预判、预算余量）
    发给模型；模型以 tool_calls 要求取证，或以 JSON
    {finish:true, conclusion, claims} 结束。成本由引擎按
    client.usage 差值逐轮落台账；CostCapExceeded 上抛引擎停循环。
    """
    mode = "llm"

    def __init__(self, tools, task_kind, config, client=None):
        self.tools = {t.name: t for t in tools}
        self.task_kind = task_kind
        self.config = config
        if client is None:
            from .llm_client import LLMClient
            client = LLMClient(llm_config())
        self.client = client
        self.client.config.max_cost_cny = config.cost_cap()
        self._usage_snapshot = dict(self.client.usage)
        self._schemas = [{"type": "function", "function": {
            "name": t.name, "description": t.description,
            "parameters": t.params_schema}} for t in tools]
        self.messages = [
            {"role": "system", "content": self._system_prompt()},
        ]

    def _system_prompt(self):
        return (
            f"你是 CommercePilot 自主循环 Agent 的规划器，任务类型：{self.task_kind}。\n"
            "工作方式：逐轮调用工具取证；每轮你会收到证据账本摘要（已有证据种类、"
            "缺失种类、样本数、独立来源数、剩余步数与成本预算）。证据不足时继续"
            "调用能补缺口的工具；证据充分时输出结束 JSON。\n"
            "硬性规则：\n"
            "1. 数值只能来自工具返回，禁止编造；\n"
            "2. 结束 JSON：{\"finish\": true, \"conclusion\": \"一句话结论\", "
            "\"claims\": [{\"text\": \"断言\", \"evidence_ids\": [\"ev-l1\"]}], "
            "\"reflection\": \"为何证据充分\"}，断言必须引用证据 id；\n"
            "3. 不要重复调用已无新证据的工具。")

    def cost_cny(self):
        return float(self.client.usage.get("cost_cny") or 0.0)

    def pop_usage_delta(self):
        cur = dict(self.client.usage)
        prev = self._usage_snapshot
        self._usage_snapshot = cur
        delta = {"prompt_tokens": cur.get("prompt_tokens", 0) - prev.get("prompt_tokens", 0),
                 "completion_tokens": cur.get("completion_tokens", 0) - prev.get("completion_tokens", 0),
                 "cost_cny": round(cur.get("cost_cny", 0.0) - prev.get("cost_cny", 0.0), 6),
                 "cost_usd": round(cur.get("cost_usd", 0.0) - prev.get("cost_usd", 0.0), 6),
                 "latency_ms": cur.get("latency_ms", 0) - prev.get("latency_ms", 0),
                 "calls": cur.get("calls", 0) - prev.get("calls", 0),
                 "tool_calls": cur.get("tool_calls", 0) - prev.get("tool_calls", 0),
                 "model": cur.get("model"), "gateway": cur.get("gateway"),
                 "provider": cur.get("provider"), "fallback_used": cur.get("fallback_used"),
                 "bridge_transport": cur.get("bridge_transport"),
                 "qoder_credits": round(float(cur.get("qoder_credits") or 0)
                                        - float(prev.get("qoder_credits") or 0), 6),
                 "tool_protocol": cur.get("tool_protocol")}
        return delta

    def _state_summary(self, state, reflection):
        recent = [{"id": e["id"], "kind": e["kind"], "title": e["title"][:60],
                   "source": e["source"], "is_demo": e["is_demo"]}
                  for e in state.evidence[-12:]]
        return {"task": state.question, "round": state.steps + 1,
                "steps_left": self.config.max_steps - state.steps,
                "cost_cny_so_far": round(self.cost_cny(), 6),
                "cost_cap_cny": self.config.cost_cap(),
                "evidence_count": len(state.evidence),
                "present_kinds": reflection.present_kinds,
                "missing_kinds": reflection.missing_kinds,
                "reflection_note": reflection.note,
                "gate_forecast": reflection.gate_forecast,
                "tools_run": state.tools_run,
                "recent_evidence": recent}

    def plan(self, state, reflection):
        from .llm_client import CostCapExceeded, LLMError
        if not self.client.enabled:
            raise PlannerDegraded("未配置 LLM（规则模式）")
        # 上下文接线（agent-mapping-closure A）：组装文本（静态前缀+
        # 状态栏+净化压缩证据）真实进入模型请求；结构化账本经
        # render_bounded 结构感知压缩替代硬截断。
        from ..context import assemble_context, build_llm_messages, render_bounded
        summary = self._state_summary(state, reflection)
        assembled = assemble_context(
            state.question, state.evidence,
            state={"rounds": state.steps,
                   "present_kinds": reflection.present_kinds,
                   "missing_kinds": reflection.missing_kinds,
                   "steps_left": summary["steps_left"],
                   "cost_cny_so_far": summary["cost_cny_so_far"],
                   "cost_cap_cny": summary["cost_cap_cny"],
                   "tools_run": state.tools_run,
                   "reflection_note": reflection.note})
        ledger_text, _ledger_info = render_bounded(summary)
        round_msgs = build_llm_messages(
            assembled, system_suffix=self._system_prompt(),
            extra_user=("证据账本（结构化）：" + ledger_text
                        + "\n请调用工具补证，或输出结束 JSON。"))
        # 对话历史保留 system+工具往返；本轮 user 以组装产物为准
        self.messages = [round_msgs[0]] + [
            m for m in self.messages[1:] if m.get("role") in ("assistant", "tool")]
        self.messages.append(round_msgs[1])
        self.last_context = assembled
        try:
            out = self.client.chat_json(
                self.messages, tools=self._schemas,
                run_id=state.payload.get("root_run_id") or state.run_id)
        except CostCapExceeded:
            raise
        except LLMError as e:
            raise PlannerDegraded(str(e)) from e
        if out.get("tool_calls"):
            calls = []
            self.messages.append({"role": "assistant", "content": out.get("content") or "",
                                  "tool_calls": [
                                      {"id": tc["id"], "type": "function",
                                       "function": {"name": tc["name"],
                                                    "arguments": json.dumps(tc["arguments"], ensure_ascii=False)}}
                                      for tc in out["tool_calls"]]})
            for tc in out["tool_calls"]:
                if tc["name"] in self.tools:
                    calls.append((tc["name"], tc["arguments"] or {}))
            if not calls:
                raise PlannerDegraded("LLM 请求了未知工具")
            self._pending_tool_msgs = [tc["id"] for tc in out["tool_calls"]]
            return PlanAction(finish=False, tool_calls=calls,
                              rationale="LLM 规划取证")
        parsed = out.get("json") or {}
        claims = parsed.get("claims") or []
        return PlanAction(finish=True, rationale=parsed.get("reflection") or "LLM 判定证据充分",
                          claims=[c for c in claims if isinstance(c, dict)],
                          conclusion_text=parsed.get("conclusion") or "")

    def observe_tool_results(self, results):
        """把工具结果回填对话（OpenAI tool 消息协议）。"""
        ids = getattr(self, "_pending_tool_msgs", [])
        from ..context import render_bounded
        for i, r in enumerate(results):
            # 工具结果入口统一净化+结构感知压缩（替代硬截断）
            text, _info = render_bounded(r)
            self.messages.append({"role": "tool",
                                  "tool_call_id": ids[i] if i < len(ids) else f"call-{i}",
                                  "content": text})


# ---------------------------------------------------------------- 深度分析工具集
def _match_hotspots(keyword):
    from ..services.hotspots import list_hotspots
    items = list_hotspots("all", 1, 50)["items"]
    matched = [h for h in items if keyword in h["topic"]
               or any(k in h["topic"] for k in keyword.split() if k)]
    if not matched:
        from ..seed import KEYWORD_MAP
        cats = []
        for kw, cs in KEYWORD_MAP.items():
            if kw in keyword:
                cats.extend(cs)
        matched = [h for h in items if h["category"] in cats]
    return matched[:5]


def _recompute_product_ctx(state):
    products = state.ctx.get("products") or []
    priced = [p for p in products if p.get("price_cny")]
    state.ctx["priced_count"] = len(priced)
    state.ctx["product_count"] = len(products)
    state.ctx["platforms"] = sorted({p.get("platform") for p in products if p.get("platform")})
    state.ctx["distinct_shops"] = len({p.get("shop") for p in products if p.get("shop")})


def _product_evidence(state, products, tool):
    from ..sources import evidence_truth as _truth
    evs = []
    for p in products[:30]:
        ext = p.get("extraction") or {}
        evs.append(make_evidence(
            state.next_ev_seq(), "product", p.get("title", ""),
            p.get("source") or "real", platform=p.get("platform", ""),
            url=p.get("url", ""), fetched_at=p.get("fetched_at"),
            is_demo=bool(p.get("is_demo")), sample_count=1,
            key_numbers={"price_cny": p.get("price_cny"), "sales": p.get("sales"),
                         "shop": p.get("shop")},
            tool=tool, detail={"price_note": p.get("price_note")}, independent=True,
            truth_tier=_truth.tier_for_product(p),
            provenance={"source_url": ext.get("source_url") or p.get("url", ""),
                        "fetched_at": p.get("fetched_at"),
                        "content_hash": ext.get("content_hash") or p.get("content_hash", ""),
                        "extraction_method": ext.get("extraction_method", ""),
                        "extraction_confidence": ext.get("extraction_confidence")}))
    return evs


def _band_evidence(state, band, source, platforms, tool):
    return make_evidence(
        state.next_ev_seq(), "price", f"真实价格带（{state.ctx['keyword']}）",
        source or "real", platform=",".join(platforms), sample_count=band.get("count"),
        key_numbers={"median": band.get("median"), "p25": band.get("p25"),
                     "p75": band.get("p75"), "min": band.get("min"), "max": band.get("max")},
        tool=tool, detail={"price_band": band}, independent=False)


def _tool_selection(state, **_args):
    from ..services.selection import analyze as selection_analyze
    keyword, market, budget = state.ctx["keyword"], state.ctx["market"], state.ctx["budget_cny"]
    sel = selection_analyze(keyword, market, budget, use_real=True)
    products = sel.get("real_products") or []
    cands = sel.get("candidates") or []
    candidate = cands[0] if cands else None
    evs = []
    band = sel.get("price_band")
    platforms = sorted({p.get("platform") for p in products if p.get("platform")})
    if band:
        evs.append(_band_evidence(state, band,
                                  (candidate or {}).get("provenance", {}).get("source"),
                                  platforms, "selection.analyze"))
    if candidate:
        evs.append(make_evidence(
            state.next_ev_seq(), "selection", f"选品候选「{candidate.get('name')}」",
            (candidate.get("provenance") or {}).get("source") or "real",
            sample_count=candidate.get("sample_count"),
            key_numbers={"total_score": candidate.get("total_score"),
                         "verdict": candidate.get("verdict"),
                         "margin_rate": (candidate.get("profit") or {}).get("margin_rate"),
                         "unit_profit": (candidate.get("profit") or {}).get("unit_profit"),
                         "priced_count": candidate.get("priced_count")},
            tool="selection.analyze",
            detail={"candidate": {k: candidate.get(k) for k in
                    ("id", "name", "price_cny", "cost_cny", "scores", "total_score",
                     "verdict", "verdict_reason", "provenance", "missing_signals")}},
            independent=False))
    evs += _product_evidence(state, products, "selection.analyze")
    updates = {"sel": sel, "products": products, "candidate": candidate,
               "data_status": sel.get("data_status"), "real_error": sel.get("real_error"),
               "selection_missing": sel.get("missing_items") or []}
    missing = []
    priced = [p for p in products if p.get("price_cny")]
    if not products:
        missing.append({"tool": "selection.analyze",
                        "reason": f"真实商品样本为 0（data_status={sel.get('data_status')}，"
                                  f"{sel.get('real_error') or '真实源未返回'}）"})
    elif not priced:
        missing.append({"tool": "selection.analyze",
                        "reason": f"商品样本 {len(products)} 条但带价样本为 0，价格结论证据不足"})
    if missing:
        updates["_missing"] = missing
    return ToolOutcome(ok=True, evidence=evs, ctx_updates=updates,
                       summary=f"商品 {len(products)} 条（带价 {len(priced)}），"
                               f"候选判定 {(candidate or {}).get('verdict')}")


def _tool_selection_expand(state, limit=50, **_args):
    """扩查：带价样本不足时经回退链扩大搜索合并新样本（循环的再查通道）。"""
    import statistics
    from ..sources import domestic_price
    keyword = state.ctx["keyword"]
    res = domestic_price.search_with_fallback(keyword, platform=None, limit=int(limit or 50))
    items = res.get("items") or []
    existing = state.ctx.get("products") or []
    seen = {(p.get("url") or p.get("title")) for p in existing}
    new_items = [p for p in items if (p.get("url") or p.get("title")) not in seen]
    merged = existing + new_items
    evs = _product_evidence(state, new_items, "selection.expand")
    priced = [float(p["price_cny"]) for p in merged if p.get("price_cny")]
    updates = {"products": merged}
    if len(priced) >= 3:
        priced_sorted = sorted(priced)
        band = {"count": len(priced), "median": statistics.median(priced_sorted),
                "p25": priced_sorted[len(priced_sorted) // 4],
                "p75": priced_sorted[(3 * len(priced_sorted)) // 4],
                "min": priced_sorted[0], "max": priced_sorted[-1]}
        platforms = sorted({p.get("platform") for p in merged if p.get("platform")})
        evs.append(_band_evidence(state, band, "domestic_price", platforms, "selection.expand"))
        updates["expanded_band"] = band
    if res.get("data_status"):
        updates["data_status"] = res.get("data_status")
    return ToolOutcome(ok=True, evidence=evs, ctx_updates=updates,
                       summary=f"扩查新增商品 {len(new_items)} 条，合并带价 {len(priced)} 条")


def _tool_distribution(state, **_args):
    from ..services.selection_deep import price_distribution
    dist = price_distribution(state.ctx.get("products") or [])
    if not dist:
        return ToolOutcome(ok=True, summary="价格分布无结果")
    basis = dist.get("basis") or {}
    candidate = state.ctx.get("candidate")
    ev = make_evidence(
        state.next_ev_seq(), "distribution", "竞品价格分布与空白带",
        (candidate or {}).get("provenance", {}).get("source") or "real",
        sample_count=basis.get("priced_count"),
        key_numbers={"status": dist.get("status"), "priced_count": basis.get("priced_count"),
                     "blank_bands": len(dist.get("blank_bands") or []),
                     "sparse_bands": len(dist.get("sparse_bands") or [])},
        tool="selection_deep.price_distribution",
        detail={"summary_lines": dist.get("summary_lines", []),
                "insufficient_note": dist.get("insufficient_note"),
                "buckets": dist.get("buckets", [])[:10]}, independent=False)
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates={"distribution": dist},
                       summary=f"价格分布 status={dist.get('status')}")


def _tool_breakdown(state, **_args):
    from ..services import analysis as svc
    bd = svc.competitor_breakdown(state.ctx.get("products") or [], [])
    if not bd:
        return ToolOutcome(ok=True, summary="竞品拆解无结果")
    conc = bd.get("concentration") or {}
    candidate = state.ctx.get("candidate")
    ev = make_evidence(
        state.next_ev_seq(), "breakdown", "竞品拆解（集中度/卖点/VOC）",
        (candidate or {}).get("provenance", {}).get("source") or "real",
        sample_count=bd.get("sample_count"),
        key_numbers={"top3_share": conc.get("top3_share"),
                     "concentration_basis": conc.get("basis"),
                     "distinct_shops": bd.get("distinct_shops"),
                     "voc_status": (bd.get("voc") or {}).get("status")},
        tool="analysis.competitor_breakdown",
        detail={"selling_points": bd.get("selling_points", [])[:8],
                "histogram": bd.get("histogram", []), "voc": bd.get("voc")},
        independent=False)
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates={"breakdown": bd},
                       summary=f"竞品拆解样本 {bd.get('sample_count')}")


def _hotspot_evidence(state, hotspots, tool):
    evs = []
    for h in hotspots[:5]:
        srcs = {e.get("source") for e in (h.get("evidence") or []) if e.get("source")}
        evs.append(make_evidence(
            state.next_ev_seq(), "hotspot", h.get("topic", ""),
            ",".join(sorted(srcs)) or "热点池", platform=h.get("market", ""),
            url=(h["evidence"][0].get("url") if h.get("evidence") else ""),
            is_demo=bool(h.get("is_demo", True)), sample_count=h.get("source_count"),
            key_numbers={"velocity": h.get("velocity"), "heat": h.get("heat"),
                         "corroboration_score": h.get("corroboration_score"),
                         "watchlist_matched": bool((h.get("watchlist_match") or {}).get("matched"))},
            tool=tool, detail={"category": h.get("category"),
                               "baseline_missing": h.get("baseline_missing"),
                               "sources": sorted(srcs)},
            independent=not h.get("is_demo", True)))
    return evs


def _tool_hotspots(state, **_args):
    hotspots = _match_hotspots(state.ctx["keyword"])
    return ToolOutcome(ok=True, evidence=_hotspot_evidence(state, hotspots, "hotspots.list_hotspots"),
                       ctx_updates={"hotspots": hotspots},
                       summary=f"匹配热点 {len(hotspots)} 条")


def _tool_rank_hotspots(state, **_args):
    from ..services import watchlist as watchlist_svc
    items = state.ctx.get("hotspots") or _match_hotspots(state.ctx["keyword"])
    ranked = watchlist_svc.rank_hotspots(items, limit=5)
    ranked_items = (ranked or {}).get("items") or []
    updates = {"hotspots": ranked_items or items,
               "watchlist_configured": bool(ranked and ranked.get("watchlist_configured"))}
    return ToolOutcome(ok=True,
                       evidence=_hotspot_evidence(state, ranked_items, "watchlist.rank_hotspots"),
                       ctx_updates=updates,
                       summary=f"watchlist 排序 {len(ranked_items)} 条")


def _tool_brands(state, **_args):
    from ..services.brands import list_brands
    keyword = state.ctx["keyword"]
    items = list_brands("all")["items"]
    rel = [b for b in items if keyword in (b.get("category") or "")
           or any(k in (b.get("category") or "") for k in keyword.split() if k)
           or keyword in (b.get("name") or "")]
    brands = (rel or items)[:5]
    evs = []
    if brands:
        evs.append(make_evidence(
            state.next_ev_seq(), "brand", "品牌 SOV（类目相关品牌）", "brand_seed",
            sample_count=len(brands),
            key_numbers={"top_brand": brands[0].get("name"), "top_sov": brands[0].get("sov"),
                         "brand_count": len(brands)},
            tool="brands.list_brands",
            detail={"brands": [{"name": b.get("name"), "sov": b.get("sov"),
                                "volume": b.get("volume"), "sentiment": b.get("sentiment"),
                                "price_band": b.get("price_band")} for b in brands],
                    "caliber_note": "品牌 SOV 来自种子品牌库（演示口径），仅作结构参考，不计入独立来源门槛"},
            is_demo=True, independent=False))
    return ToolOutcome(ok=True, evidence=evs, ctx_updates={"brands": brands},
                       summary=f"品牌 {len(brands)} 个（种子口径）")


def _tool_knowledge(state, **_args):
    from ..services import knowledge
    from .analysis_chain import SCENE_BY_DECISION
    keyword, market = state.ctx["keyword"], state.ctx["market"]
    scene = SCENE_BY_DECISION.get(state.ctx.get("decision_type", "general"), "general")
    hits = knowledge.search(q=keyword, scene=scene, market=market, limit=5)
    if not hits:
        hits = knowledge.search(q=keyword, market=market, limit=5)
    if not hits:
        hits = knowledge.search(scene=scene, market=market, limit=3)
    evs = []
    for pb in (hits or [])[:5]:
        base = knowledge.playbook_to_evidence(pb)
        evs.append(make_evidence(
            state.next_ev_seq(), "playbook", base["title"], base["source"],
            platform="knowledge", url=base.get("url", ""),
            fetched_at=base.get("fetched_at"), is_demo=False, sample_count=1,
            key_numbers={"scene": pb.get("scene"), "steps": len(pb.get("steps") or [])},
            tool="knowledge.search",
            detail={"steps": (pb.get("steps") or [])[:3], "playbook_id": pb.get("id")},
            independent=True))
    updates = {"playbooks": hits or []}
    if not hits:
        updates["_missing"] = [{"tool": "knowledge.search", "reason": "知识库无相关 playbook 命中"}]
    return ToolOutcome(ok=True, evidence=evs, ctx_updates=updates,
                       summary=f"知识库命中 {len(hits or [])} 条")


def _tool_trend(state, **_args):
    from ..services import analysis as svc
    trend = svc.trend_lifecycle(state.ctx.get("hotspots") or [])
    evs = []
    if trend:
        evs.append(make_evidence(
            state.next_ev_seq(), "trend", "趋势生命周期推断", "trend_rule",
            key_numbers={"stage": trend.get("stage"), "stage_label": trend.get("stage_label")},
            tool="analysis.trend_lifecycle", detail={"trend": trend}, independent=False))
    return ToolOutcome(ok=True, evidence=evs, ctx_updates={"trend": trend},
                       summary=f"趋势阶段 {(trend or {}).get('stage')}")


def _tool_risk(state, **_args):
    from ..services import analysis as svc
    risk = svc.risk_analysis(state.ctx.get("products") or [],
                             state.ctx.get("breakdown") or {},
                             state.ctx["keyword"], state.ctx.get("playbooks"))
    evs = []
    if risk:
        candidate = state.ctx.get("candidate")
        evs.append(make_evidence(
            state.next_ev_seq(), "risk", "风险信号（价格战/季节性/退货）",
            (candidate or {}).get("provenance", {}).get("source") or "rule",
            sample_count=state.ctx.get("priced_count"),
            key_numbers={"price_war_level": (risk.get("price_war") or {}).get("level"),
                         "low_price_density": (risk.get("price_war") or {}).get("low_price_density"),
                         "return_rate_est": (risk.get("return_risk") or {}).get("estimated_rate"),
                         "seasonality": (risk.get("seasonality") or {}).get("label")},
            tool="analysis.risk_analysis", detail={"risk": risk}, independent=False))
    return ToolOutcome(ok=True, evidence=evs, ctx_updates={"risk": risk},
                       summary=f"价格战信号 {(risk or {}).get('price_war', {}).get('level')}")


def _tool_calc_profit(state, **_args):
    from ..services import merchant_config
    from ..services.selection import calc_profit
    keyword, budget = state.ctx["keyword"], state.ctx["budget_cny"]
    candidate = state.ctx.get("candidate")
    sel = state.ctx.get("sel") or {}
    breakdown = state.ctx.get("breakdown") or {}
    band = sel.get("price_band") or breakdown.get("price_band") or state.ctx.get("expanded_band")
    price = float(band["median"]) if band and band.get("median") else (
        float(candidate["price_cny"]) if candidate and candidate.get("price_cny") else None)
    res = merchant_config.resolve("", keyword, (candidate or {}).get("name", ""))
    cfg = res.get("config")
    cost = (cfg or {}).get("purchase_cost_cny")
    cost_basis = "merchant_config" if cost is not None else None
    if cost is None and candidate and candidate.get("cost_cny") is not None:
        cost = float(candidate["cost_cny"])
        cost_basis = (candidate.get("provenance") or {}).get("cost_basis") or "candidate"
    out = {"price_cny": price, "cost_cny": cost, "cost_basis": cost_basis,
           "matched_by": res.get("matched_by"),
           "missing_fields": list(res.get("missing_fields") or []),
           "config_id": (cfg or {}).get("id"), "profit": None, "assumptions_missing": []}
    if price is None:
        out["assumptions_missing"].append("售价（无真实价格带中位）")
    elif cost is None:
        out["assumptions_missing"].append("拿货价")
    else:
        shipping = merchant_config.shipping_for(cfg, price)
        rates, rate_missing = {}, []
        for f in merchant_config.RATE_FIELDS:
            v = (cfg or {}).get(f)
            if v is None:
                rates[f] = 0.0
                rate_missing.append(merchant_config.FIELD_LABELS[f])
            else:
                rates[f] = float(v)
        if shipping is None:
            shipping = round(price * 0.06, 2)
            rate_missing.append("运费（按售价6%估算）")
        profit = calc_profit(price, float(cost), shipping, rates["platform_fee_rate"],
                             rates["ad_rate"], rates["return_rate"],
                             rates["return_loss_rate"], budget)
        out["profit"] = {"unit_profit": profit["unit_profit"],
                         "margin_rate": profit["margin_rate"],
                         "breakeven_units": profit["breakeven_units"]}
        out["shipping_cny"] = shipping
        out["rates"] = rates
        out["assumptions_missing"] = rate_missing
    ev = make_evidence(
        state.next_ev_seq(), "cost", "成本测算（商家配置+利润模型）", "merchant_config",
        sample_count=state.ctx.get("priced_count"),
        key_numbers={"price_cny": out.get("price_cny"), "cost_cny": out.get("cost_cny"),
                     "unit_profit": (out.get("profit") or {}).get("unit_profit"),
                     "margin_rate": (out.get("profit") or {}).get("margin_rate"),
                     "cost_basis": out.get("cost_basis")},
        tool="merchant_config.calc_profit",
        detail={"cost_calc": out,
                "caliber_note": "费率缺失项按 0 计算并逐项列入 assumptions_missing，不冒充真实费率"},
        independent=False)
    updates = {"cost_calc": out}
    if out["assumptions_missing"]:
        updates["_missing"] = [{"tool": "merchant_config.calc_profit",
                                "reason": "成本测算假设缺失：" + "、".join(out["assumptions_missing"])}]
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates=updates,
                       summary=f"单件利润 {(out.get('profit') or {}).get('unit_profit')}")


def _has_products(state):
    return bool(state.ctx.get("products"))


def _selection_ran(state):
    return "selection.analyze" in state.tools_run


def _hotspots_ran(state):
    return "hotspots.list_hotspots" in state.tools_run


def build_analysis_tools():
    obj = {"type": "object", "properties": {}}
    return [
        LoopTool("selection.analyze", "选品数据（真实商品搜索+候选评分）",
                 ("product", "price", "demand"), _tool_selection, obj),
        LoopTool("selection.expand", "扩查商品样本（回退链扩大搜索，带价样本不足时用）",
                 ("product", "price"), _tool_selection_expand,
                 {"type": "object", "properties": {"limit": {"type": "integer", "description": "搜索条数，默认 50"}}},
                 prerequisites=_selection_ran),
        LoopTool("selection_deep.price_distribution", "价格分布与空白带",
                 ("price",), _tool_distribution, obj, prerequisites=_has_products),
        LoopTool("analysis.competitor_breakdown", "竞品拆解（价格带/集中度/卖点/VOC）",
                 ("brand", "review"), _tool_breakdown, obj, prerequisites=_has_products),
        LoopTool("hotspots.list_hotspots", "热点池匹配",
                 ("hotspot",), _tool_hotspots, obj),
        LoopTool("watchlist.rank_hotspots", "商家 watchlist 热点排序",
                 ("hotspot",), _tool_rank_hotspots, obj, prerequisites=_hotspots_ran),
        LoopTool("brands.list_brands", "品牌 SOV/情绪（种子口径明示）",
                 ("brand",), _tool_brands, obj),
        LoopTool("knowledge.search", "知识库 playbook 检索",
                 ("playbook",), _tool_knowledge, obj),
        LoopTool("analysis.trend_lifecycle", "趋势生命周期推断",
                 ("trend",), _tool_trend, obj, prerequisites=_hotspots_ran),
        LoopTool("analysis.risk_analysis", "风险分析（价格战/季节性/退货）",
                 ("risk", "support"), _tool_risk, obj, prerequisites=_has_products),
        LoopTool("merchant_config.calc_profit", "商家成本配置+利润测算",
                 ("profit",), _tool_calc_profit, obj, prerequisites=_selection_ran),
    ]


ANALYSIS_PRIORITY = ["selection.analyze", "hotspots.list_hotspots", "knowledge.search",
                     "selection_deep.price_distribution", "analysis.competitor_breakdown",
                     "brands.list_brands", "analysis.trend_lifecycle",
                     "analysis.risk_analysis", "merchant_config.calc_profit",
                     "watchlist.rank_hotspots"]


def _analysis_extra_check(state, tools):
    from ..services.selection import MIN_PRICED_SAMPLES
    by_name = {t.name: t for t in tools}
    blockers, notes = [], []
    priced = state.ctx.get("priced_count", 0)
    sources = len(state.independent_sources())
    notes.append(f"带价样本 {priced} 个（门槛 {MIN_PRICED_SAMPLES}），独立来源 {sources} 个（门槛 2）")
    if priced < MIN_PRICED_SAMPLES and _selection_ran(state) \
            and _tool_can_run(state, by_name["selection.expand"]):
        blockers.append("带价样本不足，可扩查")
    if sources < 2:
        for name in ("knowledge.search", "hotspots.list_hotspots"):
            if _tool_can_run(state, by_name[name]):
                blockers.append(f"独立来源不足，可经 {name} 补源")
                break
    return blockers, "；".join(notes)


def _analysis_escalation(state):
    from ..services.selection import MIN_PRICED_SAMPLES
    if state.ctx.get("priced_count", 0) < MIN_PRICED_SAMPLES and _selection_ran(state):
        return "selection.expand"
    if len(state.independent_sources()) < 2:
        return "knowledge.search"
    return None


# ---------------------------------------------------------------- 热点工具集
def _registry_call(state, name, **kwargs):
    from .tools_registry import call_tool_robust
    return call_tool_robust(name, agent="Supervisor", run_id=state.run_id, **kwargs)


def _tool_search_hotspots(state, market=None, limit=8, **_args):
    res = _registry_call(state, "search_hotspots",
                         market=market or state.ctx.get("market", "all"),
                         limit=int(limit or 8))
    if not res.ok:
        return ToolOutcome(ok=False, error=res.error or res.degradation_reason,
                           error_kind=getattr(res, "error_kind", ""),
                           retryable=bool(getattr(res, "retryable", False)),
                           suggested_action=getattr(res, "suggested_action", ""),
                           fallback_tools=tuple(getattr(res, "fallback_tools", ()) or ()),
                           summary="热点检索失败")
    items = res.value or []
    keyword = state.ctx.get("keyword") or ""
    if keyword:
        matched = [h for h in items if keyword in (h.get("topic") or "")
                   or keyword in (h.get("category") or "")]
        items = matched or items
    evs = []
    for h in items[:8]:
        srcs = {e.get("source") for e in (h.get("evidence") or []) if e.get("source")}
        evs.append(make_evidence(
            state.next_ev_seq(), "hotspot", h.get("topic", ""),
            ",".join(sorted(srcs)) or "热点池", platform=h.get("market", ""),
            url=(h["evidence"][0].get("url") if h.get("evidence") else ""),
            is_demo=bool(h.get("is_demo", True)), sample_count=h.get("source_count"),
            key_numbers={"velocity": h.get("velocity"), "heat": h.get("heat"),
                         "corroboration_score": h.get("corroboration_score"),
                         "source_count": h.get("source_count")},
            tool="search_hotspots",
            detail={"category": h.get("category"), "sources": sorted(srcs),
                    "baseline_missing": h.get("baseline_missing")},
            independent=not h.get("is_demo", True)))
    return ToolOutcome(ok=True, evidence=evs, ctx_updates={"hotspots": items},
                       summary=f"热点 {len(items)} 条", value=items)


def _tool_list_brands_reg(state, market=None, **_args):
    res = _registry_call(state, "list_brands", market=market or state.ctx.get("market", "all"))
    if not res.ok:
        return ToolOutcome(ok=False, error=res.error or res.degradation_reason,
                           error_kind=getattr(res, "error_kind", ""),
                           retryable=bool(getattr(res, "retryable", False)),
                           suggested_action=getattr(res, "suggested_action", ""),
                           fallback_tools=tuple(getattr(res, "fallback_tools", ()) or ()),
                           summary="品牌列表失败")
    items = (res.value or {}).get("items") or []
    evs = []
    if items:
        evs.append(make_evidence(
            state.next_ev_seq(), "brand", "品牌 SOV 排行（注册表）", "brand_seed",
            sample_count=len(items),
            key_numbers={"top_brand": items[0].get("name"), "top_sov": items[0].get("sov"),
                         "brand_count": len(items)},
            tool="list_brands",
            detail={"brands": [{"name": b.get("name"), "sov": b.get("sov"),
                                "volume": b.get("volume")} for b in items[:5]],
                    "caliber_note": "种子品牌库口径，仅作结构参考"},
            is_demo=True, independent=False))
    return ToolOutcome(ok=True, evidence=evs, ctx_updates={"brands": items},
                       summary=f"品牌 {len(items)} 个", value=items)


def _tool_get_brand(state, name=None, **_args):
    brand_name = name or state.ctx.get("keyword") or ""
    if not brand_name:
        brands = state.ctx.get("brands") or []
        brand_name = brands[0].get("name") if brands else ""
    if not brand_name:
        return ToolOutcome(ok=True, summary="无品牌名可查")
    res = _registry_call(state, "get_brand", name=brand_name)
    if not res.ok:
        return ToolOutcome(ok=False, error=res.error or res.degradation_reason,
                           error_kind=getattr(res, "error_kind", ""),
                           retryable=bool(getattr(res, "retryable", False)),
                           suggested_action=getattr(res, "suggested_action", ""),
                           fallback_tools=tuple(getattr(res, "fallback_tools", ()) or ()),
                           summary="品牌详情失败")
    detail = res.value or {}
    if not detail:
        return ToolOutcome(ok=True, summary=f"品牌「{brand_name}」无详情")
    ev = make_evidence(
        state.next_ev_seq(), "brand", f"品牌详情「{brand_name}」", "brand_seed",
        key_numbers={"sov": detail.get("sov"), "volume": detail.get("volume"),
                     "sentiment": detail.get("sentiment")},
        tool="get_brand", detail={"brand": detail, "caliber_note": "种子品牌库口径"},
        is_demo=True, independent=False)
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates={"brand_detail": detail},
                       summary=f"品牌「{brand_name}」详情", value=detail)


def _tool_list_sources(state, **_args):
    res = _registry_call(state, "list_data_sources")
    if not res.ok:
        return ToolOutcome(ok=False, error=res.error or res.degradation_reason,
                           error_kind=getattr(res, "error_kind", ""),
                           retryable=bool(getattr(res, "retryable", False)),
                           suggested_action=getattr(res, "suggested_action", ""),
                           fallback_tools=tuple(getattr(res, "fallback_tools", ()) or ()),
                           summary="数据源盘点失败")
    value = res.value or {}
    items = value.get("items") or value.get("sources") or []
    connected = [s for s in items if s.get("status") in ("connected", "ok", "ready")]
    ev = make_evidence(
        state.next_ev_seq(), "source", "数据源连接状态盘点", "source_registry",
        sample_count=len(items),
        key_numbers={"source_count": len(items), "connected_count": len(connected)},
        tool="list_data_sources",
        detail={"sources": [{"id": s.get("id"), "status": s.get("status")} for s in items[:10]]},
        independent=False)
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates={"data_sources": value},
                       summary=f"数据源 {len(items)} 个（已连接 {len(connected)}）", value=value)


def _tool_hotspot_trend(state, **_args):
    from ..services import analysis as svc
    trend = svc.trend_lifecycle(state.ctx.get("hotspots") or [])
    evs = []
    if trend:
        evs.append(make_evidence(
            state.next_ev_seq(), "trend", "趋势生命周期推断", "trend_rule",
            key_numbers={"stage": trend.get("stage"), "stage_label": trend.get("stage_label")},
            tool="trend.lifecycle", detail={"trend": trend}, independent=False))
    return ToolOutcome(ok=True, evidence=evs, ctx_updates={"trend": trend},
                       summary=f"趋势阶段 {(trend or {}).get('stage')}")


def build_hotspot_tools():
    return [
        LoopTool("search_hotspots", "按市场检索热点话题与证据", ("hotspot",),
                 _tool_search_hotspots,
                 {"type": "object", "properties": {
                     "market": {"type": "string", "enum": ["all", "domestic", "cross_border"]},
                     "limit": {"type": "integer"}}}),
        LoopTool("list_brands", "按市场列出品牌 SOV 排行", ("brand",),
                 _tool_list_brands_reg,
                 {"type": "object", "properties": {
                     "market": {"type": "string", "enum": ["all", "domestic", "cross_border"]}}}),
        LoopTool("get_brand", "查询品牌详情与竞品矩阵", ("brand",),
                 _tool_get_brand,
                 {"type": "object", "properties": {"name": {"type": "string"}},
                  "required": ["name"]}),
        LoopTool("list_data_sources", "盘点全部数据源及连接状态", ("source",),
                 _tool_list_sources),
        LoopTool("trend.lifecycle", "趋势生命周期推断（热点速度与佐证）", ("trend",),
                 _tool_hotspot_trend,
                 prerequisites=lambda s: "search_hotspots" in s.tools_run),
    ]


# ---------------------------------------------------------------- 客服工具集
def _tool_triage(state, text=None, **_args):
    res = _registry_call(state, "triage_ticket", text=text or state.ctx["text"])
    if not res.ok:
        return ToolOutcome(ok=False, error=res.error or res.degradation_reason,
                           error_kind=getattr(res, "error_kind", ""),
                           retryable=bool(getattr(res, "retryable", False)),
                           suggested_action=getattr(res, "suggested_action", ""),
                           fallback_tools=tuple(getattr(res, "fallback_tools", ()) or ()),
                           summary="工单分流失败")
    tri = res.value or {}
    ev = make_evidence(
        state.next_ev_seq(), "triage", f"工单分流：{tri.get('category')}", "support_rules",
        key_numbers={"category": tri.get("category"),
                     "matched_rules": len(tri.get("matched_rules") or []),
                     "policy_count": len(tri.get("policy_ids") or [])},
        tool="triage_ticket", detail={"triage": tri}, independent=True)
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates={"triage": tri},
                       summary=f"分流为 {tri.get('category')}", value=tri)


def _tool_policy_evidence(state, **_args):
    from ..services.support import _policy_refs
    tri = state.ctx.get("triage") or {}
    refs = _policy_refs(tri.get("policy_ids") or [])
    evs = []
    for r in refs:
        evs.append(make_evidence(
            state.next_ev_seq(), "playbook", f"客服政策 {r.get('id')}（{r.get('title') or ''}）",
            "support_policy", platform="policy",
            key_numbers={"policy_id": r.get("id"), "version": r.get("version")},
            tool="support.policy_evidence", detail={"policy_ref": r}, independent=True))
    if not evs:
        from ..services import knowledge
        hits = knowledge.search(q=state.ctx["text"][:40], limit=3)
        for pb in (hits or [])[:3]:
            base = knowledge.playbook_to_evidence(pb)
            evs.append(make_evidence(
                state.next_ev_seq(), "playbook", base["title"], base["source"],
                platform="knowledge", url=base.get("url", ""),
                fetched_at=base.get("fetched_at"), is_demo=False, sample_count=1,
                key_numbers={"scene": pb.get("scene")}, tool="support.policy_evidence",
                detail={"playbook_id": pb.get("id")}, independent=True))
    updates = {"policy_refs": refs}
    if not evs:
        updates["_missing"] = [{"tool": "support.policy_evidence",
                                "reason": "无匹配客服政策/知识条目，草稿缺政策依据"}]
    return ToolOutcome(ok=True, evidence=evs, ctx_updates=updates,
                       summary=f"政策证据 {len(evs)} 条")


def _tool_draft(state, **_args):
    from ..services.support import generate_draft
    tri = state.ctx.get("triage") or {}
    gen = generate_draft(state.ctx["text"], tri.get("category", "general"),
                         tri.get("policy_ids") or [])
    ev = make_evidence(
        state.next_ev_seq(), "draft", "回复草稿生成", "support_draft",
        key_numbers={"draft_source": gen.get("draft_source"),
                     "guardrail_tripped": gen.get("guardrail_tripped"),
                     "executor": gen.get("executor")},
        tool="support.draft",
        detail={"draft": gen.get("draft"), "guardrail_reasons": gen.get("guardrail_reasons"),
                "policy_version": gen.get("policy_version")},
        independent=False)
    return ToolOutcome(ok=True, evidence=[ev], ctx_updates={"draft_gen": gen},
                       summary=f"草稿来源 {gen.get('draft_source')}"
                               f"{'（护栏降级）' if gen.get('guardrail_tripped') else ''}")


def build_support_tools():
    return [
        LoopTool("triage_ticket", "客服工单五类分流", ("triage",), _tool_triage,
                 {"type": "object", "properties": {"text": {"type": "string"}},
                  "required": ["text"]}),
        LoopTool("support.policy_evidence", "检索客服政策/知识条目作为回复依据",
                 ("playbook",), _tool_policy_evidence,
                 prerequisites=lambda s: "triage_ticket" in s.tools_run),
        LoopTool("support.draft", "生成回复草稿（护栏校验，待人工审批）",
                 ("draft",), _tool_draft,
                 prerequisites=lambda s: "triage_ticket" in s.tools_run),
    ]


# ---------------------------------------------------------------- Critic 门禁与结论
def _critic_gate(claims, evidence, context, hard_blockers, sample_label="带价真实样本"):
    """复用 critic.critique（只读）+ 任务硬检查：不过门禁不放行。

    critique 的样本量质疑文案为价格口径；非价格任务（热点/客服）
    以 sample_label 替换措辞，质疑本身（真实样本低于标准）不变。
    """
    from .critic import critique
    challenges = critique(claims, evidence, context)
    reasons = list(hard_blockers)
    for ch in challenges:
        if ch.get("severity") == "high":
            detail = ch.get("detail") or ""
            if sample_label != "带价真实样本" and "价格带" in detail:
                detail = (f"{sample_label} {context.get('real_product_count', 0)} 个，"
                          f"低于计划标准 {context.get('min_real_products', 0)} 个，样本不稳健")
            reasons.append(f"Critic 高严重度质疑（{ch.get('issue_type')}）：{detail}")
    return {"passed": not reasons, "reasons": reasons,
            "challenges": challenges,
            "rule": "存在任务硬拦截项或 Critic high 质疑 → 证据不足，不放行"}


def _conclude_analysis(state):
    from .analysis_chain import run_critic, run_experts, synthesize
    _recompute_product_ctx(state)
    ctx = dict(state.ctx)
    ctx.setdefault("distribution", None)
    ctx.setdefault("breakdown", None)
    ctx.setdefault("hotspots", [])
    ctx.setdefault("watchlist_configured", False)
    ctx.setdefault("trend", None)
    ctx.setdefault("brands", [])
    ctx.setdefault("playbooks", [])
    ctx.setdefault("risk", None)
    ctx.setdefault("cost_calc", None)
    ctx.setdefault("candidate", None)
    ctx.setdefault("data_status", "real")
    sources = state.independent_sources()
    ctx["independent_sources"] = sources
    ctx["independent_source_count"] = len(sources)
    ctx["missing_evidence"] = state.missing_evidence
    ctx["requested_tools"] = sorted(state.tools_run)
    experts_out = run_experts(ctx, state.evidence, state.question)
    findings = experts_out["findings"] if isinstance(experts_out, dict) else experts_out
    critic_out = run_critic(ctx, state.evidence, findings)
    conclusion = synthesize(ctx, state.evidence, findings, critic_out,
                            critic_completed=True)
    conclusion["findings"] = findings
    # 结论断言显式化（真实链路引用门禁与前端证据引用渲染的真源）
    conclusion["claims"] = [
        {"kind": f.get("kind"), "agent": f.get("expert"),
         "text": f.get("text"), "evidence_ids": f.get("evidence_ids") or [],
         "speculated": bool(f.get("speculated"))}
        for f in findings if isinstance(f, dict)]
    conclusion["critic_pairs"] = critic_out.get("pairs") or []
    if isinstance(experts_out, dict):
        conclusion["expert_mode"] = experts_out.get("expert_mode")
        conclusion["expert_caliber_note"] = experts_out.get("caliber_note")
    gate = conclusion.get("gate") or {}
    # Critic 质疑透传到 gate（真实链路 critic.challenge 事件数据源）
    gate["challenges"] = critic_out.get("challenges") or []
    gate["unresolved"] = critic_out.get("unresolved") or []
    conclusion["gate"] = gate
    status = "completed" if gate.get("passed") else "blocked_by_critic"
    return conclusion, gate, status


def _conclude_hotspot(state):
    from ..services import analysis as svc
    from .guardrails import validate_claims
    hotspots = state.ctx.get("hotspots") or []
    trend = state.ctx.get("trend") or {}
    hotspot_evs = [e for e in state.evidence if e["kind"] == "hotspot"]
    real_evs = [e for e in hotspot_evs if not e.get("is_demo")]
    claims = []
    if state.llm_claims:
        checked = validate_claims(state.llm_claims, [e["id"] for e in state.evidence])
        claims = [{"kind": "hotspot", "agent": "LoopPlanner", "text": c["text"],
                   "evidence_ids": c.get("evidence_ids") or [],
                   "speculated": bool(c.get("speculated"))} for c in checked["claims"]]
    if not claims and hotspot_evs:
        top = max(hotspot_evs, key=lambda e: (e["key_numbers"].get("velocity") or 0)
                  * (e["key_numbers"].get("corroboration_score") or 0))
        kn = top["key_numbers"]
        claims.append({"kind": "hotspot", "agent": "Trend",
                       "text": f"头部热点「{top['title']}」：速度 {kn.get('velocity')}、"
                               f"佐证分 {kn.get('corroboration_score')}、"
                               f"来源 {kn.get('source_count')} 个",
                       "evidence_ids": [top["id"]], "speculated": False})
        if trend.get("stage"):
            trend_ids = [e["id"] for e in state.evidence if e["kind"] == "trend"]
            claims.append({"kind": "trend", "agent": "Trend",
                           "text": f"趋势阶段推断为「{trend.get('stage_label') or trend.get('stage')}」",
                           "evidence_ids": trend_ids, "speculated": not trend_ids})
    demo_ratio = round(sum(1 for e in state.evidence if e.get("is_demo"))
                       / len(state.evidence), 3) if state.evidence else 1.0
    context = {"real_product_count": len(real_evs), "min_real_products": 2,
               "platforms": sorted({e.get("platform") for e in hotspot_evs if e.get("platform")}),
               "distinct_shops": 0, "demo_ratio": demo_ratio,
               "data_status": "real" if real_evs else "needs_key_fallback",
               "candidate": {}, "breakdown": {}}
    hard = []
    if not hotspot_evs:
        hard.append("无热点证据，无法解读")
    if len(state.independent_sources()) < 2:
        hard.append(f"独立证据来源 {len(state.independent_sources())} 个 < 2")
    if claims and all(c["speculated"] for c in claims):
        hard.append("全部断言无有效证据引用")
    gate = _critic_gate(claims, state.evidence, context, hard,
                        sample_label="真实热点样本")
    confidence = svc.compute_confidence(state.evidence,
                                        [c for c in gate["challenges"]
                                         if c.get("severity") == "high"],
                                        len(real_evs), min_real=2)
    if gate["passed"]:
        verdict, label = "interpreted", "解读完成"
        text = (f"热点解读：共 {len(hotspot_evs)} 条热点证据"
                f"（真实 {len(real_evs)} 条），趋势阶段"
                f"「{trend.get('stage_label') or trend.get('stage') or '未知'}」，"
                f"置信度 {confidence['score']}（{confidence['level']}）。")
    else:
        verdict, label = "insufficient_evidence", "证据不足"
        text = "热点证据不足，暂不下解读结论：" + "；".join(gate["reasons"])
    conclusion = {"verdict": verdict, "verdict_label": label, "conclusion": text,
                  "confidence": confidence, "gate": gate, "claims": claims,
                  "hotspot_count": len(hotspot_evs), "real_hotspot_count": len(real_evs),
                  "trend": trend, "analysis_mode": "loop_hotspot",
                  "mode_label": "热点解读（自主循环）",
                  "missing_items": gate["reasons"],
                  "next_actions": ["配置真实热点数据源后重跑循环解读"] if not gate["passed"]
                  else ["结合选品分析验证热点品类入场时机"]}
    return conclusion, gate, "completed" if gate["passed"] else "blocked_by_critic"


def _conclude_support(state):
    from ..services.support import make_ticket
    tri = state.ctx.get("triage") or {}
    gen = state.ctx.get("draft_gen") or {}
    policy_evs = [e for e in state.evidence if e["kind"] == "playbook"]
    draft_evs = [e for e in state.evidence if e["kind"] == "draft"]
    claims = [{"kind": "support", "agent": "Support",
               "text": (gen.get("draft") or "")[:80],
               "evidence_ids": [e["id"] for e in policy_evs + draft_evs]}]
    context = {"real_product_count": len(policy_evs), "min_real_products": 1,
               "platforms": [], "distinct_shops": 0, "demo_ratio": 0.0,
               "data_status": "real", "candidate": {}, "breakdown": {}}
    hard = []
    if not tri:
        hard.append("工单分流未完成")
    if not policy_evs and not (state.ctx.get("policy_refs")):
        hard.append("无客服政策依据，草稿不放行")
    if not gen.get("draft"):
        hard.append("回复草稿未生成")
    gate = _critic_gate(claims, state.evidence, context, hard,
                        sample_label="政策依据样本")
    order_hint = state.payload.get("order_hint")
    if gate["passed"]:
        ticket = make_ticket(state.ctx["text"], order_hint=order_hint,
                             draft_override=gen["draft"], source="loop")
        verdict, label = "draft_ready", "草稿已生成（待人工审批）"
        text = (f"工单分流为 {tri.get('category')}，循环草稿已生成并通过门禁，"
                f"待人工审批后发送（工单 {ticket['id']}）。")
    else:
        ticket = make_ticket(state.ctx["text"], order_hint=order_hint, source="loop")
        verdict, label = "insufficient_evidence", "证据不足（转人工）"
        text = ("循环结论未通过门禁，草稿不放行：" + "；".join(gate["reasons"])
                + f"。已建工单 {ticket['id']} 以模板草稿待人工处理。")
    conclusion = {"verdict": verdict, "verdict_label": label, "conclusion": text,
                  "gate": gate, "claims": claims, "ticket_id": ticket["id"],
                  "ticket_status": ticket["status"], "category": tri.get("category"),
                  "draft": ticket["draft"], "draft_source": ticket.get("draft_source"),
                  "guardrail_tripped": ticket.get("guardrail_tripped"),
                  "policy_refs": ticket.get("policy_refs"),
                  "handoff_path": tri.get("handoff_path"),
                  "analysis_mode": "loop_support", "mode_label": "客服对话（自主循环）",
                  "missing_items": gate["reasons"],
                  "next_actions": ["人工审批草稿后发送"] if gate["passed"]
                  else ["人工处理工单并补齐政策依据"]}
    return conclusion, gate, "completed" if gate["passed"] else "blocked_by_critic"


# ---------------------------------------------------------------- 引擎核心
def _execute_tool(state, tool, args):
    t0 = time.time()
    try:
        outcome = tool.fn(state, **(args or {}))
    except Exception as e:  # 工具失败记录为缺失证据，不编造
        from ..tools_robust import classify_error as _classify_error
        _err = f"{type(e).__name__}: {str(e)[:200]}"
        _cls = _classify_error(_err, tool.name)
        outcome = ToolOutcome(ok=False, error=_err,
                              summary="工具执行失败",
                              error_kind=_cls["error_kind"],
                              retryable=_cls["retryable"],
                              suggested_action=_cls["suggested_action"],
                              fallback_tools=tuple(_cls["fallback_tools"]))
    outcome.duration_ms = int((time.time() - t0) * 1000)
    state.tools_run[tool.name] = state.tools_run.get(tool.name, 0) + 1
    state.tool_calls_total += 1
    if outcome.ctx_updates:
        updates = dict(outcome.ctx_updates)
        missing = updates.pop("_missing", None)
        state.ctx.update(updates)
        if missing:
            state.missing_evidence.extend(missing)
    if state.task_kind == "analysis":
        _recompute_product_ctx(state)
    delta, added_ids = state.add_evidence(outcome.evidence)
    if delta == 0:
        # 零增量达耐心值才判定工具耗尽：允许换参重试一轮（证据增量缰绳同口径）
        state.tool_zero_counts[tool.name] = state.tool_zero_counts.get(tool.name, 0) + 1
        if state.tool_zero_counts[tool.name] >= NO_EVIDENCE_PATIENCE:
            state.tools_exhausted.add(tool.name)
    else:
        state.tool_zero_counts[tool.name] = 0
    return outcome, delta, added_ids


def _record_round_cost(state, planner):
    """逐轮成本落台账（与成本台账联动）；返回本轮成本增量。"""
    if not isinstance(planner, LLMPlanner):
        return 0.0
    delta = planner.pop_usage_delta()
    state.cost_cny = planner.cost_cny()
    if delta.get("calls"):
        try:
            from .llm_client import record_usage
            record_usage(state.run_id, "LoopPlanner", delta,
                         degraded=state.degraded,
                         degrade_reason=state.degrade_reason or None)
        except Exception:
            pass
    return float(delta.get("cost_cny") or 0.0)


def _root_hooks(state):
    """统一运行钩子：payload 带 root_run_id 时接 agent_events/agent_run_store。

    底座模块不可用时返回 None（旧入口独立运行不受影响）。
    """
    root_run_id = (state.payload or {}).get("root_run_id")
    if not root_run_id:
        return None
    try:
        from .. import agent_events, agent_run_store
    except Exception:
        return None
    return {"run_id": root_run_id, "events": agent_events, "store": agent_run_store}


def run_loop_core(state, tools, planner, reflect_fn, conclude_fn, config,
                  trace_ctx=None, on_round=None):
    """循环主干：规划→取证→反思→（继续/停止）→Critic 门禁结论。

    四道缰绳在此统一执行；trace_ctx 非空时逐轮写 trace 事件。
    payload 含 root_run_id 时（Agent-first 统一运行）：轮次边界发
    统一事件、预算预留/结算、checkpoint 落盘、暂停/取消在轮次
    边界生效（方案 §6.2/§7.3/§7.4）。
    """
    from .llm_client import CostCapExceeded
    by_name = {t.name: t for t in tools}
    stop_reason = None
    zero_streak = 0
    rule_fallback = RulePlanner(tools) if isinstance(planner, LLMPlanner) else None
    hooks = _root_hooks(state)

    def _emit(etype, payload, step_id=None):
        # 真实链路账本先行记录（脱敏同 agent_events 口径），统一运行时
        # 再同步落 agent_run_events；两条路径事件内容一致。
        # item_id 关联键（丝滑度条目演进）账本与落库同口径补齐。
        try:
            from ..agent_events import enrich_item_id as _enrich
            from ..agent_events import redact as _redact
            _rid = (hooks or {}).get("run_id") or "loop"
            payload = _enrich(etype, payload or {}, _rid)
            clean = _redact(payload)
        except Exception:
            clean = payload or {}
        elapsed = None
        if state.chain_started_at is not None:
            elapsed = int((time.monotonic() - state.chain_started_at) * 1000)
        state.chain_events.append({"type": etype, "payload": clean,
                                   "step_id": step_id, "elapsed_ms": elapsed,
                                   "occurred_at": _now()})
        if hooks is not None:
            try:
                hooks["events"].emit(hooks["run_id"], etype, payload,
                                     step_id=step_id, agent_role="LoopEngine")
            except Exception:
                pass

    def _args_summary(args):
        try:
            from ..agent_events import summarize_args
            return summarize_args(args)
        except Exception:
            return "（参数摘要不可用）"

    def _evidence_summary(items):
        try:
            from ..agent_events import summarize_evidence
            return summarize_evidence(items)
        except Exception:
            return {"count": len(items or []), "items": [], "sources": []}

    # 结构化引用（thinking-chain-coherence）：推理轮次携带基于证据
    # 与工具结果映射，前端可渲染证据引用条；tool_call_id→evidence_ids
    _tool_result_refs: dict = {}

    def _reflection_payload(round_no, phase, reflection, decision):
        return {"round": round_no, "phase": phase,
                "present_kinds": reflection.present_kinds,
                "missing_kinds": reflection.missing_kinds,
                "sufficient": reflection.sufficient,
                "note": reflection.note, "decision": decision,
                "based_on_evidence_ids": [e["id"] for e in state.evidence],
                "tool_result_refs": dict(_tool_result_refs),
                "independent_source_count": len(state.independent_sources()),
                "independent_sources": state.independent_sources(),
                "evidence_count": len(state.evidence),
                "gate_forecast": reflection.gate_forecast,
                "execution_mode": state.mode}

    def _control_stop():
        """轮次边界控制检查：返回 stop_reason 或 None。

        D6：经 agent_cancel 统一查询（令牌优先、store 镜像兜底），
        不再自查 store 标志位。
        """
        if hooks is None:
            return None
        try:
            from .. import agent_cancel
            state = agent_cancel.control_state(hooks["run_id"],
                                               store=hooks["store"])
            if state == "cancel":
                return "cancelled"
            if state == "pause":
                return "paused"
        except Exception:
            pass
        return None

    def _trace(event_type, payload, **kw):
        if trace_ctx is not None:
            try:
                trace_ctx.event(event_type, "LoopEngine", payload, node="loop",
                                executor=state.mode,
                                model=(planner.client.usage.get("model")
                                       if isinstance(planner, LLMPlanner) else "rule-engine"),
                                **kw)
            except Exception:
                pass

    _trace("loop_start", {"task_kind": state.task_kind, "question": state.question,
                          "mode": state.mode,
                          "config": {"max_steps": config.max_steps,
                                     "max_cost_cny": config.cost_cap(),
                                     "no_evidence_patience": config.no_evidence_patience},
                          "tools": sorted(by_name)})
    # 真实链路起点：计划事件带理由摘要与执行模式（规则路径明示
    # execution_mode=rule 及其真实策略，不伪装 LLM 思考）。
    state.chain_started_at = time.monotonic()
    _plan_rationale = (
        "LLM 规划器逐轮决策取证：每轮以证据账本反思裁决是否继续补查，"
        "结论须过 Critic 门禁与引用门禁" if state.mode == "llm" else
        "规则策略（固定优先级迭代取证，非 LLM 推理）：按证据缺口补查，"
        "反思判定充分或缰绳触发后停，结论须过 Critic 门禁与引用门禁")
    _emit("plan.created",
          {"scope": "loop", "task_kind": state.task_kind,
           "question": str(state.question)[:200],
           "rationale": _plan_rationale, "execution_mode": state.mode,
           "execution_mode_reason": (
               "LLM 规划器逐轮决策" if state.mode == "llm" else
               "llm_unavailable: 循环以规则规划器运行"
               + (f"（{state.degraded}）" if state.degraded else
                  "（未配置 LLM 或规则模式）")),
           "tools_available": sorted(by_name),
           "max_steps": config.max_steps,
           "evidence_gate": "独立来源 ≥2 且 Critic 通过且断言引用覆盖达标才出结论",
           "degraded": state.degraded})
    # 案例先例检索（规划时）：命中先例入证据账本（source=case_precedent），
    # 统一运行时下同步 emit evidence.added。
    try:
        from ..cases import precedent_evidence
        _prec = precedent_evidence(
            state.question, keyword=(state.payload or {}).get("keyword", ""),
            exclude_run_id=(state.payload or {}).get("root_run_id"))
        if _prec:
            _items = []
            for _pev in _prec:
                _items.append(make_evidence(
                    state.next_ev_seq(), "case", _pev["title"],
                    "case_precedent", is_demo=False,
                    key_numbers=_pev.get("key_numbers"),
                    detail={"value": _pev.get("value", ""),
                            "case_id": _pev.get("case_id")}))
            _delta, _added = state.add_evidence(_items)
            _by_id = {e["id"]: e for e in _items}
            for _eid in _added:
                _ev = _by_id.get(_eid) or {}
                _emit("evidence.added",
                      {"evidence_id": _eid, "source": "case_precedent",
                       "kind": _ev.get("kind"),
                       "summary": str(_ev.get("title") or "")[:120],
                       "is_demo": bool(_ev.get("is_demo"))})
    except Exception:
        pass
    _loop_started = time.monotonic()
    while True:
        if time.monotonic() - _loop_started >= config.wall_cap_s():
            # 缰绳0 墙钟上限（perf-2026-12-14）：防单步长等待叠加成无限长跑；
            # 已取证据照常进入合成/Critic，结论诚实标注超时停止。
            stop_reason = "wall_clock_timeout"
            break
        if state.steps >= config.max_steps:                    # 缰绳1 步数预算
            stop_reason = "step_budget"
            break
        if isinstance(planner, LLMPlanner) and planner.cost_cny() >= config.cost_cap():
            stop_reason = "cost_cap"                           # 缰绳2 成本上限
            break
        _ctl = _control_stop()
        if _ctl:
            stop_reason = _ctl
            break
        if hooks is not None:
            try:
                if not hooks["store"].reserve_budget(
                        hooks["run_id"], credits=0.5, steps=1, tool_calls=2):
                    stop_reason = "budget_exceeded"
                    break
            except Exception:
                pass
        # 每轮一个 span（计划/工具/反思/证据增量），Langfuse trace 树层级
        round_span = trace_ctx.span(
            f"round-{state.steps + 1}", as_type="span", agent="LoopEngine",
            node="loop",
            input={"round": state.steps + 1, "evidence_total": len(state.evidence),
                   "mode": state.mode}) if trace_ctx is not None else None
        reflection_before = reflect_fn(state)
        try:
            action = planner.plan(state, reflection_before)
        except CostCapExceeded:
            stop_reason = "cost_cap"
            _record_round_cost(state, planner)
            if round_span is not None:
                round_span.end(output={"stop": "cost_cap"}, level="WARNING",
                               status_message="cost cap reached during planning")
            break
        except PlannerDegraded as e:
            _record_round_cost(state, planner)  # 先落失败调用的用量再降级
            state.degraded = True
            state.degrade_reason = str(e)
            state.mode = "rule"
            planner = getattr(planner, "fallback", None) or rule_fallback
            action = planner.plan(state, reflection_before)
        round_cost = _record_round_cost(state, planner)
        _round_no = state.steps + 1
        # 真实链路：本轮规划决策与规划前反思先行可见（执行摘要，
        # 不伪造思维链；规则路径 rationale 明示规则策略）。
        # rationale 引用校验：[ev_xxx] 引用不存在的证据即剥离并记录
        from ..agent_events import validate_rationale_citations as _vrc
        _rationale, _cit_val = _vrc(
            str(action.rationale or "")[:300],
            {e["id"] for e in state.evidence})
        _emit("plan.round",
              {"round": _round_no, "rationale": _rationale,
               "citation_validation": _cit_val,
               "based_on_evidence_ids": [e["id"] for e in state.evidence],
               "tool_result_refs": dict(_tool_result_refs),
               "execution_mode": state.mode, "finish": bool(action.finish),
               "degraded": state.degraded,
               "tool_calls": [{"tool": n, "args_summary": _args_summary(a)}
                              for n, a in (action.tool_calls or [])]},
              step_id=f"loop-round-{_round_no}")
        _emit("reflection.round",
              _reflection_payload(_round_no, "before_plan", reflection_before,
                                  "finish" if action.finish else "gather"),
              step_id=f"loop-round-{_round_no}")
        # decider 接入（Freefall 两级分工）：规划模型出本轮工具提议，
        # decider 做小步判断——多候选时路由排序、逐工具风险分级
        # （commit 类高风险拦截）、步末 step_done 判定（咨询性，
        # 证据门仍以确定性反思为准）。每次判断落 decider.decision。
        _decider_blocked = {}
        if not action.finish and action.tool_calls:
            try:
                from ..agent_supervisor import (
                    _answer_of as _dec_answer,
                    _decider_question as _dec_q,
                    decide as _decide,
                    decider_risk_grade as _dec_grade)
                _names = [n for n, _a in action.tool_calls]
                if len(_names) > 1:
                    _route = _decide(
                        [_dec_q("tool_route", "choice",
                                "从本轮候选工具中选下一个最该先执行的"
                                "（优先补证据缺口）", options=_names)],
                        text=(f"任务：{state.question}；缺失证据种类："
                              f"{reflection_before.missing_kinds}；"
                              f"候选：{'、'.join(_names)}"),
                        state={"option_descriptions": {
                            n: by_name[n].description for n in _names
                            if n in by_name}},
                        run_id=(hooks["run_id"] if hooks else None),
                        step_id=f"loop-round-{_round_no}", emit_fn=_emit)
                    _pick = (_dec_answer(_route, "tool_route") or {}).get("choice")
                    if _pick in _names and _names[0] != _pick:
                        action.tool_calls = (
                            [c for c in action.tool_calls if c[0] == _pick]
                            + [c for c in action.tool_calls if c[0] != _pick])
                for _n, _a in action.tool_calls:
                    _lt = by_name.get(_n)
                    if _lt is None:
                        continue
                    _g = _dec_grade(
                        _n, _a or {},
                        run_id=(hooks["run_id"] if hooks else None),
                        step_id=f"loop-round-{_round_no}", emit_fn=_emit)
                    # LoopTool 自声明风险为地板：规格外工具以工具声明为准
                    if getattr(_lt, "side_effect", "read") == "commit" \
                            and _g["level"] == "high":
                        _decider_blocked[_n] = _g
            except Exception:
                _decider_blocked = {}
        if action.finish:
            stop_reason = "sufficient" if reflection_before.sufficient else "planner_finish"
            if action.claims:
                state.llm_claims = action.claims
            state.planner_note = action.conclusion_text or action.rationale
            if round_span is not None:
                round_span.end(output={"finish": True, "stop_reason": stop_reason,
                                       "rationale": action.rationale})
            break
        tool_results, round_delta, added_all = [], 0, []
        for _call_idx, (name, args) in enumerate(action.tool_calls):
            tool = by_name.get(name)
            if tool is None:
                _avail = sorted(by_name.keys())
                tool_results.append({
                    "tool": name, "status": "failed", "duration_ms": 0,
                    "summary": f"工具 {name} 不存在，未执行",
                    "error": f"unknown_tool: {name}",
                    "error_kind": "unknown_tool", "retryable": False,
                    "suggested_action": "从可用工具清单中重选工具名："
                                        + "、".join(_avail[:12]),
                    "fallback_tools": _avail[:5],
                    "evidence_delta": 0, "new_evidence_ids": [],
                    "args": _jsonable(args or {})})
                continue
            if name in _decider_blocked:
                _tool_call_id = f"{state.run_id}:r{_round_no}:{name}:{_call_idx}"
                _emit("tool.failed",
                      {"tool": name, "tool_call_id": _tool_call_id,
                       "status": "failed", "duration_ms": 0,
                       "evidence_delta": 0, "new_evidence_ids": [],
                       "evidence_summary": _evidence_summary([]),
                       "human_summary": "高风险写动作已被安全拦截，未执行",
                       "detail": "decider 高风险拦截：commit 类循环工具未执行",
                       "summary": "decider 高风险拦截：commit 类循环工具未执行",
                       "error": "decider_blocked_high_risk",
                       "risk_grade": _decider_blocked[name],
                       "round": _round_no, "execution_mode": state.mode},
                      step_id=f"loop-round-{_round_no}")
                tool_results.append({"tool": name, "status": "failed",
                                     "duration_ms": 0,
                                     "summary": "decider 高风险拦截",
                                     "error": "decider_blocked_high_risk",
                                     "error_kind": "blocked", "retryable": False,
                                     "suggested_action": "高风险写动作被安全拦截：改走审批或换只读工具取证",
                                     "fallback_tools": [],
                                     "evidence_delta": 0,
                                     "new_evidence_ids": [],
                                     "args": _jsonable(args or {})})
                continue
            _tool_call_id = f"{state.run_id}:r{_round_no}:{name}:{_call_idx}"
            _targeted = sorted(set(tool.kinds) & set(reflection_before.missing_kinds))
            _blockers = (reflection_before.gate_forecast or {}).get("blockers") or []
            _is_requery = bool(
                _round_no > 1 and (_targeted or _blockers
                                   or state.tools_run.get(name)
                                   or name.endswith(".expand")))
            if _is_requery:
                _emit("requery.started",
                      {"round": _round_no, "tool": name,
                       "tool_call_id": _tool_call_id,
                       "gap": {"missing_kinds": _targeted or
                               list(reflection_before.missing_kinds),
                               "blockers": _blockers,
                               "independent_source_count":
                                   len(state.independent_sources())},
                       "origin": {"reflection_round": _round_no - 1,
                                  "note": reflection_before.note},
                       "reason": (f"上一轮反思判定证据不足（{_targeted or '硬门槛未达'}），"
                                  "本轮补查"),
                       "execution_mode": state.mode},
                      step_id=f"loop-round-{_round_no}")
            _emit("tool.started",
                  {"tool": name, "tool_call_id": _tool_call_id,
                   "args_summary": _args_summary(args),
                   "args_keys": sorted((args or {}).keys()),
                   "round": _round_no, "requery": _is_requery,
                   "execution_mode": state.mode},
                  step_id=f"loop-round-{_round_no}")
            if trace_ctx is not None:
                with trace_ctx.span(f"tool:{name}", as_type="tool",
                                    agent="LoopEngine", node="loop",
                                    input={"args": _jsonable(args or {})}) as tsp:
                    outcome, delta, added_ids = _execute_tool(state, tool, args)
                    tsp.set_output({"ok": outcome.ok, "evidence_delta": delta,
                                    "summary": outcome.summary,
                                    "error": outcome.error or None})
            else:
                outcome, delta, added_ids = _execute_tool(state, tool, args)
            round_delta += delta
            added_all += added_ids
            _tool_result_refs[_tool_call_id] = list(added_ids)
            _new_items = [e for e in state.evidence if e["id"] in added_ids]
            from ..agent_events import human_tool_summary as _hts
            _emit("tool.completed" if outcome.ok else "tool.failed",
                  {"tool": name, "tool_call_id": _tool_call_id,
                   "status": "succeeded" if outcome.ok else "failed",
                   "duration_ms": outcome.duration_ms,
                   "evidence_delta": delta, "new_evidence_ids": added_ids,
                   "evidence_summary": _evidence_summary(_new_items),
                   "human_summary": _hts(name, outcome.ok,
                                         {"items": _new_items}
                                         if outcome.ok else None,
                                         outcome.error),
                   "detail": outcome.summary,
                   "summary": outcome.summary, "error": outcome.error or None,
                   "error_kind": outcome.error_kind or None,
                   "retryable": bool(outcome.retryable),
                   "suggested_action": outcome.suggested_action or None,
                   "fallback_tools": list(outcome.fallback_tools),
                   "round": _round_no, "execution_mode": state.mode,
                   "child_run_id": f"{hooks['run_id']}:loop:{name}" if hooks else None},
                  step_id=f"loop-round-{_round_no}")
            for _ev in _new_items:
                _emit("evidence.added",
                      {"evidence_id": _ev["id"], "tool": name,
                       "source": _ev.get("source"), "kind": _ev.get("kind"),
                       "summary": str(_ev.get("title") or "")[:120],
                       "is_demo": bool(_ev.get("is_demo")),
                       "independent": bool(_ev.get("independent"))},
                      step_id=f"loop-round-{_round_no}")
            tool_results.append({"tool": name,
                                 "status": "ok" if outcome.ok else "failed",
                                 "duration_ms": outcome.duration_ms,
                                 "summary": outcome.summary,
                                 "error": outcome.error or None,
                                 "error_kind": outcome.error_kind or None,
                                 "retryable": bool(outcome.retryable),
                                 "suggested_action": outcome.suggested_action or None,
                                 "fallback_tools": list(outcome.fallback_tools),
                                 "evidence_delta": delta,
                                 "new_evidence_ids": added_ids,
                                 "args": _jsonable(args or {})})
        if isinstance(planner, LLMPlanner):
            planner.observe_tool_results(
                [{"tool": r["tool"], "status": r["status"], "summary": r["summary"],
                  "new_evidence_ids": r["new_evidence_ids"],
                  "evidence": [{"id": e["id"], "kind": e["kind"], "title": e["title"],
                                "key_numbers": e["key_numbers"]}
                               for e in state.evidence if e["id"] in r["new_evidence_ids"]],
                  **({"error_detail": {
                      "error_kind": r.get("error_kind") or "tool_exception",
                      "error": r.get("error"), "retryable": bool(r.get("retryable")),
                      "suggested_action": r.get("suggested_action"),
                      "fallback_tools": r.get("fallback_tools") or [],
                      "failed_args": r.get("args")}}
                     if r["status"] != "ok" else {})}
                 for r in tool_results])
        state.steps += 1
        reflection_after = reflect_fn(state)
        zero_streak = zero_streak + 1 if round_delta == 0 else 0
        reins = {"step_budget": state.steps >= config.max_steps,
                 "cost_cap": state.cost_cny >= config.cost_cap(),
                 "wall_clock_timeout": time.monotonic() - _loop_started >= config.wall_cap_s(),
                 "no_new_evidence_streak": zero_streak}
        record = {"round": state.steps,
                  "plan": {"action": "tool", "rationale": action.rationale,
                           "tool_calls": [r["tool"] for r in tool_results]},
                  "tool_results": tool_results,
                  "evidence_delta": round_delta,
                  "evidence_total": len(state.evidence),
                  "new_evidence_ids": added_all,
                  "reflection": reflection_after.as_dict(),
                  "budget": {"steps_used": state.steps, "max_steps": config.max_steps,
                             "cost_cny": round(state.cost_cny, 6),
                             "cost_cap_cny": config.cost_cap(),
                             "round_cost_cny": round(round_cost, 6)},
                  "reins": reins, "mode": state.mode}
        state.rounds.append(record)
        _trace("loop_round", record, duration_ms=sum(r["duration_ms"] for r in tool_results))
        if zero_streak >= config.no_evidence_patience:
            _decision = "stop_no_new_evidence"
        elif reins["cost_cap"]:
            _decision = "stop_cost_cap"
        elif reflection_after.sufficient:
            _decision = "stop_sufficient"
        elif state.steps >= config.max_steps:
            _decision = "stop_step_budget"
        else:
            _decision = "continue_requery"
        # decider step_done 判定（Freefall step_done 谓词）：咨询性记录，
        # 证据充分性仍以确定性反思门为准——decider 认为完成但证据门
        # 未过时不放行结论，差异明示在反思事件中。
        _step_done = {}
        try:
            from ..agent_supervisor import (
                _answer_of as _dec_answer2,
                _decider_question as _dec_q2, decide as _decide2)
            _present_n = len(reflection_after.present_kinds)
            _missing_n = len(reflection_after.missing_kinds)
            _prob = 0.9 if reflection_after.sufficient else round(
                _present_n / max(_present_n + _missing_n, 1) * 0.6, 3)
            _sd = _decide2(
                [_dec_q2("step_done", "predicate",
                         "结合最新证据账本，本步预期效果是否已达成？")],
                text=(f"任务：{state.question}；已有证据 {len(state.evidence)} 条；"
                      f"缺失种类：{reflection_after.missing_kinds}；"
                      f"反思判定充分：{reflection_after.sufficient}"),
                state={"step_done_probability": _prob},
                run_id=(hooks["run_id"] if hooks else None),
                step_id=f"loop-round-{state.steps}", emit_fn=_emit)
            _ans = _dec_answer2(_sd, "step_done") or {}
            _step_done = {
                "probability": _ans.get("probability"),
                "backend": _sd["backend"], "heuristic": _sd["heuristic"],
                "reflection_sufficient": reflection_after.sufficient,
                "note": ("decider 与证据门一致" if (
                    (_ans.get("probability") or 0) >= 0.5)
                    == reflection_after.sufficient else
                    "decider 判定与证据门不一致，以证据门为准（不放行无据结论）")}
        except Exception:
            _step_done = {}
        _emit("reflection.round",
              {**_reflection_payload(state.steps, "after_tools",
                                     reflection_after, _decision),
               "evidence_delta": round_delta,
               "new_evidence_ids": added_all,
               "decider_step_done": _step_done,
               "next_gap": list(reflection_after.missing_kinds)},
              step_id=f"loop-round-{state.steps}")
        if round_span is not None:
            round_span.end(output={"evidence_delta": round_delta,
                                   "evidence_total": len(state.evidence),
                                   "tools": [r["tool"] for r in tool_results],
                                   "reflection": reflection_after.as_dict(),
                                   "reins": reins})
        if on_round is not None:
            try:
                on_round(state)
            except Exception:
                pass
        if hooks is not None:
            try:
                hooks["store"].save_checkpoint(
                    hooks["run_id"], "round_done",
                    {"round": state.steps, "loop_run_id": state.run_id,
                     "evidence_ids": [e["id"] for e in state.evidence],
                     "steps": state.steps, "cost_cny": round(state.cost_cny, 6)})
                _credits = 0.0
                if isinstance(planner, LLMPlanner):
                    _credits = float(planner.client.usage.get("qoder_credits") or 0)
                hooks["store"].settle_budget(
                    hooks["run_id"], credits_actual=_credits,
                    usage={"cost_cny": round(state.cost_cny, 6),
                           "tokens": "unavailable" if _credits else None,
                           "round": state.steps})
                _emit("budget.updated", {"round": state.steps,
                                         "cost_cny": round(state.cost_cny, 6),
                                         "qoder_credits": _credits})
            except Exception:
                pass
        if zero_streak >= config.no_evidence_patience:          # 缰绳3 证据增量
            stop_reason = "no_new_evidence"
            break
        if reins["cost_cap"]:
            stop_reason = "cost_cap"
            break
        if reflection_after.sufficient:
            stop_reason = "sufficient"
            break

    _trace("loop_stop", {"stop_reason": stop_reason, "steps": state.steps,
                         "evidence_count": len(state.evidence),
                         "cost_cny": round(state.cost_cny, 6),
                         "degraded": state.degraded,
                         "degrade_reason": state.degrade_reason or None})
    if trace_ctx is not None:                                   # 缰绳4 Critic 门禁 span/score
        with trace_ctx.span("critic_gate", as_type="guardrail", agent="Critic",
                            node="critic",
                            input={"evidence_count": len(state.evidence),
                                   "steps": state.steps}) as gsp:
            conclusion, gate, status = conclude_fn(state)
            gsp.set_output({"passed": gate.get("passed"),
                            "reasons": gate.get("reasons"),
                            "challenge_count": len(gate.get("challenges") or []),
                            "verdict": conclusion.get("verdict")})
            gsp.score("critic_pass", 1.0 if gate.get("passed") else 0.0,
                      comment="; ".join(gate.get("reasons") or [])[:200] or None)
            conf = conclusion.get("confidence")
            if isinstance(conf, (int, float)):
                gsp.score("conclusion_confidence", float(conf),
                          comment=f"verdict={conclusion.get('verdict')}")
    else:
        conclusion, gate, status = conclude_fn(state)
    _trace("critic_gate", {"passed": gate.get("passed"), "reasons": gate.get("reasons"),
                           "challenge_count": len(gate.get("challenges") or [])})
    loop_meta = {"mode": state.mode, "mode_label": "LLM 规划循环" if state.mode == "llm"
                 else "规则版循环（固定策略迭代取证，非 LLM 推理）",
                 "stop_reason": stop_reason, "steps": state.steps,
                 "max_steps": config.max_steps, "cost_cny": round(state.cost_cny, 6),
                 "cost_cap_cny": config.cost_cap(),
                 "within_budget": stop_reason in ("sufficient", "planner_finish"),
                 "degraded": state.degraded,
                 "degrade_reason": state.degrade_reason or None,
                 "tool_calls": state.tool_calls_total,
                 "evidence_count": len(state.evidence)}
    conclusion["loop"] = loop_meta
    if (state.payload or {}).get("root_run_id"):
        conclusion["root_run_id"] = state.payload["root_run_id"]
    # ---- 真实链路硬门（禁止瞬间/无据出答案）：独立来源与引用双门 ----
    # 门1：独立来源 <2 → 无论 conclude_fn 如何判定都拦截为证据不足。
    # 门2：断言引用——无有效引用的断言剥离为推测（critic.revision 留痕）；
    #      放行结论必须至少含 1 条带引用断言，剥离后覆盖率恒为 100%。
    _revisions = []
    _sources = state.independent_sources()
    if gate.get("passed") and len(_sources) < 2:
        _reason = f"独立证据来源 {len(_sources)} 个 < 2（硬门拦截）"
        gate = {**gate, "passed": False,
                "reasons": list(gate.get("reasons") or []) + [_reason]}
        conclusion["gate"] = gate
        status = "blocked_by_critic"
        _revisions.append({"action": "block_conclusion",
                           "detail": _reason})
    _valid_ids = {e["id"] for e in state.evidence}
    _raw_claims = [c for c in (conclusion.get("claims")
                               or state.llm_claims or [])
                   if isinstance(c, dict)]
    if not _raw_claims and conclusion.get("findings"):
        # 分析链结论断言承载于 findings（专家发现）：同口径派生断言
        _raw_claims = [{"kind": f.get("kind"), "agent": f.get("expert"),
                        "text": f.get("text"),
                        "evidence_ids": f.get("evidence_ids") or [],
                        "speculated": bool(f.get("speculated"))}
                       for f in conclusion["findings"]
                       if isinstance(f, dict)]
    _cited_claims, _stripped = [], []
    for _c in _raw_claims:
        _refs = [r for r in (_c.get("evidence_ids") or []) if r in _valid_ids]
        if _refs:
            _cited_claims.append({**_c, "evidence_ids": _refs,
                                  "speculated": False})
        else:
            _stripped.append({**_c, "evidence_ids": [],
                              "speculated": True, "label": "推测（无证据）"})
    _coverage_before = (round(len(_cited_claims) / len(_raw_claims), 3)
                        if _raw_claims else 0.0)
    if _stripped:
        conclusion["speculations"] = _stripped
        _revisions.append({
            "action": "strip_uncited_claims",
            "detail": f"{len(_stripped)} 条断言无有效证据引用，已剥离为推测"
                      "（不计入结论断言）",
            "stripped_texts": [str(s.get("text") or "")[:80]
                               for s in _stripped[:5]]})
    if gate.get("passed") and not _cited_claims:
        _reason = "结论断言缺少证据引用（无带引用断言，硬门拦截）"
        gate = {**gate, "passed": False,
                "reasons": list(gate.get("reasons") or []) + [_reason]}
        conclusion["gate"] = gate
        status = "blocked_by_critic"
        _revisions.append({"action": "block_conclusion", "detail": _reason})
    conclusion["claims"] = _cited_claims
    _cited_union = sorted({r for c in _cited_claims
                           for r in c["evidence_ids"]})
    conclusion["evidence_ids"] = _cited_union
    conclusion["citation_coverage"] = _coverage_before
    conclusion["citation_coverage_assertive"] = (
        1.0 if _cited_claims else 0.0)
    if not gate.get("passed"):
        if conclusion.get("verdict") not in (None, "insufficient_evidence"):
            conclusion["blocked_verdict"] = conclusion.get("verdict")
            conclusion["verdict"] = "insufficient_evidence"
            conclusion["verdict_label"] = "证据不足"
        conclusion["result_quality"] = "insufficient_evidence"
        if not any(r.get("action") == "block_conclusion" for r in _revisions):
            _revisions.append({
                "action": "block_conclusion",
                "detail": "Critic 门禁未通过，结论停在证据不足："
                          + "；".join(gate.get("reasons") or [])[:300]})
    elif _stripped:
        conclusion["result_quality"] = "partial"
        conclusion["coverage_downgrade"] = (
            f"剥离 {len(_stripped)} 条无引用断言后放行，"
            f"剥离前覆盖率 {_coverage_before}")
    else:
        conclusion.setdefault("result_quality", "verified")
    # 缺失清单：门禁原因 + 最终反思缺口 + 工具层缺失证据（事件明示缺什么）
    try:
        _final_reflection = reflect_fn(state)
    except Exception:
        _final_reflection = None
    _missing = []
    if not gate.get("passed"):
        _missing += list(gate.get("reasons") or [])
        if _final_reflection is not None:
            _missing += [f"缺证据种类：{k}"
                         for k in _final_reflection.missing_kinds]
        if len(_sources) < 2:
            _missing.append(f"独立证据来源（需 ≥2 个，当前 {len(_sources)} 个）")
        _missing += [str(m.get("reason") or m)
                     for m in state.missing_evidence]
        _missing += [str(m) for m in (conclusion.get("missing_items") or [])]
    _missing = list(dict.fromkeys(_missing))
    conclusion["missing"] = _missing
    if _missing:
        conclusion["missing_items"] = list(dict.fromkeys(
            list(conclusion.get("missing_items") or []) + _missing))
    # Critic 链路事件：质疑逐条 → 修正动作 → 终审汇总 → 结论发出
    _challenges = gate.get("challenges") or []
    for _ch in _challenges[:20]:
        if isinstance(_ch, dict):
            _emit("critic.challenge",
                  {"issue_type": _ch.get("issue_type"),
                   "severity": _ch.get("severity"),
                   "detail": str(_ch.get("detail") or "")[:300],
                   "target_claim": str(_ch.get("target_claim") or "")[:120],
                   "suggested_evidence":
                       str(_ch.get("suggested_evidence") or "")[:200],
                   "resolvable_by_refetch":
                       bool(_ch.get("resolvable_by_refetch")),
                   "execution_mode": state.mode})
    for _rev in _revisions:
        _emit("critic.revision", {**_rev, "execution_mode": state.mode})
    # 结论分节增量（回执四段契约）：claim 逐节（带置信度等级）+
    # gap 节（缺口+已尝试路线）+ risk 节（Critic 质疑风险标注），
    # 恒发三节。delta 在 critic.completed/conclusion.emitted 之前。
    from ..agent_thinking import grade_claim as _grade_claim
    from ..agent_thinking import overall_confidence as _overall_conf
    _ev_by_id = {e["id"]: e for e in state.evidence}
    _graded_claims = []
    for _c in _cited_claims[:10]:
        _extraction_only = bool(_c["evidence_ids"]) and all(
            (_ev_by_id.get(_eid) or {}).get("kind") == "web_extracted"
            or (_ev_by_id.get(_eid) or {}).get("quality_grade")
            == "web_extracted"
            for _eid in _c["evidence_ids"])
        _g = _grade_claim(
            required_complete=not _missing,
            independent_source_count=len(_sources),
            extraction_only=_extraction_only,
            cited_sample_count=len(_c["evidence_ids"]))
        _graded_claims.append({
            "text": str(_c.get("text") or "")[:500],
            "evidence_ids": _c["evidence_ids"],
            "level": _g["level"], "level_basis": _g["level_basis"]})
    _attempted_tools = sorted({r["tool"] for _rec in state.rounds
                               for r in (_rec.get("tool_results") or [])})
    _gap_items = [{"item": _m, "cause": f"缺{_m}（循环取证未补齐）",
                   "attempted_routes": [f"循环工具补查：{t}"
                                        for t in _attempted_tools],
                   "entry": ""}
                  for _m in _missing]
    _risk_items = [{"text": str(_ch.get("detail")
                                or _ch.get("reason") or "")[:300],
                    "severity": _ch.get("severity") or "medium"}
                   for _ch in _challenges]
    if not gate.get("passed") and not _graded_claims:
        _graded_claims = [{
            "text": "当前无法判断：证据不足以支撑方向性结论，"
                    "缺口与已尝试路线见缺口节",
            "evidence_ids": [], "level": "low",
            "level_basis": ["无带引用断言，不产方向判断"]}]
    _confidence = _overall_conf(
        _graded_claims, independent_source_count=len(_sources),
        citation_coverage=float(
            conclusion.get("citation_coverage_assertive") or 0),
        missing_count=len(_missing))
    _quality = ("verified" if gate.get("passed")
                and conclusion.get("result_quality") == "verified"
                and _confidence["level"] == "high" else "partial")
    _receipt = {"conclusion": {"claims": _graded_claims,
                               "gaps": _gap_items, "risks": _risk_items},
                "confidence": _confidence, "gaps": _gap_items,
                "touchpoints": {"input": 0, "approval": 0,
                                "auto_filled": 0}}
    _sec = 0
    for _gc in _graded_claims:
        _sec += 1
        _emit("conclusion.delta",
              {"section_index": _sec, "claim_text": _gc["text"],
               "evidence_ids": _gc["evidence_ids"],
               "section_kind": "claim", "claim": _gc, "items": [],
               "execution_mode": state.mode})
    _sec += 1
    _emit("conclusion.delta",
          {"section_index": _sec,
           "claim_text": ("证据缺口：" + "；".join(_missing)[:500]
                          if _missing else ""),
           "evidence_ids": [], "section_kind": "gap",
           "items": _gap_items, "missing": _missing,
           "execution_mode": state.mode})
    _sec += 1
    _emit("conclusion.delta",
          {"section_index": _sec, "claim_text": "",
           "evidence_ids": [], "section_kind": "risk",
           "items": _risk_items, "execution_mode": state.mode})
    _emit("critic.completed",
          {"passed": bool(gate.get("passed")),
           "reasons": gate.get("reasons") or [],
           "challenge_count": len(_challenges),
           "revision_count": len(_revisions),
           "independent_source_count": len(_sources),
           "independent_sources": _sources,
           "citation_coverage": _coverage_before,
           "citation_coverage_assertive":
               conclusion["citation_coverage_assertive"],
           "missing": _missing,
           "result_quality": conclusion.get("result_quality"),
           "execution_mode": state.mode})
    _first_tool = next((e for e in state.chain_events
                        if e["type"] == "tool.started"), None)
    _first_tool_latency = (_first_tool or {}).get("elapsed_ms")
    conclusion["real_chain"] = {
        "execution_mode": state.mode,
        "event_count": len(state.chain_events) + 1,
        "event_types": [e["type"] for e in state.chain_events]
                       + ["conclusion.emitted"],
        "first_tool_latency_ms": _first_tool_latency,
        "tool_call_count": state.tool_calls_total,
        "rounds": state.steps,
        "independent_source_count": len(_sources),
        "citation_coverage_assertive":
            conclusion["citation_coverage_assertive"],
        "events": state.chain_events,
    }
    loop_meta["execution_mode"] = state.mode
    loop_meta["first_tool_latency_ms"] = _first_tool_latency
    loop_meta["chain_event_count"] = len(state.chain_events) + 1
    _emit("conclusion.emitted",
          {"status": "concluded",
           "quality": _quality,
           "confidence": _confidence,
           "receipt": _receipt,
           "gaps": _gap_items, "risks": _risk_items,
           "verdict": conclusion.get("verdict"),
           "verdict_label": conclusion.get("verdict_label"),
           "execution_mode": state.mode,
           "evidence_ids": _cited_union,
           "claims": _graded_claims,
           "citation_coverage_assertive":
               conclusion["citation_coverage_assertive"],
           "independent_source_count": len(_sources),
           "missing": _missing, "stop_reason": stop_reason,
           "result_quality": conclusion.get("result_quality"),
           "tool_call_count": state.tool_calls_total,
           "steps": state.steps,
           "first_tool_latency_ms": _first_tool_latency})
    # 案例记忆：仅 Critic 通过的结论沉淀（失败推测不入长期记忆）
    if gate.get("passed") and conclusion.get("result_quality") in ("verified", "partial"):
        try:
            from ..cases import save_case_from_run
            save_case_from_run(state.payload.get("root_run_id") or state.run_id,
                               state.question,
                               keyword=(state.payload or {}).get("keyword", ""),
                               conclusion=str(conclusion.get("summary")
                                              or conclusion.get("verdict") or "")[:500],
                               verdict=conclusion.get("verdict"),
                               confidence=conclusion.get("confidence")
                               if isinstance(conclusion.get("confidence"), (int, float)) else None)
        except Exception:
            pass
    _trace("loop_conclusion", {"verdict": conclusion.get("verdict"),
                               "status": status, "loop": loop_meta})
    return {"conclusion": conclusion, "gate": gate, "status": status,
            "stop_reason": stop_reason, "loop": loop_meta}


# ---------------------------------------------------------------- 任务装配
def _build_task(task_kind, payload, config):
    """装配 (state, tools, planner, reflect_fn, conclude_fn)。"""
    run_id = payload.get("run_id") or f"loop-{uuid.uuid4().hex[:12]}"
    if task_kind == "analysis":
        from .analysis_chain import make_plan
        question = payload["question"]
        market = payload.get("market") or "both"
        budget = float(payload.get("budget_cny") or 10000)
        plan_pack = make_plan(question, market, budget)
        understanding = plan_pack["understanding"]
        needed = sorted({k for s in plan_pack["plan"]["sub_questions"]
                         for k in (s.get("evidence_types") or [])})
        state = LoopState(run_id, task_kind, question, payload)
        state.ctx.update({"keyword": understanding["keyword"], "market": market,
                          "budget_cny": budget,
                          "decision_type": understanding["decision_type"],
                          "products": [], "priced_count": 0, "product_count": 0})
        tools = build_analysis_tools()
        reflect = make_reflect_fn(needed, tools, extra_check=_analysis_extra_check)
        planner = _make_planner(tools, task_kind, config,
                                priority=ANALYSIS_PRIORITY, escalation=_analysis_escalation)
        state.mode = planner.mode
        return state, tools, planner, reflect, _conclude_analysis
    if task_kind == "hotspot":
        market = payload.get("market") or "all"
        keyword = payload.get("keyword") or ""
        question = payload.get("question") or f"热点解读（{market}）{keyword}".strip()
        state = LoopState(run_id, task_kind, question, payload)
        state.ctx.update({"market": market, "keyword": keyword, "hotspots": []})
        tools = build_hotspot_tools()
        reflect = make_reflect_fn(["hotspot", "trend", "brand"], tools)
        planner = _make_planner(tools, task_kind, config,
                                priority=["search_hotspots", "trend.lifecycle",
                                          "list_brands", "get_brand", "list_data_sources"])
        state.mode = planner.mode
        return state, tools, planner, reflect, _conclude_hotspot
    if task_kind == "support":
        text = payload["text"]
        state = LoopState(run_id, task_kind, text, payload)
        state.ctx.update({"text": text})
        tools = build_support_tools()
        reflect = make_reflect_fn(["triage", "playbook", "draft"], tools)
        planner = _make_planner(tools, task_kind, config,
                                priority=["triage_ticket", "support.policy_evidence",
                                          "support.draft"])
        state.mode = planner.mode
        return state, tools, planner, reflect, _conclude_support
    raise ValueError(f"未知循环任务类型：{task_kind}")


def _make_planner(tools, task_kind, config, priority=None, escalation=None,
                  client=None):
    if config.mode == "rule":
        return RulePlanner(tools, priority=priority, escalation=escalation)
    if client is None and not llm_config().enabled:
        return RulePlanner(tools, priority=priority, escalation=escalation)
    planner = LLMPlanner(tools, task_kind, config, client=client)
    planner.fallback = RulePlanner(tools, priority=priority, escalation=escalation)
    return planner


# ---------------------------------------------------------------- 持久化与入口
def ensure_loop_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS loop_runs(
        id TEXT PRIMARY KEY, task_kind TEXT, question TEXT, status TEXT,
        mode TEXT, stop_reason TEXT, steps INTEGER, max_steps INTEGER,
        cost_cny REAL, cost_cap_cny REAL, rounds_json TEXT,
        evidence_json TEXT, conclusion_json TEXT, gate_json TEXT,
        error TEXT, created_at TEXT, finished_at TEXT)""")
    # D2：root_run_id 由 payload 弱回挂升为结构化列（迁移式补列，
    # SQLite/PG 双口径：PRAGMA table_info 经 db 适配层翻译）。
    cols = {r[1] for r in c.execute("PRAGMA table_info(loop_runs)").fetchall()}
    if "root_run_id" not in cols:
        c.execute("ALTER TABLE loop_runs ADD COLUMN root_run_id TEXT")
    c.commit()
    c.close()


def _loop_write(run_id, **kw):
    ensure_loop_schema()
    c = db.conn()
    sets, vals = [], []
    for k, v in kw.items():
        sets.append(f"{k}=?")
        vals.append(v)
    vals.append(run_id)
    c.execute(f"UPDATE loop_runs SET {', '.join(sets)} WHERE id=?", vals)
    c.commit()
    c.close()


def _persist_rounds(state):
    _loop_write(state.run_id, steps=state.steps, cost_cny=round(state.cost_cny, 6),
                rounds_json=json.dumps(_jsonable(state.rounds), ensure_ascii=False),
                evidence_json=json.dumps(_jsonable(state.evidence), ensure_ascii=False))


def _execute(state, tools, planner, reflect, conclude, config):
    from ..observability import start_trace
    trace_ctx = start_trace(state.run_id, name=f"loop-{state.task_kind}",
                            metadata={"task_kind": state.task_kind, "mode": state.mode},
                            executor=state.mode,
                            model=(planner.client.usage.get("model")
                                   if isinstance(planner, LLMPlanner) else "rule-engine"))
    t0 = time.time()
    try:
        from ..observability import activate
        with activate(trace_ctx):  # LLM generation 自动归属本 trace
            result = run_loop_core(state, tools, planner, reflect, conclude, config,
                                   trace_ctx=trace_ctx, on_round=_persist_rounds)
    except Exception as e:
        trace_ctx.end(status="failed", output={"error": f"{type(e).__name__}: {e}"})
        _loop_write(state.run_id, status="failed",
                    error=f"{type(e).__name__}: {str(e)[:300]}", finished_at=_now())
        _finish_root_run(state, result_status="failed",
                         stop_reason="loop_failed")
        raise
    duration_ms = int((time.time() - t0) * 1000)
    result["duration_ms"] = duration_ms
    trace_ctx.end(status=result["status"],
                  output={"verdict": result["conclusion"].get("verdict"),
                          "stop_reason": result["stop_reason"]})
    _loop_write(state.run_id, status=result["status"], mode=state.mode,
                stop_reason=result["stop_reason"], steps=state.steps,
                cost_cny=round(state.cost_cny, 6),
                rounds_json=json.dumps(_jsonable(state.rounds), ensure_ascii=False),
                evidence_json=json.dumps(_jsonable(state.evidence), ensure_ascii=False),
                conclusion_json=json.dumps(_jsonable(result["conclusion"]), ensure_ascii=False),
                gate_json=json.dumps(_jsonable(result["gate"]), ensure_ascii=False),
                finished_at=_now())
    _emit_conclusion_to_root(state, result)
    _finish_root_run(state, result_status=result["status"],
                     stop_reason=result["stop_reason"])
    return result


def _create_run_row(state, config):
    ensure_loop_schema()
    c = db.conn()
    c.execute(
        "INSERT INTO loop_runs(id,task_kind,question,status,mode,stop_reason,steps,"
        "max_steps,cost_cny,cost_cap_cny,rounds_json,evidence_json,conclusion_json,"
        "gate_json,error,created_at,finished_at,root_run_id)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (state.run_id, state.task_kind, state.question, "running", state.mode,
         None, 0, config.max_steps, 0.0, config.cost_cap(), "[]", "[]", None, None,
         None, _now(), None, (state.payload or {}).get("root_run_id")))
    c.commit()
    c.close()


def _ensure_root_run(state, config):
    """D2/D6 联动：loop 启动前关联统一 Run。

    payload 已带 root_run_id（Supervisor 等上游已建 Run）时直接用；
    直跑路径（/api/loop/* 等）未带时在此建统一 Run
    （trigger_source=loop_internal 已登记口径）、迁移到 running 并
    由 loop 自持租约（防协调器把该 Run 当普通任务重复派发），
    loop 的取消从此可经统一 commands 路径（agent_controls）发出、
    在轮次边界经统一查询生效。建 Run 失败时不静默假装关联：
    payload.root_run_error 留痕，loop 按旧弱回挂口径继续（直跑
    取消入口随之不可用，属明示降级）。
    """
    if (state.payload or {}).get("root_run_id"):
        return state.payload["root_run_id"]
    try:
        from .. import agent_run_store as _store
        owner = str((state.payload or {}).get("owner_id") or "loop_direct")
        _task_id, run_id = _store.create_task_run(owner, {
            "instruction": str(state.question or state.task_kind)[:2000],
            "trigger_source": "loop_internal",
            "budget": {
                "max_steps": int(config.max_steps),
                "max_tool_calls": int(config.max_steps) * 2 + 10,
                "max_credits": max(12.0, float(config.max_steps) * 0.5 + 1.0),
                "max_wall_seconds": int(config.wall_cap_s()) + 60,
            }})
        state.payload["root_run_id"] = run_id
        _store.transition(run_id, "planning")
        _store.transition(run_id, "running")
        token = _store.acquire_lease(run_id, f"loop:{state.run_id}",
                                     ttl_s=int(config.wall_cap_s()) + 120)
        state._root_owned = True
        state._root_lease_token = token
        return run_id
    except Exception as e:
        state.payload["root_run_error"] = f"{type(e).__name__}: {str(e)[:200]}"
        return None


def _finish_root_run(state, result_status=None, stop_reason=None):
    """loop 自建统一 Run 的终态对账：与 loop_runs 终态一致落 runs。

    仅处理 _ensure_root_run 自建的 Run（上游传入的 root_run_id 由
    上游执行线收尾，本函数不越权）。取消中 → finalize_cancel；
    其余 → completed/failed 迁移后释放租约。
    """
    if not getattr(state, "_root_owned", False):
        return
    run_id = (state.payload or {}).get("root_run_id")
    if not run_id:
        return
    try:
        from .. import agent_run_store as _store
        run = _store.get_run(run_id) or {}
        status = run.get("run_status") or ""
        token = getattr(state, "_root_lease_token", None)
        if status == "cancelling" or stop_reason == "cancelled":
            try:
                _store.release_lease(run_id, token)
            except Exception:
                pass
            from .. import agent_controls
            agent_controls.finalize_cancel(run_id, actor="loop_engine",
                                           reason="cancelled_by_user")
            return
        if status == "running":
            target = "failed" if result_status == "failed" else "completed"
            try:
                _store.transition(run_id, target, fencing_token=token,
                                  stop_reason=stop_reason or target)
            except Exception:
                pass
        try:
            _store.release_lease(run_id, token)
        except Exception:
            pass
    except Exception:
        pass


def _emit_conclusion_to_root(state, result):
    """D2 双写对账点：结论摘要回写统一 Run 事件（agent_events）。

    loop_runs 仍是轮次/证据/结论明细真源；统一 Run 侧只落摘要事件
    （loop.concluded），对账以 loop_run_id + status + verdict 核对。
    """
    run_id = (state.payload or {}).get("root_run_id")
    if not run_id:
        return
    try:
        from .. import agent_events
        conclusion = result.get("conclusion") or {}
        agent_events.emit(run_id, "loop.concluded", {
            "loop_run_id": state.run_id,
            "task_kind": state.task_kind,
            "status": result.get("status"),
            "stop_reason": result.get("stop_reason"),
            "verdict": conclusion.get("verdict"),
            "rounds": len(state.rounds or []),
            "evidence_count": len(state.evidence or []),
            "cost_cny": round(state.cost_cny, 6),
        }, agent_role="LoopEngine")
    except Exception:
        pass


def run_loop_task(task_kind, payload, config=None):
    """同步执行一类循环任务，返回完整运行记录（服务入口）。

    payload 可带 root_run_id 关联 Agent-first 统一根 Run（旧入口收敛，
    方案 §6.1）：loop_runs 记录经 conclusion.root_run_id 可回溯根运行。
    """
    config = config or LoopConfig()
    state, tools, planner, reflect, conclude = _build_task(task_kind, payload, config)
    if (payload or {}).get("root_run_id"):
        state.payload["root_run_id"] = payload["root_run_id"]
    _ensure_root_run(state, config)
    _create_run_row(state, config)
    _execute(state, tools, planner, reflect, conclude, config)
    return get_loop_run(state.run_id)


def run_loop_custom(tools, planner, reflect_fn, conclude_fn, config=None,
                    task_kind="custom", question="", payload=None, run_id=None):
    """自定义工具集循环（评测/测试注入点，缰绳与 trace 同正式路径）。"""
    config = config or LoopConfig()
    state = LoopState(run_id or f"loop-{uuid.uuid4().hex[:12]}", task_kind,
                      question, payload or {})
    state.mode = planner.mode
    _ensure_root_run(state, config)
    _create_run_row(state, config)
    _execute(state, tools, planner, reflect_fn, conclude_fn, config)
    return get_loop_run(state.run_id)


def start_loop_task(task_kind, payload, config=None, wait=False):
    """启动循环任务：wait=False 后台执行立即返回 run_id（前端轮询）。"""
    config = config or LoopConfig()
    state, tools, planner, reflect, conclude = _build_task(task_kind, payload, config)
    if (payload or {}).get("root_run_id"):
        state.payload["root_run_id"] = payload["root_run_id"]
    _ensure_root_run(state, config)
    _create_run_row(state, config)
    if wait:
        _execute(state, tools, planner, reflect, conclude, config)
        return get_loop_run(state.run_id)

    # actor 传播（桥接守卫）：后台线程须继承发起请求的登录操作者，
    # 否则非 owner 的循环会以 system 身份绕过 Muse 桥接所有者守卫。
    # 用 copy_context 整体传播（actor + 观测 trace 上下文一并继承）。
    import contextvars
    _ctx = contextvars.copy_context()

    def _bg():
        try:
            _execute(state, tools, planner, reflect, conclude, config)
        except Exception:
            pass  # 失败已落库（status=failed），轮询可见

    threading.Thread(target=lambda: _ctx.run(_bg), daemon=True).start()
    return {"run_id": state.run_id, "task_kind": task_kind, "status": "running",
            "mode": state.mode,
            "root_run_id": (state.payload or {}).get("root_run_id")}


def get_loop_run(run_id):
    ensure_loop_schema()
    c = db.conn()
    row = c.execute("SELECT * FROM loop_runs WHERE id=?", (run_id,)).fetchone()
    c.close()
    if not row:
        return None
    cols = ["id", "task_kind", "question", "status", "mode", "stop_reason",
            "steps", "max_steps", "cost_cny", "cost_cap_cny", "rounds_json",
            "evidence_json", "conclusion_json", "gate_json", "error",
            "created_at", "finished_at", "root_run_id"]
    # SELECT * 列序以表结构为准：按行键读取（PG/SQLite 同口径）
    try:
        d = {k: row[k] for k in row.keys()}
    except Exception:
        d = dict(zip(cols, row))

    def _load(v, default):
        try:
            return json.loads(v) if v else default
        except Exception:
            return default

    return {"run_id": d["id"], "task_kind": d["task_kind"],
            "task_label": TASK_LABELS.get(d["task_kind"], d["task_kind"]),
            "question": d["question"], "status": d["status"], "mode": d["mode"],
            "stop_reason": d["stop_reason"], "steps": d["steps"],
            "max_steps": d["max_steps"], "cost_cny": d["cost_cny"],
            "cost_cap_cny": d["cost_cap_cny"],
            "rounds": _load(d["rounds_json"], []),
            "evidence": _load(d["evidence_json"], []),
            "conclusion": _load(d["conclusion_json"], None),
            "gate": _load(d["gate_json"], None), "error": d["error"],
            "root_run_id": d.get("root_run_id"),
            "created_at": d["created_at"], "finished_at": d["finished_at"]}


def list_loop_runs(limit=20, task_kind=None):
    ensure_loop_schema()
    c = db.conn()
    if task_kind:
        rows = c.execute(
            "SELECT id,task_kind,question,status,mode,stop_reason,steps,cost_cny,"
            "created_at,root_run_id FROM loop_runs WHERE task_kind=?"
            " ORDER BY created_at DESC LIMIT ?",
            (task_kind, int(limit))).fetchall()
    else:
        rows = c.execute(
            "SELECT id,task_kind,question,status,mode,stop_reason,steps,cost_cny,"
            "created_at,root_run_id FROM loop_runs ORDER BY created_at DESC LIMIT ?",
            (int(limit),)).fetchall()
    c.close()
    return [{"run_id": r[0], "task_kind": r[1], "question": r[2], "status": r[3],
             "mode": r[4], "stop_reason": r[5], "steps": r[6], "cost_cny": r[7],
             "created_at": r[8], "root_run_id": r[9]} for r in rows]


def build_replay(run_id):
    """轨迹回放：以 trace_events 为源逐轮展开（与轮次落库互校）。"""
    from ..observability import replay as trace_replay
    run = get_loop_run(run_id)
    if run is None:
        return None
    rep = trace_replay(run_id)
    rounds, stop, gate, conclusion_ev = [], None, None, None
    for ev in rep["events"]:
        if ev["event_type"] == "loop_round":
            rounds.append(ev["payload"])
        elif ev["event_type"] == "loop_stop":
            stop = ev["payload"]
        elif ev["event_type"] == "critic_gate":
            gate = ev["payload"]
        elif ev["event_type"] == "loop_conclusion":
            conclusion_ev = ev["payload"]
    return {"run_id": run_id, "task_kind": run["task_kind"], "status": run["status"],
            "mode": run["mode"], "stop_reason": run["stop_reason"],
            "trace_id": rep["trace_id"], "rounds": rounds,
            "rounds_from_store": run["rounds"],
            "stop": stop, "gate": gate, "conclusion_event": conclusion_ev,
            "conclusion": run["conclusion"],
            "events_total": rep["total"],
            "evidence_growth": [{"round": r.get("round"),
                                 "delta": r.get("evidence_delta"),
                                 "total": r.get("evidence_total")} for r in rounds]}


def loop_node(state: dict) -> dict:
    """LangGraph 节点签名接入点：骨架节点内同步跑深度分析循环。

    骨架（pipeline_graph）无需改动即可在节点中调用本函数；
    state 需含 question，可选 market/budget_cny/max_steps/max_cost_cny。
    """
    config = LoopConfig(max_steps=int(state.get("max_steps") or DEFAULT_MAX_STEPS),
                        max_cost_cny=state.get("max_cost_cny"),
                        mode=state.get("loop_mode") or "auto")
    run = run_loop_task("analysis",
                        {"question": state["question"],
                         "market": state.get("market") or "both",
                         "budget_cny": state.get("budget_cny") or 10000},
                        config=config)
    return {**state, "loop_run_id": run["run_id"], "loop_status": run["status"],
            "loop_conclusion": run["conclusion"], "loop_rounds": run["rounds"],
            "loop_stop_reason": run["stop_reason"]}
