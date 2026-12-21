"""Qoder Agent SDK 运行器：温会话池 + 流式事件消费 + 同步桥。

模型驱动 Harness（2026-12-18）的模型面收口。Spike 实测口径：
- QoderSDKClient 长会话 + include_partial_messages=True 给出
  StreamEvent：content_block_delta 的 text_delta（token 级）与
  input_json_delta（工具参数增量）；thinking 为加密
  redacted_thinking（无 thinking_delta），原始思维链不呈现，
  思考可见性由模型 commentary 文本承担。
- 冷连接约 21s、会话复用后首字约 2.1s → 温会话池：预连接槽位
  独占借出，run 结束后断开并后台补位新连接（上下文按 run 隔离，
  不跨 run 复用会话历史；SDK 的 query(session_id) 仅线缆元数据，
  本地 CLI 会话与连接绑定，故隔离以连接为单位）。
- ResultMessage.total_credits 为本轮 credits，经回调入预算账本。
- 鉴权 AccessTokenAuthOptions(access_token=环境变量)，cli_path 用
  QODER_CLI_PATH 定位结果；permission_mode='default'（daemon 会话
  不支持 dontAsk）；extra_args 传 reasoning-effort/context-window。

async 桥方案：独立守护线程跑 asyncio 事件循环（SDK 全 async），
同步 supervisor 线程经 run_coroutine_threadsafe 提交并阻塞等待；
工具 handler 内的同步网关执行由桥层 run_in_executor 卸载，
不阻塞事件循环。取消/暂停经 check_control 轮询（1s 粒度）+
client.interrupt() 传播。
"""
from __future__ import annotations

import asyncio
import os
import threading
import time

BASE_SYSTEM_PROMPT = (
    "你是 CommercePilot 的电商运营 Agent（Supervisor），服务一位商家。"
    "你以工具取证为唯一事实来源：所有数字、价格、状态判断必须来自"
    "工具返回的证据，禁止编造；证据不足时换工具/换数据源/换查询"
    "继续取证，穷尽后在结论中明示缺口与补齐入口，不给出无据方向。\n"
    "工作方式：\n"
    "1. 第一步先用一句话说明你对问题的拆解理由，然后调用 "
    "update_plan 把问题拆成子问题/待办清单（初始全部 pending）；"
    "执行中每完成一步更新状态（in_progress/completed）；反思补查"
    "需要调整拆解时再调 update_plan。\n"
    "2. 调工具前先用一句话说明意图与判断依据（为什么调这个工具、"
    "期望拿到什么证据），再发起调用。\n"
    "3. 工具结果回喂后据此决定下一步：证据够了就收尾，缺什么就"
    "针对性补查，不要重复已成功的相同调用。\n"
    "4. 写动作（发送/上架/建单等）只能生成待审批提案：调用写工具"
    "后会收到已生成提案的说明，人工批准后才执行；不要声称已发送/"
    "已上架。生成类正文（客服回复草稿、上架文案等）用 save_draft "
    "落库。客服类任务须先 save_draft(kind=support_draft) 落库回复"
    "草稿，再调用发送/建单类写工具生成审批提案，并在结论中引用"
    "草稿 artifact_id 与提案 id。\n"
    "5. 最终结论直接回答用户问题：先给结论与方向，再给依据；每条"
    "关键判断以 [ev_xxx] 引用对应证据 id；最后单列缺口与风险"
    "（没有则写无）。结论面向商家，用简洁中文。"
)


class QoderSDKUnavailable(RuntimeError):
    """SDK 导入/配置/连接不可用：supervisor 据此回退规划路径。"""


class ModelLoopTimeout(RuntimeError):
    """单采样空闲超时或整轮墙钟超限。"""


class ModelLoopControl(RuntimeError):
    """运行控制中断：kind ∈ cancel|pause|budget。"""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


class ModelLoopBudget(RuntimeError):
    """步数/credits 预算耗尽：降级收尾（与 Control budget 同义）。"""


# ---------------------------------------------------------------- 可用性
_SDK_MODULE = None
_SDK_IMPORT_ERROR = ""


