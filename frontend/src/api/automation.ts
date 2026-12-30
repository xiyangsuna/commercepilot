// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, statusFriendlyMessage } from '../api';

export async function automationFetch<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, { credentials: 'include' });
  if (!response.ok) {
    console.warn('[automation] request failed', path, response.status);
    throw new Error(statusFriendlyMessage(response.status));
  }
  return (await response.json()) as T;
}

/** 提案审批原始响应（Overview 提案审批用）：decision 须为后端契约的 approved/rejected。 */
export async function decideProposalResponse(id: string, decision: string): Promise<Response> {
  return fetch(`${API_BASE}/api/automation/proposals/${encodeURIComponent(id)}/decide`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ decision }),
  });
}
