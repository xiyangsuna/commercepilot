"""Agent 执行层（企业级 P0-6 重构）。

双实现：
- RuleExecutor：确定性规则执行器（无 key 默认、LLM 失败降级目标），
  数值全部来自纯 Python 服务层。
- LLMExecutor：LLM 主导推理——经 function calling 调用权限域内工具
  取证（工具执行走 tools_robust 健壮层：权限/超时/重试/审计），
  再输出结构化结论。数值结论只来自工具返回的确定性结果：输出 data
  由工具结果组装，LLM 不写数值；断言经证据引用校验，无有效引用
  降级为推测。超时/成本超限/输出不合规 → 降级规则结果并明示
  degraded 与原因，绝不冒充 LLM 已执行。

OpenAISDKExecutor 保留为 LLMExecutor 的兼容别名（旧名）。
"""
import json
import os
os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
from abc import ABC, abstractmethod
from pydantic import BaseModel, Field
from typing import Optional

from ..config import llm_config, llm_status


class ExpertOutput(BaseModel):
    agent: str
    conclusion: str
    evidence: list = []
    data: dict = {}
    guardrail_tripped: bool = False
    handoff_path: Optional[list] = None
    # 企业级 P0-6 新增：执行模式明示与用量计量
    executor: str = "rule"                 # rule | llm
    degraded: bool = False                 # LLM 失败降级规则结果时为 True
    degrade_reason: Optional[str] = None
    claims: list = []                      # [{text, evidence_ids, speculated}]
    usage: dict = {}                       # token/成本/耗时/重试/工具调用


class AgentExecutor(ABC):
    name = "base"
    @abstractmethod
    def run_expert(self, agent_name: str, task: dict) -> ExpertOutput: ...


class RuleExecutor(AgentExecutor):
    """确定性规则执行器：无 key 完整跑通，数值全部来自纯 Python 服务层。"""
    name = "rule"
    def run_expert(self, agent_name, task):
        from . import nodes
        fn = nodes.RULE_HANDLERS[agent_name]
        out = fn(task)
        out.executor = "rule"
        return out


class DraftClaim(BaseModel):
    text: str = ""
    evidence_ids: list = Field(default_factory=list)


class LLMExpertDraft(BaseModel):
    """LLM 结构化输出契约：结论 + 带证据引用的断言 + 风险提示。"""
    conclusion: str = ""
    claims: list[DraftClaim] = Field(default_factory=list)
    risk_notes: list = Field(default_factory=list)


AGENT_ROLES = {
    "Scout": "数据源与证据侦察专家：盘点数据源连接状态，定位可用证据池",
    "Trend": "热点趋势专家：判断热点速度、佐证强度与品类机会窗口",
    "Brand": "品牌竞争专家：分析品牌声量份额（SOV）与竞品格局",
    "Selector": "选品专家：基于五维评分与利润测算给出 Go/No-Go 判断",
    "Support": "客服专家：工单分流并起草合规回复（草稿须人工审批后发送）",
    "Reporter": "报告专家：汇总各专家结论与证据成运营报告要点",
    "Supervisor": "运营主管：综合各专家结论做决策建议",
}


def _trim(obj, limit=6000):
    s = json.dumps(obj, ensure_ascii=False, default=str)
    return s if len(s) <= limit else s[:limit] + "…(截断)"


