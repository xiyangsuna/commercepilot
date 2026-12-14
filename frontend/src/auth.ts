import { getApiBase, isUserFacingMessage, statusFriendlyMessage } from './api';

export type Role = 'owner' | 'admin' | 'operator';

/** admin 全部权限的角色集合：admin 与 owner（所有者）。 */
export function isAdminLike(role: Role | string | undefined): boolean {
  return role === 'admin' || role === 'owner';
}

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
  // 去 Mock（enterprise-pg-demock B 线）：会话只来自真实后端，旧模拟会话一律作废。
  source: 'backend';
  loggedInAt: string;
}

const SESSION_KEY = 'cp_session';

/**
 * 登录契约（后端 fastapi-users，Cookie 会话）：
 * POST /api/auth/login { username, password } -> 200 { username, role, frontends } + Set-Cookie cp_session（httponly）
 * 错误体 { error: { code, message } }；401 凭据错误、429 登录限流。
 * 去 Mock（enterprise-pg-demock B 线）：不再有本地演示账号回退。后端不可达
 * （网络错误/404）时明确提示先完成连接设置；新用户走真实注册流程。
 */

export function frontendsFor(role: Role): string[] {
  return isAdminLike(role) ? ['ops', 'admin'] : ['ops'];
}

export function loadSession(): Session | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Session;
    // 旧版模拟会话（source 非 backend）直接作废，避免去 Mock 后仍进入模拟数据路径。
    if (parsed?.source !== 'backend') { clearSession(); return null; }
    if (!parsed?.user?.username || !['owner', 'admin', 'operator'].includes(parsed.user.role)) return null;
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

interface AuthPayload {
  username?: string;
  role?: string;
  frontends?: string[];
  token?: string;
  access_token?: string;
  user?: { id?: string | number; username?: string; displayName?: string; display_name?: string; role?: string };
}

function sessionFromPayload(data: AuthPayload, fallbackName: string): Session {
  const rawRole = data.role ?? data.user?.role;
  const role: Role = rawRole === 'owner' ? 'owner' : rawRole === 'admin' ? 'admin' : 'operator';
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
  // 登录错误与全站同一口径：后端中文业务文案直显，其余按状态映射，状态码只进控制台。
  let candidate = '';
  try {
    const data = (await response.clone().json()) as { error?: { message?: string } | string; detail?: string; message?: string };
    if (data.error && typeof data.error === 'object' && data.error.message) candidate = data.error.message;
    else if (typeof data.error === 'string') candidate = data.error;
    else candidate = data.detail ?? data.message ?? '';
  } catch {
    // 非 JSON 错误走状态映射。
  }
  if (candidate && isUserFacingMessage(candidate)) return candidate.trim();
  console.warn('[auth] login error detail suppressed for user:', response.status, candidate);
  if (response.status === 401) return '用户名或密码错误';
  if (response.status === 403) return '该操作暂不可用，请联系管理员';
  if (response.status === 409) return '该用户名已被使用，请换一个';
  if (response.status === 422) return '输入不符合要求，请检查后重试';
  if (response.status === 429) return '操作太频繁，请稍后再试';
  return statusFriendlyMessage(response.status);
}

const BACKEND_UNREACHABLE_MESSAGE = '后端未连接：请先在下方连接设置中填写后端地址，并确认服务已启动';

export async function login(username: string, password: string): Promise<Session> {
  const name = username.trim();
  let response: Response;
  try {
    response = await fetch(`${getApiBase()}/api/auth/login`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: name, password }),
    });
  } catch {
    // 网络不可达：不再回退演示账号，引导用户先连接真实后端。
    throw new Error(BACKEND_UNREACHABLE_MESSAGE);
  }
  if (response.ok) {
    const session = sessionFromPayload((await response.json()) as AuthPayload, name);
    saveSession(session);
    return session;
  }
  // 静态托管无登录接口（404）等同于未连接后端：给连接指引而非凭据错误。
  if (response.status === 404 || response.status === 405 || response.status === 501) {
    throw new Error(BACKEND_UNREACHABLE_MESSAGE);
  }
  throw new Error(await backendErrorMessage(response));
}

/**
 * 用后端 /api/auth/me 校验已保存的后端会话（Cookie 是否仍有效）。
 * 返回刷新后的会话；401 返回 null（调用方应清会话）；接口 404/网络不可达时返回原会话不打扰。
 */
export async function verifySession(session: Session): Promise<Session | null> {
  try {
    const response = await fetch(`${getApiBase()}/api/auth/me`, { credentials: 'include' });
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

/**
 * 注册契约：POST /api/auth/register { username, password, confirm_password }
 * -> 201 { id, username, role: 'operator' }（不自动登录）；403 注册已关闭、
 * 409 用户名已存在、422 强度/格式、429 过于频繁。错误一律友好中文。
 */
export async function register(username: string, password: string, confirmPassword: string): Promise<{ username: string }> {
  const name = username.trim();
  let response: Response;
  try {
    response = await fetch(`${getApiBase()}/api/auth/register`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: name, password, confirm_password: confirmPassword }),
    });
  } catch {
    throw new Error('后端未连接：注册需先在连接设置中填写后端地址，并确认服务已启动');
  }
  if (response.ok) {
    const data = (await response.json().catch(() => ({}))) as { username?: string };
    return { username: data.username ?? name };
  }
  throw new Error(await backendErrorMessage(response));
}

/** 注册开关状态：true 开放、false 已关闭、null 后端不可达（入口照常展示，提交时再报错）。 */
export async function registerStatus(): Promise<boolean | null> {
  try {
    const response = await fetch(`${getApiBase()}/api/auth/register/status`, { credentials: 'include' });
    if (!response.ok) return null;
    const data = (await response.json()) as { enabled?: boolean };
    return data.enabled !== false;
  } catch {
    return null;
  }
}

/** 真实登出：通知后端撤销服务端会话，再清本地会话。 */
export async function logout(): Promise<void> {
  try {
    await fetch(`${getApiBase()}/api/auth/logout`, { method: 'POST', credentials: 'include' });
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
