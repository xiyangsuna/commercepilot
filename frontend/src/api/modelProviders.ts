// 模型配置页 API（deep2-models L 线）：与 backend model_providers_router 对齐。
// 密钥只在保存/测试请求里单向提交，响应永不含明文（仅脱敏尾号）。
// Harness 段3：后端正在为 presets/routes 响应补充流式能力档位
// （stream_full/stream_text/staged）与按角色路由（planner/executor/
// reflection/conclusion + 全局默认）；本层全部可选字段防御式兼容，
// 字段缺失时按既有字段渲染并标注「能力档位待后端下发」。
import { API_BASE, ApiError } from '../api';
import { streamModeOf, type StreamMode } from '../components/streamMode';

export interface ProviderModel {
  id: string; label: string; tools: boolean; streaming: boolean;
  structured: boolean; note: string;
  // 段3 可选：模型级流式档位（后端下发后优先于 provider 级）
  stream_mode?: string; streaming_mode?: string; stream_tier?: string;
  stream_capability?: string; capabilities?: Record<string, unknown>;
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
  // 段3 可选：显式连接状态（connected/needs_config/…）与流式档位
  status?: string; connection_status?: string; state?: string;
  stream_mode?: string; streaming_mode?: string;
}
export interface ProviderPreset {
  id: string; name: string; category: string; base_url: string;
  auth_env: string; needs_key: boolean; litellm_prefix: string;
  protocol: string; probe: string; models: ProviderModel[];
  billing: string; docs_url: string; borrow: string;
  extra_fields: string[]; status: ProviderStatus;
  // 段3 可选：provider 级流式档位
  stream_mode?: string; streaming_mode?: string; stream_tier?: string;
  stream_capability?: string; capabilities?: Record<string, unknown>;
}

export interface ModelRouteSelection { provider: string; model: string }
export type ModelRoutesMap = Record<string, ModelRouteSelection>;

export interface PresetsResponse {
  items: ProviderPreset[];
  scenes: { id: string; label: string }[];
  counts: { providers: number; models: number };
  encryption: string;
  routes: ModelRoutesMap;
  // 段3 可选：角色目录与角色路由（后端下发后以此为准，缺失走前端兜底目录）
  roles?: { id: string; label: string; description?: string }[];
  role_routes?: ModelRoutesMap;
  model_roles?: ModelRoutesMap;
  role_routing?: ModelRoutesMap;
  // 段3 可选：后端模型选择清单（list_model_options 形态）内嵌时合并流式档位
  providers?: ModelOptionProvider[];
  selection?: { providers?: ModelOptionProvider[]; role_routes?: ModelRoutesMap };
}

export interface ModelOptionProvider {
  provider: string;
  needs_config?: boolean;
  configured?: boolean;
  models?: { id: string; stream_mode?: string }[];
}

export interface RoutesResponse {
  routes: ModelRoutesMap;
  scenes?: { id: string; label: string }[];
  roles?: { id: string; label: string; description?: string }[];
  role_routes?: ModelRoutesMap;
  model_roles?: ModelRoutesMap;
  role_routing?: ModelRoutesMap;
}

// ---------------- 模型选择（全局默认 + 四角色）防御式解析 ----------------

export interface ModelRoleDef { id: string; label: string; description: string }

/** 四角色兜底目录（id 与后端 ROLE_IDS 对齐）；后端 roles 下发后以其 label 为准。 */
export const MODEL_ROLE_DEFS: ModelRoleDef[] = [
  { id: 'planner', label: '规划', description: '理解目标、拆解计划与步骤' },
  { id: 'executor_decider', label: '执行决策', description: '主循环采样与小步决策、工具调用推进' },
  { id: 'reflection', label: '反思', description: '复核证据、决定补查与改计划' },
  { id: 'conclusion', label: '结论', description: '汇总证据生成结论与回执' },
];

const ROLE_ALIASES: Record<string, string[]> = {
  planner: ['planner', 'planning', 'plan'],
  executor_decider: ['executor_decider', 'executor', 'execution', 'execute', 'worker'],
  reflection: ['reflection', 'reflect', 'reflecting', 'reviewer'],
  conclusion: ['conclusion', 'conclude', 'final', 'summarizer'],
};
const GLOBAL_KEYS = ['default', 'global', 'global_default', '__global__', 'fallback'];

function asSelection(raw: unknown): ModelRouteSelection {
  if (typeof raw === 'string') {
    const s = raw.trim();
    if (!s) return { provider: '', model: '' };
    const slash = s.indexOf('/');
    if (slash > 0) return { provider: s.slice(0, slash), model: s.slice(slash + 1) };
    return { provider: '', model: s };
  }
  if (raw && typeof raw === 'object') {
    const o = raw as Record<string, unknown>;
    return {
      provider: String(o.provider ?? o.provider_id ?? '').trim(),
      model: String(o.model ?? o.model_id ?? '').trim(),
    };
  }
  return { provider: '', model: '' };
}