def _import_sdk():
    global _SDK_MODULE, _SDK_IMPORT_ERROR
    if _SDK_MODULE is not None:
        return _SDK_MODULE
    if _SDK_IMPORT_ERROR:
        raise QoderSDKUnavailable(_SDK_IMPORT_ERROR)
    try:
        import qoder_agent_sdk
        _SDK_MODULE = qoder_agent_sdk
        return _SDK_MODULE
    except Exception as e:
        _SDK_IMPORT_ERROR = f"qoder-agent-sdk 导入失败：{type(e).__name__}: {e}"
        raise QoderSDKUnavailable(_SDK_IMPORT_ERROR)


def _pat() -> str:
    """PAT 只从环境读（QODER_PERSONAL_ACCESS_TOKEN），不打印不落盘。"""
    return os.environ.get("QODER_PERSONAL_ACCESS_TOKEN", "").strip()


def sdk_status() -> dict:
    """SDK 可用性（导入+PAT+CLI 三件套），不发起连接。

    鉴权定版（2026-12-18）：固定 PAT 无头模式，不假设交互式登录态、
    不触发 qodercli login；PAT 缺失即不可用，原因明示「未配置 PAT」。
    """
    try:
        _import_sdk()
    except QoderSDKUnavailable as e:
        return {"available": False, "reason": str(e),
                "pat_configured": bool(_pat())}
    if not _pat():
        return {"available": False, "pat_configured": False,
                "reason": "未配置 PAT（QODER_PERSONAL_ACCESS_TOKEN）："
                          "在模型配置页填写 PAT 或设置环境变量后可启用"}
    try:
        from .model_providers import find_qoder_cli
        cli = find_qoder_cli()
    except Exception:
        cli = ""
    if not cli:
        return {"available": False, "pat_configured": True,
                "reason": "未检测到 qodercli 可执行文件"}
    return {"available": True, "reason": "", "cli_path": cli,
            "auth": "pat", "pat_configured": True}


def _build_options(can_use_tool, mcp_servers=None):
    sdk = _import_sdk()
    token = _pat()
    if not token:
        raise QoderSDKUnavailable(
            "未配置 PAT（QODER_PERSONAL_ACCESS_TOKEN）")
    auth = sdk.AccessTokenAuthOptions(access_token=token)
    from .model_providers import find_qoder_cli
    model = (os.environ.get("QODER_MODEL", "").strip()
             or os.environ.get("LLM_MODEL", "").strip() or "Ultimate")
    kwargs = {}
    if mcp_servers:
        # MCP 服务器必须在连接/initialize 时注册：运行期
        # set_mcp_servers 在本 SDK+CLI 组合下静默无操作
        # （2026-12-18 实测 added=[]、mcp_status 为空，模型侧
        # mcp_list 返回 tools=[]），故槽位连接即带目录服务器。
        kwargs["mcp_servers"] = mcp_servers
    return sdk.QoderAgentOptions(
        auth=auth,
        cli_path=find_qoder_cli() or None,
        model=model,
        system_prompt=BASE_SYSTEM_PROMPT,
        permission_mode="default",
        include_partial_messages=True,
        tools=[],
        allowed_tools=[],
        can_use_tool=can_use_tool,
        max_turns=64,
        extra_args={
            "reasoning-effort": os.environ.get(
                "QODER_REASONING_EFFORT", "").strip() or "high",
            "context-window": os.environ.get(
                "QODER_CONTEXT_WINDOW", "").strip() or "1000000",
        },
        **kwargs,
    )


