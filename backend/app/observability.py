"""可观测层：Langfuse 正式集成（主通道）+ 本地 SQLite trace 离线兜底。

设计（docs/langfuse-integration.md）：
- 配置 LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY（HOST 可选，默认
  https://cloud.langfuse.com）时，经官方 langfuse SDK（锁定 3.15.0）上报
  全链路 trace：运行根 span → 每轮 span → 工具 span / LLM generation
  （模型/token/成本/延迟）→ Critic 门禁与审批 span/score；评测分数上报
  scores，黄金集同步为 Langfuse Dataset。
- 未配置时零依赖路径：不 import langfuse，只写本地 trace_events
  （与上报同 schema：executor/model/duration_ms/tokens/cost_usd/
  cost_note/node + trace_id/parent_id 关联），行为与集成前一致，
  不报错、不阻塞。
- Langfuse 不可用时本地照常落库并记录 langfuse_error 事件；恢复后
  backfill_run() 可把本地轨迹回放到 Langfuse（离线兜底→回放补传）。
- 成本口径：llm_usage 事件是成本/延迟台账（五指标来源）；generation
  本地事件只作明细（tokens/cost 列为 0，真实用量在 payload 与
  Langfuse generation 的 usage_details/cost_details），避免双计。
- 观测失败绝不打断业务运行：Langfuse 调用全部 try/except 吞错。

新表/新列由 ensure_observability_schema() 独立创建（不改 db.py）：
- trace_events 增列 trace_id / parent_id / observation_type
- trace_scores（评估分数本地落库，与 Langfuse scores API 同步）
- eval_runs（评估运行历史，供趋势 API）
协调者接线时在启动处调用一次即可；本模块首次使用时亦会惰性调用。
"""
import contextvars
import threading
import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from . import db

LANGFUSE_DEFAULT_HOST = "https://cloud.langfuse.com"

# 当前运行的 TraceContext（LLM generation 归属用；activate() 设置）
_current_ctx: contextvars.ContextVar = contextvars.ContextVar(
    "commercepilot_trace_ctx", default=None)

_schema_ready = None  # 已初始化的 DB 路径（测试换库时自动重建）
_schema_lock = threading.Lock()  # E1: poller/请求并发 ensure 防 PG DDL 竞态
_client = None
_client_tried = False


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_observability_schema():
    """创建观测/评估所需的新列与新表（幂等）。协调者接线时调用。

    E1 集成修复：后台观测轮询与请求路径并发调用时，PG 的
    CREATE TABLE IF NOT EXISTS 仍可能撞 pg_class/pg_type 唯一键；
    进程内锁串行化 + 竞态重试一次（另一连接已建好即视为成功）。
    """
    with _schema_lock:
        _ensure_observability_schema_locked()


def _ensure_observability_schema_locked():
    global _schema_ready
    from .config import db_path, db_identity
    # 缓存键含 schema 代次：核心 schema 重建后观测表/列自动补建
    if _schema_ready == (db_identity(), db.schema_generation()):
        return
    db.init_db()
    c = db.conn()
    cols = {r[1] for r in c.execute("PRAGMA table_info(trace_events)").fetchall()}
    for col, typ in (("trace_id", "TEXT"), ("parent_id", "TEXT"), ("observation_type", "TEXT")):
        if col not in cols:
            try:
                c.execute(f"ALTER TABLE trace_events ADD COLUMN {col} {typ}")
            except Exception as exc:  # 并发初始化竞态：另一连接已加列
                if "duplicate column" not in str(exc):
                    raise
    _ddl = """
    CREATE TABLE IF NOT EXISTS trace_scores(
        id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT, run_id TEXT,
        name TEXT, value REAL, comment TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS eval_runs(
        id TEXT PRIMARY KEY, created_at TEXT, suites_json TEXT,
        metrics_json TEXT, report_json TEXT);
    """
    try:
        c.executescript(_ddl)
        c.commit()
    except Exception as exc:  # 跨进程并发建表竞态：回滚后重试一次
        try:
            c.rollback()
        except Exception:
            pass
        if "already exists" not in str(exc).lower() \
                and "duplicate" not in str(exc).lower():
            raise
        c.executescript(_ddl)
        c.commit()
    c.close()
    _schema_ready = (db_identity(), db.schema_generation())


def langfuse_enabled() -> bool:
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


_client_error = None


