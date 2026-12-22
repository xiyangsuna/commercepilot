"""Codex 工具结果解析单点（P1 方案 §1.8）。

P0 冒烟事故：Codex 把 MCP 工具结果包装为
``Wall time: Ns\\nOutput:\\n{"result": "<gate json>"}``，路由层未解析
导致 delegate 重复触发 4 轮多耗 15.3181 credits。本模块是桥接层唯一
解析入口：任何解析 Codex 工具结果的代码必须经此，契约测试以 P0 真实
样本覆盖正常/error/空/超长/格式漂移。解析失败返回结构化错误，调用方
必须诚实收尾，绝不静默重试 delegate。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

_MAX_EXCERPT = 1200


@dataclass
class ParseResult:
    ok: bool
    data: Optional[dict] = None          # gate.data 或等价业务 dict
    gate: Optional[dict] = None          # 完整 gate {status,data,provenance}
    error_kind: str = ""                 # empty|format_drift|tool_error|not_json
    error: str = ""
    raw_excerpt: str = ""
    candidates_tried: int = 0


def _excerpt(s: str) -> str:
    return (s or "")[:_MAX_EXCERPT]


def _candidate_strings(output: Any) -> list[str]:
    """从各种包装形态展开候选 JSON 字符串（顺序：外层→内层）。"""
    cands: list[str] = []
    if output is None:
        return cands
    if isinstance(output, dict):
        # mcpToolCall item.result 形态：{content:[{type:text,text}], ...}
        for c in output.get("content") or []:
            if isinstance(c, dict) and c.get("text"):
                cands.append(str(c["text"]))
        sc = output.get("structuredContent") or output.get("structured_content")
        if isinstance(sc, dict):
            cands.append(json.dumps(sc, ensure_ascii=False))
        if isinstance(output.get("result"), str):
            cands.append(output["result"])
        if output.get("text"):
            cands.append(str(output["text"]))
        cands.append(json.dumps(output, ensure_ascii=False, default=str))
        return cands
    s = str(output)
    cands.append(s)
    if "Output:\n" in s:
        cands.append(s.split("Output:\n", 1)[1])
    # 展开 {"result": "..."} / {"content":[...]} 一层
    expanded = list(cands)
    for cand in cands:
        try:
            d = json.loads(cand)
        except Exception:
            continue
        if isinstance(d, dict):
            if isinstance(d.get("result"), str):
                expanded.append(d["result"])
            for c in d.get("content") or []:
                if isinstance(c, dict) and c.get("text"):
                    expanded.append(str(c["text"]))
            if d.get("text"):
                expanded.append(str(d["text"]))
            sc = d.get("structuredContent")
            if isinstance(sc, dict):
                expanded.append(json.dumps(sc, ensure_ascii=False))
    return expanded


def _as_gate(obj: Any) -> Optional[dict]:
    if isinstance(obj, dict) and isinstance(obj.get("data"), dict) \
            and "provenance" in obj:
        return obj
    return None


def parse_tool_output(output: Any) -> ParseResult:
    """解析 Codex function_call_output / mcpToolCall result。

    成功：ok=True，data 为 gate.data（或裸业务 dict），gate 为完整
    {status,data,provenance}（若有）。失败：ok=False + 结构化
    error_kind（empty / tool_error / format_drift / not_json）。
    """
    if output is None or (isinstance(output, str) and not output.strip()):
        return ParseResult(ok=False, error_kind="empty",
                           error="工具输出为空", raw_excerpt="")
    cands = _candidate_strings(output)
    raw = _excerpt(cands[0] if cands else str(output))
    # 工具级 error 形态优先识别（Codex/MCP error 包装）
    for cand in cands:
        try:
            d = json.loads(cand)
        except Exception:
            continue
        if isinstance(d, dict) and d.get("error") and "data" not in d:
            err = d["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return ParseResult(ok=False, error_kind="tool_error",
                               error=f"工具返回错误：{msg}"[:400],
                               raw_excerpt=raw,
                               candidates_tried=len(cands))
        if isinstance(d, dict) and d.get("isError"):
            texts = [str(c.get("text", "")) for c in d.get("content") or []
                     if isinstance(c, dict)]
            return ParseResult(ok=False, error_kind="tool_error",
                               error=("工具返回错误：" + " ".join(texts))[:400],
                               raw_excerpt=raw,
                               candidates_tried=len(cands))
    for cand in cands:
        try:
            d = json.loads(cand)
        except Exception:
            continue
        gate = _as_gate(d)
        if gate is not None:
            return ParseResult(ok=True, data=gate["data"], gate=gate,
                               raw_excerpt=raw,
                               candidates_tried=len(cands))
        if isinstance(d, dict) and isinstance(d.get("data"), dict) \
                and "status" in d:
            return ParseResult(ok=True, data=d["data"], gate=d,
                               raw_excerpt=raw,
                               candidates_tried=len(cands))
    # 裸业务 dict（无 gate 包装）
    for cand in cands:
        try:
            d = json.loads(cand)
        except Exception:
            continue
        if isinstance(d, dict) and d:
            return ParseResult(ok=True, data=d, gate=None,
                               raw_excerpt=raw,
                               candidates_tried=len(cands))
    # 有文本但解不出任何 JSON dict → 格式漂移（P0 事故形态）
    return ParseResult(ok=False, error_kind="format_drift",
                       error="工具输出包装格式无法解析（疑似格式漂移）",
                       raw_excerpt=raw, candidates_tried=len(cands))


def parse_delegate_output(output: Any) -> ParseResult:
    """解析 delegate_qoder 结果：data 须含 conclusion 键。"""
    r = parse_tool_output(output)
    if not r.ok:
        return r
    if isinstance(r.data, dict) and "conclusion" in r.data:
        return r
    return ParseResult(ok=False, error_kind="format_drift",
                       error="delegate 结果缺少 conclusion 字段",
                       raw_excerpt=r.raw_excerpt,
                       candidates_tried=r.candidates_tried)
