// 商家记忆 API（线6）：运营端 CRUD/停用/清空/召回 + 本轮引用。
import { getApiBase, isUserFacingMessage, statusFriendlyMessage } from '../../api';

export interface MerchantMemory {
  id: string;
  category: string;
  category_label: string;
  content: string;
  value?: { key?: string; amount?: number; unit?: string } | null;
  source_kind: string;
  source_run_id?: string | null;
  source_thread_id?: string | null;
  basis?: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface MemoryCitation {
  memory_id: string;
  category: string;
  category_label: string;
  content: string;
  value?: unknown;
  score: number;
  source_run_id?: string | null;
  source_thread_id?: string | null;
  created_at: string;
  basis?: string;
  note?: string;
}

export interface MemoryConflict {
  memory_id: string;
  old_content: string;
  old_created_at: string;
  new_content: string;
  new_created_at: string;
  resolution: string;
}

async function memFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${getApiBase()}${path}`, {
    ...init,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!resp.ok) {
    let msg = '';
    try {
      const data = (await resp.clone().json()) as { error?: { message?: string } };
      const candidate = data.error?.message ?? '';
      if (candidate && isUserFacingMessage(candidate)) msg = candidate.trim();
    } catch { /* 非 JSON 错误走状态文案 */ }
    throw new Error(msg || statusFriendlyMessage(resp.status));
  }
  return (await resp.json()) as T;
}

export async function listMemories(): Promise<{ memories: MerchantMemory[]; grouped: Record<string, MerchantMemory[]>; total: number }> {
  return memFetch('/api/agent/memories');
}

export async function createMemory(category: string, content: string): Promise<unknown> {
  return memFetch('/api/agent/memories', { method: 'POST', body: JSON.stringify({ category, content }) });
}

export async function updateMemory(id: string, content: string): Promise<unknown> {
  return memFetch(`/api/agent/memories/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify({ content }) });
}

export async function setMemoryStatus(id: string, action: 'disable' | 'enable'): Promise<unknown> {
  return memFetch(`/api/agent/memories/${encodeURIComponent(id)}/${action}`, { method: 'POST', body: '{}' });
}

export async function deleteMemory(id: string): Promise<unknown> {
  return memFetch(`/api/agent/memories/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

export async function clearMemories(): Promise<{ cleared: number }> {
  return memFetch('/api/agent/memories/clear', { method: 'POST', body: '{}' });
}

export async function runMemoryCitations(runId: string): Promise<{ citations: MemoryCitation[]; conflicts: MemoryConflict[] }> {
  return memFetch(`/api/agent/runs/${encodeURIComponent(runId)}/memory-citations`);
}