def _build_httpx_client(host):
    """为 SDK 构造 httpx 客户端（显式代理处理，避开 env NO_PROXY 解析坑）。

    实测：部分环境 NO_PROXY 含 IPv6 条目会让 httpx.Client() 默认构造
    抛 InvalidURL，导致 SDK 初始化静默失败。故显式读取代理 env：
    loopback host 直连；其余走 HTTPS_PROXY/HTTP_PROXY（企业出口代理
    CONNECT 443 场景）；无代理时直连。trust_env=False 避免重复解析。
    """
    import httpx
    from urllib.parse import urlparse
    hostname = (urlparse(host).hostname or "").lower()
    proxy = None
    if hostname not in ("127.0.0.1", "localhost", "::1"):
        proxy = (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
                 or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy"))
    return httpx.Client(proxy=proxy, trust_env=False, timeout=15.0)


def get_langfuse_client():
    """惰性构造 Langfuse 客户端；无 key 或 SDK 缺失时返回 None（零依赖路径）。"""
    global _client, _client_tried, _client_error
    if _client_tried:
        return _client
    _client_tried = True
    if not langfuse_enabled():
        return None
    host = os.environ.get("LANGFUSE_HOST") or LANGFUSE_DEFAULT_HOST
    try:
        from langfuse import Langfuse
        # SDK 内部还会自建 httpx.AsyncClient 并解析 env 代理：NO_PROXY 中
        # 的 IPv6 条目（如 [::1]）会让 httpx 抛 InvalidURL 使初始化失败。
        # 构造期间临时净化 NO_PROXY（保留主机名/IPv4 条目），构造后恢复。
        saved = {}
        for key in ("NO_PROXY", "no_proxy"):
            if key in os.environ:
                saved[key] = os.environ[key]
                kept = [p.strip() for p in os.environ[key].split(",")
                        if p.strip() and "[" not in p and ":" not in p]
                os.environ[key] = ",".join(kept)
        try:
            _client = Langfuse(
                public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
                secret_key=os.environ["LANGFUSE_SECRET_KEY"],
                host=host,
                httpx_client=_build_httpx_client(host),
            )
        finally:
            for key, val in saved.items():
                os.environ[key] = val
        _client_error = None
    except Exception as e:
        _client = None
        _client_error = f"{type(e).__name__}: {e}"[:300]
    return _client


def set_client_for_tests(client):
    """测试注入假 Langfuse 客户端（传 None 恢复惰性构造）。"""
    global _client, _client_tried
    _client = client
    _client_tried = client is not None


def langfuse_host() -> str:
    return os.environ.get("LANGFUSE_HOST") or LANGFUSE_DEFAULT_HOST


def status() -> dict:
    """观测状态（管理后台观测页与状态 API 用；不回显密钥）。

    connection_state 诚实口径：未配置 key = not_configured（本地
    观测，未连通）；已配置但客户端未就绪 = client_error；客户端
    就绪仅代表 SDK 可构造，真实服务端连通以实际上报/回放为准
    （configured_unverified），不冒充已连通。
    """
    project_id = os.environ.get("LANGFUSE_PROJECT_ID") or None
    host = langfuse_host()
    configured = langfuse_enabled()
    client_ready = get_langfuse_client() is not None if configured else False
    if not configured:
        connection_state = "not_configured"
        connection_label = "未连通（本地观测）"
    elif not client_ready:
        connection_state = "client_error"
        connection_label = "已配置但客户端初始化失败（本地观测兜底）"
    else:
        connection_state = "configured_unverified"
        connection_label = "已配置（服务端连通以实际上报为准）"
    return {"configured": configured, "host": host,
            "project_id": project_id,
            "traces_url": (f"{host}/project/{project_id}/traces"
                           if project_id else host),
            "sdk": "langfuse==3.15.0",
            "client_ready": client_ready,
            "client_error": _client_error,
            "connection_state": connection_state,
            "connection_label": connection_label}


def trace_url(trace_id):
    """Langfuse trace 深链（需 LANGFUSE_PROJECT_ID；缺失时返回 None）。"""
    project_id = os.environ.get("LANGFUSE_PROJECT_ID")
    if not (trace_id and project_id):
        return None
    return f"{langfuse_host()}/project/{project_id}/traces/{trace_id}"


def lf_trace_id(run_id) -> str:
    """由 run_id 派生 Langfuse 合规 trace_id（32 位 hex，确定性）。"""
    return hashlib.md5(str(run_id).encode("utf-8")).hexdigest()


def current_trace_ctx():
    return _current_ctx.get()


@contextmanager
def activate(ctx):
    """在当前执行上下文激活 TraceContext（LLM generation 自动归属）。"""
    token = _current_ctx.set(ctx)
    try:
        yield ctx
    finally:
        _current_ctx.reset(token)


def _next_seq(run_id) -> int:
    c = db.conn()
    row = c.execute("SELECT COALESCE(MAX(seq),0) FROM trace_events WHERE run_id=?", (run_id,)).fetchone()
    c.close()
    return int(row[0]) + 1


def _insert_event(run_id, trace_id, parent_id, observation_type, event_type, agent,
                  payload, node=None, duration_ms=None, executor="rule",
                  model="rule-engine", tokens_in=0, tokens_out=0,
                  cost_usd=0.0, cost_note="rule_zero"):
    ensure_observability_schema()
    if executor == "rule":
        cost_usd, cost_note = 0.0, "rule_zero"
    seq = _next_seq(run_id)
    c = db.conn()
    c.execute(
        "INSERT INTO trace_events(run_id,seq,event_type,agent,payload_json,created_at,"
        "executor,model,duration_ms,tokens_in,tokens_out,cost_usd,cost_note,node,"
        "trace_id,parent_id,observation_type) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, seq, event_type, agent, json.dumps(payload, ensure_ascii=False, default=str),
         _now(), executor, model, duration_ms, tokens_in, tokens_out, cost_usd,
         cost_note, node or agent, trace_id, parent_id, observation_type))
    c.commit()
    c.close()
    return seq


