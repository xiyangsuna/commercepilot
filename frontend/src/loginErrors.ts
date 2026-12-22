export const BACKEND_UNREACHABLE_MESSAGE =
  '后端未连接：请先在下方连接设置中填写后端地址，并确认服务已启动';

/**
 * 登录失败文案按 HTTP 状态判定：401 永远是凭据问题，绝不误报后端未连接；
 * 只有 fetch 本身抛错（网络不可达）才使用 BACKEND_UNREACHABLE_MESSAGE。
 */
export function loginErrorMessageForStatus(
  status: number,
  candidate = '',
): string {
  const message = candidate.trim();
  if (status === 401) {
    return message.includes('停用') ? message : '用户名或密码错误';
  }
  if (status === 403) return '该操作暂不可用，请联系管理员';
  if (status === 409) return '该用户名已被使用，请换一个';
  if (status === 422) return '输入不符合要求，请检查后重试';
  if (status === 429) {
    return message || '操作太频繁，请稍后再试';
  }
  if (status === 404 || status === 405 || status === 501) {
    return BACKEND_UNREACHABLE_MESSAGE;
  }
  if (status >= 500) return '服务暂时不可用，请稍后重试';
  return message || '登录失败，请稍后重试';
}

export class AuthRequestError extends Error {
  status?: number;

  constructor(message: string, status?: number) {
    super(message);
    this.name = 'AuthRequestError';
    this.status = status;
  }
}
