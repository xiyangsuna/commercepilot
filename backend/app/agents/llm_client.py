"""LiteLLM 库嵌入式网关客户端（企业级 P0-6，借用 LiteLLM 65k★ MIT）。

库模式嵌入（不另起代理服务）：LiteLLM 统一路由 DeepSeek / 百炼
DashScope / Ollama / OpenAI / 任意 OpenAI-compatible 服务；本层补
单商家场景需要的：provider fallback 链、调用限流（RPM）、单次运行
成本上限熔断、用量计量。LiteLLM 不可用时回退 httpx 直连并明示
gateway=httpx-fallback。

成本台账：record_usage() 把每次运行用量落 trace_events 的
llm_usage 事件（executor/model/tokens/cost_usd 列 + payload 含
cost_cny），cost_ledger() 按运行聚合，供经营复盘消费。

传输层可注入（transport callable）供 mock 测试；extra_kwargs 可
透传 LiteLLM 参数（如测试用 mock_response）。
"""
import json
import os
import time
from datetime import datetime, timezone

# LiteLLM 成本表本地优先：禁止启动/首调时远程抓取成本表阻塞（离线/代理环境下会重试约 50s）。
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import httpx

from ..config import LLMConfig, llm_config


class LLMError(Exception):
    """LLM 调用失败基类（降级原因以 str(e) 明示）。"""

class LLMUnavailable(LLMError):
    """服务不可达/重试耗尽（全部 provider）。"""

class LLMOutputInvalid(LLMError):
    """响应结构不合规（无 choices/内容为空/JSON 解析失败）。"""

class CostCapExceeded(LLMError):
    """单次运行成本达到上限，熔断。"""

class LLMCancelled(LLMError):
    """运行被取消（Qoder 子进程已终止）；不 fallback、不重试、不伪装成功。"""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _litellm_available() -> bool:
    import importlib.util
    return importlib.util.find_spec("litellm") is not None