class SpanHandle:
    """嵌套 span 句柄：Langfuse observation（带 parent）+ 本地 span 事件。

    用法：with ctx.span("round-1") as sp: ...; sp.score(...)。
    本地事件在 span 结束时写入（payload 含 duration_ms；duration_ms 列
    留空，避免与工具/台账事件在五指标延迟样本中双计）。
    """

    def __init__(self, ctx, name, as_type="span", input=None, metadata=None,
                 agent="LoopEngine", node=None, executor="rule", model="rule-engine"):
        self.ctx = ctx
        self.name = name
        self.as_type = as_type
        self.agent = agent
        self.node = node
        self.executor = executor
        self.model = model
        self.local_id = f"span-{uuid.uuid4().hex[:12]}"
        self.parent_local_id = ctx._current_local_parent()
        self._input = input
        self._metadata = metadata or {}
        self._output = None
        self._level = None
        self._status_message = None
        self._started = time.time()
        self._lf_obs = None
        self._ended = False
        lf = get_langfuse_client()
        if lf is not None:
            try:
                tc = {"trace_id": ctx.trace_id}
                parent_lf = ctx._current_lf_parent()
                if parent_lf:
                    tc["parent_span_id"] = parent_lf
                self._lf_obs = lf.start_observation(
                    name=name, as_type=as_type, trace_context=tc,
                    input=input, metadata={**self._metadata, "run_id": ctx.run_id})
            except Exception as e:
                ctx._lf_error("span_start", e)
        ctx._span_stack.append(self)

    @property
    def lf_id(self):
        return getattr(self._lf_obs, "id", None)

    def set_output(self, output):
        self._output = output

    def score(self, name, value, comment=None):
        return record_score(self.ctx.trace_id, name, value, comment=comment,
                            run_id=self.ctx.run_id, observation_id=self.lf_id)

    def end(self, output=None, level=None, status_message=None):
        if self._ended:
            return
        self._ended = True
        if output is not None:
            self._output = output
        duration_ms = int((time.time() - self._started) * 1000)
        if self in self.ctx._span_stack:
            self.ctx._span_stack.remove(self)
        _insert_event(self.ctx.run_id, self.ctx.trace_id, self.parent_local_id,
                      self.as_type, "span", self.agent,
                      {"name": self.name, "as_type": self.as_type,
                       "span_id": self.local_id, "duration_ms": duration_ms,
                       "input": self._input, "output": self._output,
                       "level": level or self._level,
                       "status_message": status_message or self._status_message,
                       **self._metadata},
                      node=self.node or self.agent, executor=self.executor,
                      model=self.model)
        if self._lf_obs is not None:
            try:
                self._lf_obs.update(output=self._output,
                                    level=level or self._level,
                                    status_message=status_message or self._status_message)
                self._lf_obs.end()
            except Exception as e:
                self.ctx._lf_error("span_end", e)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.end(level="ERROR", status_message=f"{exc_type.__name__}: {exc}"[:200])
        else:
            self.end()
        return False


class GenerationHandle:
    """LLM generation 句柄：调用前开启（真实计时），调用后带用量结束。

    Langfuse generation 带 model/usage_details/cost_details；本地
    llm_generation 事件 tokens/cost 列为 0（台账仍由 llm_usage 承担，
    真实用量在 payload），避免五指标双计。
    """

    def __init__(self, ctx, model, input=None, metadata=None, agent="LLM"):
        self.ctx = ctx
        self.model = model
        self.agent = agent
        self._input = input
        self._metadata = metadata or {}
        self._started = time.time()
        self._lf_obs = None
        self._ended = False
        lf = get_langfuse_client()
        if lf is not None and ctx is not None:
            try:
                tc = {"trace_id": ctx.trace_id}
                parent_lf = ctx._current_lf_parent()
                if parent_lf:
                    tc["parent_span_id"] = parent_lf
                self._lf_obs = lf.start_observation(
                    name=f"llm:{model}", as_type="generation", trace_context=tc,
                    input=input, model=model,
                    metadata={**self._metadata, "run_id": ctx.run_id})
            except Exception as e:
                ctx._lf_error("generation_start", e)

    def end(self, output=None, tokens_in=0, tokens_out=0, cost_usd=0.0,
            cost_cny=None, latency_ms=None, level=None, status_message=None,
            metadata=None):
        if self._ended:
            return
        self._ended = True
        if latency_ms is None:
            latency_ms = int((time.time() - self._started) * 1000)
        meta = {**self._metadata, **(metadata or {}),
                "latency_ms": latency_ms, "cost_cny": cost_cny}
        if self.ctx is not None:
            _insert_event(self.ctx.run_id, self.ctx.trace_id,
                          self.ctx._current_local_parent(), "generation",
                          "llm_generation", self.agent,
                          {"model": self.model, "input": self._input,
                           "output": output, "tokens_in": tokens_in,
                           "tokens_out": tokens_out, "cost_usd": cost_usd,
                           "cost_cny": cost_cny, "latency_ms": latency_ms,
                           "level": level, "status_message": status_message,
                           **meta},
                          node="llm_gateway", executor="llm", model=self.model,
                          tokens_in=0, tokens_out=0, cost_usd=0.0,
                          cost_note="generation_detail")
        if self._lf_obs is not None:
            try:
                self._lf_obs.update(
                    output=output, model=self.model,
                    usage_details={"input": int(tokens_in or 0),
                                   "output": int(tokens_out or 0)},
                    cost_details=({"total": float(cost_usd)}
                                  if cost_usd else None),
                    level=level, status_message=status_message, metadata=meta)
                self._lf_obs.end()
            except Exception as e:
                if self.ctx is not None:
                    self.ctx._lf_error("generation_end", e)