class EventMapper:
    """SDK 流式事件 → 统一采样事件（sink 回调，纯映射可单测）。

    sink 接口（与网关适配器共用，见 model_router）：
    turn_start(turn) / text_delta(text) / flush_text(as_answer) /
    tool_args(call_id, registry_name, args_text累积) /
    tool_call(call_id, registry_name, args) /
    turn_end(turn, tool_calls, commentary_override) /
    sample_end(final_text, finish_reason, usage) / status(s, detail)。
    phase 划分（commentary/answer）与事件下发在 sink 内完成。
    thinking/redacted_thinking 块不呈现原始思维链。

    文本分类（2026-12-18 验收修复）：按 content block 缓冲——text
    block 的 delta 先缓冲至块结束；同轮随后出现 tool_use block
    时逐条回放为 reasoning（sink flush_text(False) → reasoning.
    delta + reasoning.completed），终局轮（无工具调用）回放为
    answer（flush_text(True) → message.delta answer）。真实 SDK
    事件序中 message_stop 可先于 tool_use block 到达（文本段先
    收尾、工具段随后），故 message_stop 不作分类决断：分类决断点
    为 tool_use block start（→reasoning）或权威 AssistantMessage
    （含工具→reasoning，不含→answer）；缓冲以 block 为界，决断
    在相邻块/权威消息到达时完成，不整轮攒包。
    """

    def __init__(self, sink, bridge=None, run_id=""):
        self.sink = sink
        self.bridge = bridge
        self.run_id = run_id
        self.round = 0
        self.final_text = ""
        self.answer_text = ""
        self.credits = 0.0
        self.num_turns = 0
        self.stop_reason = ""
        self.tool_uses: list = []
        self._text_chunks: list = []
        self._round_has_tool = False
        self._tool_blocks: dict = {}
        # block 级缓冲：当前 text block 增量 + 已结束待分类的块
        self._cur_block: list | None = None
        self._pending_blocks: list = []
        self._round_streamed_text = False

    # ------------------------------------------------------------ 元工具
    @staticmethod
    def _meta_kind(raw_name):
        """CLI 懒加载元工具分类：discovery|call|None（直达工具）。"""
        name = str(raw_name or "").strip()
        if name in ("mcp_list", "mcp_get"):
            return "discovery"
        if name == "mcp_call":
            return "call"
        return None

    def _resolve_call(self, raw_name, args):
        """mcp_call 解包 → (展示名, 注册表名|None, 有效参数)。"""
        args = dict(args or {})
        if self.bridge is not None:
            reg, eff, _disc = self.bridge.unwrap_meta_call(
                raw_name, args)
            if reg:
                return reg, reg, eff
            inner = str(args.get("toolName") or args.get("tool_name")
                        or "")
            return inner or str(raw_name or ""), None, eff
        inner = str(args.get("toolName") or args.get("tool_name") or "")
        eff = args.get("arguments")
        return (inner or str(raw_name or "")), None, \
            dict(eff) if isinstance(eff, dict) else {}

    # ------------------------------------------------------------ 缓冲决断
    def _close_cur_block(self):
        if self._cur_block is not None:
            if self._cur_block:
                self._pending_blocks.append(self._cur_block)
            self._cur_block = None

    def _resolve_pending(self, as_reasoning: bool):
        """待分类 text block 逐块回放（保持增量粒度与顺序）。"""
        self._close_cur_block()
        blocks, self._pending_blocks = self._pending_blocks, []
        for chunks in blocks:
            for ch in chunks:
                self.sink.text_delta(ch)
            self.sink.flush_text(not as_reasoning)

    # -- StreamEvent（dict 形态）
    def feed_stream_event(self, event: dict):
        if not isinstance(event, dict):
            return
        etype = event.get("type")
        if etype == "message_start":
            # 上一轮遗留待分类块（无权威消息兜底时）：按其工具标记决断
            if self._pending_blocks or self._cur_block:
                self._resolve_pending(self._round_has_tool)
            self.round += 1
            self._round_has_tool = False
            self._round_streamed_text = False
            self._tool_blocks = {}
            self.sink.turn_start(self.round)
            self.sink.status("streaming", "模型采样中")
        elif etype == "content_block_start":
            block = event.get("content_block") or {}
            btype = block.get("type")
            idx = event.get("index")
            if btype == "text":
                self._close_cur_block()
                self._cur_block = []
                self._text_chunks = []
            elif btype == "tool_use":
                self._round_has_tool = True
                # 同轮 text block 后跟 tool_use → reasoning 通道
                self._resolve_pending(True)
                raw = str(block.get("name") or "")
                meta = self._meta_kind(raw)
                if meta == "discovery":
                    # 发现元工具不下发工具事件（无业务执行/证据）
                    self._tool_blocks[idx] = {
                        "id": block.get("id") or "", "name": raw,
                        "partial": "", "meta": meta}
                    return
                if meta == "call":
                    # 内层工具名待参数增量到达后解析再下发 progress
                    self._tool_blocks[idx] = {
                        "id": block.get("id") or "", "name": "",
                        "partial": "", "meta": meta, "resolved": False}
                    return
                reg = None
                if self.bridge is not None:
                    reg = self.bridge.registry_name(raw)
                name = reg or raw
                self._tool_blocks[idx] = {
                    "id": block.get("id") or "", "name": name,
                    "partial": "", "meta": None}
                self.sink.tool_args(self._tool_blocks[idx]["id"], name, "")
        elif etype == "content_block_delta":
            delta = event.get("delta") or {}
            dtype = delta.get("type")
            if dtype == "text_delta":
                text = str(delta.get("text") or "")
                if self._cur_block is None:
                    self._cur_block = []
                self._cur_block.append(text)
                self._text_chunks.append(text)
                self._round_streamed_text = True
            elif dtype == "input_json_delta":
                tb = self._tool_blocks.get(event.get("index"))
                if tb is not None:
                    tb["partial"] += str(delta.get("partial_json") or "")
                    if tb.get("meta") == "discovery":
                        pass
                    elif tb.get("meta") == "call":
                        if not tb.get("resolved"):
                            import re as _re
                            m = _re.search(
                                r'"toolName"\s*:\s*"([^"]+)"',
                                tb["partial"])
                            if m:
                                reg = None
                                if self.bridge is not None:
                                    reg = self.bridge.registry_name(
                                        m.group(1))
                                tb["name"] = reg or m.group(1)
                                tb["resolved"] = True
                        if tb.get("resolved"):
                            self.sink.tool_args(tb["id"], tb["name"],
                                                tb["partial"])
                    else:
                        self.sink.tool_args(tb["id"], tb["name"],
                                            tb["partial"])
        elif etype == "content_block_stop":
            self._close_cur_block()
        elif etype == "message_delta":
            delta = event.get("delta") or {}
            if str(delta.get("stop_reason") or "") == "tool_use":
                self._round_has_tool = True
                self._resolve_pending(True)
        elif etype == "message_stop":
            # 不决断：真实 SDK 中 tool_use 段可随后到达，决断等
            # tool_use block / AssistantMessage（见类 docstring）
            self._close_cur_block()

    # -- AssistantMessage（权威块）
    def feed_assistant_blocks(self, blocks: list):
        tool_calls = []
        has_tool = any((b or {}).get("type") == "tool_use"
                       for b in blocks or [])
        for b in blocks or []:
            btype = b.get("type")
            if btype == "tool_use":
                raw = str(b.get("name") or "")
                args = b.get("input") or {}
                if self._meta_kind(raw) == "discovery":
                    continue
                if self._meta_kind(raw) == "call":
                    name, reg, args = self._resolve_call(raw, args)
                else:
                    reg = None
                    if self.bridge is not None:
                        reg = self.bridge.registry_name(raw)
                    name = reg or raw
                if self.bridge is not None and reg:
                    self.bridge.register_tool_use(b.get("id") or "",
                                                  reg, args)
                self.tool_uses.append({"tool": name,
                                       "tool_call_id": b.get("id") or "",
                                       "args": args})
                self.sink.tool_call(b.get("id") or "", name, args)
                tool_calls.append({"id": b.get("id") or "", "name": name,
                                   "arguments": args})
            elif btype == "text" and not self._round_streamed_text \
                    and not self.answer_text:
                # 无流式增量时的兜底（partial 缺失）：按块文本映射，
                # 分类随本消息工具标记（下方统一决断）
                text = str(b.get("text") or "")
                if text:
                    self._pending_blocks.append([text])
                    self._text_chunks = [text]
        if tool_calls:
            self._round_has_tool = True
            self._resolve_pending(True)
            self.sink.turn_end(self.round, tool_calls, None)
        elif has_tool:
            # 仅发现元工具的轮次：文本仍属 commentary，决断为
            # reasoning，但不下发业务 turn_end
            self._round_has_tool = True
            self._resolve_pending(True)
        else:
            # 纯文本 AssistantMessage 不决断：真实 SDK 把文本段与
            # 工具段拆成先后两条 AssistantMessage（同轮），工具段
            # 随后到达时由 tool_use block / 工具 AssistantMessage
            # 决断为 reasoning；终局轮由 ResultMessage（feed_result）
            # 或下一轮 message_start 决断为 answer。
            self._close_cur_block()

    def feed_result(self, result: dict):
        self.credits = float(result.get("total_credits") or 0.0)
        self.num_turns = int(result.get("num_turns") or self.round)
        self.stop_reason = str(result.get("stop_reason") or "")
        text = str(result.get("result") or "")
        self.final_text = text or self.answer_text
        # 终局决断：遗留待分类块按本轮工具标记回放后再做权威对齐
        if self._pending_blocks or self._cur_block:
            self._resolve_pending(self._round_has_tool)
        self.sink.sample_end(text, self.stop_reason,
                             {"total_credits": self.credits,
                              "num_turns": self.num_turns})
        if text:
            self.answer_text = text

    def summary(self) -> dict:
        return {"final_text": self.final_text or self.answer_text,
                "credits": self.credits, "num_turns": self.num_turns,
                "rounds": self.round, "stop_reason": self.stop_reason,
                "tool_uses": list(self.tool_uses)}