class LLMClient:
    # 无原生 token 流的 provider：流式接口只发等待状态，不伪造 delta
    NON_STREAMING_PROVIDERS = frozenset({"qoder", "claude_code", "muse_bridge"})

    def __init__(self, config: LLMConfig = None, transport=None,
                 http_client=None, sleep_fn=None, extra_kwargs: dict = None,
                 scene: str = None, stream_transport=None):
        # deep2-models：scene 给定时按场景路由取模型（config.llm_config(scene)），
        # 未命中回退既有 env 链；显式 config 优先（测试注入不变）。
        self.scene = scene
        self.config = config or llm_config(scene)
        self._transport = transport          # callable(messages, tools, max_tokens) -> dict
        # 流式注入点（测试）：callable(messages, tools, max_tokens) -> Iterable[str|dict]
        self._stream_transport = stream_transport
        self._http = http_client             # httpx.Client（可注入 MockTransport）
        self._sleep = sleep_fn or time.sleep
        self._extra_kwargs = extra_kwargs or {}
        self._last_call_ts = 0.0
        self.gateway = "muse-bridge" if self.config.provider == "muse_bridge" else (
            "litellm" if (_litellm_available() and transport is None) else (
                "mock-transport" if transport is not None else "httpx-fallback"))
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0,
                      "cost_cny": 0.0, "cost_usd": 0.0, "calls": 0,
                      "retries": 0, "latency_ms": 0, "tool_calls": 0,
                      "provider": self.config.provider,
                      "model": self.config.model,
                      "fallback_used": None, "gateway": self.gateway}

    def effective_config(self) -> dict:
        """实际生效模型配置（运行快照与管理端差异标注依据）。"""
        cfg = self.config
        version = None
        try:
            from .model_providers import config_version
            version = config_version()
        except Exception:
            version = None
        return {
            "provider": cfg.provider, "model": cfg.model,
            "config_version": version,
            "context_window": getattr(cfg, "context_window", None),
            "reasoning_effort": getattr(cfg, "reasoning_effort", None),
            "tool_protocol": "prompt_json" if cfg.provider == "qoder" else "native",
            "gateway": self.gateway, "enabled": self.enabled,
        }

    @property
    def enabled(self) -> bool:
        return self.config.enabled or self._transport is not None

    def reset_usage(self):
        keep = {"provider": self.config.provider, "model": self.config.model,
                "gateway": self.gateway}
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0,
                      "cost_cny": 0.0, "cost_usd": 0.0, "calls": 0,
                      "retries": 0, "latency_ms": 0, "tool_calls": 0,
                      "fallback_used": None, **keep}

    def _check_cost_cap(self):
        if self.usage["cost_cny"] >= self.config.max_cost_cny:
            raise CostCapExceeded(
                f"单次运行成本已达上限 ¥{self.config.max_cost_cny}"
                f"（累计 ¥{self.usage['cost_cny']:.4f}），熔断降级")

    def _rate_limit(self):
        rpm = self.config.rpm or 0
        if rpm <= 0:
            return
        min_interval = 60.0 / rpm
        wait = self._last_call_ts + min_interval - time.time()
        if wait > 0:
            self._sleep(wait)

    # ---- 单 provider 调用 ----

    def _call_provider(self, entry: dict, messages, tools, max_tokens):
        """调用单个 provider，返回原始响应 dict（OpenAI 形状）。"""
        if self._transport is not None:
            return self._transport(messages, tools, max_tokens)
        if entry.get("provider") == "muse_bridge":
            return self._call_bridge(entry, messages, tools, max_tokens)
        if entry.get("provider") == "qoder":
            # Qoder：官方 qodercli 无头模式薄层（工具走提示词 JSON 协议，
            # 解析失败按纯文本降级并在 usage 标注；限制见 docs/model-providers.md）
            from .model_providers import QoderCancelledError, call_qoder_cli
            try:
                return call_qoder_cli(
                    messages, tools=tools,
                    model=entry["litellm_model"].split("/", 1)[-1],
                    timeout_s=max(self.config.timeout_s, 180.0),
                    max_tokens=max_tokens,
                    run_id=getattr(self, "run_id", None),
                    token=entry.get("api_key") or "")
            except QoderCancelledError as e:
                raise LLMCancelled(str(e)) from e
            except Exception as e:
                raise LLMUnavailable(str(e)) from e
        if entry.get("provider") == "claude_code":
            # deep2-models 可选 provider：官方 claude CLI 薄层（限制见 docs）
            from .model_providers import call_claude_cli
            try:
                return call_claude_cli(messages, model=entry["litellm_model"].split("/", 1)[-1],
                                       timeout_s=max(self.config.timeout_s, 120.0))
            except Exception as e:
                raise LLMUnavailable(str(e)) from e
        if _litellm_available():
            return self._call_litellm(entry, messages, tools, max_tokens)
        return self._call_httpx(entry, messages, tools, max_tokens)

    def _call_bridge(self, entry, messages, tools, max_tokens):
        """Muse 桥接：优先 HTTP 源头（OpenAI 兼容）。

        源头在本机时不可达回退文件队列；远端源头不可达抛
        BridgeSourceUnreachable → 本层判 LLMUnavailable，分析链路
        降级规则执行器并以「桥接源头不可达，已回退规则模式」明示。
        超时/守卫拒绝直接判不可用不重试提交（避免重复入队）。
        """
        from .muse_bridge import (BridgeForbidden, BridgeSourceError,
                                  BridgeTimeout, submit_preferred)
        model = entry["litellm_model"].split("/", 1)[-1]
        try:
            raw, transport_used = submit_preferred(
                messages, tools=tools, max_tokens=max_tokens, model=model)
        except (BridgeTimeout, BridgeForbidden, BridgeSourceError) as e:
            raise LLMUnavailable(str(e)) from e
        self.usage["bridge_transport"] = transport_used
        if transport_used == "file-queue":
            self.usage["fallback_used"] = "file-queue"
        return raw

    def _call_litellm(self, entry, messages, tools, max_tokens):
        import litellm
        kwargs = {"model": entry["litellm_model"], "messages": messages,
                  "temperature": 0, "timeout": self.config.timeout_s,
                  "num_retries": 0}
        if entry.get("api_key"):
            kwargs["api_key"] = entry["api_key"]
        if entry.get("api_base"):
            kwargs["api_base"] = entry["api_base"]
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        kwargs.update(self._extra_kwargs)
        resp = litellm.completion(**kwargs)
        if hasattr(resp, "model_dump"):
            return resp.model_dump()
        return dict(resp)

    def _call_httpx(self, entry, messages, tools, max_tokens):
        client = self._http or httpx.Client(timeout=self.config.timeout_s)
        payload = {"model": entry["litellm_model"].split("/", 1)[-1],
                   "temperature": 0, "messages": messages}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if max_tokens:
            payload["max_tokens"] = max_tokens
        headers = {"Content-Type": "application/json"}
        if entry.get("api_key"):
            headers["Authorization"] = f"Bearer {entry['api_key']}"
        resp = client.post(f"{entry['api_base']}/chat/completions",
                           headers=headers, json=payload)
        resp.raise_for_status()
        return resp.json()

    # ---- 主入口 ----

    def chat(self, messages: list, tools: list = None,
             max_tokens: int = None, scene: str = None,
             run_id: str = None) -> dict:
        """单步 chat：provider 链 fallback + 退避重试 + 限流 + 成本熔断。

        返回 {content, tool_calls, finish_reason, usage}。
        scene（deep2-models）：本次调用按场景路由取模型（覆盖构造时 scene），
        路由未命中时保持当前 config 不变。run_id 给定时登记为取消句柄
        归属（Qoder 子进程可经 cancel_qoder(run_id) 终止）。
        """
        if run_id:
            self.run_id = run_id
        if scene and scene != self.scene and self._transport is None:
            cfg = llm_config(scene)
            if cfg.provider != self.config.provider or cfg.model != self.config.model:
                self.config = cfg
                self.scene = scene
                self.gateway = "muse-bridge" if cfg.provider == "muse_bridge" else (
                    "litellm" if _litellm_available() else "httpx-fallback")
                self.usage["provider"] = cfg.provider
                self.usage["model"] = cfg.model
                self.usage["gateway"] = self.gateway
        self._check_cost_cap()
        if self._transport is None:
            # 配额门禁（deep2-governance）：超限限流/停用桥接由治理配额执行
            from ..config import current_actor
            from ..services.governance_usage import quota_gate
            actor = current_actor.get() or {}
            allowed, reason = quota_gate(actor.get("username", ""),
                                         self.config.provider)
            if not allowed:
                raise LLMUnavailable(reason)
        chain = self.config.provider_chain() if self._transport is None else [
            {"provider": "mock", "litellm_model": "mock", "api_key": "", "api_base": ""}]
        errors = []
        for idx, entry in enumerate(chain):
            try:
                return self._chat_one_provider(entry, messages, tools, max_tokens)
            except CostCapExceeded:
                raise
            except LLMCancelled:
                raise
            except LLMOutputInvalid:
                raise
            except LLMUnavailable as e:
                errors.append(f"{entry['provider']}: {e}")
                if idx < len(chain) - 1:
                    self.usage["fallback_used"] = chain[idx + 1]["provider"]
                    continue
                raise LLMUnavailable("LLM 全部 provider 失败：" + "；".join(errors)) from e
        raise LLMUnavailable("无可用 provider")

    def _chat_one_provider(self, entry, messages, tools, max_tokens):
        last_error = ""
        attempts = self.config.max_retries + 1
        model_name = entry["litellm_model"].split("/", 1)[-1]
        for attempt in range(attempts):
            self._rate_limit()
            t0 = time.time()
            gen = _start_generation(model_name, messages, entry, attempt)
            try:
                raw = self._call_provider(entry, messages, tools, max_tokens)
            except httpx.HTTPStatusError as e:
                last_error = f"HTTP {e.response.status_code}"
                gen.end(level="ERROR", status_message=last_error,
                        latency_ms=int((time.time() - t0) * 1000))
                if e.response.status_code not in (408, 429) and e.response.status_code < 500:
                    raise LLMUnavailable(f"LLM 接口拒绝请求（{last_error}，不重试）") from e
            except LLMError:
                gen.end(level="ERROR", status_message="LLMError",
                        latency_ms=int((time.time() - t0) * 1000))
                raise
            except Exception as e:
                # LiteLLM 异常（含其 RateLimitError/APIError/Timeout）与传输异常统一重试
                last_error = f"{type(e).__name__}: {e}"
                gen.end(level="ERROR", status_message=last_error[:200],
                        latency_ms=int((time.time() - t0) * 1000))
                if "authentication" in last_error.lower() or "invalid api key" in last_error.lower():
                    raise LLMUnavailable(f"LLM 鉴权失败（不重试）：{last_error}") from e
            else:
                self._last_call_ts = time.time()
                latency_ms = int((time.time() - t0) * 1000)
                self.usage["latency_ms"] += latency_ms
                self.usage["calls"] += 1
                self.usage["retries"] += attempt
                self.usage["provider"] = entry["provider"]
                self.usage["model"] = model_name
                before = (self.usage["prompt_tokens"], self.usage["completion_tokens"],
                          self.usage["cost_usd"], self.usage["cost_cny"])
                parsed = self._parse(raw)
                gen.end(output=(parsed.get("content") or "")[:2000],
                        tokens_in=self.usage["prompt_tokens"] - before[0],
                        tokens_out=self.usage["completion_tokens"] - before[1],
                        cost_usd=round(self.usage["cost_usd"] - before[2], 6),
                        cost_cny=round(self.usage["cost_cny"] - before[3], 6),
                        latency_ms=latency_ms,
                        metadata={"provider": entry["provider"],
                                  "gateway": self.gateway,
                                  "tool_calls": len(parsed.get("tool_calls") or []),
                                  "finish_reason": parsed.get("finish_reason")})
                return parsed
            if attempt < attempts - 1:
                self._sleep(0.5 * (2 ** attempt))
        self.usage["retries"] += attempts - 1
        raise LLMUnavailable(f"provider {entry['provider']} 调用失败"
                             f"（重试 {attempts - 1} 次耗尽）：{last_error}")

    def _parse(self, raw: dict) -> dict:
        try:
            choice = raw["choices"][0]
            msg = choice["message"]
        except Exception as e:
            raise LLMOutputInvalid(f"LLM 响应结构不合规：{str(raw)[:200]}") from e
        if hasattr(msg, "model_dump"):
            msg = msg.model_dump()
        usage = raw.get("usage") or {}
        if hasattr(usage, "model_dump"):
            usage = usage.model_dump()
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        self.usage["prompt_tokens"] += pt
        self.usage["completion_tokens"] += ct
        if usage.get("qoder_credits"):
            # Qoder 按 credits 计费、token 不回传：台账记 credits，USD 不编造
            self.usage["qoder_credits"] = round(
                float(self.usage.get("qoder_credits") or 0)
                + float(usage["qoder_credits"]), 6)
            self.usage["cost_note"] = "qoder credits 计费（token 不回传）"
        if usage.get("tool_protocol"):
            self.usage["tool_protocol"] = usage["tool_protocol"]
        # 成本：LiteLLM completion_cost（USD）优先，失败回退配置单价表
        cost_usd = None
        if _litellm_available() and self._transport is None:
            try:
                import litellm
                cost_usd = float(litellm.completion_cost(completion_response=raw))
            except Exception:
                cost_usd = None
        if cost_usd is not None and cost_usd > 0:
            self.usage["cost_usd"] = round(self.usage["cost_usd"] + cost_usd, 6)
            self.usage["cost_cny"] = round(
                self.usage["cost_cny"] + cost_usd * self.config.usd_cny_rate, 6)
        else:
            cny = self.config.cost_cny(pt, ct)
            self.usage["cost_cny"] = round(self.usage["cost_cny"] + cny, 6)
            self.usage["cost_usd"] = round(
                self.usage["cost_usd"] + cny / self.config.usd_cny_rate, 6)
        tool_calls = []
        for tc in msg.get("tool_calls") or []:
            if hasattr(tc, "model_dump"):
                tc = tc.model_dump()
            fn = tc.get("function") or {}
            args_raw = fn.get("arguments") or "{}"
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else dict(args_raw)
            except Exception:
                args = {}
            tool_calls.append({"id": tc.get("id") or f"call-{len(tool_calls)}",
                               "name": fn.get("name") or "", "arguments": args})
        self.usage["tool_calls"] += len(tool_calls)
        return {"content": msg.get("content") or "", "tool_calls": tool_calls,
                "finish_reason": choice.get("finish_reason") or "",
                "usage": dict(self.usage)}

    def chat_json(self, messages: list, tools: list = None,
                  max_tokens: int = None, run_id: str = None) -> dict:
        """单步 chat 并把 content 解析为 JSON 对象（容忍代码围栏）。"""
        out = self.chat(messages, tools=tools, max_tokens=max_tokens, run_id=run_id)
        if out["tool_calls"]:
            return out
        out["json"] = self._parse_json_text(out["content"])
        return out

    @staticmethod
    def _parse_json_text(content) -> dict:
        text = (content or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
        try:
            start, end = text.index("{"), text.rindex("}") + 1
            return json.loads(text[start:end])
        except Exception as e:
            raise LLMOutputInvalid(f"LLM 输出非 JSON：{text[:200]}") from e

    # ---- 流式输出（Codex 工作台） ----

    def supports_streaming(self) -> bool:
        """当前生效 provider 是否支持原生 token 流。

        Qoder/Claude CLI/Muse 桥接无原生 token 流 → False（调用方
        只发等待状态事件，绝不拆分整段文本伪造 delta）。
        """
        if self._stream_transport is not None:
            return True
        if self._transport is not None:
            return callable(getattr(self._transport, "stream", None))
        return self.config.provider not in self.NON_STREAMING_PROVIDERS

    def chat_stream(self, messages: list, tools: list = None,
                    max_tokens: int = None, run_id: str = None,
                    cancel_token=None):
        """流式 chat：逐 token 产出 delta，末尾产出 final。

        产出序列：
        - {"type":"status","status":"started","streaming":bool,...}
        - {"type":"delta","text":..., "delta_index":n}（仅真流式）
        - {"type":"final","content":..., "tool_calls":[...],
           "finish_reason":..., "usage":{..., "first_token_latency_ms":...}}

        无原生流 provider：status(waiting, streaming=False) → 非流式
        chat() → final，不产出任何 delta。cancel_token 取消时抛
        LLMCancelled（不 fallback、不伪装成功）。
        """
        if run_id:
            self.run_id = run_id
        self._check_cost_cap()
        streaming = self.supports_streaming()
        yield {"type": "status", "status": "started" if streaming else "waiting",
               "streaming": streaming, "provider": self.config.provider,
               "model": self.config.model}
        if not streaming:
            if cancel_token is not None and getattr(
                    cancel_token, "is_cancelled", lambda: False)():
                raise LLMCancelled("运行已取消，流式调用中止")
            out = self.chat(messages, tools=tools, max_tokens=max_tokens,
                            run_id=run_id)
            self.usage["first_token_latency_ms"] = None
            yield {"type": "final", "content": out["content"],
                   "tool_calls": out["tool_calls"],
                   "finish_reason": out["finish_reason"],
                   "usage": dict(self.usage), "streaming": False}
            return
        t0 = time.time()
        self._rate_limit()
        full_text = ""
        tool_calls_acc: dict = {}
        finish_reason = ""
        usage_chunk = None
        first_token_latency_ms = None
        delta_index = 0
        try:
            for chunk in self._iter_stream_chunks(messages, tools, max_tokens):
                if cancel_token is not None and getattr(
                        cancel_token, "is_cancelled", lambda: False)():
                    raise LLMCancelled("运行已取消，流式调用中止")
                text, tc_parts, fr, usage_part = self._stream_chunk_parts(chunk)
                if fr:
                    finish_reason = fr
                if usage_part:
                    usage_chunk = usage_part
                for part in tc_parts:
                    idx = part.get("index", 0)
                    acc = tool_calls_acc.setdefault(
                        idx, {"id": "", "name": "", "arguments": ""})
                    if part.get("id"):
                        acc["id"] = part["id"]
                    fn = part.get("function") or {}
                    if fn.get("name"):
                        acc["name"] += fn["name"]
                    if fn.get("arguments"):
                        acc["arguments"] += fn["arguments"]
                if text:
                    if first_token_latency_ms is None:
                        first_token_latency_ms = int((time.time() - t0) * 1000)
                    full_text += text
                    delta_index += 1
                    yield {"type": "delta", "text": text,
                           "delta_index": delta_index}
        except LLMCancelled:
            raise
        except LLMError:
            raise
        except Exception as e:
            raise LLMUnavailable(f"流式调用失败：{type(e).__name__}: {e}") from e
        latency_ms = int((time.time() - t0) * 1000)
        self._last_call_ts = time.time()
        self.usage["latency_ms"] += latency_ms
        self.usage["calls"] += 1
        self.usage["first_token_latency_ms"] = first_token_latency_ms
        if usage_chunk:
            if hasattr(usage_chunk, "model_dump"):
                usage_chunk = usage_chunk.model_dump()
            self.usage["prompt_tokens"] += int(
                usage_chunk.get("prompt_tokens") or 0)
            self.usage["completion_tokens"] += int(
                usage_chunk.get("completion_tokens") or 0)
            cny = self.config.cost_cny(
                int(usage_chunk.get("prompt_tokens") or 0),
                int(usage_chunk.get("completion_tokens") or 0))
            self.usage["cost_cny"] = round(self.usage["cost_cny"] + cny, 6)
            self.usage["cost_usd"] = round(
                self.usage["cost_usd"] + cny / self.config.usd_cny_rate, 6)
        else:
            # 流式未回 usage：如实标注，不编造 token 数
            self.usage["stream_usage_unavailable"] = True
        tool_calls = []
        for idx in sorted(tool_calls_acc):
            acc = tool_calls_acc[idx]
            try:
                args = json.loads(acc["arguments"]) if acc["arguments"] else {}
            except Exception:
                args = {}
            tool_calls.append({"id": acc["id"] or f"call-{idx}",
                               "name": acc["name"], "arguments": args})
        self.usage["tool_calls"] += len(tool_calls)
        yield {"type": "final", "content": full_text,
               "tool_calls": tool_calls, "finish_reason": finish_reason,
               "usage": dict(self.usage), "streaming": True,
               "first_token_latency_ms": first_token_latency_ms}

    def _iter_stream_chunks(self, messages, tools, max_tokens):
        if self._stream_transport is not None:
            yield from self._stream_transport(messages, tools, max_tokens)
            return
        if self._transport is not None:
            yield from self._transport.stream(messages, tools, max_tokens)
            return
        entry = self.config.provider_chain()[0]
        if _litellm_available():
            import litellm
            kwargs = {"model": entry["litellm_model"], "messages": messages,
                      "temperature": 0, "timeout": self.config.timeout_s,
                      "num_retries": 0, "stream": True,
                      "stream_options": {"include_usage": True}}
            if entry.get("api_key"):
                kwargs["api_key"] = entry["api_key"]
            if entry.get("api_base"):
                kwargs["api_base"] = entry["api_base"]
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"
            if max_tokens:
                kwargs["max_tokens"] = max_tokens
            kwargs.update(self._extra_kwargs)
            yield from litellm.completion(**kwargs)
            return
        # httpx SSE 回退（OpenAI 兼容 /chat/completions stream=true）
        client = self._http or httpx.Client(timeout=self.config.timeout_s)
        payload = {"model": entry["litellm_model"].split("/", 1)[-1],
                   "temperature": 0, "messages": messages, "stream": True,
                   "stream_options": {"include_usage": True}}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if max_tokens:
            payload["max_tokens"] = max_tokens
        headers = {"Content-Type": "application/json"}
        if entry.get("api_key"):
            headers["Authorization"] = f"Bearer {entry['api_key']}"
        with client.stream("POST", f"{entry['api_base']}/chat/completions",
                           headers=headers, json=payload) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    yield json.loads(data)
                except Exception:
                    continue

    @staticmethod
    def _stream_chunk_parts(chunk):
        """把单个流式 chunk 拆为 (text, tool_call_parts, finish, usage)。"""
        if isinstance(chunk, str):
            return chunk, [], "", None
        if hasattr(chunk, "model_dump"):
            chunk = chunk.model_dump()
        if not isinstance(chunk, dict):
            return "", [], "", None
        if "text" in chunk and "choices" not in chunk:
            return str(chunk.get("text") or ""), [], "", chunk.get("usage")
        choices = chunk.get("choices") or []
        if not choices:
            return "", [], "", chunk.get("usage")
        choice = choices[0]
        delta = choice.get("delta") or choice.get("message") or {}
        if hasattr(delta, "model_dump"):
            delta = delta.model_dump()
        text = delta.get("content") or ""
        tc_parts = []
        for tc in delta.get("tool_calls") or []:
            if hasattr(tc, "model_dump"):
                tc = tc.model_dump()
            tc_parts.append(tc)
        return text, tc_parts, choice.get("finish_reason") or "", \
            chunk.get("usage")


def _start_generation(model_name, messages, entry, attempt):
    """Langfuse generation 开启（无激活 trace 时为空句柄，零开销）。

    输入做截断摘要（角色 + 前 500 字），避免把完整提示词整包上报。
    """
    try:
        from ..observability import start_generation
        summary = [{"role": m.get("role"), "content": str(m.get("content") or "")[:500]}
                   for m in (messages or [])][:12]
        return start_generation(model_name, input=summary,
                                metadata={"provider": entry.get("provider"),
                                          "attempt": attempt})
    except Exception:
        class _Null:
            def end(self, **kw):
                pass
        return _Null()


# ---------- 成本台账（喂经营复盘） ----------

def record_usage(run_id: str, agent: str, usage: dict,
                 degraded: bool = False, degrade_reason: str = None) -> None:
    """把一次运行的 LLM 用量落 trace_events（llm_usage 事件）。

    台账失败不阻断主流程（复盘侧以缺失标注，不静默伪造）。

    D5 去向（批 7 成本合一账，字段映射见 batch7 cost-mapping.md）：
    本函数是合一账的「明细来源」写入点，不是独立账本——落入
    trace_events 的 tokens_in/out 与 cost_usd/cost_cny 由
    v_run_cost 视图（cost_usd 列）与 agent_budget_panel 的 provider
    分桶消费，run 级成本真源仍是 agent_run_store 的 reserve/settle
    credits 口径；本台账不许再被单独当作一本账查询/对账。
    """
    try:
        from .. import db
        rid = run_id or "llm-ledger"
        # 用量归集（deep2-governance）：payload 带 actor，订阅与用量按用户/组织归集
        actor_name = ""
        try:
            from ..config import current_actor
            actor_name = (current_actor.get() or {}).get("username", "")
        except Exception:
            pass
        payload = {"agent": agent, "usage": usage, "degraded": degraded,
                   "degrade_reason": degrade_reason,
                   "cost_cny": usage.get("cost_cny", 0.0),
                   "gateway": usage.get("gateway"),
                   "actor": actor_name,
                   "provider": usage.get("provider") or "",
                   "fallback_used": usage.get("fallback_used")}
        db.add_trace(rid, db.next_trace_seq(rid), "llm_usage", agent, payload,
                     _now(), node="llm_gateway",
                     duration_ms=usage.get("latency_ms"),
                     executor="llm", model=usage.get("model") or "",
                     tokens_in=usage.get("prompt_tokens", 0),
                     tokens_out=usage.get("completion_tokens", 0),
                     cost_usd=usage.get("cost_usd", 0.0),
                     cost_note=(f"cny={usage.get('cost_cny', 0.0)}"
                                + (f"; qoder_credits={usage.get('qoder_credits')}"
                                   if usage.get("qoder_credits") else "")))
    except Exception:
        pass


def cost_ledger(run_id: str = None, limit: int = 200) -> dict:
    """聚合成本台账：总量 + 按 Agent + 按模型 + 最近运行明细。

    经营复盘消费口径：token 与费用（CNY/USD）按运行可追溯。
    """
    from .. import db
    c = db.conn()
    try:
        if run_id:
            rows = c.execute(
                "SELECT run_id, agent, model, tokens_in, tokens_out, cost_usd,"
                " duration_ms, payload_json, created_at FROM trace_events"
                " WHERE event_type='llm_usage' AND run_id=? ORDER BY id DESC LIMIT ?",
                (run_id, limit)).fetchall()
        else:
            rows = c.execute(
                "SELECT run_id, agent, model, tokens_in, tokens_out, cost_usd,"
                " duration_ms, payload_json, created_at FROM trace_events"
                " WHERE event_type='llm_usage' ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
    finally:
        c.close()
    entries = []
    total = {"prompt_tokens": 0, "completion_tokens": 0,
             "cost_usd": 0.0, "cost_cny": 0.0, "calls": 0}
    by_agent, by_model = {}, {}
    for r in rows:
        try:
            payload = json.loads(r[7] or "{}")
        except Exception:
            payload = {}
        cost_cny = float(payload.get("cost_cny") or 0.0)
        entry = {"run_id": r[0], "agent": r[1], "model": r[2],
                 "prompt_tokens": r[3] or 0, "completion_tokens": r[4] or 0,
                 "cost_usd": r[5] or 0.0, "cost_cny": cost_cny,
                 "duration_ms": r[6], "created_at": r[8],
                 "degraded": payload.get("degraded", False),
                 "fallback_used": payload.get("fallback_used")}
        entries.append(entry)
        total["prompt_tokens"] += entry["prompt_tokens"]
        total["completion_tokens"] += entry["completion_tokens"]
        total["cost_usd"] = round(total["cost_usd"] + entry["cost_usd"], 6)
        total["cost_cny"] = round(total["cost_cny"] + cost_cny, 6)
        total["calls"] += 1
        for bucket, key in ((by_agent, entry["agent"]), (by_model, entry["model"])):
            b = bucket.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0,
                                        "cost_cny": 0.0, "calls": 0})
            b["prompt_tokens"] += entry["prompt_tokens"]
            b["completion_tokens"] += entry["completion_tokens"]
            b["cost_cny"] = round(b["cost_cny"] + cost_cny, 6)
            b["calls"] += 1
    return {"run_id": run_id, "total": total, "by_agent": by_agent,
            "by_model": by_model, "entries": entries}