class _NullGeneration:
    def end(self, **kw):
        pass


def start_generation(model, input=None, metadata=None, agent="LLM"):
    """为当前激活 trace 开启 generation；无激活 trace 时返回空句柄。"""
    ctx = current_trace_ctx()
    if ctx is None:
        return _NullGeneration()
    return GenerationHandle(ctx, model, input=input, metadata=metadata, agent=agent)


class TraceContext:
    """一次运行的 trace 上下文：本地落库 + 可选 Langfuse 上报。"""

    def __init__(self, run_id, name, trace_id=None, metadata=None):
        self.run_id = run_id
        self.name = name
        self.trace_id = trace_id or uuid.uuid4().hex
        self.metadata = metadata or {}
        self.started_at = time.time()
        self._lf_root = None
        self._ended = False
        self._span_stack = []
        self.executor = "rule"
        self.model = "rule-engine"

    # ---- 嵌套父级（Langfuse parent_span_id / 本地 parent_id） ----
    def _current_lf_parent(self):
        for sp in reversed(self._span_stack):
            if sp.lf_id:
                return sp.lf_id
        return getattr(self._lf_root, "id", None)

    def _current_local_parent(self):
        if self._span_stack:
            return self._span_stack[-1].local_id
        return "root"

    def _lf_error(self, stage, e):
        _insert_event(self.run_id, self.trace_id, None, "event", "langfuse_error",
                      "observability", {"stage": stage, "error": str(e)[:200]},
                      node="observability", executor=self.executor, model=self.model)

    def event(self, event_type, agent, payload=None, **kw):
        return record_event(self, event_type, agent, payload or {}, **kw)

    def span(self, name, as_type="span", input=None, metadata=None,
             agent="LoopEngine", node=None):
        return SpanHandle(self, name, as_type=as_type, input=input,
                          metadata=metadata, agent=agent, node=node,
                          executor=self.executor, model=self.model)

    def generation(self, model, input=None, metadata=None, agent="LLM"):
        return GenerationHandle(self, model, input=input, metadata=metadata,
                                agent=agent)

    def score(self, name, value, comment=None):
        return record_score(self.trace_id, name, value, comment=comment, run_id=self.run_id)

    def end(self, status="completed", output=None):
        return end_trace(self, status=status, output=output)


def start_trace(run_id, name="run", trace_id=None, metadata=None,
                executor="rule", model="rule-engine") -> TraceContext:
    """开启一条 trace：写本地 trace_start 事件；有 key 时同步开 Langfuse observation。"""
    ctx = TraceContext(run_id, name, trace_id=trace_id, metadata=metadata)
    ctx.executor, ctx.model = executor, model
    lf = get_langfuse_client()
    _insert_event(run_id, ctx.trace_id, None, "trace", "trace_start", "observability",
                  {"name": name, "metadata": ctx.metadata, "langfuse": langfuse_enabled(),
                   "langfuse_client": lf is not None},
                  node="observability", executor=executor, model=model)
    if lf is not None:
        try:
            ctx._lf_root = lf.start_observation(
                name=name, as_type="span",
                trace_context={"trace_id": ctx.trace_id},
                metadata={**ctx.metadata, "run_id": run_id})
        except Exception as e:  # 上报失败不打断运行，本地留痕
            _insert_event(run_id, ctx.trace_id, None, "event", "langfuse_error",
                          "observability", {"stage": "start_trace", "error": str(e)[:200]},
                          node="observability", executor=executor, model=model)
    return ctx


def record_event(ctx_or_run_id, event_type, agent, payload=None, node=None,
                 duration_ms=None, executor="rule", model="rule-engine",
                 tokens_in=0, tokens_out=0, cost_usd=0.0, cost_note="rule_zero",
                 parent_id=None, observation_type="event", trace_id=None):
    """记录一个轨迹事件（节点/工具/模型/审批门等），本地落库并按需上报。"""
    if isinstance(ctx_or_run_id, TraceContext):
        ctx = ctx_or_run_id
        run_id, tid = ctx.run_id, ctx.trace_id
    else:
        ctx, run_id, tid = None, ctx_or_run_id, trace_id
    payload = payload or {}
    if ctx is not None and parent_id is None:
        parent_id = ctx._current_local_parent()
    seq = _insert_event(run_id, tid, parent_id, observation_type, event_type, agent,
                        payload, node=node, duration_ms=duration_ms, executor=executor,
                        model=model, tokens_in=tokens_in, tokens_out=tokens_out,
                        cost_usd=cost_usd, cost_note=cost_note)
    lf = get_langfuse_client()
    if lf is not None and tid:
        try:
            as_type = observation_type if observation_type in (
                "generation", "span", "agent", "tool", "chain", "retriever",
                "evaluator", "guardrail", "embedding") else "span"
            tc = {"trace_id": tid}
            if ctx is not None:
                parent_lf = ctx._current_lf_parent()
                if parent_lf:
                    tc["parent_span_id"] = parent_lf
            level = "ERROR" if payload.get("error") else None
            obs = lf.start_observation(
                name=f"{agent}:{event_type}", as_type=as_type,
                trace_context=tc,
                input=payload, level=level,
                metadata={"node": node or agent, "seq": seq,
                          "executor": executor, "model": model,
                          "duration_ms": duration_ms})
            if as_type == "generation":
                try:
                    obs.update(model=model, usage_details={
                        "input": tokens_in, "output": tokens_out},
                        cost_details=({"total": float(cost_usd)}
                                      if cost_usd else None))
                except Exception:
                    pass
            obs.end()
        except Exception as e:
            _insert_event(run_id, tid, parent_id, "event", "langfuse_error",
                          "observability", {"stage": "record_event", "error": str(e)[:200]},
                          node="observability", executor=executor, model=model)
    return seq