def _extract_evidence(tool_name, value, pool):
    """从工具结果提取证据条目并赋稳定 id（供 LLM 断言引用）。"""
    def add(source, title, url="", is_demo=True, eid=None):
        eid = eid or f"ev-{tool_name}-{len(pool) + 1}"
        if any(e["id"] == eid for e in pool):
            return
        pool.append({"id": eid, "source": source, "title": title,
                     "url": url, "is_demo": is_demo})
    if tool_name == "search_hotspots" and isinstance(value, list):
        for h in value:
            hid = h.get("id") or h.get("topic", "")
            add("热点引擎", f"热点「{h.get('topic','')}」速度 {h.get('velocity','')}"
                f" 佐证 {h.get('corroboration_score','')}",
                is_demo=bool(h.get("is_demo", True)), eid=f"ev-hotspot-{hid}")
            for e in (h.get("evidence") or [])[:1]:
                add(e.get("source", "热点证据"), e.get("title", ""),
                    e.get("url", ""), bool(e.get("is_demo", True)))
    elif tool_name == "list_data_sources" and isinstance(value, dict):
        items = value.get("items") or []
        connected = sum(1 for s in items if s.get("status") == "connected")
        add("数据源注册表", f"数据源 {len(items)} 个，已连接 {connected} 个",
            is_demo=False, eid="ev-sources-1")
    elif tool_name == "list_brands" and isinstance(value, dict):
        for b in (value.get("items") or [])[:5]:
            add("品牌库", f"{b.get('name','')} SOV {b.get('sov', 0):.1%}",
                is_demo=bool(b.get("is_demo", True)),
                eid=f"ev-brand-{b.get('name','')}")
    elif tool_name == "get_brand" and isinstance(value, dict) and value:
        add("品牌库", f"{value.get('name','')} 品牌详情",
            is_demo=bool(value.get("is_demo", True)), eid="ev-brand-detail")
    elif tool_name == "analyze_selection" and isinstance(value, dict):
        demo = bool(value.get("fallback_demo", True))
        for i, c in enumerate((value.get("candidates") or [])[:5]):
            add("选品分析", f"{c.get('name','')} 总分 {c.get('total_score','')}"
                f" 判定 {c.get('verdict','')}", is_demo=demo,
                eid=f"ev-selection-{i + 1}")
        band = value.get("price_band") or {}
        if band:
            add("价格带", f"价格带中位 ¥{band.get('median')}（样本 {band.get('count')}）",
                is_demo=demo, eid="ev-price-band")
    elif tool_name == "calc_profit" and isinstance(value, dict):
        add("利润测算", f"单件利润 ¥{value.get('profit')} 毛利率 {value.get('margin')}",
            is_demo=False, eid="ev-profit-1")
    elif tool_name == "triage_ticket" and isinstance(value, dict):
        for pid in value.get("policy_ids") or []:
            add("政策库", pid, is_demo=False, eid=f"ev-policy-{pid}")


def _assemble_data(tool_name, value, data):
    """data 由工具结果组装（确定性数值来源，LLM 不写数值）。"""
    if tool_name == "search_hotspots":
        data["hotspots"] = value
    elif tool_name == "list_data_sources" and isinstance(value, dict):
        items = value.get("items") or []
        data["source_count"] = len(items)
        data["sources"] = items
    elif tool_name == "list_brands" and isinstance(value, dict):
        data["brands"] = (value.get("items") or [])[:5]
    elif tool_name == "get_brand":
        data["brand"] = value
    elif tool_name == "analyze_selection" and isinstance(value, dict):
        data["selection"] = value.get("candidates") or []
        data["selection_meta"] = {k: value.get(k) for k in
                                  ("keyword", "market", "data_status",
                                   "fallback_demo", "price_band", "factory_price")}
    elif tool_name == "calc_profit":
        data["profit"] = value
    elif tool_name == "triage_ticket":
        data["triage"] = value


