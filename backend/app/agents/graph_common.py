"""LangGraph 图共享实现（批 7 D3 收敛）。

- `make_checkpointer()`：全仓唯一的图内 checkpointer 构造实现
  （graph / pipeline_graph / analysis_graph 三图共用）。图内
  checkpointer 只供单次图执行与图内 interrupt 续跑，不对外提供
  恢复入口；产品级恢复只认 `agent_checkpoint` 内核 checkpoint。
- `save_graph_pause_checkpoint()`：图 interrupt 暂停桥接——图节点
  在 interrupt 前同步落一条内核 checkpoint
  （kind=waiting_approval / waiting_input），恢复方凭 run_id +
  内核 checkpoint 即可判定恢复点，无需持有 thread_id。
"""
from __future__ import annotations

import os
import sqlite3

_saver_cache = {}


def _lg_saver():
    from langgraph.checkpoint.sqlite import SqliteSaver
    return SqliteSaver


def make_checkpointer():
    """PG 模式借用 langgraph-checkpoint-postgres 官方 PostgresSaver；否则 SqliteSaver。

    PostgresSaver 按 DATABASE_URL 缓存复用（其内部连接池不可反复创建，
    否则连接泄漏耗尽 PG 连接数）。
    """
    from ..config import checkpoint_path, database_url, is_postgres
    if is_postgres():
        url = database_url()
        if url not in _saver_cache:
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg_pool import ConnectionPool
            pool = ConnectionPool(url, min_size=1, max_size=int(os.environ.get("CP_SAVER_POOL_MAX", "5")), open=True,
                                  kwargs={"autocommit": True})
            saver = PostgresSaver(pool)
            saver.setup()
            _saver_cache[url] = saver
        return _saver_cache[url]
    conn = sqlite3.connect(str(checkpoint_path()), check_same_thread=False)
    return _lg_saver()(conn)


def save_graph_pause_checkpoint(run_id, kind, payload=None) -> bool:
    """图暂停桥接：interrupt 前落内核 checkpoint（失败不阻断图暂停）。

    kind 只许 waiting_approval / waiting_input（内核 checkpoint
    封闭 kind 集内）；run_id 为空或落盘失败返回 False。
    """
    if not run_id or kind not in ("waiting_approval", "waiting_input"):
        return False
    try:
        from .. import agent_checkpoint
        agent_checkpoint.save_run_checkpoint(run_id, kind, dict(payload or {}))
        return True
    except Exception:
        return False


__all__ = ["make_checkpointer", "save_graph_pause_checkpoint"]