# ---------------------------------------------------------------- 温会话池
class _LoopThread:
    """独立事件循环线程：SDK async 全部在此跑，同步侧经 Future 桥接。"""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(
            target=self._run, daemon=True, name="qoder-sdk-loop")
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def call_soon(self, fn):
        self.loop.call_soon_threadsafe(fn)


_LOOP_THREAD = None
_LOOP_LOCK = threading.Lock()


def _loop_thread() -> _LoopThread:
    global _LOOP_THREAD
    with _LOOP_LOCK:
        if _LOOP_THREAD is None:
            _LOOP_THREAD = _LoopThread()
        return _LOOP_THREAD


class _Slot:
    def __init__(self, pool):
        self.pool = pool
        self.client = None
        self.holder = {"bridge": None}
        self.ready = False
        self.borrowed = False
        self.connecting = False
        self._ready_event = None
        # 连接后 MCP 注册核验：None=未知（状态查询失败不阻断），
        # 0=服务器未注册/无工具（采样前按不可用回退，禁止静默空跑）
        self.mcp_tool_count = None

    async def _can_use_tool(self, tool_name, tool_input, context):
        bridge = self.holder.get("bridge")
        if bridge is None:
            sdk = _import_sdk()
            return sdk.PermissionResultDeny(
                behavior="deny", message="会话未绑定运行，已拒绝",
                interrupt=False)
        return await bridge.can_use_tool(tool_name, tool_input, context)

    def _event(self):
        if self._ready_event is None:
            self._ready_event = asyncio.Event()
        return self._ready_event

    async def connect(self):
        if self.connecting:
            await self._event().wait()
            return
        self.connecting = True
        self._event().clear()
        try:
            sdk = _import_sdk()
            from .mcp_tool_bridge import SERVER_NAME, \
                build_slot_server_config
            self.client = sdk.QoderSDKClient(
                options=_build_options(
                    self._can_use_tool,
                    mcp_servers={SERVER_NAME: build_slot_server_config(
                        self.holder)}))
            await self.client.connect()
            self.mcp_tool_count = await self._verify_mcp()
            self.ready = True
        finally:
            self.connecting = False
            self._event().set()

    async def _verify_mcp(self):
        """连接后核验 MCP 注册（尽力而为）：返回工具数或 None。"""
        try:
            status = await self.client.get_mcp_status()
        except Exception:
            return None
        try:
            from .mcp_tool_bridge import SERVER_NAME
            servers = (status or {}).get("mcpServers") or []
            for srv in servers:
                if not isinstance(srv, dict):
                    continue
                if str(srv.get("name") or "") != SERVER_NAME:
                    continue
                tools = srv.get("tools") or []
                return len(tools) if isinstance(tools, list) else 0
            return 0
        except Exception:
            return None

    async def wait_ready(self, timeout_s=60.0):
        if self.ready and self.client is not None:
            return True
        if self.connecting:
            try:
                await asyncio.wait_for(self._event().wait(),
                                       timeout=timeout_s)
            except asyncio.TimeoutError:
                return False
            return bool(self.ready and self.client is not None)
        return False

    async def disconnect(self):
        self.ready = False
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None


