import { API_BASE } from './api';

export type Role = 'admin' | 'operator';

export interface SessionUser {
  id: string;
  username: string;
  displayName: string;
  role: Role;
}

export interface Session {
  token: string;
  user: SessionUser;
  frontends: string[];
  source: 'backend' | 'contract-mock';
  loggedInAt: string;
}

const SESSION_KEY = 'cp_session';

/**
 * 登录契约（后端 fastapi-users，Cookie 会话）：
 * POST /api/auth/login { username, password } -> 200 { username, role, frontends } + Set-Cookie cp_session（httponly）
 * 错误体 { error: { code, message } }；401 凭据错误、429 登录限流。
 * 后端返回 404（接口未就绪）或网络不可达时，使用本地契约 Mock 完成前端联调，并在界面明示。
 * 后端返回 401/403/429 时不回退 Mock，直接报错。
 */
const MOCK_USERS: Record<string, { password: string; user: SessionUser }> = {
  admin: { password: 'admin123', user: { id: 'mock-admin', username: 'admin', displayName: '系统管理员', role: 'admin' } },
  operator: { password: 'operator123', user: { id: 'mock-operator', username: 'operator', displayName: '运营专员', role: 'operator' } },
};

export const MOCK_ACCOUNTS = [
  { username: 'admin', password: 'admin123', role: 'admin' as Role, label: '管理员（可进管理后台）' },
  { username: 'operator', password: 'operator123', role: 'operator' as Role, label: '运营（仅运营端）' },
];

export function frontendsFor(role: Role): string[] {
  return role === 'admin' ? ['ops', 'admin'] : ['ops'];
}

export function loadSession(): Session | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Session;
    if (!parsed?.user?.username || !['admin', 'operator'].includes(parsed.user.role)) return null;
    if (!Array.isArray(parsed.frontends) || !parsed.frontends.length) parsed.frontends = frontendsFor(parsed.user.role);
    return parsed;
  } catch {
    return null;
  }
}

export function saveSession(session: Session) {
  localStorage.setItem(SESSION_KEY, JSON.stringify(session));
}

export function clearSession() {
  localStorage.removeItem(SESSION_KEY);
}

function mockLogin(username: string, password: string): Session {
  const hit = MOCK_USERS[username];
  if (!hit || hit.password !== password) throw new Error('用户名或密码错误（本地契约 Mock）');
  return { token: `mock-${username}`, user: hit.user, frontends: frontendsFor(hit.user.role), source: 'contract-mock', loggedInAt: new Date().toISOString() };
}

interface AuthPayload {
  username?: string;
  role?: string;
  frontends?: string[];
  token?: string;
  access_token?: string;
  user?: { id?: string | number; username?: string; displayName?: string; display_name?: string; role?: string };
}

function sessionFromPayload(data: AuthPayload, fallbackName: string): Session {
  const role: Role = (data.role ?? data.user?.role) === 'admin' ? 'admin' : 'operator';
  const username = data.username ?? data.user?.username ?? fallbackName;
  return {
    token: data.token ?? data.access_token ?? '',
    user: {
      id: String(data.user?.id ?? username),
      username,
      displayName: data.user?.displayName ?? data.user?.display_name ?? username,
      role,
    },
    frontends: Array.isArray(data.frontends) && data.frontends.length ? data.frontends : frontendsFor(role),
    source: 'backend',
    loggedInAt: new Date().toISOString(),
  };
}

async function backendErrorMessage(response: Response): Promise<string> {
  try {
    const data = (await response.clone().json()) as { error?: { message?: string } | string; detail?: string; message?: string };
    if (data.error && typeof data.error === 'object' && data.error.message) return data.error.message;
    if (typeof data.error === 'string') return data.error;
    return data.detail ?? data.message ?? `HTTP ${response.status}`;
  } catch {
    return `HTTP ${response.status}`;
  }
}

export async function login(username: string, password: string): Promise<Session> {
  const name = username.trim();
  try {
    const response = await fetch(`${API_BASE}/api/auth/login`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: name, password }),
    });
    if (response.ok) {
      const session = sessionFromPayload((await response.json()) as AuthPayload, name);
      saveSession(session);
      return session;
    }
    if (response.status === 401 || response.status === 403) throw new Error(await backendErrorMessage(response));
    if (response.status === 429) throw new Error(await backendErrorMessage(response));
    if (response.status !== 404) throw new Error(`登录接口返回 HTTP ${response.status}：${await backendErrorMessage(response)}`);
  } catch (err) {
    if (err instanceof Error && !err.message.startsWith('Failed to fetch') && err.name !== 'TypeError') throw err;
    // 网络不可达或接口 404：进入契约 Mock（界面会明示）。
  }
  const session = mockLogin(name, password);
  saveSession(session);
  return session;
}

/**
 * 用后端 /api/auth/me 校验已保存的后端会话（Cookie 是否仍有效）。
 * 返回刷新后的会话；401 返回 null（调用方应清会话）；接口 404/网络不可达时返回原会话不打扰。
 */
export async function verifySession(session: Session): Promise<Session | null> {
  if (session.source !== 'backend') return session;
  try {
    const response = await fetch(`${API_BASE}/api/auth/me`, { credentials: 'include' });
    if (response.ok) {
      const refreshed = sessionFromPayload((await response.json()) as AuthPayload, session.user.username);
      refreshed.loggedInAt = session.loggedInAt;
      saveSession(refreshed);
      return refreshed;
    }
    if (response.status === 401) {
      clearSession();
      return null;
    }
    return session;
  } catch {
    return session;
  }
}

/** 真实登出：通知后端撤销服务端会话，再清本地会话。 */
export async function logout(): Promise<void> {
  try {
    await fetch(`${API_BASE}/api/auth/logout`, { method: 'POST', credentials: 'include' });
  } catch {
    // 后端不可达时仍清本地会话。
  }
  clearSession();
}

export function openAdmin(route = 'overview') {
  window.location.href = `./admin.html#${route}`;
}

export function openOperator() {
  window.location.href = './index.html';
}
