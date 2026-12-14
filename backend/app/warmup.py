"""本地运行启动预热（CP_WARMUP=1 时由 main 启动线程追加调用）。

启动线程既有预热（perf-2026-12-14）：首屏候选缓存、热点全量
缓存、关注词选品候选池。本模块在其之上补关注词热点排名预计算，
让今日运营/热点页首开直接命中排名缓存；定时预拉由自动化调度
hotspot_scan 周期任务承担（默认 6 小时，HOTSPOT_SCAN_INTERVAL_S
可调）。全部复用既有缓存口径，不新增数据路径；失败只记日志，
不阻塞启动、不伪造数据。
"""
from __future__ import annotations

import logging

logger = logging.getLogger("commercepilot.warmup")


def warmup_hotspots(limit: int = 20) -> dict:
    """预拉热点并按关注词排名；返回摘要（失败项如实标注）。"""
    summary: dict = {"hotspots": 0, "ranked": 0, "error": ""}
    try:
        from .services.hotspots import top_hotspots
        from .services.watchlist import rank_hotspots

        hs = top_hotspots("all", limit)
        items = hs.get("items") if isinstance(hs, dict) else hs
        summary["hotspots"] = len(items or [])
        ranked = rank_hotspots(hs, limit=8)
        summary["ranked"] = len((ranked or {}).get("items") or [])
    except Exception as e:  # 预热失败不阻塞启动，页面首开走正常拉取
        summary["error"] = f"{type(e).__name__}: {e}"
        logger.warning("warmup hotspots failed: %s", summary["error"])
    return summary


def warmup_all() -> dict:
    """本地预热总入口（后台线程调用）。"""
    report = {"hotspots": warmup_hotspots()}
    logger.info("warmup done: %s", report)
    return report