class WarmSessionPool:
    """温会话池：预连接槽位独占借出，归还后断开并后台补位。

    隔离口径：连接即会话（CLI 会话与连接绑定），run 结束断开，
    下一 run 用全新连接，杜绝跨 run 上下文串扰；补位在后台完成，
    借出时大概率已温（冷连接仅首跑与池耗尽时发生）。
    """

    def __init__(self, size=None):
        self.size = max(1, int(size or os.environ.get(
            "CP_QODER_POOL_SIZE", "2")))
        self._slots = [_Slot(self) for _ in range(self.size)]
        self._sem = None
        self._started = False

    async def _ensure_sem(self):
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.size)

    async def prewarm(self):
        await self._ensure_sem()
        if self._started:
            return
        self._started = True
        for slot in self._slots:
            asyncio.create_task(self._connect_slot(slot))

    async def _connect_slot(self, slot):
        try:
            await slot.connect()
        except Exception:
            slot.ready = False

    async def acquire(self, timeout_s=60.0) -> _Slot:
        """借槽：优先已温槽位；槽位后台连接中则等其就绪，不重复冷连。

        2026-12-18 验收修复：旧实现按 holder 空闲选槽，归还后槽位
        断开重连中（约 21s）即被下一次借出同步冷连，意图/主循环
        首内容被冷连接吞掉。现按 ready 优先、connecting 等待、
        最后才同步连接的顺序借槽，禁止为单次采样新建冷连接抢跑。
        """
        await self.prewarm()
        try:
            await asyncio.wait_for(self._sem.acquire(),
                                   timeout=timeout_s)
        except asyncio.TimeoutError:
            raise QoderSDKUnavailable("温会话池繁忙：等待空闲会话超时")
        # 同步选槽并立即标记 borrowed（选槽与标记之间无 await，
        # 事件循环单线程内原子）：并发借出不得选中同一槽位，
        # 否则一方的归还断开会打断另一方采样（Not connected）
        free = [s for s in self._slots if not s.borrowed]
        slot = next((s for s in free
                     if s.ready and s.client is not None), None) \
            or next((s for s in free if s.connecting), None) \
            or (free[0] if free else self._slots[0])
        slot.borrowed = True
        try:
            if slot.ready and slot.client is not None:
                return slot
            if slot.connecting and await slot.wait_ready(timeout_s):
                return slot
            await slot.connect()
        except QoderSDKUnavailable:
            slot.borrowed = False
            self._sem.release()
            raise
        except Exception as e:
            slot.borrowed = False
            self._sem.release()
            raise QoderSDKUnavailable(
                f"Qoder SDK 连接失败：{type(e).__name__}: "
                f"{str(e)[:200]}")
        return slot

    async def release(self, slot: _Slot):
        slot.holder["bridge"] = None
        slot.borrowed = False
        await slot.disconnect()
        self._sem.release()
        asyncio.create_task(self._connect_slot(slot))


