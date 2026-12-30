// Agent 平台三段式（列表-详情-试运行）API 客户端（refactor-rd）。
// 六模块列表统一 q/status 筛选；详情走后端详情端点；试运行真跑。
// 错误消息提取后抛 Error，由页面经 friendlyError 映射为友好文案。

import { isUserFacingMessage, statusFriendlyMessage } from '../api';

async function rdFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[agent-platform-rd] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string } };
      message = data.error?.message ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    console.warn('[agent-platform-rd] request failed:', response.status, path, message);
    throw new Error(message && isUserFacingMessage(message) ? message.trim() : statusFriendlyMessage(response.status));
  }
  return (await response.json()) as T;
}

function qs(params: Record<string, string>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v) sp.set(k, v); });
  const s = sp.toString();
  return s ? `?${s}` : '';
}

const enc = encodeURIComponent;

export interface McpServer {
  id: string; name: string; kind: string; status: string; detail: string;
  enabled: boolean; tool_count: number; tools: string[];
  transport?: string; env?: string | null; endpoint?: string; apply?: string;
  tools_note?: string; source?: string; env_names?: string[];
}
export interface McpTool {
  name: string; description: string; input_schema: Record<string, unknown>;
  permission_scope: string[]; idempotent: boolean; category: string;
  audit: boolean; executable: boolean; server_id: string; source: string;
  timeout_s?: number; max_retries?: number;
  enabled?: boolean; authorized?: boolean; server_status?: string;
  server_enabled?: boolean; call_count?: number; error_count?: number;
  error_rate?: number; avg_latency_ms?: number | null;
  last_called_at?: string | null; health?: string;
}
export interface McpServerDetail {
  server: McpServer; tools: McpTool[]; total: number; authorized: boolean;
  enabled_tool_count: number; metrics_basis: string; policy_note: string; note: string;
}
export interface Skill {
  name: string; version: string; title: string; description: string;
  category: string; tools: string[]; eval_case_count: number; valid: boolean;
  source: string; enabled: boolean; prompt_points?: string[];
  eval_cases?: { id: string; input: Record<string, unknown> }[];
  input_schema?: Record<string, unknown>; output_schema?: Record<string, unknown>;
  schema_source?: string; error?: string;
}
export interface SkillDetail {
  skill: Skill; declared_tools: ToolItem[];
  recent_logs: Record<string, unknown>[]; policy_note: string; note: string;
}
export interface AgentItem {
  id: string; role: string; responsibilities: string;
  service_capabilities: string[]; default_tools: string[]; tools: string[];
  tools_configured: boolean; model_pref: string; current_version: number;
  config_updated_at?: string | null; config_updated_by?: string | null;
  model_routing: { mode: string; provider: string | null; model: string; mode_label: string; note: string };
}
export interface AgentVersion {
  version: number; summary: string; actor: string; created_at: string;
  model_pref: string; tool_allowlist: string[];
}
export interface TriableTool {
  name: string; description: string; category: string;
  sample_args: Record<string, unknown>;
}
export interface AgentDetail {
  agent: AgentItem; tool_details: ToolItem[]; triable_tools: TriableTool[];
  recent_runs: Record<string, unknown>[]; versions: AgentVersion[];
  metrics_basis: string; policy_note: string;
}
export interface ToolItem extends McpTool {
  server_name: string; server_status: string; server_enabled: boolean;
  health: string; call_count: number; error_count: number; error_rate: number;
  avg_latency_ms: number | null; last_called_at: string | null; stats_note: string;
  enabled: boolean; authorized: boolean;
}
export interface ToolDetail {
  tool: ToolItem; recent_calls: Record<string, unknown>[];
  metrics_basis: string; policy_note: string; sample_args: Record<string, unknown>;
}
export interface PromptItem {
  id: string; scene: string; name: string; template: string;
  variables: string[]; version: number; source: string; is_default: boolean;
  created_by?: string; updated_by?: string; created_at?: string; updated_at: string;
}
export interface PromptHistoryItem {
  version: number; scene: string; name: string; template: string;
  variables: string[]; actor: string; created_at: string;
}
export interface PromptDetail {
  prompt: PromptItem; history: PromptHistoryItem[];
  variable_details: { name: string; occurrences: number }[];
  policy_note: string; note: string;
}
export interface WorkflowItem {
  id: string; kind: string; name: string; trigger_mode: string;
  schedule?: string; steps?: string[]; gates?: string[]; enabled: boolean;
  last_run: Record<string, unknown> | null; trigger_params: string[]; note?: string;
}
export interface WorkflowDetail {
  workflow: WorkflowItem; chain: { step: string; index: number }[];
  gates: string[]; runs: Record<string, unknown>[];
  policy_note: string; note: string;
}
export interface UsageAgent {
  agent: string; calls: number; tokens_in: number; tokens_out: number;
  cost_usd: number; cost_cny: number; models: string[];
  last_used_at: string | null; status: string;
}
export interface UsageModel {
  model: string; calls: number; tokens_in: number; tokens_out: number;
  cost_usd: number; cost_cny: number; models: string[];
  last_used_at: string | null; status: string;
}
export interface UsageTool {
  tool: string; server_name: string; calls: number; error_count: number;
  error_rate: number; avg_latency_ms: number | null;
  last_used_at: string | null; status: string;
}
export interface UsageResp {
  by_agent: UsageAgent[]; by_model: UsageModel[]; by_tool: UsageTool[];
  totals: { llm_calls: number; tokens_in: number; tokens_out: number; cost_usd: number; cost_cny: number; tool_calls: number };
  metrics_basis: string; note: string;
}
export interface ConfigItem {
  key: string; name: string; category: string; status: string;
  env_names: string[]; impact: string; detail: string;
  entry: { kind: string; target: string; label: string };
}
export interface ConfigStatusResp {
  items: ConfigItem[]; total: number; needs_config_count: number; note: string;
}