function routesContainers(source: {
  routes?: ModelRoutesMap; role_routes?: ModelRoutesMap;
  model_roles?: ModelRoutesMap; role_routing?: ModelRoutesMap;
}): ModelRoutesMap[] {
  return [source.role_routes, source.model_roles, source.role_routing, source.routes]
    .filter((m): m is ModelRoutesMap => Boolean(m && typeof m === 'object'));
}

export interface ResolvedModelRouting {
  global: ModelRouteSelection;
  roles: Record<string, ModelRouteSelection>;
  roleDefs: ModelRoleDef[];
  /** 后端是否已下发任一角色键（routes/role_routes 中出现角色键即视为已支持）。 */
  rolesSupported: boolean;
}

/**
 * 从 presets/routes 响应解析全局默认 + 四角色选择（多别名防御式）。
 * 全局默认读 routes.default（既有场景键，后端现已持久化）；角色键缺失时
 * 全部「继承全局」，rolesSupported=false 供界面诚实标注后端待下发。
 */
export function resolveModelRouting(source: {
  routes?: ModelRoutesMap; role_routes?: ModelRoutesMap;
  model_roles?: ModelRoutesMap; role_routing?: ModelRoutesMap;
  roles?: { id: string; label: string; description?: string }[];
  scenes?: { id: string; label: string }[];
}): ResolvedModelRouting {
  const containers = routesContainers(source);
  const pick = (keys: string[]): { sel: ModelRouteSelection; found: boolean } => {
    for (const map of containers) {
      for (const key of keys) {
        if (key in map) return { sel: asSelection(map[key]), found: true };
      }
    }
    return { sel: { provider: '', model: '' }, found: false };
  };
  const global = pick(GLOBAL_KEYS).sel;
  const roles: Record<string, ModelRouteSelection> = {};
  // 后端下发 role_routes 容器（哪怕为空）即视为角色路由已支持
  let rolesSupported = Boolean(
    source.role_routes || source.model_roles || source.role_routing,
  );
  for (const def of MODEL_ROLE_DEFS) {
    const { sel, found } = pick(ROLE_ALIASES[def.id]);
    roles[def.id] = sel;
    if (found) rolesSupported = true;
  }
  const backendRoles = new Map((source.roles ?? []).map((r) => [r.id, r]));
  const sceneLabels = new Map((source.scenes ?? []).map((s) => [s.id, s.label]));
  const roleDefs = MODEL_ROLE_DEFS.map((def) => {
    const b = backendRoles.get(def.id);
    return {
      id: def.id,
      label: b?.label || sceneLabels.get(def.id) || def.label,
      description: b?.description || def.description,
    };
  });
  return { global, roles, roleDefs, rolesSupported };
}

/** 保存载荷：保留既有场景路由，覆盖全局默认（default）与四角色键。 */
export function buildRoutesPayload(
  existing: ModelRoutesMap,
  global: ModelRouteSelection,
  roles: Record<string, ModelRouteSelection>,
): ModelRoutesMap {
  const payload: ModelRoutesMap = { ...(existing ?? {}) };
  payload.default = { provider: global.provider, model: global.model };
  for (const def of MODEL_ROLE_DEFS) {
    const sel = roles[def.id] ?? { provider: '', model: '' };
    payload[def.id] = { provider: sel.provider, model: sel.model };
  }
  return payload;
}

/** 角色路由载荷（后端 role_routes 存储形态：default + 四角色，空 provider=清除/继承）。 */
export function buildRoleRoutesPayload(
  global: ModelRouteSelection,
  roles: Record<string, ModelRouteSelection>,
): ModelRoutesMap {
  const payload: ModelRoutesMap = {
    default: { provider: global.provider, model: global.model },
  };
  for (const def of MODEL_ROLE_DEFS) {
    const sel = roles[def.id] ?? { provider: '', model: '' };
    payload[def.id] = { provider: sel.provider, model: sel.model };
  }
  return payload;
}

// ---------------- 配置状态与流式档位（选择器徽标数据源） ----------------

export type ProviderConnectionState = 'connected' | 'needs_config' | 'configured_unverified';

export function connectionStateOf(preset: ProviderPreset): ProviderConnectionState {
  const raw = String(
    preset.status.status ?? preset.status.connection_status ?? preset.status.state ?? '',
  ).trim().toLowerCase();
  if (['connected', 'healthy', 'ok', 'available', 'active'].includes(raw)) return 'connected';
  if (['needs_config', 'needs_key', 'not_configured', 'unconfigured', 'missing_key'].includes(raw)) return 'needs_config';
  if (['configured_unverified', 'configured', 'unverified'].includes(raw)) return 'configured_unverified';
  return preset.status.configured ? 'connected' : 'needs_config';
}