_POOL = None
_POOL_LOCK = threading.Lock()


def _pool() -> WarmSessionPool:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = WarmSessionPool()
        return _POOL


def prewarm_pool() -> None:
    """后端启动预热（warmup 调用；失败静默，首跑时再连）。"""
    st = sdk_status()
    if not st["available"]:
        return
    try:
        _loop_thread().submit(_pool().prewarm())
    except Exception:
        pass


# ---------------------------------------------------------------- 同步入口
def _message_to_dicts(msg):
    """SDK 消息 → mapper 输入（按类名分派，不硬依赖类对象）。"""
    name = type(msg).__name__
    if name == "StreamEvent":
        return ("stream", getattr(msg, "event", {}) or {})
    if name == "AssistantMessage":
        blocks = []
        for b in getattr(msg, "content", []) or []:
            bn = type(b).__name__
            if bn == "TextBlock":
                blocks.append({"type": "text",
                               "text": getattr(b, "text", "")})
            elif bn == "ToolUseBlock":
                blocks.append({"type": "tool_use",
                               "id": getattr(b, "id", ""),
                               "name": getattr(b, "name", ""),
                               "input": getattr(b, "input", {}) or {}})
            elif bn in ("ThinkingBlock",):
                blocks.append({"type": "thinking"})
            else:
                blocks.append({"type": bn.lower()})
        return ("assistant", blocks)
    if name == "ResultMessage":
        return ("result", {
            "total_credits": getattr(msg, "total_credits", None),
            "num_turns": getattr(msg, "num_turns", 0),
            "stop_reason": getattr(msg, "stop_reason", ""),
            "result": getattr(msg, "result", ""),
            "is_error": getattr(msg, "is_error", False),
            "errors": getattr(msg, "errors", None)})
    return ("other", name)


async def _acquire_client_async(session):
    """借出连接（池槽或测试工厂客户端），不发起采样。"""
    if session.client_factory is not None:
        client = session.client_factory()
        await client.connect()
        session.client = client
        return
    pool = _pool()
    slot = await pool.acquire()
    session.pool = pool
    session.slot = slot
    session.client = slot.client


async def _release_client_async(session):
    if session.slot is not None and session.pool is not None:
        slot, pool = session.slot, session.pool
        session.slot = None
        session.pool = None
        session.client = None
        await pool.release(slot)
    elif session.client is not None:
        client, session.client = session.client, None
        try:
            await client.disconnect()
        except Exception:
            pass


