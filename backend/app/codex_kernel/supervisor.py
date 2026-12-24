"""CodexSupervisor：app-server 进程池与 run 执行（P1 方案 §1.2）。

- 每用户 CODEX_HOME（config_render 剥离集）+ 懒启动进程池（全局上限 +
  每用户单进程）、健康探针、空闲回收、冷启串行化 + owner 预热。
- pin 0.179.0（rpc_client.codex_binary 固定路径）。
- user↔CODEX_HOME↔threadId↔run_id 映射落 PG（engine_switch）。
- run 生命周期复用 agent_run_store 状态机与租约；事件经 event_mapper
  落 PG，心跳经 heartbeat，审批经 approval_bridge。
- 故障：进程死亡 → 重启 + thread/read 对账（gap_recovered），对账
  失败标 interrupted；turn 超时 → interrupt → interrupted。终态必达。
"""
from __future__ import annotations

import os
import threading
import time
from typing import Optional

from . import config_render, engine_switch
from .approval_bridge import ApprovalBridge
from .event_mapper import EventMapper, RunEventState
from .heartbeat import HeartbeatManager
from .rpc_client import CodexRpcClient, RpcError

DEVELOPER_INSTRUCTIONS = (
    "你是 CommercePilot 电商运营 Agent。先识别意图并拆解问题，"
    "再用工具取证，结论必须引用证据；写动作先出草稿待审批。")

TERMINAL = {"completed", "failed", "cancelled", "interrupted",
            "waiting_approval"}


def _max_processes() -> int:
    try:
        return max(1, int(os.environ.get("CODEX_MAX_PROCESSES", "8")))
    except ValueError:
        return 8


def _idle_timeout_s() -> float:
    try:
        return float(os.environ.get("CODEX_IDLE_TIMEOUT_S", "600"))
    except ValueError:
        return 600.0


def _turn_timeout_s() -> float:
    try:
        return float(os.environ.get("CODEX_TURN_TIMEOUT_S", "900"))
    except ValueError:
        return 900.0


class _TurnCtx:
    def __init__(self, run_id: str, owner_id: str):
        self.run_id = run_id
        self.owner_id = owner_id
        self.state = RunEventState(run_id)
        self.done = threading.Event()
        self.fencing_token = None
        self.interrupted_by_host = False
        self.disconnect_reason = ""
        self.approval_declined = False  # elicitation 被拒（终态语义区分）
        # P1c 护城河状态
        self.critic_redo_done = False
        self.critic_result = None
        self.fault_ref_injected = False
        self.budget_interrupt_sent = False
        self.delegate_calls = 0
        self.credits_total = 0.0
        self._accumulated_delegate_id = None


