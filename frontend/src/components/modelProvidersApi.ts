// 模型配置页 API（deep2-models L 线）：与 backend model_providers_router 对齐。
// 密钥只在保存/测试请求里单向提交，响应永不含明文（仅脱敏尾号）。
import { API_BASE, ApiError } from '../api';

export interface ProviderModel {
  id: string; label: string; tools: boolean; streaming: boolean;
  structured: boolean; note: string;
}
export interface BridgeSourceStatus {
  configured: boolean; healthy: boolean; base_url: string;
  latency_ms: number | null; pending_requests: number | null;
  last_call_latency_ms: number | null; last_call_status: string | null;
  error: string;
  // 源头不可达时的回退明示（文件队列 / 规则模式），后端按部署形态给出
  fallback_notice?: string;
}
export interface QoderCliStatus {
  found: boolean; path: string; token_configured: boolean; local_login_enabled: boolean; hint: string;
}
export interface ProviderStatus {
  provider: string; configured: boolean; key_source: string;
  key_masked: string; base_url: string; model: string;
  needs_key: boolean; auth_env: string;
  bridge_source?: BridgeSourceStatus;
  qoder_cli?: QoderCliStatus;
}
export interface ProviderPreset {
  id: string; name: string; category: string; base_url: string;
  auth_env: string; needs_key: boolean; litellm_prefix: string;
  protocol: string; probe: string; models: ProviderModel[];
  billing: string; docs_url: string; borrow: string;
  extra_fields: string[]; status: ProviderStatus;
}
export interface PresetsResponse {
  items: ProviderPreset[];
  scenes: { id: string; label: string }[];
  counts: { providers: number; models: number };
  encryption: string;
  routes: Record<string, { provider: string; model: string }>;
}
export interface TestResult {
  ok: boolean; category: string; category_label: string;
  message: string; recovery: string; latency_ms: number | null;
  model_checked: string; detail: string;
}
export interface CostsResponse {
  total: { prompt_tokens: number; completion_tokens: number; cost_usd: number; cost_cny: number; calls: number };
  by_provider: { provider: string; name: string; prompt_tokens: number; completion_tokens: number; cost_usd: number; cost_cny: number; calls: number }[];
  by_model: { model: string; prompt_tokens: number; completion_tokens: number; cost_usd: number; cost_cny: number; calls: number }[];
  basis: string;
}
export interface StatusResponse {
  effective_mode: string;
  llm: { enabled: boolean; mode: string; mode_label: string; provider: string | null; model: string | null; note?: string };
  scenes: Record<string, { provider: string | null; model: string | null; source: string; note?: string }>;
  note: string;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init, credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!resp.ok) {
    let msg = '请求失败，请稍后重试';
    try {
      const data = await resp.json();
      msg = data?.error?.message ?? msg;
    } catch { /* 保持友好文案 */ }
    throw new ApiError(msg, resp.status);
  }
  return (await resp.json()) as T;
}

export const modelProvidersApi = {
  presets: () => call<PresetsResponse>('/api/admin/model-providers/presets'),
  status: () => call<StatusResponse>('/api/admin/model-providers/status'),
  saveConfig: (body: { provider: string; api_key?: string; base_url?: string; model?: string }) =>
    call<{ ok: boolean; status: ProviderStatus; message: string }>(
      '/api/admin/model-providers/config', { method: 'POST', body: JSON.stringify(body) }),
  clearConfig: (provider: string) =>
    call<{ ok: boolean; status: ProviderStatus; message: string }>(
      `/api/admin/model-providers/config/${provider}`, { method: 'DELETE' }),
  test: (body: { provider: string; api_key?: string; base_url?: string; model?: string }) =>
    call<TestResult>('/api/admin/model-providers/test', { method: 'POST', body: JSON.stringify(body) }),
  saveRoutes: (routes: Record<string, { provider: string; model: string }>) =>
    call<{ ok: boolean; message: string }>('/api/admin/model-providers/routes',
      { method: 'PUT', body: JSON.stringify({ routes }) }),
  costs: () => call<CostsResponse>('/api/admin/model-providers/costs'),
};
