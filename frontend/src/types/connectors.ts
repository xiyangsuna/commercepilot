// types 领域模块：connectors（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { asArr, asBool, asNum, asStr } from './shared';
import type { Raw } from './shared';

export interface ConnectorItem {
  id: string; platform: string; status: string; configured: boolean;
  missing_env: string[]; supports_approval_card: boolean; supports_callback: boolean;
  last_ok: boolean | null;
}

export interface DomesticMcpItem {
  id: string; name: string; status: string; env: string | null;
  tools: string[]; apply: string; verified: string;
}

export interface ConnectorStatus {
  connectors: ConnectorItem[]; configured_count: number; total: number;
  url_approval_enabled: boolean; domestic_mcp: DomesticMcpItem[]; pending_approvals: number;
}

export function normalizeConnectorStatus(rawIn: unknown): ConnectorStatus {
  const raw = (rawIn ?? {}) as Raw;
  const connectors: ConnectorItem[] = asArr<Raw>(raw.connectors).map((c) => {
    const lr = c.last_result as Raw | null;
    return {
      id: asStr(c.id), platform: asStr(c.platform, asStr(c.id)), status: asStr(c.status, 'needs_config'),
      configured: asBool(c.configured), missing_env: asArr<string>(c.missing_env),
      supports_approval_card: asBool(c.supports_approval_card), supports_callback: asBool(c.supports_callback),
      last_ok: lr && typeof lr === 'object' ? asBool(lr.ok) : null,
    };
  });
  const domestic_mcp: DomesticMcpItem[] = asArr<Raw>(raw.domestic_mcp).map((m) => ({
    id: asStr(m.id), name: asStr(m.name, asStr(m.id)), status: asStr(m.status, 'needs_key'),
    env: typeof m.env === 'string' ? m.env : null, tools: asArr<string>(m.tools),
    apply: asStr(m.apply), verified: asStr(m.verified),
  }));
  const pendingRaw = raw.pending_approvals;
  return {
    connectors,
    configured_count: asNum(raw.configured_count, connectors.filter((c) => c.configured).length),
    total: asNum(raw.total, connectors.length),
    url_approval_enabled: asBool(raw.url_approval_enabled),
    domestic_mcp,
    pending_approvals: Array.isArray(pendingRaw) ? pendingRaw.length : asNum(pendingRaw),
  };
}
