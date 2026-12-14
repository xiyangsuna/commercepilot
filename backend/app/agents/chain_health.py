"""核心 Agent 链路健康自检（perf-2026-12-14 链路保运转）。

自检四件（全部只读、不消耗 LLM 额度）：
1. 桥接源头健康（muse_bridge.source_status 探活）与回退路径可用性；
2. 工具注册表可用性：注册工具数 + 一次廉价只读工具冒烟调用；
3. 最近一次自主循环运行状态（loop_runs 最新一条）；
4. LLM 执行器状态（规则/真实模型/桥接）。

结果缓存于进程内存，管理后台「观测与 Judge」展示最近一次自检；
POST 触发即时复检。任何一项异常都如实标注，不把不健康说成健康。
"""
import threading
import time
from datetime import datetime, timezone

_lock = threading.Lock()
_last = {"checked_at": None, "result": None}


def _check_bridge():
    from . import muse_bridge
    status = muse_bridge.source_status(force=True)
    return {
        "source_healthy": bool(status.get("healthy")),
        "source_configured": bool(status.get("configured")),
        "base_url": status.get("base_url"),
        "latency_ms": status.get("latency_ms"),
        "last_call_status": status.get("last_call_status"),
        "error": status.get("error") or None,
        "fallback": "file_queue",
        "ok": bool(status.get("healthy")) or bool(status.get("configured")) is False,
        "note": ("源头健康，深度分析经源头直连" if status.get("healthy")
                 else "源头不可达时自动回退文件队列（功能不中断，延迟升高）"),
    }


def _check_tools():
    from .tools_registry import LOCAL_TOOLS, call_tool_robust
    smoke = {"tool": "search_hotspots", "ok": False, "detail": ""}
    t0 = time.perf_counter()
    try:
        # 用 Supervisor 身份冒烟（工具权限域按 Agent 名校验，自检不新增权限域）
        res = call_tool_robust("search_hotspots", agent="Supervisor",
                               market="all", limit=1)
        ok = bool(getattr(res, "ok", False))
        smoke["ok"] = ok
        smoke["detail"] = "冒烟调用成功" if ok else f"工具降级/失败: {getattr(res, 'error', '') or str(res)[:120]}"
    except Exception as e:
        smoke["detail"] = f"{type(e).__name__}: {e}"
    smoke["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return {"registered": len(LOCAL_TOOLS), "smoke": smoke,
            "ok": smoke["ok"] and len(LOCAL_TOOLS) > 0}


def _check_last_run():
    from .loop_engine import list_loop_runs
    runs = list_loop_runs(limit=1)
    if not runs:
        return {"has_run": False, "ok": True, "note": "尚无自主循环运行记录（首次分析后出现）"}
    r = runs[0]
    return {"has_run": True, "run_id": r.get("run_id"), "status": r.get("status"),
            "stop_reason": r.get("stop_reason"), "steps": r.get("steps"),
            "created_at": r.get("created_at"),
            "ok": r.get("status") not in ("failed", "error")}


def _check_llm():
    from ..config import llm_status
    st = llm_status()
    return {"executor": st.get("executor"), "mode_label": st.get("mode_label"),
            "llm_enabled": st.get("llm_enabled"),
            "ok": True,
            "note": "无真实 key 时规则引擎诚实降级，不编造 LLM 输出"}


def run_chain_health_check():
    checks = {}
    for name, fn in (("bridge", _check_bridge), ("tools", _check_tools),
                     ("last_run", _check_last_run), ("llm", _check_llm)):
        try:
            checks[name] = fn()
        except Exception as e:
            checks[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    result = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "ok": all(bool(c.get("ok")) for c in checks.values()),
        "checks": checks,
    }
    with _lock:
        _last["checked_at"] = result["checked_at"]
        _last["result"] = result
    return result


def last_chain_health():
    with _lock:
        if _last["result"] is not None:
            return _last["result"]
    return run_chain_health_check()
