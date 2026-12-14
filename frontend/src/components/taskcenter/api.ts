// 任务中心（deep2-taskcenter）组件内 API 封装：不改 api.ts，
// 错误统一经全站 friendlyError 口径，原始异常只进控制台。
import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from '../../api';

export class TcFetchError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'TcFetchError';
    this.status = status;
  }
}

export async function tcFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
      ...init,
    });
  } catch (error) {
    console.warn('[taskcenter] network error:', path, error);
    throw new TcFetchError('网络连接不稳定，请检查网络后重试');
  }
  if (!resp.ok) {
    let msg = '';
    try {
      const data = (await resp.clone().json()) as { error?: { message?: string } };
      const candidate = data.error?.message;
      if (candidate && isUserFacingMessage(candidate)) msg = candidate.trim();
      else console.warn('[taskcenter] error detail suppressed:', path, resp.status, candidate);
    } catch {
      console.warn('[taskcenter] non-json error:', path, resp.status);
    }
    throw new TcFetchError(msg || statusFriendlyMessage(resp.status), resp.status);
  }
  return (await resp.json()) as T;
}

export const tcGet = <T,>(path: string) => tcFetch<T>(path);
export const tcPost = <T,>(path: string, body?: unknown) =>
  tcFetch<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
export const tcPatch = <T,>(path: string, body: unknown) =>
  tcFetch<T>(path, { method: 'PATCH', body: JSON.stringify(body) });
export const tcDelete = <T,>(path: string) => tcFetch<T>(path, { method: 'DELETE' });

// ---------------- 类型（与后端 task_center 对齐，防御式可选） ----------------
export interface Suite {
  id: string; label: string; description: string; loop_kind: string;
  agents: string[]; skills: string[]; tools: string[];
  model_route: { mode?: string; scene?: string; note?: string };
  enabled: boolean; is_preset: boolean;
}
export interface Template { id: string; label: string; suite_id: string; instruction_hint: string; scaffold: string }
export interface RouteResult {
  suite_id: string; suite_label: string; template_id?: string | null;
  matched_rule: string; route_source: string; llm_used: boolean; llm_note: string;
  confidence: string; fallback_note: string; loop_kind?: string;
  agents?: string[]; skills?: string[]; disabled_skills?: string[]; tools?: string[];
}
export interface TaskResult {
  verdict?: string; verdict_label?: string; conclusion?: string;
  loop_run_id?: string; loop_status?: string; mode?: string; stop_reason?: string;
  steps?: number; evidence_count?: number; gate_passed?: boolean;
  gate_reasons?: string[]; draft_excerpt?: string; ticket_id?: string | null;
  requires_approval?: boolean; approval_note?: string;
}
export interface TcTask {
  id: string; title: string; instruction: string; template_id?: string | null;
  suite_id: string; route: RouteResult; status: string; loop_run_id?: string | null;
  result?: TaskResult | null; approval_status: string; source: string;
  created_by?: string; created_at: string; finished_at?: string | null; error?: string | null;
  attachments?: { id: string; filename: string; size: number; summary?: Record<string, unknown> }[];
}
export interface SkillItem {
  name: string; version?: string; title?: string; description?: string;
  category?: string; tools?: string[]; eval_case_count?: number; valid?: boolean;
  error?: string; source?: string; source_label?: string; enabled?: boolean;
}
export interface SkillImport {
  id: string; name: string; version: string; status: string;
  review: { valid?: boolean; checks?: { check: string; ok: boolean; detail: string }[]; note?: string };
  created_at: string;
}
export interface ImConnector {
  id: string; label: string; status: string; configured: boolean;
  missing_env: string[]; supports_approval_card: boolean; supports_callback: boolean;
  adapter: string; adapter_note: string; config_entry: string;
}
export interface DataSourceItem {
  id: string; label: string; platform?: string; status: string;
  detail?: string; last_checked?: string | null; config_entry: string;
}
export interface Schedule {
  id: string; name: string; instruction: string; suite_id: string; suite_label?: string;
  template_id?: string | null; period_kind: string; period: Record<string, unknown>;
  period_label: string; push_channel: string; enabled: boolean;
  last_run_at?: string | null; last_status?: string | null; last_task_id?: string | null;
  next_run_at?: string | null; run_count: number; success_count: number; fail_count: number;
  scheduler_sync?: { registered: boolean; next_run_at?: string | null; reason?: string };
}
export interface ScheduleRun {
  id: string; schedule_id: string; task_id?: string | null; status: string;
  detail: Record<string, unknown>; started_at: string; finished_at?: string | null;
}
export interface ImBinding {
  id: string; platform: string; channel_id: string; channel_name: string;
  suite_id: string; suite_label?: string; owner_sender_id: string;
  allowed_users: string[]; require_mention: boolean; approval_mode: string;
  enabled: boolean; adapter?: string; adapter_note?: string;
}
export interface ImEvent {
  id: string; platform: string; channel_id: string; sender_id: string;
  sender_name?: string; text: string; kind: string; task_id?: string | null;
  detail: Record<string, unknown>; created_at: string;
}
export interface ImOutbox {
  id: string; platform: string; channel_id: string; task_id?: string | null;
  kind: string; payload: Record<string, unknown>; status: string; adapter: string;
  created_at: string;
}
export interface Overview {
  suites: { total: number; enabled: number };
  skills: { total: number; enabled: number };
  tasks: { total: number; pending_approval: number; running: number };
  schedules: { total: number; enabled: number };
  im_bindings: { total: number; enabled: number };
  connectors: { im_configured: number; data_source_total: number };
  templates: number;
}

export const STATUS_LABELS: Record<string, string> = {
  queued: '排队中', running: '执行中', completed: '已完成', failed: '失败',
  pending: '待批准', approved: '已批准', rejected: '已驳回',
  success: '成功', needs_config: '待配置', configured: '已配置（未实测）',
  connected: '已连接', error: '异常', adapter_pending: '适配器待就绪',
  available: '可用', needs_key: '待配置密钥', needs_license: '待资质',
  needs_login: '需登录态', not_configured: '未配置', sent_mock: '已回推（mock）',
  sent: '已发送', recorded: '已记录',
};
export const statusLabel = (s?: string | null) => (s ? STATUS_LABELS[s] ?? s : '—');
export const LOOP_KIND_LABELS: Record<string, string> = {
  analysis: '深度分析循环', hotspot: '热点解读循环', support: '客服对话循环', custom: '办公自定义循环',
};
export const ROUTE_SOURCE_LABELS: Record<string, string> = {
  user_selected: '用户指定套件', template: '模板绑定', rule_keyword: '规则分类（关键词）',
  rule_attachment: '规则分类（附件类型）', llm_assist: 'LLM 辅助分类', rule_fallback: '规则兜底',
};