async def _query_async(session, *, bridge, prompt, sink, check_control,
                       on_ready, on_credits, max_turns,
                       idle_timeout_s, wall_deadline_s, run_id):
    """在已借出连接上执行一轮采样（意图首轮/主循环共用同一连接）。"""
    client = session.client
    if session.slot is not None:
        client = session.slot.client or client
        session.client = client
    if client is None:
        raise QoderSDKUnavailable("借出会话连接已断开")
    mapper = EventMapper(sink, bridge=bridge, run_id=run_id)
    if session.slot is not None:
        session.slot.holder["bridge"] = bridge
    else:
        bind = getattr(client, "bind_bridge", None)
        if callable(bind):
            bind(bridge)
    t0 = time.monotonic()
    try:
        try:
            if bridge is not None and session.slot is not None:
                # 槽位连接时已注册目录服务器（运行期 set_mcp_servers
                # 静默无操作，不再调用）；注册为空按不可用回退，
                # 禁止模型在零工具下静默空跑出「无法判断」。
                if session.slot.mcp_tool_count == 0:
                    raise QoderSDKUnavailable(
                        "MCP 工具注册为空（槽位连接未带工具目录）")
            elif bridge is not None:
                result = await client.set_mcp_servers(
                    {bridge.server_name: bridge.server_config()})
                errors = (result or {}).get("errors") \
                    if isinstance(result, dict) else None
                if errors:
                    raise QoderSDKUnavailable(
                        f"MCP 服务器注册失败：{str(errors)[:200]}")
            if on_ready is not None:
                on_ready()
            await client.query(prompt)
        except Exception as e:
            # 连接失效（CLI 已断开）：按不可用处理供上层回退，
            # 不让连接异常穿透成运行失败
            if type(e).__name__ == "CLIConnectionError" \
                    or "Not connected" in str(e):
                raise QoderSDKUnavailable(
                    f"Qoder SDK 连接失效：{str(e)[:160]}") from e
            raise
        agen = client.receive_response()
        last_event_ts = time.monotonic()
        # 注意：禁止用 wait_for(agen.__anext__()) 做轮询——超时取消会
        # 杀死异步生成器（工具 handler 在 executor 线程继续跑、流却
        # 已断，收尾与工具完成竞态）。用持久 task + asyncio.wait
        # 只等不取消，控制检查在等待间隙进行。
        next_task = asyncio.ensure_future(agen.__anext__())
        try:
            while True:
                ctrl = check_control() if check_control else None
                if ctrl in ("cancel", "pause"):
                    try:
                        await client.interrupt()
                    except Exception:
                        pass
                    raise ModelLoopControl(ctrl)
                if bridge is not None and bridge.control_request:
                    raise ModelLoopControl(bridge.control_request)
                if time.monotonic() - t0 > wall_deadline_s:
                    try:
                        await client.interrupt()
                    except Exception:
                        pass
                    raise ModelLoopTimeout(
                        f"模型循环墙钟超限（>{wall_deadline_s:.0f}s）")
                done, _pending = await asyncio.wait({next_task},
                                                    timeout=1.0)
                if not done:
                    # 单采样硬超时：事件间隔超限即中断（沿用既有 180s 口径）
                    if time.monotonic() - last_event_ts > idle_timeout_s:
                        try:
                            await client.interrupt()
                        except Exception:
                            pass
                        raise ModelLoopTimeout(
                            f"模型采样空闲超时（>{idle_timeout_s:.0f}s 无事件）")
                    continue
                try:
                    msg = next_task.result()
                except StopAsyncIteration:
                    break
                next_task = asyncio.ensure_future(agen.__anext__())
                last_event_ts = time.monotonic()
                kind, payload = _message_to_dicts(msg)
                if kind == "stream":
                    mapper.feed_stream_event(payload)
                elif kind == "assistant":
                    _tools_before = len(mapper.tool_uses)
                    mapper.feed_assistant_blocks(payload)
                    if bridge is not None and bridge.budget_exhausted \
                            and len(mapper.tool_uses) > _tools_before:
                        # 预算已耗尽仍发起新工具调用：中断并降级收尾
                        # （模型若直接收尾出结论则不打断，ResultMessage
                        # 正常结算 credits）
                        try:
                            await client.interrupt()
                        except Exception:
                            pass
                        raise ModelLoopControl("budget")
                    if mapper.round > max_turns:
                        try:
                            await client.interrupt()
                        except Exception:
                            pass
                        raise ModelLoopControl("budget")
                elif kind == "result":
                    mapper.feed_result(payload)
                    if on_credits is not None:
                        try:
                            on_credits(mapper.credits, payload)
                        except Exception:
                            pass
                    if payload.get("is_error"):
                        raise ModelLoopTimeout(
                            "模型返回错误结果："
                            + str(payload.get("errors") or "")[:200])
                    break
        finally:
            if not next_task.done():
                next_task.cancel()
    finally:
        # 采样结束不归还连接：归还由 BorrowedSession.close 统一做
        # （意图首轮与主循环共用同一借出会话，避免二次冷连接）
        if session.slot is not None:
            session.slot.holder["bridge"] = None
    return mapper.summary()