def end_trace(ctx: TraceContext, status="completed", output=None):
    """结束 trace：写 trace_end（含总耗时），Langfuse 侧 end + flush。"""
    if ctx._ended:
        return ctx
    ctx._ended = True
    # 未正常关闭的 span 先收尾（异常路径不丢 Langfuse 观测）
    for sp in list(reversed(ctx._span_stack)):
        sp.end(level="WARNING" if status != "completed" else None,
               status_message=f"trace ended with status={status}")
    duration_ms = int((time.time() - ctx.started_at) * 1000)
    _insert_event(ctx.run_id, ctx.trace_id, None, "trace", "trace_end", "observability",
                  {"name": ctx.name, "status": status, "output": output},
                  node="observability", duration_ms=duration_ms)
    lf = get_langfuse_client()
    if lf is not None:
        try:
            if ctx._lf_root is not None:
                ctx._lf_root.update(output=output, metadata={"status": status})
                ctx._lf_root.end()
            lf.flush()
        except Exception as e:
            _insert_event(ctx.run_id, ctx.trace_id, None, "event", "langfuse_error",
                          "observability", {"stage": "end_trace", "error": str(e)[:200]},
                          node="observability")
    return ctx


def record_score(trace_id, name, value, comment=None, run_id=None,
                 observation_id=None, metadata=None):
    """记录评估分数：本地 trace_scores 落库 + Langfuse scores API 同步。

    observation_id 给定时分数挂在对应 span/generation 上（如 suite
    span 的 hit_rate、Critic span 的 critic_pass），否则挂 trace 级。
    """
    ensure_observability_schema()
    c = db.conn()
    c.execute("INSERT INTO trace_scores(trace_id,run_id,name,value,comment,created_at) "
              "VALUES(?,?,?,?,?,?)", (trace_id, run_id, name, float(value), comment, _now()))
    c.commit()
    c.close()
    lf = get_langfuse_client()
    if lf is not None and trace_id:
        try:
            kw = {}
            if observation_id:
                kw["observation_id"] = observation_id
            if metadata:
                kw["metadata"] = metadata
            lf.create_score(name=name, value=float(value), trace_id=trace_id,
                            comment=comment, **kw)
        except Exception:
            pass  # 分数已本地落库，上报失败静默（本地为权威回放源）
    return {"trace_id": trace_id, "run_id": run_id, "name": name, "value": float(value)}


# ---------------- 人工审批事件（span/score） ----------------

def record_approval(entity, entity_id, approved, actor, run_id=None, detail=None):
    """人工审批落观测：span + human_approval 分数（1=批准，0=驳回）。

    run_id 给定时挂到该运行的 trace（团队/流水线审批门）；否则以
    实体为单位开独立 trace（客服工单审批）。观测失败不打断审批动作。
    """
    try:
        detail = detail or {}
        if run_id:
            tid = lf_trace_id(run_id)
            record_event(run_id, "approval", "Approval",
                         {"entity": entity, "entity_id": str(entity_id),
                          "approved": bool(approved), "actor": actor, **detail},
                         node="approval", observation_type="span", trace_id=tid)
            record_score(tid, "human_approval", 1.0 if approved else 0.0,
                         comment=f"{entity} {entity_id} by {actor}", run_id=run_id)
            return {"trace_id": tid, "run_id": run_id}
        ctx = start_trace(f"approval-{entity}-{entity_id}",
                          name=f"approval:{entity}",
                          metadata={"entity": entity, "entity_id": str(entity_id)})
        with ctx.span(f"approval:{entity}", as_type="guardrail", agent="Approval",
                      node="approval",
                      input={"entity_id": str(entity_id), "actor": actor}) as sp:
            sp.set_output({"approved": bool(approved), **detail})
            sp.score("human_approval", 1.0 if approved else 0.0,
                     comment=f"{entity} {entity_id} by {actor}")
        ctx.end(status="approved" if approved else "rejected",
                output={"approved": bool(approved), "actor": actor})
        return {"trace_id": ctx.trace_id, "run_id": ctx.run_id}
    except Exception:
        return None


# ---------------- 评测集同步为 Langfuse Dataset ----------------