class LLMExecutor(AgentExecutor):
    """LLM 主导执行器：推理 + 工具取证 + 结构化输出 + 降级明示。"""
    name = "llm"

    def __init__(self, client=None):
        if client is not None:
            self._client = client
        else:
            from .llm_client import LLMClient
            self._client = LLMClient(llm_config())

    # -- 降级 --
    def _degrade(self, agent_name, task, reason):
        out = RuleExecutor().run_expert(agent_name, task)
        out.executor = "rule"
        out.degraded = True
        out.degrade_reason = reason
        out.usage = dict(self._client.usage)
        self._record_ledger(agent_name, task, out)
        return out

    def _record_ledger(self, agent_name, task, out):
        """用量落成本台账（经营复盘消费）；台账失败不阻断运行。"""
        try:
            from .llm_client import record_usage
            record_usage(task.get("run_id"), agent_name, out.usage or {},
                         degraded=out.degraded,
                         degrade_reason=out.degrade_reason)
        except Exception:
            pass

    def _system_prompt(self, agent_name):
        role = AGENT_ROLES.get(agent_name, "电商运营专家")
        return (
            f"你是电商运营团队的 {agent_name}（{role}）。\n"
            "工作方式：先用工具取证（可多轮调用），再基于工具返回的证据下结论。\n"
            "硬性规则：\n"
            "1. 数值（分数/价格/利润/速度等）只能来自工具返回结果，禁止编造或改写数字；\n"
            "2. 每条断言必须引用证据 id（工具结果中标注的 ev-* id），无证据的判断不要写成断言；\n"
            "3. 最终只输出 JSON：{\"conclusion\": \"一句话结论\", "
            "\"claims\": [{\"text\": \"断言\", \"evidence_ids\": [\"ev-...\"]}], "
            "\"risk_notes\": [\"风险提示\"]}，不要输出 JSON 之外的文字。")

    def run_expert(self, agent_name, task):
        from .llm_client import LLMError
        from .tools_registry import build_openai_tool_schemas, call_tool_robust
        from .guardrails import validate_claims
        from ..structured import validate_and_repair

        client = self._client
        client.reset_usage()
        if not client.enabled:
            return self._degrade(agent_name, task, "未配置 LLM（规则模式）")

        tools = build_openai_tool_schemas(agent_name)
        evidence_pool = []
        data = {}
        # Reporter 等无工具场景：任务自带证据入池
        for i, e in enumerate(task.get("evidence") or []):
            eid = e.get("id") or f"ev-task-{i + 1}"
            evidence_pool.append({"id": eid, "source": e.get("source", "任务证据"),
                                  "title": e.get("title", ""), "url": e.get("url", ""),
                                  "is_demo": bool(e.get("is_demo", True))})
        # 上下文接线（agent-mapping-closure A）：组装文本（静态前缀+
        # 状态栏+净化压缩证据）真实进入模型请求，替代裸任务截断。
        from ..context import assemble_context, build_llm_messages, render_bounded
        _question = str(task.get("question") or task.get("task") or task.get("goal") or "")
        _ev_for_ctx = [{"id": e["id"], "kind": e.get("kind"),
                        "title": e.get("title", ""),
                        "value": e.get("value", ""),
                        "is_demo": e.get("is_demo")} for e in evidence_pool]
        _assembled = assemble_context(
            _question, _ev_for_ctx,
            state={"rounds": 0, "data_status": task.get("data_status", "unknown")})
        _task_text, _ = render_bounded(task, char_budget=3000)
        messages = build_llm_messages(
            _assembled, system_suffix=self._system_prompt(agent_name),
            extra_user=(f"任务详情：{_task_text}\n"
                        "请先调用工具取证（工具结果会标注证据 id），证据齐备后输出 JSON 结论。"))
        draft = None
        try:
            rounds = client.config.max_tool_rounds
            for rnd in range(rounds + 1):
                last_round = rnd == rounds
                out = client.chat_json(messages, tools=None if last_round else tools)
                if out["tool_calls"] and not last_round:
                    messages.append({"role": "assistant", "content": out["content"] or "",
                                     "tool_calls": [
                                         {"id": tc["id"], "type": "function",
                                          "function": {"name": tc["name"],
                                                       "arguments": json.dumps(tc["arguments"], ensure_ascii=False)}}
                                         for tc in out["tool_calls"]]})
                    for tc in out["tool_calls"]:
                        res = call_tool_robust(tc["name"], agent=agent_name,
                                               run_id=task.get("run_id"),
                                               **(tc["arguments"] or {}))
                        if res.ok:
                            _extract_evidence(tc["name"], res.value, evidence_pool)
                            _assemble_data(tc["name"], res.value, data)
                            payload = {"ok": True, "value": res.value,
                                       "evidence_ids": [e["id"] for e in evidence_pool],
                                       "degraded": res.degraded}
                        else:
                            payload = {"ok": False, "error": res.error or res.degradation_reason}
                        # 工具结果入口统一净化+结构感知压缩（替代硬截断）
                        _payload_text, _pinfo = render_bounded(payload)
                        messages.append({"role": "tool", "tool_call_id": tc["id"],
                                         "content": _payload_text})
                    continue
                # 最终输出：结构化校验
                parsed = out.get("json")
                if parsed is None:
                    return self._degrade(agent_name, task, "LLM 未输出结构化结论")
                checked = validate_and_repair(parsed, LLMExpertDraft,
                                              schema_name="LLMExpertDraft")
                if not checked.ok or not checked.value.conclusion:
                    return self._degrade(
                        agent_name, task,
                        f"LLM 输出结构不合规（修正后仍失败）：{checked.errors[:2]}")
                draft = checked.value
                break
        except LLMError as e:
            return self._degrade(agent_name, task, str(e))
        except Exception as e:
            return self._degrade(agent_name, task, f"LLM 执行异常：{type(e).__name__}: {e}")

        if draft is None:
            return self._degrade(agent_name, task, "LLM 工具轮次耗尽未产出结论")

        # 断言证据引用校验（无有效引用 → 推测降级）
        claims_in = [c.model_dump() for c in draft.claims]
        validated = validate_claims(claims_in, [e["id"] for e in evidence_pool])
        claims = validated["claims"]
        cited = set(validated["cited_evidence_ids"])
        evidence = [e for e in evidence_pool if e["id"] in cited] or evidence_pool[:5]
        data["claims_downgraded"] = validated["downgraded"]
        # 引用覆盖率门禁：低于阈值 → 结论降级 partial（方案 §8.2）
        try:
            from ..context import assemble_context as _ac, coverage_gate as _cg
            _gate = _cg(claims, _ac(_question, _ev_for_ctx,
                                    state={"rounds": 0}))
            data["citation_coverage"] = _gate["citation_coverage"]
            data["result_quality"] = "verified" if _gate["passed"] else "partial"
            if not _gate["passed"]:
                data["coverage_downgrade"] = _gate["note"]
        except Exception:
            pass
        if draft.risk_notes:
            data["risk_notes"] = draft.risk_notes

        out = ExpertOutput(
            agent=agent_name, conclusion=draft.conclusion, evidence=evidence,
            data=data, claims=claims, executor="llm",
            usage=dict(client.usage))
        if agent_name == "Support":
            self._finalize_support(out, task, draft)
        self._record_ledger(agent_name, task, out)
        return out

    def _finalize_support(self, out, task, draft):
        """客服：LLM 草稿经护栏后由确定性服务建工单（审批流不变）。"""
        from .guardrails import apply_guardrail
        from ..services.support import DRAFTS, classify, make_ticket
        text = task.get("support_text") or "我的包裹到哪了？想查一下物流"
        tri = out.data.get("triage")
        if not tri:
            cat, hits, pols, path = classify(text)
            tri = {"category": cat, "matched_rules": hits,
                   "policy_ids": pols, "handoff_path": path}
        rule_draft = DRAFTS[tri["category"]]
        llm_draft = "；".join(c.text for c in draft.claims if c.text) or draft.conclusion
        final, tripped, _reasons = apply_guardrail(llm_draft, rule_draft)
        ticket = make_ticket(text, draft_override=final)
        out.data["ticket"] = ticket
        out.data["triage"] = tri
        out.guardrail_tripped = tripped
        out.handoff_path = tri.get("handoff_path")
        if tripped:
            out.conclusion = (f"工单已分流为 {tri['category']}，LLM 草稿触发护栏，"
                              "已降级为规则草稿待人工审批。")
        else:
            out.conclusion = (f"工单已分流为 {tri['category']}，LLM 草稿已生成，"
                              "待人工审批后发送。")


class OpenAISDKExecutor(LLMExecutor):
    """兼容别名：旧 OpenAI Agents SDK 执行器名，现由 LLMExecutor 实现。"""


def get_executor(client=None) -> AgentExecutor:
    if client is not None:
        return LLMExecutor(client=client)
    if llm_config().enabled:
        return LLMExecutor()
    return RuleExecutor()


def executor_status() -> dict:
    """供 API/界面明示当前执行模式（规则模式/LLM 模式）。"""
    st = llm_status()
    st["executor"] = "llm" if st["enabled"] else "rule"
    return st
