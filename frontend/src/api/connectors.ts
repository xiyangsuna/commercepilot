// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, ApiError } from '../api';

export interface ConfigField {
key: string; label: string; required: boolean; secret: boolean;
help: string; placeholder: string; input_type: string; options: string[];
}
export interface ConfigValue { value: string; set: boolean; source: string}
export interface PlatformStatus {
platform: string; label: string; group: string; status: string;
configured: boolean; missing: string[]; enabled: boolean;
capabilities: {
send_text: boolean; send_card: boolean; approval_mode: string;
approval_callback: boolean; create_task: boolean; rate_limit_note: string;
};
borrow: { adopted?: string; license?: string; integration?: string; repo?: string};
callback_path: string;
config_fields: ConfigField[];
config: Record<string, ConfigValue>;
last_result: SendResult | null;
}
export interface SendResult {
ok: boolean; status: string; detail_zh: string; category_zh: string;
platform_code: unknown; attempts: number; target: string;
}
export interface PlatformsResponse {
platforms: PlatformStatus[]; configured_count: number; total: number;
rules: Record<string, { platforms: string[] | null; enabled: boolean}>;
delivery_counts: Record<string, number>; encryption: string;
}
export interface Delivery {
id: string; event_kind: string; platform: string; status: string;
attempts: number; max_attempts: number; next_retry_at: string | null;
last_error_zh: string; category_zh: string; task_id: string;
created_at: string; updated_at: string;
}
export interface InboundItem {
platform: string; event_type: string; task_id: string; decision: string;
actor: string; handled: boolean; detail: string; created_at: string;
}

export async function connectorsFetch<T>(path: string, init?: RequestInit): Promise<T> {
const resp = await fetch(`${API_BASE}${path}`, {
...init, credentials: 'include',
headers: { 'Content-Type': 'application/json',...(init?.headers?? {})},
});
if (!resp.ok) {
let msg = '请求失败，请稍后重试';
try {
const data = await resp.json();
msg = data?.error?.message?? msg;
} catch { /* 保持友好文案 */}
throw new ApiError(msg, resp.status);
}
return (await resp.json()) as T;
}

export const notifyApi = {
platforms: () => connectorsFetch<PlatformsResponse>('/api/notify/platforms'),
saveConfig: (id: string, config: Record<string, string>, enabled: boolean) =>
connectorsFetch<PlatformStatus>(`/api/notify/platforms/${id}/config`, {
method: 'PUT', body: JSON.stringify({ config, enabled}),
}),
test: (id: string) =>
connectorsFetch<SendResult>(`/api/notify/platforms/${id}/test`, { method: 'POST'}),
saveRules: (rules: PlatformsResponse['rules']) =>
connectorsFetch<{ rules: PlatformsResponse['rules']}>('/api/notify/rules', {
method: 'PUT', body: JSON.stringify({ rules}),
}),
deliveries: () =>
connectorsFetch<{ items: Delivery[]; counts: Record<string, number>}>(
'/api/notify/deliveries?limit=50'),
retry: (id: string) =>
connectorsFetch<{ result: SendResult}>(`/api/notify/deliveries/${id}/retry`,
{ method: 'POST'}),
runRetries: () =>
connectorsFetch<{ retried: number}>('/api/notify/retries/run', { method: 'POST'}),
inbound: () => connectorsFetch<{ items: InboundItem[]}>('/api/notify/inbound?limit=20'),
};

export async function pmFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  const data = (await response.json().catch(() => ({}))) as T & {
    error?: { message?: string };
  };
  if (!response.ok) {
    throw new Error(data?.error?.message || '操作失败，请稍后重试');
  }
  return data;
}
