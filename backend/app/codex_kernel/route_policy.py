"""路线引擎策略（P1 方案 §1.9，P1c）：失败换源/换工具策略注入。

宿主层策略 + 委托提示词双通道，不硬编码编排：
- 工具失败返回结构化错误（含可换源提示 route_hint + fallback_tools），
  模型自行换路（MCP base 与 delegate ctx 共用本策略）。
- 同工具连续失败达阈值（默认 2，CP_CODEX_ROUTE_FAIL_THRESHOLD 可调）
  → 注入强换源提示并落 route.switched 事件；每次失败落
  route.attempted（outcome=failed），与 Harness 轮路线事件同口径。
- 成功调用清零该工具失败 streak；needs_config（用户侧缺口）不计
  streak（换源无意义，走行动卡）。
"""
from __future__ import annotations

import os
import threading

_lock = threading.Lock()
_streaks: dict[str, int] = {}          # f"{scope}:{tool}" -> 连续失败数
_switches: dict[str, int] = {}         # scope -> 换源注入次数


def threshold() -> int:
    try:
        return max(1, int(os.environ.get(
            "CP_CODEX_ROUTE_FAIL_THRESHOLD", "2") or 2))
    except ValueError:
        return 2


def _emit(scope: str, etype: str, payload: dict) -> None:
    if not str(scope or "").startswith("run_"):
        return
    try:
        from .. import agent_events
        agent_events.emit(scope, etype, payload, agent_role="codex_kernel")
    except Exception:
        pass


def record_outcome(scope: str, tool: str, ok: bool, *,
                   error_kind: str = "", fallback_tools=(),
                   suggested_action: str = "") -> dict:
    """记录一次工具结局并返回路线提示（失败时）。

    返回 {streak, route_hint, fallback_tools, switched}：streak 达
    阈值时 switched=True 且 route_hint 为强换源指令；未达阈值时
    route_hint 为常规换路建议（网关 suggested_action 优先）。
    成功返回空提示并清零 streak。needs_config 类不计 streak。
    """
    from . import moat
    key = f"{scope}:{tool}"
    fallbacks = [str(f) for f in (fallback_tools or ()) if f]
    if ok:
        with _lock:
            _streaks.pop(key, None)
        return {"streak": 0, "route_hint": "", "fallback_tools": fallbacks,
                "switched": False}
    if error_kind in ("needs_key", "needs_config", "not_configured",
                      "disabled", "not_authorized", "quota"):
        return {"streak": 0,
                "route_hint": "该缺口属用户侧配置（key/执照/登录态/配额），"
                              "换源无法补齐；请在结论中明示缺口与行动卡，"
                              "并改用其他已接通数据源继续。",
                "fallback_tools": fallbacks, "switched": False}
    with _lock:
        streak = _streaks.get(key, 0) + 1
        _streaks[key] = streak
    _emit(scope, "route.attempted", {
        "tool": tool, "outcome": "failed", "error_kind": error_kind,
        "streak": streak, "route_kind": "tool_retry",
        "human_summary": f"{tool} 第 {streak} 次连续失败"})
    if not moat.route_enabled():
        return {"streak": streak, "route_hint": suggested_action or "",
                "fallback_tools": fallbacks, "switched": False}
    if streak >= threshold():
        with _lock:
            _switches[scope] = _switches.get(scope, 0) + 1
        alt = ("建议改用：" + "、".join(fallbacks)) if fallbacks else \
            "建议改用其他数据源/工具或放宽查询条件"
        hint = (f"路线策略：{tool} 已连续失败 {streak} 次，请停止重试该工具，"
                f"换源/换工具继续取证。{alt}。"
                + (f"网关建议：{suggested_action}。" if suggested_action
                   else ""))
        _emit(scope, "route.switched", {
            "tool": tool, "streak": streak,
            "fallback_tools": fallbacks, "route_kind": "source_switch",
            "human_summary": f"{tool} 连续失败 {streak} 次，已注入换源提示"})
        return {"streak": streak, "route_hint": hint,
                "fallback_tools": fallbacks, "switched": True}
    hint = suggested_action or "可换查询条件或备选工具继续"
    if fallbacks:
        hint += f"；备选工具：{'、'.join(fallbacks)}"
    return {"streak": streak, "route_hint": hint,
            "fallback_tools": fallbacks, "switched": False}


def reset_scope(scope: str) -> None:
    with _lock:
        for k in [k for k in _streaks if k.startswith(f"{scope}:")]:
            _streaks.pop(k, None)
        _switches.pop(scope, None)


def scope_stats(scope: str) -> dict:
    with _lock:
        return {
            "streaks": {k.split(":", 1)[1]: v for k, v in _streaks.items()
                        if k.startswith(f"{scope}:")},
            "switches": _switches.get(scope, 0),
            "threshold": threshold(),
        }


ROUTE_POLICY_PROMPT = (
    "路线策略：同一工具连续失败 2 次后不要再重试该工具，改用工具结果中"
    "提示的备选工具/数据源或放宽查询条件（宽查询、类目上溯、同义词）"
    "继续取证；工具返回 needs_config（缺 key/登录态等用户侧配置）时"
    "换其他已接通数据源，并在结论中明示该缺口。结论引用证据时以 "
    "[evidence_id] 标注，只引用工具结果中已入账的 evidence_id，"
    "不得编造引用。")
