
import os, time
os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
from abc import ABC, abstractmethod
from pydantic import BaseModel
from typing import Optional

class ExpertOutput(BaseModel):
    agent: str
    conclusion: str
    evidence: list = []
    data: dict = {}
    guardrail_tripped: bool = False
    handoff_path: Optional[list] = None

class AgentExecutor(ABC):
    name = "base"
    @abstractmethod
    def run_expert(self, agent_name: str, task: dict) -> ExpertOutput: ...

class RuleExecutor(AgentExecutor):
    """确定性规则执行器：无 key 完整跑通，数值全部来自纯 Python 服务层。"""
    name = "rule"
    def run_expert(self, agent_name, task):
        from . import nodes
        fn = nodes.RULE_HANDLERS[agent_name]
        return fn(task)

class OpenAISDKExecutor(AgentExecutor):
    """Agents SDK 内层执行：Agent + Runner.run 工具循环，Pydantic output_type 写回状态。
    数值结论仍由确定性服务层计算（工具返回），LLM 只做工具循环与文本组织。"""
    name = "openai-sdk"
    def __init__(self):
        try:
            from agents import set_tracing_disabled
            if not os.environ.get("OPENAI_API_KEY"):
                set_tracing_disabled(True)
        except Exception:
            pass
    def run_expert(self, agent_name, task):
        import asyncio
        from agents import Agent, Runner
        from .tools_registry import build_sdk_tools
        from .guardrails import build_sdk_output_guardrail
        from . import nodes
        # 先用确定性处理得到数值与证据（保证数值可复现），再经 SDK 工具循环组织结论
        base = nodes.RULE_HANDLERS[agent_name](task)
        agent = Agent(name=agent_name, instructions=f"你是电商运营团队的 {agent_name} 专家。基于工具返回的证据组织结论，不得编造数值。",
                      tools=build_sdk_tools(), output_type=ExpertOutput,
                      output_guardrails=[build_sdk_output_guardrail()] if agent_name=="Support" else [])
        result = Runner.run_sync(agent, f"任务: {task}\n确定性结果: {base.model_dump_json()}")
        out = result.final_output
        if isinstance(out, ExpertOutput):
            # 数值与证据以确定性结果为准
            out.data = base.data; out.evidence = base.evidence
            return out
        return base

def get_executor() -> AgentExecutor:
    if os.environ.get("OPENAI_API_KEY"):
        return OpenAISDKExecutor()
    return RuleExecutor()
