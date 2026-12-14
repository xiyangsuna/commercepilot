// Pages 展示版 Mock 会话判定（deep2-pages）。
// 仅当本地会话 source=contract-mock 时激活 Mock 数据层；真实后端会话永不走 Mock。
// 直接读 localStorage 会话，避免与 auth.ts 形成循环导入（auth 依赖 api）。

interface StoredSession {
  source?: string;
  user?: { username?: string; role?: string; displayName?: string };
}

function readStoredSession(): StoredSession | null {
  try {
    const raw = localStorage.getItem('cp_session');
    if (!raw) return null;
    return JSON.parse(raw) as StoredSession;
  } catch {
    return null;
  }
}

/** 当前是否为契约 Mock 会话（Pages 静态展示 / 后端不可达时的演示登录）。 */
export function isMockSession(): boolean {
  return readStoredSession()?.source === 'contract-mock';
}

/** Mock 会话角色（admin 可进管理后台，operator 被守卫拒绝，与真实口径一致）。 */
export function mockRole(): string {
  return readStoredSession()?.user?.role ?? 'operator';
}

export function mockUsername(): string {
  return readStoredSession()?.user?.username ?? 'operator';
}