class BorrowedSession:
    """单 run 借出会话：温池借槽一次，意图首轮+主循环共用。

    2026-12-18 验收修复：意图采样禁止独立短会话冷连接——同一
    借出连接先跑意图采样（首轮），再跑主循环/快速通道，run
    结束统一归还（断开+后台补位，上下文按 run 隔离口径不变）。
    采样中途异常（超时/中断）标记 broken，下一次 run_query
    重新借槽，保证回退语义不被坏连接拖累。
    """

    def __init__(self, client_factory=None, run_id=""):
        self.client_factory = client_factory
        self.run_id = run_id
        self.client = None
        self.slot = None
        self.pool = None
        self._acquired = False
        self._broken = False
        self._closed = False
        self._unavailable = ""

    def _ensure(self):
        if self._closed:
            raise QoderSDKUnavailable("借出会话已关闭")
        if self._unavailable:
            raise QoderSDKUnavailable(self._unavailable)
        if self._acquired and not self._broken:
            return
        if self._acquired and self._broken:
            self._release_now()
        if self.client_factory is None:
            st = sdk_status()
            if not st["available"]:
                self._unavailable = st["reason"]
                raise QoderSDKUnavailable(st["reason"])
        lt = _loop_thread()
        try:
            lt.submit(_acquire_client_async(self)).result()
        except QoderSDKUnavailable as e:
            self._unavailable = str(e)
            raise
        self._acquired = True
        self._broken = False

    def _release_now(self):
        if not self._acquired:
            return
        self._acquired = False
        try:
            _loop_thread().submit(
                _release_client_async(self)).result(timeout=30)
        except Exception:
            pass

    def run_query(self, *, bridge, prompt, sink, check_control=None,
                  on_ready=None, on_credits=None, max_turns=24,
                  idle_timeout_s=180.0, wall_deadline_s=300.0) -> dict:
        """在借出连接上跑一轮采样；异常标记 broken 待重借。"""
        self._ensure()
        lt = _loop_thread()
        fut = lt.submit(_query_async(
            self, bridge=bridge, prompt=prompt, sink=sink,
            check_control=check_control, on_ready=on_ready,
            on_credits=on_credits, max_turns=max_turns,
            idle_timeout_s=idle_timeout_s,
            wall_deadline_s=wall_deadline_s, run_id=self.run_id))
        try:
            return fut.result()
        except BaseException:
            self._broken = True
            raise

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._release_now()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def borrow_session(client_factory=None, run_id="") -> BorrowedSession:
    """借出单 run 会话（懒借：首轮 run_query 时才占槽）。"""
    return BorrowedSession(client_factory=client_factory, run_id=run_id)


def run_model_session(*, bridge, prompt, sink, check_control=None,
                      on_ready=None, on_credits=None, max_turns=24,
                      idle_timeout_s=180.0, wall_deadline_s=300.0,
                      client_factory=None, run_id="") -> dict:
    """同步执行一轮模型会话（阻塞调用线程，事件经 sink 实时下发）。

    抛 QoderSDKUnavailable（连接前失败，供回退）、ModelLoopTimeout、
    ModelLoopControl(cancel/pause/budget)。返回 mapper.summary()。
    单轮入口经 BorrowedSession 实现（借→采→还），与多轮共用
    同一连接路径。
    """
    session = BorrowedSession(client_factory=client_factory,
                              run_id=run_id)
    try:
        return session.run_query(
            bridge=bridge, prompt=prompt, sink=sink,
            check_control=check_control, on_ready=on_ready,
            on_credits=on_credits, max_turns=max_turns,
            idle_timeout_s=idle_timeout_s,
            wall_deadline_s=wall_deadline_s)
    finally:
        session.close()