export function connectionLabelOf(preset: ProviderPreset): string {
  const state = connectionStateOf(preset);
  if (state === 'connected') return '已连接';
  if (state === 'configured_unverified') return '已配置待验证';
  // Qoder 按 PAT 个人令牌呈现：只报已配置/未配置，令牌值永不回显
  if (preset.id === 'qoder') return 'PAT 未配置';
  return preset.needs_key ? '待填 Key' : '待配置';
}

/** Qoder PAT 是否已配置（只读状态，不接触令牌值）。 */
export function qoderPatConfigured(preset: ProviderPreset): boolean {
  if (preset.status.qoder_cli) return preset.status.qoder_cli.token_configured;
  return preset.status.key_source === 'env' || preset.status.key_source === 'stored';
}

export interface StreamTierInfo {
  /** 归一档位；'' 表示后端尚未下发。 */
  mode: StreamMode | '';
  /** 既有字段兜底说明（档位缺失时按模型 streaming 字段标注，不冒充档位）。 */
  fallbackNote: string;
}

/** 档位解析：模型级 → provider 级 → status 级；全缺失时给既有字段说明。 */
export function streamTierOf(preset: ProviderPreset, modelId?: string): StreamTierInfo {
  const model = modelId
    ? preset.models.find((m) => m.id === modelId)
    : preset.models.find((m) => m.id === preset.status.model) ?? preset.models[0];
  const mode = streamModeOf(model) || streamModeOf(preset) || streamModeOf(preset.status);
  if (mode) return { mode, fallbackNote: '' };
  const note = model
    ? `既有字段：流式${model.streaming ? '支持' : '不支持'} · 能力档位待后端下发`
    : '能力档位待后端下发';
  return { mode: '', fallbackNote: note };
}

/** 选择项的生效模型：显式选择 → provider 已配置模型 → 代表模型首项。 */
export function effectiveModelOf(preset: ProviderPreset | undefined, sel: ModelRouteSelection): string {
  if (!preset) return sel.model;
  return sel.model || preset.status.model || preset.models[0]?.id || '';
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
  llm: { enabled: boolean; mode: string; mode_label: string; provider: string | null; model: string | null; note?: string; stream_mode?: string };
  scenes: Record<string, { provider: string | null; model: string | null; source: string; note?: string }>;
  note: string;
  // 段3 可选：角色生效视图（后端下发后展示，缺失不渲染该行）
  roles?: Record<string, { provider: string | null; model: string | null; source: string; note?: string; stream_mode?: string }>;
  stream_mode?: string;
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

/** 把后端选择清单（providers/selection.providers）的模型级 stream_mode 合并进预设。 */
function mergeOptionStreamModes(data: PresetsResponse): PresetsResponse {
  const options = data.providers ?? data.selection?.providers;
  if (data.selection?.role_routes && !data.role_routes) {
    data = { ...data, role_routes: data.selection.role_routes };
  }
  if (!options?.length) return data;
  const byProvider = new Map(options.map((o) => [o.provider, o]));
  return {
    ...data,
    items: data.items.map((item) => {
      const opt = byProvider.get(item.id);
      if (!opt?.models?.length) return item;
      const modes = new Map(opt.models.map((m) => [m.id, m.stream_mode]));
      return {
        ...item,
        models: item.models.map((m) => (modes.get(m.id) ? { ...m, stream_mode: modes.get(m.id) } : m)),
      };
    }),
  };
}

export const modelProvidersApi = {
  presets: async () => mergeOptionStreamModes(
    await call<PresetsResponse>('/api/admin/model-providers/presets'),
  ),
  status: () => call<StatusResponse>('/api/admin/model-providers/status'),
  saveConfig: (body: { provider: string; api_key?: string; base_url?: string; model?: string }) =>
    call<{ ok: boolean; status: ProviderStatus; message: string }>(
      '/api/admin/model-providers/config', { method: 'POST', body: JSON.stringify(body) }),
  clearConfig: (provider: string) =>
    call<{ ok: boolean; status: ProviderStatus; message: string }>(
      `/api/admin/model-providers/config/${provider}`, { method: 'DELETE' }),
  test: (body: { provider: string; api_key?: string; base_url?: string; model?: string }) =>
    call<TestResult>('/api/admin/model-providers/test', { method: 'POST', body: JSON.stringify(body) }),
  getRoutes: () => call<RoutesResponse>('/api/admin/model-providers/routes'),
  saveRoutes: (routes: ModelRoutesMap, roleRoutes?: ModelRoutesMap) =>
    call<{ ok: boolean; message: string; routes?: ModelRoutesMap; role_routes?: ModelRoutesMap }>(
      '/api/admin/model-providers/routes',
      {
        method: 'PUT',
        body: JSON.stringify(roleRoutes ? { routes, role_routes: roleRoutes } : { routes }),
      }),
  costs: () => call<CostsResponse>('/api/admin/model-providers/costs'),
};