def sync_eval_datasets(suites=None) -> dict:
    """黄金集同步为 Langfuse Dataset（幂等：item id=suite:case_id）。

    未配置 Langfuse 时返回 enabled=False，不做任何事。单条失败计数
    errors 并继续（同步是增强，不阻塞评测）。
    """
    lf = get_langfuse_client()
    if lf is None:
        return {"enabled": False, "datasets": {}}
    from .eval.runner import SUITE_FILES, load_suite
    suites = suites or list(SUITE_FILES)
    out = {}
    for suite in suites:
        name = f"commercepilot-{suite}"
        created, errors = 0, 0
        try:
            lf.create_dataset(name=name,
                              description=f"CommercePilot 黄金集 {suite}（{SUITE_FILES[suite]}）",
                              metadata={"suite": suite, "source": SUITE_FILES[suite]})
        except Exception:
            pass  # 已存在时 create 可能报错，继续同步 items
        try:
            cases = load_suite(suite)
        except Exception as e:
            out[suite] = {"dataset": name, "items": 0, "errors": 1,
                          "error": f"{type(e).__name__}: {e}"[:200]}
            continue
        for case in cases:
            try:
                lf.create_dataset_item(
                    dataset_name=name, id=f"{suite}:{case.get('id')}",
                    input=case.get("input"), expected_output=case.get("expected"),
                    metadata={"kind": case.get("kind"), "note": case.get("note"),
                              "suite": suite})
                created += 1
            except Exception:
                errors += 1
        out[suite] = {"dataset": name, "items": created, "errors": errors}
    try:
        lf.flush()
    except Exception:
        pass
    return {"enabled": True, "datasets": out}


# ---------------- 离线兜底回放补传（backfill） ----------------

def backfill_run(run_id, force=False) -> dict:
    """把本地轨迹回放到 Langfuse（Langfuse 不可用期间的离线兜底补传）。

    仅补传「记录时 Langfuse 未启用或出现 langfuse_error」的运行；
    已补传过（存在 langfuse_backfilled 事件）且未 force 时跳过，
    避免重复观测。回放按本地 parent_id 重建嵌套（root/span 两级+
    span 内事件归属对应 span）。
    """
    lf = get_langfuse_client()
    if lf is None:
        return {"run_id": run_id, "backfilled": False, "reason": "langfuse_not_configured"}
    rep = replay(run_id)
    events = rep["events"]
    if not events:
        return {"run_id": run_id, "backfilled": False, "reason": "no_events"}
    types = [e["event_type"] for e in events]
    if "langfuse_backfilled" in types and not force:
        return {"run_id": run_id, "backfilled": False, "reason": "already_backfilled"}
    recorded_offline = any(
        (e["payload"].get("langfuse") is False
         or e["payload"].get("langfuse_client") is False) for e in events
        if e["event_type"] == "trace_start") or "langfuse_error" in types \
        or not any(e["event_type"] == "trace_start" for e in events)
    if not recorded_offline and not force:
        return {"run_id": run_id, "backfilled": False, "reason": "already_reported_live"}
    tid = rep["trace_id"]
    if not (tid and len(str(tid)) == 32 and all(ch in "0123456789abcdef" for ch in str(tid))):
        tid = lf_trace_id(run_id)
    name = next((e["payload"].get("name") for e in events
                 if e["event_type"] == "trace_start"), f"run:{run_id}")
    root = lf.start_observation(name=name or f"run:{run_id}", as_type="span",
                                trace_context={"trace_id": tid},
                                metadata={"run_id": run_id, "backfill": True})
    root_id = getattr(root, "id", None)
    span_lf_ids = {}   # local span_id -> langfuse observation id
    counts = {"observations": 0, "scores": 0, "errors": 0}

    def _parent_lf(local_parent):
        if local_parent and local_parent in span_lf_ids:
            return span_lf_ids[local_parent]
        return root_id

    # span 事件在本地于 span 结束时落库（seq 晚于其子事件），先建 span
    # 观测注册父级映射，再回放其余事件，嵌套关系才完整
    ordered = [e for e in events if e["event_type"] == "span"] + \
              [e for e in events if e["event_type"] != "span"]
    for e in ordered:
        et = e["event_type"]
        if et in ("trace_start", "trace_end", "langfuse_error", "langfuse_backfilled"):
            continue
        try:
            tc = {"trace_id": tid}
            plf = _parent_lf(e.get("parent_id"))
            if plf:
                tc["parent_span_id"] = plf
            if et == "span":
                obs = lf.start_observation(
                    name=e["payload"].get("name") or "span",
                    as_type=e["payload"].get("as_type") or "span",
                    trace_context=tc, input=e["payload"].get("input"),
                    output=e["payload"].get("output"),
                    metadata={"backfill": True, "seq": e["seq"]})
                sid = e["payload"].get("span_id")
                if sid and getattr(obs, "id", None):
                    span_lf_ids[sid] = obs.id
                obs.end()
            elif et == "llm_generation" or e.get("observation_type") == "generation":
                p = e["payload"]
                obs = lf.start_observation(
                    name=f"llm:{e.get('model') or p.get('model') or 'unknown'}",
                    as_type="generation", trace_context=tc,
                    input=p.get("input"), output=p.get("output"),
                    model=e.get("model") or p.get("model"),
                    usage_details={"input": int(p.get("tokens_in") or e.get("tokens_in") or 0),
                                   "output": int(p.get("tokens_out") or e.get("tokens_out") or 0)},
                    cost_details=({"total": float(p.get("cost_usd") or e.get("cost_usd") or 0)}
                                  if (p.get("cost_usd") or e.get("cost_usd")) else None),
                    metadata={"backfill": True, "seq": e["seq"]})
                obs.end()
            else:
                obs = lf.start_observation(
                    name=f"{e['agent']}:{et}", as_type="span", trace_context=tc,
                    input=e["payload"],
                    metadata={"backfill": True, "seq": e["seq"],
                              "node": e.get("node"), "duration_ms": e.get("duration_ms")})
                obs.end()
            counts["observations"] += 1
        except Exception:
            counts["errors"] += 1
    for s in rep["scores"]:
        try:
            lf.create_score(name=s["name"], value=float(s["value"]), trace_id=tid,
                            comment=s.get("comment"))
            counts["scores"] += 1
        except Exception:
            counts["errors"] += 1
    try:
        root.end()
        lf.flush()
    except Exception:
        counts["errors"] += 1
    _insert_event(run_id, tid, None, "event", "langfuse_backfilled", "observability",
                  {"counts": counts, "trace_url": trace_url(tid)},
                  node="observability")
    return {"run_id": run_id, "backfilled": True, "trace_id": tid,
            "trace_url": trace_url(tid), **counts}


