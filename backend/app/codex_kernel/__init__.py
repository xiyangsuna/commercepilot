"""CommercePilot Codex 内核桥接层（P1a）。

Codex app-server 0.179.0 原样做内核（pin，不 fork 不改源码），本包只写
薄桥接：进程治理、事件映射、心跳、commentary 桥接、审批骨架、确定性
Responses 路由层。推理引擎 = Qoder CLI 模型经 delegate_qoder 挂靠；
Responses provider direct 接受度未验（等 key），路由层不冒充模型推理。
"""
from __future__ import annotations

CODEX_VERSION_PIN = "0.179.0"
