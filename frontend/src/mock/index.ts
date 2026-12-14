// Pages 展示版 Mock 传输层（deep2-pages）。
// 仅 contract-mock 会话拦截 /api/* 请求；真实会话完全走原始 fetch/EventSource。
import { mockDispatch, mockHealth, type MockResponse } from './handlers';
import { isMockSession } from './session';

export { isMockSession, mockHealth };

let installed = false;
let noBackend = false;
let backendKnown: Promise<void> | null = null;
let originalFetch: typeof fetch | null = null;
let OriginalEventSource: typeof EventSource | null = null;
let originalOpen: typeof window.open | null = null;

function pathFromUrl(raw: string): string | null {
  try {
    const url = new URL(raw, window.location.href);
    return `${url.pathname}${url.search}`;
  } catch {
    return raw.startsWith('/api/') ? raw : null;
  }
}

function responseFromMock(result: MockResponse): Response {
  const headers = new Headers();
  if (result.text != null) {
    headers.set('Content-Type', result.contentType ?? 'text/plain; charset=utf-8');
    return new Response(result.text, { status: result.status, headers });
  }
  headers.set('Content-Type', 'application/json; charset=utf-8');
  return new Response(JSON.stringify(result.json ?? {}), { status: result.status, headers });
}

async function bodyTextFrom(input: RequestInfo | URL, init?: RequestInit): Promise<string> {
  const body = init?.body;
  if (typeof body === 'string') return body;
  if (body instanceof URLSearchParams) return JSON.stringify(Object.fromEntries(body.entries()));
  if (body instanceof FormData) {
    const obj: Record<string, string> = {};
    body.forEach((value, key) => { obj[key] = typeof value === 'string' ? value : value.name; });
    return JSON.stringify(obj);
  }
  if (input instanceof Request) {
    try { return await input.clone().text(); } catch { return ''; }
  }
  return '';
}

function methodFrom(input: RequestInfo | URL, init?: RequestInit): string {
  if (init?.method) return init.method;
  if (input instanceof Request) return input.method;
  return 'GET';
}

function urlFrom(input: RequestInfo | URL): string {
  if (typeof input === 'string') return input;
  if (input instanceof URL) return input.href;
  return input.url;
}

class MockEventSource {
  url: string;
  readyState = 2;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  constructor(url: string) { this.url = url; }
  addEventListener(): void { /* 演示模式：实时事件降级为静态数据 */ }
  removeEventListener(): void { /* noop */ }
  close(): void { this.readyState = 2; }
  dispatchEvent(): boolean { return true; }
}

/** 静态展示环境判定：GitHub Pages 等纯静态托管没有后端，登录前接口需本地兜底。 */
function isStaticShowcase(): boolean {
  try { return window.location.hostname.endsWith('github.io'); } catch { return false; }
}