def replay(run_id):
    """按运行 id 回放全部轨迹事件 + 分数（本地 schema 与 Langfuse 同构）。"""
    ensure_observability_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT seq,event_type,agent,payload_json,created_at,executor,model,duration_ms,"
        "tokens_in,tokens_out,cost_usd,cost_note,node,trace_id,parent_id,observation_type "
        "FROM trace_events WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
    scores = c.execute(
        "SELECT name,value,comment,created_at FROM trace_scores WHERE run_id=? ORDER BY id",
        (run_id,)).fetchall()
    c.close()
    events = [{"seq": r[0], "event_type": r[1], "agent": r[2],
               "payload": json.loads(r[3]), "created_at": r[4], "executor": r[5],
               "model": r[6], "duration_ms": r[7], "tokens_in": r[8],
               "tokens_out": r[9], "cost_usd": r[10], "cost_note": r[11],
               "node": r[12], "trace_id": r[13], "parent_id": r[14],
               "observation_type": r[15]} for r in rows]
    # db.add_trace 路径（分析图/团队图/Pipeline）不写 trace_id 列：回退为 run_id，
    # 保证回放样本始终带可关联的 trace 标识（Langfuse 路径则用其真实 trace_id）
    trace_id = next((e["trace_id"] for e in events if e["trace_id"]), None) or (run_id if events else None)
    # 五指标随回放一并产出（成功率/幻觉近似/延迟/成本/结构化失败率）
    metrics = None
    try:
        from .services.metrics import compute_metrics_from_events
        claims, status = None, None
        payload = db.get_analysis(run_id)
        if payload:
            claims, status = payload.get("claims"), payload.get("status")
        else:
            run = db.get_run(run_id)
            if run:
                status = run.get("status")
        metrics = compute_metrics_from_events(events, claims=claims, run_status=status)
    except Exception:
        metrics = None
    return {"run_id": run_id,
            "trace_id": trace_id,
            "events": events, "total": len(events),
            "scores": [{"name": s[0], "value": s[1], "comment": s[2],
                        "created_at": s[3]} for s in scores],
            "metrics": metrics,
            "langfuse_enabled": langfuse_enabled(),
            "langfuse_trace_url": trace_url(trace_id) if langfuse_enabled() else None}


# ---------------- 轨迹回放完整性校验（deep2-automation） ----------------
TERMINAL_EVENT_TYPES = {"trace_end", "run_completed", "run_failed", "decision"}
FIVE_METRIC_KEYS = ("success_rate", "hallucination_rate_approx", "latency_ms",
                    "cost_usd_per_run", "structured_validation_failure_rate")