class CodexSupervisor:
    def __init__(self):
        self._clients: dict[str, CodexRpcClient] = {}
        self._last_used: dict[str, float] = {}
        self._owner_locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        self._cold_sem = threading.Semaphore(2)
        self._active: dict[str, _TurnCtx] = {}       # run_id -> ctx
        self._active_by_owner: dict[str, str] = {}   # owner -> run_id
        self.heartbeat = HeartbeatManager()
        self.mapper = EventMapper(touch_fn=self.heartbeat.touch)
        try:
            _approval_timeout = float(
                os.environ.get("CP_APPROVAL_TIMEOUT_S", "600") or 600)
        except ValueError:
            _approval_timeout = 600.0
        self.approvals = ApprovalBridge(
            timeout_s=_approval_timeout,
            on_waiting=self._on_approval_waiting,
            on_decided=self._on_approval_decided)
        self._reaper_started = False

    # ------------------------------------------------------------ 进程池
    def _owner_lock(self, owner_id: str) -> threading.Lock:
        with self._lock:
            return self._owner_locks.setdefault(owner_id, threading.Lock())

    def get_or_start(self, owner_id: str) -> CodexRpcClient:
        with self._owner_lock(owner_id):
            client = self._clients.get(owner_id)
            if client is not None and client.alive and \
                    client.proc.poll() is None:
                self._last_used[owner_id] = time.monotonic()
                return client
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
                self._clients.pop(owner_id, None)
            self._evict_if_needed()
            home = config_render.render_home(owner_id)
            scratch = config_render.scratch_for(owner_id)
            with self._cold_sem:
                client = CodexRpcClient(
                    home, scratch,
                    on_notification=lambda m, p, o=owner_id:
                        self._on_notification(o, m, p),
                    on_server_request=lambda m, p, rid, o=owner_id:
                        self._on_server_request(o, m, p, rid),
                    on_disconnect=lambda o=owner_id:
                        self._on_disconnect(o))
                client.initialize(timeout=90)
            self._clients[owner_id] = client
            self._last_used[owner_id] = time.monotonic()
            self._ensure_reaper()
            return client

    def _evict_if_needed(self) -> None:
        with self._lock:
            alive = [o for o, c in self._clients.items() if c.alive]
            if len(alive) < _max_processes():
                return
            idle = sorted(
                (o for o in alive if o not in self._active_by_owner),
                key=lambda o: self._last_used.get(o, 0))
            for o in idle[:len(alive) - _max_processes() + 1]:
                try:
                    self._clients[o].close()
                except Exception:
                    pass
                self._clients.pop(o, None)

    def _ensure_reaper(self) -> None:
        if self._reaper_started:
            return
        self._reaper_started = True
        threading.Thread(target=self._reaper_loop, daemon=True,
                         name="codex-idle-reaper").start()

    def _reaper_loop(self) -> None:
        while True:
            time.sleep(30)
            now = time.monotonic()
            with self._lock:
                owners = list(self._clients.keys())
            for owner in owners:
                if owner in self._active_by_owner:
                    continue
                if now - self._last_used.get(owner, now) > _idle_timeout_s():
                    with self._owner_lock(owner):
                        client = self._clients.pop(owner, None)
                        if client is not None:
                            try:
                                client.close()
                            except Exception:
                                pass

    def prewarm(self, owner_id: str) -> dict:
        """owner 预热：拉起进程并完成 initialize（冷启不计入首内容）。"""
        t0 = time.monotonic()
        client = self.get_or_start(owner_id)
        return {"owner_id": owner_id, "pid": client.proc.pid,
                "warm_s": round(time.monotonic() - t0, 2),
                "alive": client.alive}

    def kill_process(self, owner_id: str) -> bool:
        """故障注入/运维：杀掉该用户 app-server 进程。"""
        with self._lock:
            client = self._clients.get(owner_id)
        if client is None:
            return False
        try:
            client.proc.kill()
            return True
        except Exception:
            return False

    def status(self) -> dict:
        with self._lock:
            return {
                "processes": [
                    {"owner_id": o, "pid": c.proc.pid, "alive": c.alive,
                     "codex_home": c.codex_home,
                     "active_run_id": self._active_by_owner.get(o)}
                    for o, c in self._clients.items()],
                "active_runs": list(self._active.keys()),
                "max_processes": _max_processes(),
            }

    # ------------------------------------------------------------ 回调
    def _ctx_for_owner(self, owner_id: str) -> Optional[_TurnCtx]:
        run_id = self._active_by_owner.get(owner_id)
        return self._active.get(run_id) if run_id else None

    @staticmethod
    def _thread_id_of(params: dict) -> str:
        params = params or {}
        tid = params.get("threadId") or params.get("thread_id")
        if tid:
            return str(tid)
        thread = params.get("thread") or {}
        if isinstance(thread, dict) and thread.get("id"):
            return str(thread["id"])
        turn = params.get("turn") or {}
        if isinstance(turn, dict) and turn.get("threadId"):
            return str(turn["threadId"])
        return ""

    def _ctx_for_thread(self, owner_id: str,
                        thread_id: str) -> Optional[_TurnCtx]:
        """按 threadId 路由（同用户并发 run 共用一个 app-server 进程，
        owner 单槽路由会串话：turn/completed 落到别的 run 致本 run
        悬空。thread/started 等新 thread 通知回退到尚无 thread 的
        owner ctx，再回退 owner 单槽）。"""
        with self._lock:
            ctxs = list(self._active.values())
        if thread_id:
            for ctx in ctxs:
                if ctx.state.thread_id == thread_id:
                    return ctx
        owner_ctxs = [c for c in ctxs if c.owner_id == owner_id]
        awaiting = [c for c in owner_ctxs if not c.state.thread_id]
        if len(awaiting) == 1:
            return awaiting[0]
        if len(owner_ctxs) == 1:
            return owner_ctxs[0]
        return self._ctx_for_owner(owner_id)

    def _on_notification(self, owner_id: str, method: str,
                         params: dict) -> None:
        ctx = self._ctx_for_thread(owner_id, self._thread_id_of(params))
        if ctx is None:
            return
        try:
            self.mapper.handle(ctx.state, method, params)
        except Exception:
            pass
        # 预算缰绳 token 口径（P1c）：tokenUsage 事件即时判定，
        # 超限异步 interrupt 硬停（不阻塞通知回调线程）
        if method == "thread/tokenUsage/updated":
            try:
                from . import moat
                usage = (params or {}).get("tokenUsage") or \
                    (params or {}).get("usage") or {}
                if moat.reins_for(ctx.run_id).on_token_usage(usage):
                    self._budget_interrupt(ctx)
            except Exception:
                pass
        if method == "turn/completed":
            ctx.done.set()

    def _budget_interrupt(self, ctx: _TurnCtx) -> None:
        """预算超限硬停：turn/interrupt + budget_tripped 事件留痕。"""
        if ctx.budget_interrupt_sent or ctx.done.is_set():
            return
        ctx.budget_interrupt_sent = True
        ctx.interrupted_by_host = True

        def _do():
            try:
                from . import moat
                snap = moat.reins_for(ctx.run_id).snapshot()
                from .. import agent_events
                agent_events.emit(ctx.run_id, "budget_tripped", {
                    "trip_kind": snap["trip_kind"],
                    "trip_detail": snap["trip_detail"],
                    "limits": snap["limits"],
                    "credits_so_far": snap["credits_so_far"],
                    "tokens": snap["tokens"],
                    "human_summary": "预算缰绳硬停：已 interrupt 本轮，"
                                     "按已收集证据 partial 收尾"},
                    agent_role="codex_kernel")
            except Exception:
                pass
            try:
                client = self.get_or_start(ctx.owner_id)
                client.turn_interrupt(ctx.state.thread_id,
                                      ctx.state.turn_id, timeout=30)
            except Exception:
                ctx.done.set()

        threading.Thread(target=_do, daemon=True,
                         name="codex-budget-interrupt").start()

    def _on_server_request(self, owner_id: str, method: str,
                           params: dict, request_id) -> dict:
        ctx = self._ctx_for_thread(owner_id, self._thread_id_of(params))
        run_id = ctx.run_id if ctx else ""
        return self.approvals.handle(run_id, method, params, request_id)

    def _on_approval_waiting(self, run_id: str) -> None:
        ctx = self._active.get(run_id)
        if ctx is None:
            return
        self._safe_transition(ctx, "waiting_approval",
                              stop_reason="mcp_elicitation")

    def _on_approval_decided(self, run_id: str, decision: str) -> None:
        ctx = self._active.get(run_id)
        if ctx is None:
            return
        if decision in ("decline", "cancel"):
            ctx.approval_declined = True
        if ctx.done.is_set():
            return
        self._safe_transition(ctx, "running",
                              stop_reason="elicitation_decided")

    def _on_disconnect(self, owner_id: str) -> None:
        with self._lock:
            self._clients.pop(owner_id, None)
            ctxs = [c for c in self._active.values()
                    if c.owner_id == owner_id]
        for ctx in ctxs:
            if ctx.done.is_set():
                continue
            ctx.disconnect_reason = "app_server_disconnected"
            threading.Thread(target=self._reconcile_after_disconnect,
                             args=(ctx,), daemon=True,
                             name="codex-reconcile").start()

    def _reconcile_after_disconnect(self, ctx: _TurnCtx) -> None:
        try:
            client = self.get_or_start(ctx.owner_id)
            snap = client.thread_read(ctx.state.thread_id, timeout=30)
            result = self.mapper.reconcile(ctx.state, snap)
            if result.get("turn_status") in ("completed", "interrupted",
                                             "failed"):
                ctx.done.set()
                return
            # 快照显示 turn 未终结但原进程已死：诚实 interrupted
            ctx.state.turn_status = "interrupted"
            ctx.done.set()
        except Exception:
            ctx.state.turn_status = "interrupted"
            ctx.done.set()

    # ------------------------------------------------------------ 状态机
    def _safe_transition(self, ctx: _TurnCtx, to_status: str, **kw) -> bool:
        from .. import agent_run_store as store
        try:
            store.transition(ctx.run_id, to_status,
                             fencing_token=ctx.fencing_token, **kw)
            return True
        except Exception:
            return False

    def _transition_terminal(self, ctx: _TurnCtx, to_status: str,
                             **kw) -> bool:
        """终态转移兜底：transition 失败时直写终态，run 绝不悬空
        （终态必达验收门）。waiting_approval 非直写终态，仅走
        transition（失败时补 running 中转再试）。"""
        if self._safe_transition(ctx, to_status, **kw):
            return True
        from .. import agent_run_store as store
        run = store.get_run(ctx.run_id)
        if run is not None and run["run_status"] in (
                "queued", "planning", "waiting_approval"):
            self._safe_transition(ctx, "running")
            if self._safe_transition(ctx, to_status, **kw):
                return True
        if to_status in ("completed", "failed", "cancelled"):
            try:
                return bool(store.mark_run_terminal_direct(
                    ctx.run_id, to_status,
                    stop_reason=str(kw.get("stop_reason") or "")[:200]))
            except Exception:
                return False
        return False

    def _run_state_name(self, run_id: str) -> str:
        from .. import agent_run_store as store
        run = store.get_run(run_id)
        if run is None:
            return "terminal"
        st = run["run_status"]
        if st in ("running", "planning"):
            return "running"
        if st == "waiting_approval":
            return "waiting_approval"
        return "terminal"

    # ------------------------------------------------------------ 执行
    def execute_run(self, run_id: str) -> None:
        """codex run 执行线程入口（由 router/分发点启动）。"""
        from .. import agent_run_store as store
        run = store.get_run(run_id)
        if run is None:
            return
        if run["run_status"] in ("completed", "failed", "cancelled"):
            return
        owner_id = str(run.get("owner_id") or "owner")
        ctx = _TurnCtx(run_id, owner_id)
        with self._lock:
            if run_id in self._active:
                return
            self._active[run_id] = ctx
            self._active_by_owner[owner_id] = run_id
        token = store.acquire_lease(run_id, f"codex-{os.getpid()}")
        if token is None:
            # 已被其他 worker 持有（重复派发）：直接退出
            with self._lock:
                self._active.pop(run_id, None)
                self._active_by_owner.pop(owner_id, None)
            return
        ctx.fencing_token = token
        lease_stop = threading.Event()
        threading.Thread(target=self._lease_loop,
                         args=(run_id, token, lease_stop), daemon=True).start()
        try:
            self._execute(ctx, run)
        except Exception as e:
            self._finalize_failed(ctx, f"execution_error: "
                                  f"{type(e).__name__}: {e}"[:300])
        finally:
            lease_stop.set()
            # 草稿审批等待期保留心跳保活（前端不误判断连）；心跳循环
            # 在 run 进入终态时自停（heartbeat._loop terminal 自停）
            try:
                _run_now = store.get_run(run_id)
                if _run_now is None or _run_now["run_status"] != \
                        "waiting_approval":
                    self.heartbeat.stop(run_id)
            except Exception:
                self.heartbeat.stop(run_id)
            with self._lock:
                self._active.pop(run_id, None)
                if self._active_by_owner.get(owner_id) == run_id:
                    self._active_by_owner.pop(owner_id, None)
            try:
                from . import moat, route_policy
                moat.drop_reins(run_id)
                route_policy.reset_scope(run_id)
            except Exception:
                pass
            try:
                store.release_lease(run_id, token)
            except Exception:
                pass

    def _lease_loop(self, run_id: str, token, stop: threading.Event) -> None:
        from .. import agent_run_store as store
        while not stop.wait(30):
            try:
                if not store.heartbeat(run_id, token):
                    return
            except Exception:
                return

    def _execute(self, ctx: _TurnCtx, run: dict) -> None:
        from .. import agent_run_store as store
        run_id = ctx.run_id
        st = run["run_status"]
        if st == "queued":
            self._safe_transition(ctx, "planning")
        elif st == "interrupted":
            self._safe_transition(ctx, "queued")
            self._safe_transition(ctx, "planning")
        self._safe_transition(ctx, "running")
        engine_switch.update_run_map(run_id, status="running")
        # 首内容即时可见：引擎启动状态卡（§1.2 冷启/会话建立期可见，
        # 首内容口径=发问→第一条可见内容事件，含心跳类状态事件）
        try:
            from .. import agent_events as _ae
            _ae.emit(run_id, "host_heartbeat", {
                "label": "引擎启动中 · 正在建立内核会话",
                "waiting_s": 0, "active_tool": None,
                "run_state": "running", "synthetic": True,
                "phase": "engine_starting"}, agent_role="codex_kernel")
        except Exception:
            pass
        self.heartbeat.start(run_id, lambda: self._run_state_name(run_id))
        client = self.get_or_start(ctx.owner_id)
        if not client.health_probe(timeout=5):
            client = self.get_or_start(ctx.owner_id)
        # M1 记忆接 Codex：thread resume 优先（同 CP 线程上一轮
        # codex_thread_id），失败回退新建并诚实标注；prompt 组装
        # 注入商家记忆（core 常驻+场景召回，带出处，上下文非证据）
        # 与线程上下文（摘要+近 2 轮），落 memory.recalled 事件。
        from . import memory_adapter
        continuity = {"mode": "new_thread"}
        thread_id = ""
        prev_thread = memory_adapter.previous_codex_thread_id(
            str(run.get("task_id") or ""), exclude_run_id=run_id)
        if prev_thread:
            try:
                th = client.thread_resume(
                    prev_thread,
                    config_render.scratch_for(ctx.owner_id),
                    DEVELOPER_INSTRUCTIONS, timeout=60)
                thread_id = (th.get("thread") or {}).get("id") or prev_thread
                continuity = {"mode": "resumed",
                              "resumed_thread_id": thread_id}
            except Exception as exc:
                continuity = {"mode": "resume_failed_new_thread",
                              "resume_error":
                              f"{type(exc).__name__}: {str(exc)[:160]}"}
                thread_id = ""
        if not thread_id:
            th = client.thread_start(
                config_render.scratch_for(ctx.owner_id),
                DEVELOPER_INSTRUCTIONS, timeout=120)
            thread_id = (th.get("thread") or {}).get("id") or ""
        ctx.state.thread_id = thread_id
        engine_switch.update_run_map(
            run_id, codex_thread_id=thread_id,
            codex_home=config_render.codex_home_for(ctx.owner_id))
        prompt = memory_adapter.build_run_prompt(run, continuity)["prompt"]
        ctx.state.started_mono = time.monotonic()
        t0 = time.monotonic()
        turn_res = client.turn_start(thread_id, prompt, timeout=120)
        turn_id = (turn_res.get("turn") or {}).get("id") or ""
        ctx.state.turn_id = turn_id
        engine_switch.update_run_map(run_id, codex_turn_id=turn_id)
        finished = self._wait_turn(ctx, client, thread_id)
        if not finished:
            ctx.interrupted_by_host = True
            try:
                client.turn_interrupt(thread_id, turn_id, timeout=30)
            except Exception:
                pass
            ctx.done.wait(30)
            if ctx.state.turn_status is None:
                ctx.state.turn_status = "interrupted"
        total_s = round(time.monotonic() - t0, 1)
        self._accumulate_delegate(ctx)
        # Critic 打回重做（P1c，上限 1 次）：终检不过且可重做时
        # 以纠正指令开新 turn，委托重做结论后再次终检
        redo = self._critic_gate(ctx, run)
        if redo is not None:
            self._run_redo_turn(ctx, client, thread_id, redo)
            total_s = round(time.monotonic() - t0, 1)
            self._accumulate_delegate(ctx)
        self._finalize(ctx, total_s)

    def _accumulate_delegate(self, ctx: _TurnCtx) -> None:
        """delegate credits 累积（幂等）：通知竞态下 delegate 结果
        可能在 _wait_turn 返回后才被 mapper 吸收，finalize 前补记
        一次；以 delegate dict 身份去重防重做轮次重复计数。"""
        delegate = ctx.state.delegate or {}
        if delegate and id(delegate) != ctx._accumulated_delegate_id:
            ctx._accumulated_delegate_id = id(delegate)
            ctx.delegate_calls += 1
            ctx.credits_total += float(delegate.get("credits") or 0)
            try:
                from . import moat
                moat.reins_for(ctx.run_id).on_credits(ctx.credits_total)
            except Exception:
                pass

    def _critic_gate(self, ctx: _TurnCtx, run: dict):
        """Critic 终检（重做判定）：返回纠正指令或 None（不重做）。

        打回条件：引用不存在的 evidence_ref 或内容护栏 tripwire，
        且未重做过、预算未打断、turn 正常完成、委托有结论。
        故障注入（验收③）：注入伪造引用触发打回链路。
        """
        from . import moat
        if not moat.critic_enabled() or ctx.critic_redo_done:
            return None
        state = ctx.state
        if (state.turn_status or "completed") != "completed":
            return None
        if ctx.interrupted_by_host or ctx.disconnect_reason:
            return None
        if moat.reins_for(ctx.run_id).tripped:
            return None
        delegate = state.delegate or {}
        conclusion = str(delegate.get("conclusion") or "").strip() \
            or state.message_text.strip()
        if not conclusion:
            return None
        from .. import agent_run_store as store
        evidence = []
        try:
            evidence = store.list_evidence(ctx.run_id, limit=200)
        except Exception:
            pass
        ledger_ids = [e["evidence_id"] for e in evidence]
        checked_text = conclusion
        if moat.fault_bad_ref() and not ctx.fault_ref_injected:
            ctx.fault_ref_injected = True
            checked_text = conclusion + "\n依据：[ev_fault0000000000]"
            try:
                from .. import agent_events
                agent_events.emit(ctx.run_id, "fault_injected", {
                    "kind": "bad_evidence_ref",
                    "ref": "ev_fault0000000000",
                    "human_summary": "故障注入：结论引用不存在的证据，"
                                     "验证 Critic 打回"}, agent_role="codex_kernel")
            except Exception:
                pass
        claims = [{"text": checked_text[:500],
                   "evidence_ids": moat.extract_cited_refs(
                       checked_text, delegate, [])}]
        result = moat.critic_check(checked_text, delegate, claims,
                                   ledger_ids)
        ctx.critic_result = result
        if result["passed"]:
            return None  # 通过事件由 _finalize 统一发射，避免重复
        ctx.critic_redo_done = True
        try:
            from .. import agent_events
            agent_events.emit(ctx.run_id, "critic_rejected", {
                "invalid_refs": result["invalid_refs"],
                "reasons": result["reasons"],
                "action": "redo",
                "human_summary": "Critic 打回：结论引用不存在的证据，"
                                 "已要求委托重做"}, agent_role="codex_kernel")
        except Exception:
            pass
        goal = run.get("goal") or ""
        correction = (
            "Critic 打回：上一版结论引用了证据账本中不存在的 "
            f"evidence_ref（{'、'.join(result['invalid_refs']) or '内容护栏未过'}），"
            "该引用无效。请重做结论：只引用已入账的 [evidence_id]，"
            "证据不足时先用工具补查再下结论，引用不存在的证据不得再出现。"
            "复述上轮结论/商家记忆时标注来源即可，不得把上轮或记忆中"
            "的引用当作本轮账本证据。\n"
            f"原任务：{goal}")
        # M1：重做委托是新会话，须带回记忆/线程上下文段，否则追问类
        # 任务重做时丢失上轮结论（2026-12-22 真跑实测）
        try:
            from . import memory_adapter
            ctx_segment = memory_adapter.build_run_prompt(
                run, {"mode": "critic_redo"}, emit=False
            ).get("context_segment") or ""
            if ctx_segment:
                correction = f"{correction}\n\n{ctx_segment}"
        except Exception:
            pass
        return correction

    def _run_redo_turn(self, ctx: _TurnCtx, client, thread_id: str,
                       correction: str) -> None:
        """Critic 打回重做 turn：新 turn 委托重做，终态必达。"""
        ctx.done = threading.Event()
        ctx.state.turn_status = None
        ctx.state.delegate = None
        ctx.state.delegate_parse_error = None
        ctx.state.message_text = ""
        try:
            from .. import agent_events
            agent_events.emit(ctx.run_id, "critic_redo_started", {
                "human_summary": "Critic 打回重做已开始（上限 1 次）"},
                agent_role="codex_kernel")
        except Exception:
            pass
        try:
            turn_res = client.turn_start(thread_id, correction,
                                         timeout=120)
            turn_id = (turn_res.get("turn") or {}).get("id") or ""
            ctx.state.turn_id = turn_id
            engine_switch.update_run_map(ctx.run_id,
                                         codex_turn_id=turn_id)
        except Exception:
            ctx.state.turn_status = "interrupted"
            return
        finished = self._wait_turn(ctx, client, thread_id)
        if not finished:
            try:
                client.turn_interrupt(thread_id, ctx.state.turn_id,
                                      timeout=30)
            except Exception:
                pass
            ctx.done.wait(30)
            if ctx.state.turn_status is None:
                ctx.state.turn_status = "interrupted"

    def _wait_turn(self, ctx: _TurnCtx, client, thread_id: str) -> bool:
        """分片等待 turn 终态 + thread/read 对账看门狗：通知丢失/
        误路由时以快照为准收尾，run 绝不悬空等满 turn 超时。"""
        deadline = time.monotonic() + _turn_timeout_s()
        while time.monotonic() < deadline:
            if ctx.done.wait(15):
                return True
            # 预算缰绳 credits 口径轮询（P1c）：delegate 结算 credits
            # 超限 → interrupt 后续执行，partial 收尾
            try:
                from . import moat
                delegate = ctx.state.delegate or {}
                credits = float(delegate.get("credits") or 0)
                if credits and moat.reins_for(ctx.run_id).on_credits(
                        ctx.credits_total + credits):
                    self._budget_interrupt(ctx)
            except Exception:
                pass
            try:
                snap = client.thread_read(thread_id, timeout=10)
                result = self.mapper.reconcile(ctx.state, snap)
                if result.get("turn_status") in ("completed",
                                                 "interrupted", "failed"):
                    ctx.done.set()
                    return True
            except Exception:
                pass  # 快照暂不可用：继续等通知/下一轮对账
        return ctx.done.is_set()

    # ------------------------------------------------------------ 收尾
    def _finalize(self, ctx: _TurnCtx, total_s: float) -> None:
        from .. import agent_events, agent_run_store as store
        from . import cost_ledger, moat
        run_id = ctx.run_id
        state = ctx.state
        run = store.get_run(run_id)
        if run is None or run["run_status"] in ("completed", "failed",
                                                "cancelled"):
            return
        self._accumulate_delegate(ctx)  # 通知竞态补记（幂等）
        delegate = state.delegate or {}
        credits = ctx.credits_total or float(delegate.get("credits") or 0)
        # 重规划第二程（新 ctx）不得把已入账 credits 覆盖为 0
        try:
            _existing = engine_switch.get_run_map(run_id) or {}
            credits = max(credits, float(_existing.get("credits") or 0))
        except Exception:
            pass
        if credits:
            try:
                store.settle_budget(
                    run_id, credits_actual=credits,
                    usage={"steps": int(delegate.get("num_turns") or 0),
                           "tool_calls": int(delegate.get("tool_uses") or 0)})
            except Exception:
                pass
        evidence = []
        try:
            evidence = store.list_evidence(run_id, limit=200)
        except Exception:
            pass
        evidence_ids = [e["evidence_id"] for e in evidence]
        conclusion = str(delegate.get("conclusion") or "").strip() \
            or state.message_text.strip()
        # 草稿/写提案 → 审批卡（两级审批的第二级）。重规划循环上限：
        # 草稿已被拒绝 ≥2 次后不再生成新审批卡，诚实收尾（防拒绝→
        # 重规划→再拒绝的 credits 循环）。
        rejected_drafts = sum(
            1 for a in store.list_approvals(run_id)
            if a.get("status") == "rejected"
            and (a.get("action") or {}).get("kind")
            in ("draft_publish", "write_proposal"))
        if rejected_drafts >= 2:
            pending_approvals = []
            if not conclusion:
                conclusion = ("草稿已被人工拒绝两次，本轮不再生成新草稿，"
                              "按已收集证据诚实收尾；未发送任何内容。")
        else:
            pending_approvals = self._create_draft_approvals(ctx, delegate)
        # ---- P1c 护城河：Critic 终检裁决 + 置信度分级 + 预算口径
        reins = moat.reins_for(run_id)
        budget_tripped = reins.tripped
        delegate_unavailable = (
            delegate.get("status") in ("needs_config", "error")
            or delegate.get("degraded_reason") in (
                "delegate_unavailable", "delegate_error",
                "budget_exceeded: 本轮 credits 预算已耗尽，未再发起委托")
            or str(delegate.get("degraded_reason") or "").startswith(
                "budget_exceeded"))
        if str(delegate.get("degraded_reason") or "").startswith(
                "budget_exceeded"):
            budget_tripped = True
        delegate_ok = bool(state.delegate) and \
            not state.delegate_parse_error and not delegate_unavailable
        cited = moat.extract_cited_refs(conclusion, delegate, [])
        claims = ([{"text": conclusion[:500], "evidence_ids": cited}]
                  if conclusion else [])
        critic = None
        if moat.critic_enabled() and conclusion and delegate_ok:
            checked_text = conclusion
            if moat.fault_bad_ref() and not ctx.fault_ref_injected:
                ctx.fault_ref_injected = True
                checked_text = conclusion + "\n依据：[ev_fault0000000000]"
                claims = [{"text": checked_text[:500],
                           "evidence_ids": moat.extract_cited_refs(
                               checked_text, delegate, [])}]
            critic = moat.critic_check(checked_text, delegate, claims,
                                       evidence_ids)
            ctx.critic_result = critic
            if not critic["passed"]:
                # 打回重做已用尽/不可重做 → 降级：剔除无效引用留痕
                conclusion = moat.strip_invalid_refs(
                    conclusion, critic["invalid_refs"])
                try:
                    agent_events.emit(run_id, "critic_rejected", {
                        "invalid_refs": critic["invalid_refs"],
                        "reasons": critic["reasons"],
                        "action": "downgrade",
                        "human_summary": "Critic 终检未通过，已剔除无效"
                                         "引用并降级 partial"},
                        agent_role="codex_kernel")
                except Exception:
                    pass
            else:
                try:
                    agent_events.emit(run_id, "critic.completed", {
                        "passed": True,
                        "cited_refs": critic["valid_refs"],
                        "independent_source_count": len({
                            e.get("source") for e in evidence
                            if e["evidence_id"] in set(
                                critic["valid_refs"])}),
                        "human_summary": "Critic 终检通过：引用均在"
                                         "证据账本内"},
                        agent_role="codex_kernel")
                except Exception:
                    pass
        extra_gaps = []
        if state.delegate_parse_error:
            extra_gaps.append({
                "item": "委托结果解析",
                "cause": state.delegate_parse_error.get("error", ""),
                "attempted_routes": ["tool_result_parser 单点解析"],
                "entry": "查看 delegate_guardrail_tripped 事件详情"})
        if delegate_unavailable:
            card = delegate.get("action_card") or {}
            extra_gaps.append({
                "item": "委托通道不可用",
                "cause": str(delegate.get("message")
                             or delegate.get("degraded_reason") or "")[:240],
                "attempted_routes": ["delegate_qoder 委托"],
                "entry": card.get("action") or "恢复委托通道后复跑",
                "action_card": card})
        graded = moat.grade(
            evidence=evidence,
            cited_refs=(critic["valid_refs"] if critic else cited),
            critic=critic, budget_tripped=budget_tripped,
            conclusion=conclusion, delegate_ok=delegate_ok,
            extra_gaps=extra_gaps)
        quality = graded["quality"]
        gaps = graded["gaps"]
        # 简单寒暄快路径（responses_router.fast_path_reply）：无取证
        # 需求，不进证据分级口径——否则「你好」被标 partial+证据
        # 缺口。仅当本轮确实未委托且 goal 整句命中寒暄时生效。
        if not state.delegate and conclusion:
            try:
                from .responses_router import fast_path_reply
                if fast_path_reply(str(run.get("goal") or "")):
                    quality = "verified"
                    gaps = []
                    graded["confidence"] = {
                        "level": "high",
                        "basis": "简单寒暄快路径直答，无取证需求，"
                                 "零 credits"}
            except Exception:
                pass
        cited_valid = graded["cited_valid"]
        claims_out = []
        if conclusion:
            claims_out = [{
                "text": conclusion[:500],
                "evidence_ids": cited_valid,
                "level": "high" if quality == "verified" else "medium",
                "level_basis": graded["confidence"]["basis"],
                "speculated": not cited_valid}]
        receipt = {
            "conclusion": {"claims": claims_out, "gaps": gaps,
                           "risks": []},
            "confidence": graded["confidence"],
            "gaps": gaps,
            "critic": ({"passed": critic["passed"],
                        "invalid_refs": critic["invalid_refs"],
                        "reasons": critic["reasons"]}
                       if critic else None),
            "budget": reins.snapshot(),
            "touchpoints": ([{"type": "approval", "required": True,
                              "label": "草稿待人工审批"}]
                            if pending_approvals else []),
        }
        turn_status = state.turn_status or "completed"
        delegate_failed = bool(state.delegate_parse_error) or any(
            tc.get("tool") == "delegate_qoder"
            and tc.get("status") in ("failed", "error")
            for tc in state.tool_calls)
        metrics = self._compute_metrics(run_id, state)
        engine_switch.update_run_map(
            run_id, credits=credits,
            first_content_s=metrics["first_content_s"],
            max_silence_s=metrics["max_silence_s"])
        # 成本账本逐 run 入账（P1c；终态确定后回填 terminal_state）
        try:
            cost_ledger.record_run_cost(
                run_id, task_id=str(run.get("task_id") or ""),
                owner_id=ctx.owner_id, credits=credits,
                delegate_calls=ctx.delegate_calls,
                token_usage_events=state.token_usage,
                evidence_count=len(evidence_ids),
                budget_tripped=budget_tripped,
                budget_trip_kind=reins.trip_kind,
                result_quality=quality, terminal_state="")
        except Exception:
            pass
        ctx._p1c = {"quality": quality, "gaps": gaps, "receipt": receipt,
                    "budget_tripped": budget_tripped,
                    "delegate_unavailable": delegate_unavailable,
                    "cited_valid": cited_valid,
                    "conclusion": conclusion,
                    "evidence_count": len(evidence_ids)}
        if budget_tripped:
            # 预算缰绳硬停收尾（P1c）：partial + 预算说明，不悬空
            if not ctx.budget_interrupt_sent:
                try:
                    agent_events.emit(run_id, "budget_tripped", {
                        "trip_kind": reins.trip_kind or "credits",
                        "trip_detail": reins.trip_detail or str(
                            delegate.get("degraded_reason") or ""),
                        "limits": reins.snapshot()["limits"],
                        "credits_so_far": credits,
                        "human_summary": "预算缰绳硬停：按已收集证据 "
                                         "partial 收尾"},
                        agent_role="codex_kernel")
                except Exception:
                    pass
            if not conclusion:
                conclusion = (
                    "预算缰绳硬停：本轮预算已超限，已按已收集证据诚实"
                    f"收尾（证据 {len(evidence_ids)} 条）。未执行步骤的"
                    "结论缺失，调高预算上限后可复跑补齐；未编造结论。")
                receipt["conclusion"]["claims"] = [{
                    "text": conclusion[:500],
                    "evidence_ids": cited_valid, "level": "medium",
                    "level_basis": graded["confidence"]["basis"],
                    "speculated": not cited_valid}]
            self._emit_conclusion(
                run_id, conclusion, evidence_ids, "partial", gaps,
                receipt, status="awaiting_approval" if pending_approvals
                else "concluded")
            if pending_approvals:
                self._transition_terminal(
                    ctx, "waiting_approval", result_quality="partial",
                    stop_reason="budget_exceeded",
                    event_payload={"receipt": receipt,
                                   "result_quality": "partial",
                                   "total_s": total_s, **metrics})
                engine_switch.update_run_map(
                    run_id, status="waiting_approval",
                    terminal_state="waiting_approval")
                self._record_terminal(ctx, "waiting_approval")
            else:
                self._transition_terminal(
                    ctx, "completed", result_quality="partial",
                    stop_reason="budget_exceeded",
                    event_payload={"receipt": receipt,
                                   "result_quality": "partial",
                                   "total_s": total_s, **metrics})
                engine_switch.update_run_map(
                    run_id, status="completed",
                    terminal_state="completed")
                self._record_terminal(ctx, "completed")
            return
        if delegate_unavailable:
            # fault-mcp 终态优化（P1c）：partial 降级文案 + 行动卡
            if not conclusion:
                conclusion = (
                    "委托通道当前不可用，本轮未能执行取证与生成，未编造"
                    "任何结论。已尝试路线：delegate_qoder 委托。"
                    "行动卡：恢复委托通道（MCP delegate 开关/Qoder "
                    "登录态）后可直接复跑本轮任务。")
            self._emit_conclusion(
                run_id, conclusion, evidence_ids, "partial", gaps,
                receipt, status="concluded")
            self._transition_terminal(
                ctx, "completed", result_quality="partial",
                stop_reason="delegate_unavailable",
                event_payload={"receipt": receipt,
                               "result_quality": "partial",
                               "total_s": total_s, **metrics})
            engine_switch.update_run_map(
                run_id, status="completed", terminal_state="completed")
            self._record_terminal(ctx, "completed")
            return
        if turn_status == "interrupted" or ctx.interrupted_by_host \
                or ctx.disconnect_reason:
            if pending_approvals:
                self._emit_conclusion(run_id, conclusion, evidence_ids,
                                      quality, gaps, receipt,
                                      status="awaiting_approval")
                self._transition_terminal(
                    ctx, "waiting_approval", result_quality=quality,
                    stop_reason="interrupted_with_draft",
                    event_payload={"receipt": receipt,
                                   "result_quality": quality,
                                   "total_s": total_s, **metrics})
                engine_switch.update_run_map(
                    run_id, status="waiting_approval",
                    terminal_state="waiting_approval")
                self._record_terminal(ctx, "waiting_approval")
                return
            self._transition_terminal(
                ctx, "interrupted", result_quality=quality,
                stop_reason=ctx.disconnect_reason or "turn_interrupted",
                event_payload={"receipt": receipt,
                               "result_quality": quality,
                               "total_s": total_s, **metrics})
            engine_switch.update_run_map(
                run_id, status="interrupted", terminal_state="interrupted")
            self._record_terminal(ctx, "interrupted")
            return
        if ctx.approval_declined and turn_status != "failed":
            # 审批链被人工拒绝：completed-with-rejection 诚实收尾
            # （拒绝是人的决定，不是执行失败）
            if not conclusion or "user rejected" in conclusion \
                    or "结果解析失败" in conclusion:
                conclusion = ("审批已被人工拒绝，本轮未执行任何写动作"
                              "（草稿未发布、消息未发送），"
                              "按已收集证据诚实收尾。")
            self._emit_conclusion(
                run_id, conclusion, evidence_ids, "partial", gaps, receipt,
                status="awaiting_approval" if pending_approvals
                else "concluded")
            if pending_approvals:
                self._transition_terminal(
                    ctx, "waiting_approval", result_quality="partial",
                    stop_reason="draft_awaiting_approval",
                    event_payload={"receipt": receipt,
                                   "result_quality": "partial",
                                   "total_s": total_s, **metrics})
                engine_switch.update_run_map(
                    run_id, status="waiting_approval",
                    terminal_state="waiting_approval")
            else:
                self._transition_terminal(
                    ctx, "completed", result_quality="partial",
                    stop_reason="approval_declined",
                    event_payload={"receipt": receipt,
                                   "result_quality": "partial",
                                   "total_s": total_s, **metrics})
                engine_switch.update_run_map(
                    run_id, status="completed",
                    terminal_state="completed")
            self._record_terminal(
                ctx, "waiting_approval" if pending_approvals
                else "completed")
            return
        if turn_status == "failed" or delegate_failed:
            reason = "delegate_failed" if delegate_failed else "turn_failed"
            agent_events.emit(run_id, "engine_error", {
                "message": "委托执行失败，已诚实收尾，可重试本轮任务",
                "human_summary": "委托失败已记录，未编造结论",
                "turn_error": state.turn_error}, agent_role="codex_kernel")
            self._transition_terminal(
                ctx, "failed", result_quality=quality, stop_reason=reason,
                event_payload={"receipt": receipt,
                               "result_quality": quality,
                               "total_s": total_s, **metrics})
            engine_switch.update_run_map(
                run_id, status="failed", terminal_state="failed")
            self._record_terminal(ctx, "failed")
            return
        # completed 路径
        self._emit_conclusion(
            run_id, conclusion, evidence_ids, quality, gaps, receipt,
            status="awaiting_approval" if pending_approvals else "concluded")
        if pending_approvals:
            self._transition_terminal(
                ctx, "waiting_approval", result_quality=quality,
                stop_reason="draft_awaiting_approval",
                event_payload={"receipt": receipt,
                               "result_quality": quality,
                               "total_s": total_s, **metrics})
            engine_switch.update_run_map(
                run_id, status="waiting_approval",
                terminal_state="waiting_approval")
        else:
            self._transition_terminal(
                ctx, "completed", result_quality=quality,
                stop_reason=("approval_declined" if rejected_drafts >= 2
                             else "completed"),
                event_payload={"receipt": receipt,
                               "result_quality": quality,
                               "total_s": total_s, **metrics})
            engine_switch.update_run_map(
                run_id, status="completed", terminal_state="completed")
        self._record_terminal(
            ctx, "waiting_approval" if pending_approvals else "completed")

    def _record_terminal(self, ctx: _TurnCtx, terminal_state: str) -> None:
        """成本账本终态回填 + 护城河状态回收（P1c）+ M1 记忆沉淀判定。

        沉淀在全部终态路径统一触发（completed/waiting_approval/
        interrupted/failed）：verified 结论与审批信号经门槛写入，
        partial 不沉淀为事实；失败不改变终态。草稿决定后的二次
        沉淀由 codex_kernel_router 钩子补（驳回信号在决定后才有）。
        """
        try:
            from . import cost_ledger, moat
            p1c = getattr(ctx, "_p1c", {}) or {}
            reins = moat.reins_for(ctx.run_id)
            cost_ledger.record_run_cost(
                ctx.run_id, owner_id=ctx.owner_id,
                credits=ctx.credits_total,
                delegate_calls=ctx.delegate_calls,
                token_usage_events=ctx.state.token_usage,
                evidence_count=int(p1c.get("evidence_count") or 0),
                budget_tripped=bool(p1c.get("budget_tripped")),
                budget_trip_kind=reins.trip_kind,
                result_quality=str(p1c.get("quality") or ""),
                terminal_state=terminal_state)
        except Exception:
            pass
        try:
            from . import memory_adapter
            p1c = getattr(ctx, "_p1c", {}) or {}
            memory_adapter.sediment_run(
                ctx.run_id, quality=str(p1c.get("quality") or ""),
                conclusion=str(p1c.get("conclusion") or ""),
                evidence_ids=p1c.get("cited_valid") or [],
                terminal_state=terminal_state)
        except Exception:
            pass

    def _emit_conclusion(self, run_id, conclusion, evidence_ids, quality,
                         gaps, receipt, status) -> None:
        from .. import agent_events
        agent_events.emit(run_id, "conclusion.emitted", {
            "status": status,
            "verdict": (conclusion[:200] if conclusion else "已完成"),
            "execution_mode": "codex_kernel_qoder_delegate",
            "evidence_ids": evidence_ids, "missing": gaps,
            "quality": quality,
            "confidence": receipt["confidence"],
            "claims": receipt["conclusion"]["claims"],
            "receipt": receipt}, agent_role="codex_kernel")

    def _create_draft_approvals(self, ctx: _TurnCtx,
                                delegate: dict) -> list[dict]:
        from .. import agent_run_store as store
        run_id = ctx.run_id
        created = []
        existing = {(a.get("artifact_id")) for a in store.list_approvals(run_id)
                    if a.get("status") == "pending"}
        for draft in delegate.get("drafts") or []:
            aid = draft.get("id")
            if not aid or aid in existing:
                continue
            art = store.get_artifact(aid)
            if art is None:
                continue
            approval = store.create_approval(
                run_id, "delegate_draft", aid, {
                    "kind": "draft_publish", "tool": "publish_draft",
                    "tool_name": "publish_draft",
                    "draft_kind": draft.get("kind"),
                    "note": "草稿发布审批：批准后按确切版本执行"},
                risk_level="medium")
            created.append(approval)
            self._emit_approval_requested(run_id, approval, art)
        for prop in delegate.get("write_proposals") or []:
            aid = prop.get("artifact_id")
            if not aid:
                art = store.create_artifact(
                    run_id, "write_proposal", prop,
                    evidence_ids=[])
                aid = art["artifact_id"] if "artifact_id" in art else art["id"]
            if aid in existing:
                continue
            approval = store.create_approval(
                run_id, "delegate_write", aid, {
                    "kind": "write_proposal",
                    "tool": prop.get("tool") or "write_tool",
                    "tool_name": prop.get("tool") or "write_tool",
                    "args": prop.get("args") or {},
                    "note": "写动作提案审批：批准后按确切版本执行"},
                risk_level="high")
            created.append(approval)
            self._emit_approval_requested(
                run_id, approval, store.get_artifact(aid))
        # 免审批档：草稿/写提案自动批准并执行确切版本，审计照常留痕
        from . import approval_mode as _am
        if created and _am.auto_approve(run_id):
            remaining = []
            for approval in created:
                try:
                    self.approvals.decide_draft(
                        approval["approval_id"], "accept",
                        decided_by="auto_approval_mode")
                    try:
                        from .. import agent_events
                        agent_events.emit(run_id, "approval_decided", {
                            "approval_id": approval["approval_id"],
                            "decision": "accept",
                            "decided_by": "auto_approval_mode",
                            "kind": (approval.get("action") or {}).get("kind"),
                        }, agent_role="codex_kernel")
                    except Exception:
                        pass
                except Exception:
                    remaining.append(approval)
            return remaining
        return created

    @staticmethod
    def _emit_approval_requested(run_id: str, approval: dict,
                                 art: Optional[dict]) -> None:
        """前端对齐事件 approval_requested（与 approval.required 并行）。"""
        try:
            from .. import agent_events
            content = (art or {}).get("content")
            summary = ""
            if isinstance(content, dict):
                summary = str(content.get("title")
                              or content.get("text") or "")[:200]
            elif isinstance(content, str):
                summary = content[:200]
            agent_events.emit(run_id, "approval_requested", {
                "approval_id": approval["approval_id"],
                "artifact_id": approval.get("artifact_id"),
                "artifact_hash": approval.get("artifact_hash") or "",
                "artifact_version": approval.get("artifact_version"),
                "artifact_summary": summary,
                "kind": (approval.get("action") or {}).get("kind"),
                "tool": (approval.get("action") or {}).get("tool"),
                "risk_level": approval.get("risk_level")},
                agent_role="codex_kernel")
        except Exception:
            pass

    def _finalize_failed(self, ctx: _TurnCtx, reason: str) -> None:
        from .. import agent_run_store as store
        run = store.get_run(ctx.run_id)
        if run is None or run["run_status"] in ("completed", "failed",
                                                "cancelled"):
            return
        # queued/planning 不能直达 interrupted：先 running 再收尾
        if run["run_status"] in ("queued", "planning"):
            self._safe_transition(ctx, "planning")
            self._safe_transition(ctx, "running")
        ok = self._safe_transition(ctx, "failed", stop_reason=reason[:200])
        if not ok:
            try:
                store.mark_run_terminal_direct(
                    ctx.run_id, "failed", stop_reason=reason[:200],
                    error=reason[:500])
            except Exception:
                pass
        engine_switch.update_run_map(ctx.run_id, status="failed",
                                     terminal_state="failed")
        # M1 沉淀判定（failed 结论不沉淀为事实，审批信号照常判定）
        try:
            from . import memory_adapter
            memory_adapter.sediment_run(ctx.run_id, quality="failed",
                                        terminal_state="failed")
        except Exception:
            pass

    def _compute_metrics(self, run_id: str,
                         state: RunEventState) -> dict:
        from .. import agent_events
        from datetime import datetime
        events = agent_events.list_events(run_id, after_seq=0, limit=5000)
        stamps = []
        for e in events:
            try:
                stamps.append(datetime.fromisoformat(
                    e["occurred_at"]).timestamp())
            except Exception:
                pass
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        seqs = [e["seq"] for e in events]
        return {
            "first_content_s": state.first_content_s,
            "max_silence_s": round(max(gaps), 3) if gaps else None,
            "event_count": len(events),
            "seq_monotonic": seqs == sorted(seqs)
            and len(seqs) == len(set(seqs)),
            "reasoning_deltas": state.reasoning_deltas,
        }

    # ------------------------------------------------------------ 控制面
    def steer(self, run_id: str, text: str) -> dict:
        ctx = self._active.get(run_id)
        if ctx is None:
            raise KeyError("运行不在 codex 活跃集（可能已终态）")
        client = self.get_or_start(ctx.owner_id)
        client.turn_steer(ctx.state.thread_id, ctx.state.turn_id, text)
        return {"run_id": run_id, "steered": True}

    def interrupt(self, run_id: str) -> dict:
        """中断 run 并保证终态：无活跃 turn（Codex 已收尾但通知
        丢失/误路由）时以 thread/read 对账收尾；ctx 不在活跃集但
        run 非终态（孤儿 run）时直写终态。绝不因 no active turn
        让 run 悬空。"""
        from .. import agent_run_store as store
        ctx = self._active.get(run_id)
        if ctx is None:
            run = store.get_run(run_id)
            if run is None:
                raise KeyError(f"运行不存在: {run_id}")
            if run["run_status"] in ("completed", "failed", "cancelled",
                                     "interrupted"):
                return {"run_id": run_id, "interrupted": True,
                        "already_terminal": run["run_status"]}
            # 孤儿 run：执行线程已不在，直写终态
            orphan = _TurnCtx(run_id, str(run.get("owner_id") or "owner"))
            self._transition_terminal(
                orphan, "interrupted", stop_reason="orphan_interrupt")
            run2 = store.get_run(run_id)
            if run2["run_status"] not in ("interrupted", "completed",
                                          "failed", "cancelled"):
                try:
                    store.mark_run_terminal_direct(
                        run_id, "cancelled",
                        stop_reason="orphan_interrupt")
                except Exception:
                    pass
            engine_switch.update_run_map(
                run_id, status="interrupted",
                terminal_state="interrupted")
            self.heartbeat.stop(run_id)
            return {"run_id": run_id, "interrupted": True,
                    "orphan_recovered": True}
        ctx.interrupted_by_host = True
        try:
            client = self.get_or_start(ctx.owner_id)
            client.turn_interrupt(ctx.state.thread_id, ctx.state.turn_id)
        except Exception:
            # no active turn 等：turn 已在 Codex 侧结束或不可达，
            # 对账后本地收尾（_execute 的 _wait_turn/_finalize 接管）
            try:
                client = self.get_or_start(ctx.owner_id)
                snap = client.thread_read(ctx.state.thread_id, timeout=10)
                self.mapper.reconcile(ctx.state, snap)
            except Exception:
                pass
            if ctx.state.turn_status is None:
                ctx.state.turn_status = "interrupted"
            ctx.done.set()
            return {"run_id": run_id, "interrupted": True,
                    "no_active_turn_recovered": True}
        return {"run_id": run_id, "interrupted": True}

    def start_run_async(self, run_id: str) -> None:
        threading.Thread(target=self.execute_run, args=(run_id,),
                         daemon=True,
                         name=f"codex-run-{run_id[:12]}").start()


_SUPERVISOR: Optional[CodexSupervisor] = None
_SUP_LOCK = threading.Lock()


def get_supervisor() -> CodexSupervisor:
    global _SUPERVISOR
    with _SUP_LOCK:
        if _SUPERVISOR is None:
            _SUPERVISOR = CodexSupervisor()
        return _SUPERVISOR
