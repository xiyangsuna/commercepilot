// types 领域模块：platform（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。

export type Market = 'cross_border' | 'domestic' | 'both';

export type MarketFilter = 'cross_border' | 'domestic' | 'both';

// ---------------- v0.3: health / executor / finetune ----------------
export interface ExecutorDetail { executor: string; model?: string; provider?: string; stream_mode?: string; skill_versions?: Record<string, string> | string[]; }

export interface FinetuneInfo {
  adapter_version?: string; data_version?: string; base_model?: string;
  active?: string;
  versions?: { version?: string; data_version?: string; base_model?: string }[];
}

export interface Health {
  status: string; engine_mode: 'rules' | 'llm-assisted'; executor: string; version: string; demo_data: boolean;
  // v0.3（后端并行实现，全部可选，缺失时前端隐藏对应徽章）
  model?: string; provider?: string; stream_mode?: string;
  executor_detail?: ExecutorDetail; finetune?: FinetuneInfo;
  automation?: { enabled?: boolean; switches?: Record<string, boolean> };
  langfuse?: { configured?: boolean; enabled?: boolean; host?: string; project_id?: string | null; traces_url?: string; sdk?: string } | boolean;
  knowledge?: { seed_present?: boolean; playbook_count?: number };
}

export interface ExecutorInfo {
  executor: string; model: string | null; adapterVersion: string | null; dataVersion: string | null;
  skillVersions: { name: string; version: string }[];
  /** 当前生效流式档位（后端下发 stream_mode 后非空；缺失为 null 不冒充）。 */
  streamMode: string | null;
  provider: string | null;
}

export function executorInfoOf(h: Health | null): ExecutorInfo | null {
  if (!h) return null;
  const d = h.executor_detail;
  const executor = d?.executor || h.executor || '';
  if (!executor && !d?.model && !h.model && !h.finetune?.adapter_version) return null;
  const sv = d?.skill_versions;
  const skillVersions = Array.isArray(sv)
    ? sv.map((s) => { const [name, version] = String(s).split('@'); return { name: name || String(s), version: version || '' }; })
    : sv && typeof sv === 'object' ? Object.entries(sv).map(([name, version]) => ({ name, version: String(version) })) : [];
  const activeFinetune = h.finetune?.versions?.find((v) => v.version === h.finetune?.active) ?? h.finetune?.versions?.[0];
  return {
    executor: executor || '未知执行器',
    model: d?.model || h.model || activeFinetune?.base_model || h.finetune?.base_model || null,
    adapterVersion: h.finetune?.adapter_version || activeFinetune?.version || h.finetune?.active || null,
    dataVersion: h.finetune?.data_version || activeFinetune?.data_version || null,
    skillVersions,
    streamMode: d?.stream_mode || h.stream_mode || null,
    provider: d?.provider || h.provider || null,
  };
}