export const rdApi = {
  // MCP
  mcpServers: (q = '', status = '') =>
    rdFetch<{ items: McpServer[]; total: number; note: string }>(`/api/platform/mcp/servers${qs({ q, status })}`),
  mcpServerDetail: (id: string) =>
    rdFetch<McpServerDetail>(`/api/platform/mcp/servers/${enc(id)}`),
  mcpToggle: (id: string, enabled: boolean) =>
    rdFetch<{ enabled: boolean }>(`/api/platform/mcp/servers/${enc(id)}/toggle`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  mcpToolToggle: (id: string, tool: string, enabled: boolean) =>
    rdFetch<{ enabled: boolean; authorized: boolean }>(`/api/platform/mcp/servers/${enc(id)}/tools/${enc(tool)}/toggle`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  mcpTry: (id: string, tool: string, args: Record<string, unknown>) =>
    rdFetch<Record<string, unknown>>(`/api/platform/mcp/servers/${enc(id)}/tools/${enc(tool)}/try`, { method: 'POST', body: JSON.stringify({ args }) }),
  mcpCreate: (body: Record<string, unknown>) =>
    rdFetch<{ server: McpServer; secret_policy: string }>('/api/platform/mcp/servers', { method: 'POST', body: JSON.stringify(body) }),
  // Skill
  skills: (q = '', status = '') =>
    rdFetch<{ items: Skill[]; total: number }>(`/api/platform/skills${qs({ q, status })}`),
  skillDetail: (name: string) =>
    rdFetch<SkillDetail>(`/api/platform/skills/${enc(name)}`),
  skillToggle: (name: string, enabled: boolean) =>
    rdFetch<{ enabled: boolean }>(`/api/platform/skills/${enc(name)}/toggle`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  skillTry: (name: string, body: Record<string, unknown>) =>
    rdFetch<Record<string, unknown>>(`/api/platform/skills/${enc(name)}/try`, { method: 'POST', body: JSON.stringify(body) }),
  skillImportPreview: (manifestText: string) =>
    rdFetch<{ valid: boolean; errors: string[]; warnings: string[] }>('/api/platform/skills/import/preview', { method: 'POST', body: JSON.stringify({ manifest_text: manifestText }) }),
  skillImport: (manifestText: string, overwrite: boolean) =>
    rdFetch<{ imported: boolean; name: string; warnings: string[] }>('/api/platform/skills/import', { method: 'POST', body: JSON.stringify({ manifest_text: manifestText, overwrite }) }),
  skillLogs: (name: string) =>
    rdFetch<{ items: Record<string, unknown>[]; total: number }>(`/api/platform/skills/${enc(name)}/logs`),
  // Agent
  agents: (q = '', status = '') =>
    rdFetch<{ items: AgentItem[]; total: number }>(`/api/platform/agents${qs({ q, status })}`),
  agentDetail: (id: string) =>
    rdFetch<AgentDetail>(`/api/platform/agents/${enc(id)}`),
  agentConfig: (id: string, body: Record<string, unknown>) =>
    rdFetch<{ agent: AgentItem; version: number; version_summary: string }>(`/api/platform/agents/${enc(id)}/config`, { method: 'PUT', body: JSON.stringify(body) }),
  agentTry: (id: string, body: Record<string, unknown>) =>
    rdFetch<Record<string, unknown>>(`/api/platform/agents/${enc(id)}/try`, { method: 'POST', body: JSON.stringify(body) }),
  // 工具目录
  tools: (q = '', status = '') =>
    rdFetch<{ items: ToolItem[]; total: number; metrics_basis: string; note: string }>(`/api/platform/tools${qs({ q, status })}`),
  toolDetail: (id: string) =>
    rdFetch<ToolDetail>(`/api/platform/tools/${enc(id)}`),
  toolTry: (id: string, args: Record<string, unknown>) =>
    rdFetch<Record<string, unknown>>(`/api/platform/tools/${enc(id)}/try`, { method: 'POST', body: JSON.stringify({ args }) }),
  // Prompt
  prompts: (q = '', status = '') =>
    rdFetch<{ items: PromptItem[]; total: number }>(`/api/platform/prompts${qs({ q, status })}`),
  promptDetail: (id: string) =>
    rdFetch<PromptDetail>(`/api/platform/prompts/${enc(id)}`),
  promptCreate: (body: Record<string, unknown>) =>
    rdFetch<{ prompt: PromptItem }>('/api/platform/prompts', { method: 'POST', body: JSON.stringify(body) }),
  promptUpdate: (id: string, body: Record<string, unknown>) =>
    rdFetch<{ prompt: PromptItem }>(`/api/platform/prompts/${enc(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  promptPreview: (id: string, variables: Record<string, string>, runLlm: boolean) =>
    rdFetch<Record<string, unknown>>(`/api/platform/prompts/${enc(id)}/preview`, { method: 'POST', body: JSON.stringify({ variables, run_llm: runLlm }) }),
  // 工作流
  workflows: (q = '', status = '') =>
    rdFetch<{ items: WorkflowItem[]; total: number }>(`/api/platform/workflows${qs({ q, status })}`),
  workflowDetail: (id: string) =>
    rdFetch<WorkflowDetail>(`/api/platform/workflows/${enc(id)}`),
  workflowTrigger: (id: string, body: Record<string, unknown>) =>
    rdFetch<Record<string, unknown>>(`/api/platform/workflows/${enc(id)}/trigger`, { method: 'POST', body: JSON.stringify(body) }),
  // 用量与配置状态
  usage: (q = '', status = '') =>
    rdFetch<UsageResp>(`/api/platform/usage${qs({ q, status })}`),
  configStatus: (q = '', status = '') =>
    rdFetch<ConfigStatusResp>(`/api/platform/config-status${qs({ q, status })}`),
};