def verify_replay(run_id) -> dict:
    """回放完整性校验：逐项检查轨迹可回放性，给完整率与问题清单。

    检查：事件非空 / seq 自 1 连续唯一有序 / trace_id 存在 / trace_id
    全程一致（非空值至多一种）/ 终局事件存在 / 载荷均为可解析 dict /
    五指标齐备 / 延迟样本>0 / 结构化尝试计数与事件一致。
    完整率=通过检查数/总检查数；duration_coverage 为信息项（不计入
    完整率，口径与五指标延迟样本一致）。
    """
    checks = []

    def add(name, passed, detail):
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    try:
        rep = replay(run_id)
    except Exception as e:  # 载荷损坏等：校验本身不抛异常，报失败
        return {"run_id": run_id, "total": 0, "completeness": 0.0,
                "checks": [{"check": "replay_readable", "passed": False,
                            "detail": f"{type(e).__name__}: {e}"}],
                "issues": [f"回放读取失败：{type(e).__name__}: {e}"],
                "metrics": None, "duration_coverage": 0.0}
    events = rep["events"]
    total = len(events)
    add("events_nonempty", total > 0, f"事件 {total} 条")
    seqs = [e["seq"] for e in events]
    add("seq_contiguous", seqs == list(range(1, total + 1)),
        f"seq 自 1 连续唯一有序：{seqs == list(range(1, total + 1))}"
        f"（首 {seqs[0] if seqs else None} 尾 {seqs[-1] if seqs else None}）")
    add("trace_id_present", bool(rep["trace_id"]), f"trace_id={rep['trace_id']}")
    distinct_tids = {e["trace_id"] for e in events if e["trace_id"]}
    add("trace_id_consistent", len(distinct_tids) <= 1,
        f"非空 trace_id 种类 {len(distinct_tids)}（add_trace 路径为空列，回退 run_id）")
    types = [e["event_type"] for e in events]
    terminal_hits = [t for t in types if t in TERMINAL_EVENT_TYPES]
    add("has_terminal", bool(terminal_hits),
        f"终局事件 {terminal_hits}（末事件 {types[-1] if types else None}）")
    bad_payloads = [e["seq"] for e in events if not isinstance(e["payload"], dict)]
    add("payloads_parseable", not bad_payloads,
        f"载荷非 dict 的 seq：{bad_payloads}" if bad_payloads else "全部载荷为 dict")
    metrics = rep["metrics"]
    five_ok = bool(metrics) and all(k in metrics for k in FIVE_METRIC_KEYS)
    add("five_metrics_present", five_ok,
        "五指标齐备" if five_ok else f"五指标缺失：metrics={metrics}")
    samples = (metrics or {}).get("latency_ms", {}).get("samples", 0)
    add("latency_samples_positive", samples > 0, f"延迟样本 {samples} 个")
    structured_ok = False
    structured_detail = "指标缺失，无法核对"
    if metrics:
        try:
            from .services.metrics import _is_structured_attempt
            recount = sum(1 for e in events if _is_structured_attempt(e))
            structured_ok = recount == metrics.get("structured_attempts")
            structured_detail = (f"结构化尝试：指标 {metrics.get('structured_attempts')} "
                                 f"vs 事件复算 {recount}")
        except Exception as e:
            structured_detail = f"复算失败：{e}"
    add("structured_attempts_consistent", structured_ok, structured_detail)
    passed = sum(1 for c in checks if c["passed"])
    issues = [f"{c['check']}: {c['detail']}" for c in checks if not c["passed"]]
    durations = sum(1 for e in events if e["duration_ms"] is not None)
    return {"run_id": run_id, "trace_id": rep["trace_id"], "total": total,
            "event_types": sorted(set(types)),
            "nodes": sorted({str(e["node"]) for e in events}),
            "checks": checks, "completeness": round(passed / len(checks), 4),
            "issues": issues, "metrics": metrics,
            "duration_coverage": round(durations / total, 4) if total else 0.0,
            "scores": rep["scores"]}


def replay_integrity_report(run_ids) -> dict:
    """多运行回放完整性汇总：逐运行校验 + 完整率 + 五指标聚合。"""
    per_run = [verify_replay(rid) for rid in run_ids]
    n = len(per_run)
    complete = sum(1 for r in per_run if r["completeness"] == 1.0)
    check_names = [c["check"] for c in per_run[0]["checks"]] if per_run else []
    per_check = {}
    for name in check_names:
        ok = sum(1 for r in per_run
                 for c in r["checks"] if c["check"] == name and c["passed"])
        per_check[name] = round(ok / n, 4) if n else 0.0
    aggregate = {"runs": 0}
    try:
        from .services.metrics import aggregate_metrics
        aggregate = aggregate_metrics([r["metrics"] for r in per_run if r["metrics"]])
    except Exception:
        pass
    return {"runs": n, "complete_runs": complete,
            "complete_rate": round(complete / n, 4) if n else 0.0,
            "mean_completeness": round(sum(r["completeness"] for r in per_run) / n, 4) if n else 0.0,
            "per_check_pass_rate": per_check,
            "five_metrics_aggregate": aggregate,
            "per_run": [{"run_id": r["run_id"], "total": r["total"],
                         "completeness": r["completeness"], "issues": r["issues"],
                         "duration_coverage": r["duration_coverage"],
                         "metrics": r["metrics"]} for r in per_run]}


def save_eval_run(run_id, suites, metrics, report):
    """评估运行历史落库（趋势 API 数据源）。"""
    ensure_observability_schema()
    c = db.conn()
    c.execute("INSERT OR REPLACE INTO eval_runs(id,created_at,suites_json,metrics_json,report_json) "
              "VALUES(?,?,?,?,?)",
              (run_id, _now(), json.dumps(suites, ensure_ascii=False),
               json.dumps(metrics, ensure_ascii=False, default=str),
               json.dumps(report, ensure_ascii=False, default=str)))
    c.commit()
    c.close()


def list_eval_runs(limit=50):
    ensure_observability_schema()
    c = db.conn()
    rows = c.execute("SELECT id,created_at,suites_json,metrics_json FROM eval_runs "
                     "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    c.close()
    return [{"id": r[0], "created_at": r[1], "suites": json.loads(r[2]),
             "metrics": json.loads(r[3])} for r in rows]


def latest_eval_run():
    runs = list_eval_runs(limit=1)
    if not runs:
        return None
    ensure_observability_schema()
    c = db.conn()
    row = c.execute("SELECT report_json FROM eval_runs WHERE id=?", (runs[0]["id"],)).fetchone()
    c.close()
    return json.loads(row[0]) if row else None