function openMockDownload(path: string): boolean {
  const result = mockDispatch('GET', path, '');
  const body = result.text ?? JSON.stringify(result.json ?? {}, null, 2);
  const blob = new Blob([body], { type: result.contentType ?? 'text/plain; charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const opened = originalOpen?.call(window, url, '_blank');
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  return Boolean(opened);
}

export function installMockTransport(): void {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  originalFetch = window.fetch.bind(window);
  OriginalEventSource = window.EventSource;
  originalOpen = window.open.bind(window);

  const ensureBackendKnown = async (): Promise<void> => {
    if (isStaticShowcase()) { noBackend = true; return; }
    if (!backendKnown) {
      backendKnown = (async () => {
        try {
          const resp = await originalFetch!('/api/health', { credentials: 'include' });
          if ([404, 405, 501].includes(resp.status)) noBackend = true;
        } catch { noBackend = true; }
      })();
    }
    await backendKnown;
  };

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = pathFromUrl(urlFrom(input));
    if (isMockSession() && path?.startsWith('/api/')) {
      const bodyText = await bodyTextFrom(input, init);
      return responseFromMock(mockDispatch(methodFrom(input, init), path, bodyText));
    }
    if (path?.startsWith('/api/health')) {
      try {
        const response = await originalFetch!(input, init);
        if ([404, 405, 501].includes(response.status)) noBackend = true;
        return response;
      } catch (error) {
        noBackend = true;
        throw error;
      }
    }
    if (path?.startsWith('/api/auth/register/status') || path?.startsWith('/api/auth/register') || path?.startsWith('/api/live/events')) {
      await ensureBackendKnown();
      if (isStaticShowcase() || noBackend) {
        const bodyText = await bodyTextFrom(input, init);
        return responseFromMock(mockDispatch(methodFrom(input, init), path, bodyText));
      }
      try {
        const response = await originalFetch!(input, init);
        if ([404, 405, 501].includes(response.status)) {
          const bodyText = await bodyTextFrom(input, init);
          return responseFromMock(mockDispatch(methodFrom(input, init), path, bodyText));
        }
        return response;
      } catch {
        const bodyText = await bodyTextFrom(input, init);
        return responseFromMock(mockDispatch(methodFrom(input, init), path, bodyText));
      }
    }
    if (path?.startsWith('/api/auth/login')) {
      await ensureBackendKnown();
      if (isStaticShowcase() || noBackend) {
        return new Response(JSON.stringify({ error: { code: 'not_found', message: '静态展示环境无登录接口' } }), { status: 404, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
      }
      try {
        const response = await originalFetch!(input, init);
        if ([404, 405, 501].includes(response.status)) {
          return new Response(JSON.stringify({ error: { code: 'not_found', message: '静态展示环境无登录接口' } }), { status: 404, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
        }
        return response;
      } catch {
        return new Response(JSON.stringify({ error: { code: 'not_found', message: '静态展示环境无登录接口' } }), { status: 404, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
      }
    }
    return originalFetch!(input, init);
  };

  const MockOrRealEventSource = function (url: string, eventSourceInitDict?: EventSourceInit): EventSource {
    if ((isMockSession() || isStaticShowcase() || noBackend) && pathFromUrl(url)?.startsWith('/api/')) return new MockEventSource(url) as unknown as EventSource;
    return new OriginalEventSource!(url, eventSourceInitDict);
  } as unknown as typeof EventSource;
  window.EventSource = MockOrRealEventSource;

  window.open = ((url?: string | URL, target?: string, features?: string) => {
    const raw = url ? String(url) : '';
    const path = raw ? pathFromUrl(raw) : null;
    if (isMockSession() && path?.startsWith('/api/')) {
      openMockDownload(path);
      return null;
    }
    return originalOpen!(url, target, features);
  }) as typeof window.open;

  document.addEventListener('click', (event) => {
    if (!isMockSession()) return;
    const anchor = (event.target as HTMLElement | null)?.closest?.('a[href]') as HTMLAnchorElement | null;
    if (!anchor) return;
    const path = pathFromUrl(anchor.href);
    if (!path?.startsWith('/api/')) return;
    event.preventDefault();
    openMockDownload(path);
  }, true);
}

export async function mockDispatchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const bodyText = await bodyTextFrom(path, init);
  const result = mockDispatch(methodFrom(path, init), path, bodyText);
  if (result.status >= 400) {
    const message = result.json && typeof result.json === 'object' && 'error' in result.json
      ? String((result.json as { error?: { message?: string } }).error?.message ?? '演示请求失败')
      : '演示请求失败';
    throw new Error(message);
  }
  if (result.text != null) return result.text as T;
  return result.json as T;
}

export async function mockDispatchText(path: string): Promise<string> {
  const result = mockDispatch('GET', path, '');
  if (result.status >= 400) throw new Error('演示请求失败');
  if (result.text != null) return result.text;
  const data = result.json as { markdown?: string; content?: string } | undefined;
  return data?.markdown ?? data?.content ?? JSON.stringify(result.json ?? {}, null, 2);
}
