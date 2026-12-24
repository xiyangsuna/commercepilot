"""本地 Responses 路由层（生产化 P0 mock 路由，P1 方案 §1.10）。

Codex 的 Responses provider 位由宿主确定性薄层占位：意图路由 →
update_plan 拆解 → delegate_qoder 调度 → 核对证据收尾。推理与工具
执行全部经 delegate 挂靠 Qoder CLI 模型；本层 reasoning 文案明示
委托关系，不冒充模型推理。原生 Responses provider direct 接受度
未验（等 key），接入后本层退役。

防循环护栏（P0 事故平移）：每 turn delegate ≤3 次；工具结果解析
走 tool_result_parser 单点，解析失败诚实收尾绝不静默重试；护栏
命中落 delegate_guardrail_tripped 事件。请求体 tools 全量记录供
工具集断言（验收门②）。
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import engine_switch, tool_result_parser

router = APIRouter()

MAX_DELEGATE_PER_TURN = 3

_toolset_lock = threading.Lock()
_toolset_records: list[dict] = []
_turn_delegate_counts: dict[str, int] = {}


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def toolset_log_path() -> str:
    from .config_render import data_root
    return os.path.join(data_root(), "router-requests.jsonl")


def record_toolset(thread_id: str, run_id: str, tools: list) -> None:
    names = extract_tool_names(tools)
    rec = {"ts": time.time(), "thread_id": thread_id, "run_id": run_id,
           "tools": names}
    with _toolset_lock:
        _toolset_records.append(rec)
        del _toolset_records[:-200]
        try:
            path = toolset_log_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass


def extract_tool_names(tools) -> list[str]:
    names: list[str] = []
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        if t.get("type") == "namespace":
            for inner in t.get("tools") or []:
                names.append(f"{t.get('name')}.{inner.get('name')}")
        else:
            names.append(str(t.get("name") or t.get("type")))
    return names


def expected_mcp_tools() -> set:
    """预期 MCP 清单（P1b 六 server 全量，registry 单一事实源）。"""
    from ..mcp_servers import registry
    return registry.expected_mcp_tool_names()


# 兼容旧引用（P1a 六工具清单已由 registry 全量取代）
EXPECTED_MCP_TOOLS = {
    "mcp__selection.analyze_selection", "mcp__selection.calc_profit",
    "mcp__selection.list_data_sources", "mcp__hotspots.search_hotspots",
    "mcp__selection.get_brand", "mcp__delegate.delegate_qoder",
}
HARMLESS_BUILTINS = {
    "update_plan", "list_mcp_resources", "list_mcp_resource_templates",
    "read_mcp_resource", "message_user.request_user_input",
}
FORBIDDEN_SUBSTRINGS = ("shell", "exec", "apply_patch", "patch",
                        "web_search", "spawn_agent", "command", "file",
                        "image", "computer", "browser")


def toolset_assertion(records: list[dict] | None = None) -> dict:
    recs = records if records is not None else list(_toolset_records)
    seen = [r["tools"] for r in recs if r.get("tools")]
    flat = sorted({n for names in seen for n in names})
    expected = expected_mcp_tools()
    # forbidden 只针对未登记工具：已登记域工具名含 browser 等子串
    # （browser_open_page 等上架域执行通道）属合法工具面，不误杀。
    forbidden = [n for n in flat
                 if n not in expected and n not in HARMLESS_BUILTINS
                 and any(k in n.lower() for k in FORBIDDEN_SUBSTRINGS)]
    mcp_seen = {n for n in flat if n.startswith("mcp__")}
    missing = sorted(expected - mcp_seen)
    unexpected = sorted(set(flat) - expected - HARMLESS_BUILTINS)
    return {"requests_with_tools": len(seen), "tool_names": flat,
            "forbidden_found": forbidden, "missing_mcp": missing,
            "unexpected": unexpected,
            "pass": bool(seen) and not forbidden and not missing
            and not unexpected}


def latest_toolset_records(limit: int = 50) -> list[dict]:
    with _toolset_lock:
        return list(_toolset_records[-limit:])


# ------------------------------------------------------------ 意图路由
def classify_intent(user_text: str) -> tuple[str, list[str], str]:
    """返回 (intent, plan_steps, delegate_task)。确定性关键词路由。

    P1c 补齐：客服委托任务嵌入用户原问题（不再写死快递话术）；
    新增热点日报/经营复盘意图与 Critic 打回重做意图，使五域任务
    均走取证委托。确定性薄层口径不变，不冒充模型推理。"""
    t = user_text or ""
    if "Critic 打回" in t:
        return ("结论重做", [
            "委托 Qoder 按 Critic 打回意见重做结论",
            "只引用证据账本内存在的 evidence_id",
            "汇报重做结论与依据"], (
            f"{t}\n重做要求：先核对已入账证据，证据不足时用工具补查；"
            "最终结论只以 [evidence_id] 引用账本内存在的证据，"
            "不得引用不存在的引用；生成类产出仍用 save_draft 保存草稿。"))
    # 经营复盘优先于客服弱信号（退款/售后在复盘语境下是经营数据，
    # 不是客服工单）：复盘关键词命中即走复盘域，避免误路由 support
    if any(k in t for k in ("复盘", "经营", "报表", "周报", "库存",
                            "订单异常", "退款和售后", "售后情况")):
        return ("经营复盘", [
            "委托 Qoder 拉取经营数据并归因",
            "核对证据完整性与缺口",
            "汇报复盘结论与改进动作"], (
            f"完成经营复盘任务：{t}。用经营数据工具取证"
            "（office_data_snapshot/inventory.overview/"
            "inventory.low_stock/orders.anomaly_scan 等按需），"
            "基于真实数据归因并给出改进动作；数据不可得时明说缺口"
            "与补齐入口，不得编造订单/库存数字；复盘报告用 "
            "save_draft 保存草稿。"))
    if any(k in t for k in ("快递", "客户", "客服", "退款", "物流", "回复",
                            "差评", "投诉", "工单", "顾客")):
        return ("客服处理", [
            "委托 Qoder 起草客服回复",
            "草稿保存待人工审批（不直接发送）",
            "汇报草稿与依据"], (
            f"完成客服处理任务：{t}。先用 triage_ticket 做工单分流"
            "（识别问题类型与紧急程度），需要时用 query_connector_status"
            "核对通道状态、query_express 查物流；再按分流结果起草回复"
            "（安抚情绪+处理承诺+时效说明+补偿口径如适用），用 "
            "save_draft 保存草稿，不要直接发送；完成后给出草稿全文与"
            "依据的证据引用。"))
    if any(k in t for k in ("热点", "日报", "趋势", "热搜")):
        return ("热点日报", [
            "委托 Qoder 抓取热点并筛选机会",
            "核对证据完整性与缺口",
            "汇报热点简报与机会结论"], (
            f"完成热点日报任务：{t}。用 search_hotspots 取证（热点/"
            "趋势/比价信号），需要时结合选品工具评估机会；简报结论"
            "必须引用证据，证据不足就明说缺口；生成类简报用 "
            "save_draft 保存草稿。"))
    if any(k in t for k in ("猫砂", "值不值得", "选品", "能不能做",
                            "卖什么", "利润", "品类")):
        return ("选品决策", [
            "委托 Qoder 取证分析（价格/竞品/利润）",
            "核对证据完整性与缺口",
            "给出做/不做结论与依据"], (
            f"完成选品决策任务：{t}。用选品工具取证（市场/价格/竞品），"
            "需要时做利润测算（成本未给时先查商家成本配置/默认填充并"
            "标注待确认）；结论必须引用证据，证据不足就明说缺口，"
            "不要编造价格与销量。"))
    if any(k in t for k in ("文案", "上架", "标题", "详情", "主图",
                            "商品描述")):
        return ("上架物料", [
            "委托 Qoder 生成上架物料草稿",
            "草稿保存待人工审批",
            "汇报草稿与依据"], (
            f"完成上架物料任务：{t}。需要时先用选品工具取证（价格带/"
            "竞品卖点），用 save_draft 保存草稿，文案不得编造销量与"
            "价格数字；定价建议须标注依据或假设。"))
    return ("能力问答", ["委托 Qoder 直接回答", "汇报结果"],
            f"{t}（直接回答即可，不要调用 save_draft 保存草稿，"
            "不要生成待审批产物）")


def _input_texts(items) -> list[str]:
    texts = []
    for it in items or []:
        if isinstance(it, dict) and it.get("type") == "message" \
                and it.get("role") == "user":
            for c in it.get("content") or []:
                if isinstance(c, dict) and c.get("type") in ("input_text", "text"):
                    texts.append(str(c.get("text", "")))
    return texts


def _tool_outputs(items) -> list[str]:
    return [str(it.get("output", "")) for it in items or []
            if isinstance(it, dict) and it.get("type") == "function_call_output"]


def _called_tools(items) -> list[str]:
    return [str(it.get("name", "")) for it in items or []
            if isinstance(it, dict) and it.get("type") == "function_call"]


def _find_tool(tools, needle: str):
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        if t.get("type") == "namespace":
            for inner in t.get("tools") or []:
                if needle in str(inner.get("name", "")):
                    return {"name": inner["name"], "namespace": t.get("name")}
        if needle in str(t.get("name", "")):
            return {"name": t["name"], "namespace": None}
    return None


def _emit_guardrail(run_id: str, reason: str, detail: str = "") -> None:
    if not run_id:
        return
    try:
        from .. import agent_events
        agent_events.emit(run_id, "delegate_guardrail_tripped", {
            "reason": reason, "detail": detail[:500],
            "max_delegate_per_turn": MAX_DELEGATE_PER_TURN,
            "human_summary": "防循环护栏命中：已诚实收尾，未重复委托"},
            agent_role="codex_kernel")
    except Exception:
        pass


def _turn_scoped_items(items) -> list:
    """turn 作用域：只取最后一条用户消息之后的工具调用/输出。

    多 turn thread（Critic 打回重做）时 Codex input 含全历史；
    不作用域化会把上一 turn 的 delegate 输出误判为本 turn 结果。
    """
    items = list(items or [])
    last_user = -1
    for i, it in enumerate(items):
        if isinstance(it, dict) and it.get("type") == "message" \
                and it.get("role") == "user":
            last_user = i
    return items[last_user + 1:] if last_user >= 0 else items


import re as _re

# 简单问题快路径（性能批遗留，2026-12-24）：纯寒暄/致谢/告别整句
# 全匹配才直答，不走 plan+审批+delegate 全程（实测「你好」45s）。
# 带任何任务内容（寒暄+问题）不命中，仍走委托取证；直答明示
# 路由层口径、零 credits，不冒充模型推理、不编造经营结论。
_FAST_PATH = [
    (_re.compile(r"^(你好|您好|hi|hello|hey|在吗|在么|早上好|下午好|"
                 r"晚上好)[呀啊哈~～!！。.\s]*$", _re.I),
     "你好，我在。选品、上架物料、客服草稿、热点日报、经营复盘"
     "都可以直接交给我，带上商品或问题就行。"),
    (_re.compile(r"^(谢谢|感谢|辛苦了|多谢)[呀啊哈~～!！。.\s]*$"),
     "不客气。有新的选品、客服或复盘任务随时发我。"),
    (_re.compile(r"^(再见|拜拜|bye|晚安)[呀啊哈~～!！。.\s]*$", _re.I),
     "再见，需要时随时喊我。"),
    (_re.compile(r"^(好的|好|嗯|嗯嗯|ok|收到|知道了)[呀啊哈~～!！。.\s]*$",
                 _re.I),
     "收到。"),
]


def fast_path_reply(goal_text: str) -> str:
    """纯寒暄整句命中返回直答文案，否则空串（走正常委托）。"""
    t = (goal_text or "").strip()
    if not t or len(t) > 20:
        return ""
    for pat, reply in _FAST_PATH:
        if pat.match(t):
            return reply
    return ""


def _kick_delegate_prewarm() -> None:
    """计划阶段后台预热委托温会话池（消审批后冷启动静默）。

    审批通过→委托首条 commentary 实测静默 5.4–24s，主因是
    Qoder 会话冷连接（约 21s）在审批后才开始。plan 阶段即
    后台预热，冷连接与计划呈现+审批等待重叠；池本身幂等
    （_started 守卫），重复调用无副作用。CP_DELEGATE_PREWARM=0
    可关；失败静默（委托时正常冷连，不伪造已预热）。
    """
    if os.environ.get("CP_DELEGATE_PREWARM", "1") == "0":
        return
    def _run():
        try:
            from ..agents.qoder_sdk_runner import prewarm_pool
            prewarm_pool()
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True,
                     name="delegate-prewarm").start()


def _goal_and_context(user_text: str) -> tuple[str, str]:
    """M1 prompt 分段：【本轮任务】段供意图分类（记忆/线程上下文段
    的关键词不得污染路由，如记忆里出现「退款」误路由客服）；上下文
    段原文附到委托任务，委托模型可见记忆与上轮摘录。无标记时
    全文即任务（旧 prompt 兼容）。"""
    t = user_text or ""
    marker = "【本轮任务】"
    if marker not in t:
        return t, ""
    rest = t.split(marker, 1)[1].lstrip("\n")
    # 任务段到下一个【…】段首为止
    idx = rest.find("\n【")
    if idx < 0:
        return rest.strip(), ""
    return rest[:idx].strip(), rest[idx:].strip()


def plan_turn(body: dict, run_id: str = "") -> tuple[str, object]:
    """路由决策（纯逻辑，单测对象）。返回 (kind, payload)。"""
    items = body.get("input") or []
    texts = _input_texts(items)
    scoped = _turn_scoped_items(items)
    outs = _tool_outputs(scoped)
    called = _called_tools(scoped)
    user_text = texts[-1] if texts else ""
    tools = body.get("tools") or []
    meta = body.get("client_metadata") or {}
    turn_key = f"{meta.get('thread_id', '')}:{meta.get('turn_id', '')}"
    delegate_calls = sum(1 for c in called if "delegate_qoder" in c)
    for out in reversed(outs):
        parsed = tool_result_parser.parse_delegate_output(out)
        if parsed.ok:
            return ("delegate_final", parsed.data)
    if delegate_calls > 0:
        # delegate 已执行但结果解析失败 → 诚实收尾，绝不静默重试
        _emit_guardrail(run_id, "parse_failed_after_delegate",
                        (outs[-1][:300] if outs else "无输出"))
        return ("final", "Qoder 委托已执行，但结果解析失败，已按防循环"
                "护栏诚实收尾（未重复委托，避免重复消耗）。原始输出摘录：\n"
                + (outs[-1][:1200] if outs else "（无输出）"))
    if delegate_calls >= MAX_DELEGATE_PER_TURN:
        _emit_guardrail(run_id, "delegate_limit", f"calls={delegate_calls}")
        return ("final", "本轮委托次数已达上限，已诚实收尾。")
    goal_text, context_text = _goal_and_context(user_text)
    if "update_plan" not in called:
        fast = fast_path_reply(goal_text)
        if fast:
            return ("fast_final", fast)
        _kick_delegate_prewarm()
        intent, steps, _task = classify_intent(goal_text)
        return ("plan", (intent, steps))
    t = _find_tool(tools, "delegate_qoder")
    if not t:
        return ("final", "delegate_qoder 工具不可见，Qoder 挂靠通道未接通，"
                "已诚实收尾（请检查 MCP delegate server 状态）。")
    intent, _steps, task = classify_intent(goal_text)
    marker = f"[run_id={run_id}]" if run_id else ""
    from ..mcp_servers import registry as _reg
    # 域判定只看任务段（上下文段关键词不污染工具域）
    domain = _reg.domain_for_task(task + " " + goal_text)
    if context_text:
        task = f"{task}\n\n{context_text}"
    return ("delegate_call", (t, {
        "task": task,
        "context": (f"经 Codex 内核 turn 委托；结论须引用证据。"
                    f"{marker}[domain={domain}]")}))


# ------------------------------------------------------------ SSE 输出
class _Sse:
    def __init__(self):
        self.seq = 0
        self.chunks: list[bytes] = []

    def send(self, event: dict) -> None:
        event = dict(event)
        event["sequence_number"] = self.seq
        self.seq += 1
        self.chunks.append(
            f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())

    def reasoning(self, text: str, idx: int = 0) -> dict:
        rid = _id("rs")
        self.send({"type": "response.output_item.added", "output_index": idx,
                   "item": {"id": rid, "type": "reasoning", "summary": []}})
        self.send({"type": "response.reasoning_summary_part.added",
                   "item_id": rid, "output_index": idx, "summary_index": 0,
                   "part": {"type": "summary_text", "text": ""}})
        for i in range(0, len(text), 12):
            self.send({"type": "response.reasoning_summary_text.delta",
                       "item_id": rid, "output_index": idx,
                       "summary_index": 0, "delta": text[i:i + 12]})
        self.send({"type": "response.reasoning_summary_text.done",
                   "item_id": rid, "output_index": idx, "summary_index": 0,
                   "text": text})
        self.send({"type": "response.reasoning_summary_part.done",
                   "item_id": rid, "output_index": idx, "summary_index": 0,
                   "part": {"type": "summary_text", "text": text}})
        item = {"id": rid, "type": "reasoning",
                "summary": [{"type": "summary_text", "text": text}]}
        self.send({"type": "response.output_item.done",
                   "output_index": idx, "item": item})
        return item

    def function_call(self, tool: dict, args: dict, idx: int = 1) -> dict:
        cid, fid = _id("call"), _id("fc")
        item = {"id": fid, "type": "function_call", "status": "in_progress",
                "name": tool["name"], "call_id": cid, "arguments": ""}
        if tool.get("namespace"):
            item["namespace"] = tool["namespace"]
        self.send({"type": "response.output_item.added",
                   "output_index": idx, "item": item})
        argstr = json.dumps(args, ensure_ascii=False)
        for i in range(0, len(argstr), 16):
            self.send({"type": "response.function_call_arguments.delta",
                       "item_id": fid, "output_index": idx,
                       "delta": argstr[i:i + 16]})
        self.send({"type": "response.function_call_arguments.done",
                   "item_id": fid, "output_index": idx, "arguments": argstr})
        item = dict(item, status="completed", arguments=argstr)
        self.send({"type": "response.output_item.done",
                   "output_index": idx, "item": item})
        return item

    def message(self, text: str, idx: int = 1) -> dict:
        mid = _id("msg")
        self.send({"type": "response.output_item.added", "output_index": idx,
                   "item": {"id": mid, "type": "message",
                            "status": "in_progress", "role": "assistant",
                            "content": []}})
        self.send({"type": "response.content_part.added", "item_id": mid,
                   "output_index": idx, "content_index": 0,
                   "part": {"type": "output_text", "text": "",
                            "annotations": []}})
        for i in range(0, len(text), 10):
            self.send({"type": "response.output_text.delta", "item_id": mid,
                       "output_index": idx, "content_index": 0,
                       "delta": text[i:i + 10]})
        self.send({"type": "response.output_text.done", "item_id": mid,
                   "output_index": idx, "content_index": 0, "text": text})
        part = {"type": "output_text", "text": text, "annotations": []}
        self.send({"type": "response.content_part.done", "item_id": mid,
                   "output_index": idx, "content_index": 0, "part": part})
        item = {"id": mid, "type": "message", "status": "completed",
                "role": "assistant", "content": [part]}
        self.send({"type": "response.output_item.done",
                   "output_index": idx, "item": item})
        return item


def build_sse_chunks(body: dict, run_id: str = "") -> list[bytes]:
    sse = _Sse()
    rid = _id("resp")
    model = body.get("model") or "deepseek-v4-pro"
    base = {"id": rid, "object": "response", "created_at": int(time.time()),
            "status": "in_progress", "model": model, "output": [],
            "parallel_tool_calls": True, "tool_choice": "auto",
            "tools": body.get("tools") or []}
    sse.send({"type": "response.created", "response": base})
    sse.send({"type": "response.in_progress", "response": base})
    kind, payload = plan_turn(body, run_id)
    outputs = []
    if kind == "fast_final":
        outputs.append(sse.reasoning(
            "意图识别：简单寒暄，无需取证与委托，路由层直接回答"
            "（零 credits；带任务内容的问题仍走委托取证）。", 0))
        outputs.append(sse.message(str(payload), 1))
    elif kind == "plan":
        intent, steps = payload
        outputs.append(sse.reasoning(
            f"意图识别：{intent}。问题拆解见计划清单；本轮推理与工具执行"
            "委托 Qoder（挂靠通道），Codex 内核负责 turn 编排与审批门。"
            "（路由层为确定性薄层，不做模型推理。）", 0))
        plan_tool = _find_tool(body.get("tools") or [], "update_plan") \
            or {"name": "update_plan", "namespace": None}
        outputs.append(sse.function_call(plan_tool, {
            "explanation": f"{intent}：拆解后委托 Qoder 执行",
            "plan": [{"step": s,
                      "status": "in_progress" if i == 0 else "pending"}
                     for i, s in enumerate(steps)]}, 1))
    elif kind == "delegate_call":
        tool, args = payload
        outputs.append(sse.reasoning(
            "计划已拆解。现在调用 delegate_qoder，把推理与工具执行"
            "交给 Qoder 模型（自身循环取证/生成），写动作走审批门。", 0))
        outputs.append(sse.function_call(tool, args, 1))
    elif kind == "delegate_final":
        data = payload or {}
        outputs.append(sse.reasoning(
            "Qoder 委托已返回，正在核对证据引用与草稿/审批状态，组织最终结论。", 0))
        conclusion = str(data.get("conclusion") or "").strip()
        if data.get("status") in ("needs_config", "error") \
                or data.get("degraded_reason") in (
                    "delegate_unavailable", "delegate_error"):
            # 委托不可用降级文案（P1c）：partial 语义，行动卡明示
            card = data.get("action_card") or {}
            text = (conclusion or "委托通道当前不可用，本轮未产出结论。")
            if card:
                text += (f"\n行动卡：{card.get('action', '')}"
                         f"（{card.get('why', '')}）")
            outputs.append(sse.message(text[:3500], 1))
            final = dict(base, status="completed", output=outputs,
                         usage={"input_tokens": 321,
                                "input_tokens_details": {"cached_tokens": 0},
                                "output_tokens": 123,
                                "output_tokens_details": {"reasoning_tokens": 45},
                                "total_tokens": 444})
            sse.send({"type": "response.completed", "response": final})
            return sse.chunks
        ev = data.get("evidence") or []
        drafts = data.get("drafts") or []
        props = data.get("write_proposals") or []
        footer = ["", "——",
                  f"（Qoder 挂靠执行：证据 {len(ev)} 条"
                  f"（{', '.join(e.get('id', '') for e in ev) or '无'}）；"
                  f"credits {data.get('credits')}；"
                  f"turns {data.get('num_turns')}）"]
        if drafts:
            footer.append("草稿状态：" + "、".join(
                f"{d.get('id')}（{d.get('kind')}，{d.get('status')}）"
                for d in drafts) + "——待人工审批后发送/上架。")
        if props:
            footer.append("写动作提案：" + "、".join(
                f"{p.get('tool')}（{p.get('status')}）" for p in props))
        text = (conclusion[:3500] if conclusion
                else "（Qoder 委托未返回结论文本，见工具原始结果）") \
            + "\n".join(footer)
        outputs.append(sse.message(text, 1))
    else:
        outputs.append(sse.reasoning(
            "路由层已完成意图识别，按诚实收尾路径给出结果。", 0))
        outputs.append(sse.message(str(payload), 1))
    final = dict(base, status="completed", output=outputs,
                 usage={"input_tokens": 321,
                        "input_tokens_details": {"cached_tokens": 0},
                        "output_tokens": 123,
                        "output_tokens_details": {"reasoning_tokens": 45},
                        "total_tokens": 444})
    sse.send({"type": "response.completed", "response": final})
    return sse.chunks


def _check_token(request: Request) -> bool:
    from .config_render import internal_token
    expected = internal_token()
    got = request.headers.get("X-CP-Internal-Token", "")
    return bool(expected) and got == expected


@router.get("/internal/codex/v1/models")
async def list_models(request: Request):
    if not _check_token(request):
        return JSONResponse({"error": {"message": "unauthorized"}},
                            status_code=401)
    return {"object": "list", "data": [{"id": "deepseek-v4-pro",
                                        "object": "model"}]}


@router.post("/internal/codex/v1/responses")
async def responses(request: Request):
    if not _check_token(request):
        return JSONResponse({"error": {"message": "unauthorized"}},
                            status_code=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    meta = body.get("client_metadata") or {}
    thread_id = str(meta.get("thread_id") or body.get("prompt_cache_key")
                    or "")
    run_id = engine_switch.run_id_for_thread(thread_id) or ""
    record_toolset(thread_id, run_id, body.get("tools") or [])
    chunks = build_sse_chunks(body, run_id)

    async def _gen():
        for ch in chunks:
            yield ch
            await asyncio.sleep(0.01)

    return StreamingResponse(_gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})
