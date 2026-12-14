import { useCallback, useEffect, useMemo, useState } from 'react';
import { diffLines } from 'diff';
import {
  ArrowLeft, GitCompareArrows, History, RefreshCw, RotateCcw,
  Search, ShieldCheck, ShieldAlert,
} from 'lucide-react';
import { API_BASE, friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import {
  EmptyState, ErrorState, FormField, LoadingState, MetricCard,
  PageShell, SectionCard, fmtTime, toast,
} from './shared';

// 版本中心（deep2-versioning）：统一版本注册表管理页（AI 管理组）。
// 数据源 GET /api/versioning/*（P 线 AI 资产页同源引用）；文本 diff 渲染
// 借用 jsdiff（diff 包，BSD-3-Clause）的 diffLines，字段级 diff 由后端计算。
// 导航接入（协调者合并）：AdminApp 增 route 'versioning' + AI 管理组菜单项
// { key: 'versioning', label: '版本中心', icon: History } + lazy 导入本组件。

interface AssetTypeMeta { type: string; label: string; reserved: boolean; gate_suites: string[] }
interface AssetItem {
  asset_type: string; type_label: string; asset_id: string; name: string;
  source_version: number | string | null; current_version: number | null;
  current_version_id: string | null; content_hash: string | null;
  version_count: number; draft_count: number; pending_count: number;
  drift: boolean; reserved: boolean; updated_at: string;
}
interface GateCheck { name: string; passed: boolean; detail: string }
interface GateResult { passed: boolean; checks: GateCheck[]; blocked_reasons: string[] }
interface AssetVersion {
  id: string; asset_type: string; asset_id: string; version: number;
  content_hash: string; content: Record<string, unknown>; status: string;
  status_label: string; author: string | null; note: string | null;
  created_at: string; published_at: string | null; published_by: string | null;
  gate: GateResult | null; approval_id: string | null;
  rollback_of: number | null; is_current?: boolean; warnings?: string[];
}
interface AssetDetail {
  asset_type: string; type_label: string; asset_id: string; name: string;
  source_version: number | string | null; current: AssetVersion | null;
  source_content: Record<string, unknown> | null; drift: boolean;
  versions: AssetVersion[]; gate_suites: string[]; reserved: boolean;
}
interface DiffField {
  path: string; change: 'added' | 'removed' | 'changed';
  before: unknown; after: unknown; is_text?: boolean;
  added_items?: string[]; removed_items?: string[];
}
interface DiffResult {
  from_version: number; to_version: number; fields: DiffField[];
  summary: { changed_fields: number; text_fields: number; identical: boolean };
}
interface ApprovalItem {
  id: string; version_id: string; asset_type: string; asset_id: string;
  version: number; status: string; requested_by: string | null;
  requested_at: string; type_label: string; title: string;
}

const STATUS_VARIANT: Record<string, 'success' | 'warning' | 'info' | 'muted' | 'danger'> = {
  published: 'success', pending: 'warning', draft: 'info',
  superseded: 'muted', rolled_back: 'warning', rejected: 'danger',
};
const CHANGE_LABEL: Record<string, string> = { added: '新增', removed: '删除', changed: '变更' };

async function vcFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[versioning] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[versioning] error detail suppressed:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

function fmtValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value.length > 120 ? `${value.slice(0, 120)}…` : value;
  const text = JSON.stringify(value);
  return text.length > 120 ? `${text.slice(0, 120)}…` : text;
}

/** 文本字段行级 diff（jsdiff diffLines 渲染，增绿删红）。 */
function TextDiffView({ before, after }: { before: string; after: string }) {
  const parts = useMemo(() => diffLines(before, after), [before, after]);
  return (
    <div className="overflow-x-auto rounded-md border bg-muted/30 font-mono text-xs leading-5">
      {parts.map((part, i) => {
        const lines = part.value.split('\n');
        if (lines[lines.length - 1] === '') lines.pop();
        const cls = part.added
          ? 'bg-emerald-50 text-emerald-800'
          : part.removed
            ? 'bg-red-50 text-red-800'
            : 'text-muted-foreground';
        const sign = part.added ? '+' : part.removed ? '-' : ' ';
        return lines.map((line, j) => (
          <div key={`${i}-${j}`} className={`whitespace-pre-wrap px-2 ${cls}`}>
            {sign} {line}
          </div>
        ));
      })}
    </div>
  );
}

function GateView({ gate }: { gate: GateResult }) {
  return (
    <div className="space-y-2">
      {gate.checks.map((check) => (
        <div key={check.name} className="flex items-start gap-2 text-sm">
          {check.passed
            ? <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
            : <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />}
          <div>
            <span className="font-medium">{check.name}</span>
            <span className="text-muted-foreground">：{check.detail}</span>
          </div>
        </div>
      ))}
      {!gate.passed && gate.blocked_reasons.length > 0 && (
        <Alert variant="destructive">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>评测门禁未通过，已拦截发布</AlertTitle>
          <AlertDescription>{gate.blocked_reasons.join('；')}</AlertDescription>
        </Alert>
      )}
    </div>
  );
}

export default function VersionCenter() {
  const [types, setTypes] = useState<AssetTypeMeta[]>([]);
  const [assets, setAssets] = useState<AssetItem[]>([]);
  const [typeFilter, setTypeFilter] = useState('all');
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<'assets' | 'approvals'>('assets');
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [detail, setDetail] = useState<AssetDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [diffFrom, setDiffFrom] = useState<number | null>(null);
  const [diffTo, setDiffTo] = useState<number | null>(null);
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [draftJson, setDraftJson] = useState('');
  const [draftNote, setDraftNote] = useState('');
  const [busy, setBusy] = useState('');
  const [gateResult, setGateResult] = useState<GateResult | null>(null);
  const [runId, setRunId] = useState('');
  const [runVersions, setRunVersions] = useState<Record<string, unknown> | null>(null);

  const loadAssets = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const params = new URLSearchParams();
      if (typeFilter !== 'all') params.set('type', typeFilter);
      if (query.trim()) params.set('q', query.trim());
      const data = await vcFetch<{ items: AssetItem[]; types: AssetTypeMeta[] }>(
        `/api/versioning/assets?${params.toString()}`);
      setAssets(data.items);
      setTypes(data.types);
    } catch (err) {
      setError(friendlyError(err, '版本中心数据加载失败，请稍后重试'));
    } finally {
      setLoading(false);
    }
  }, [typeFilter, query]);

  const loadApprovals = useCallback(async () => {
    try {
      const data = await vcFetch<{ items: ApprovalItem[] }>('/api/versioning/approvals?status=pending');
      setApprovals(data.items);
    } catch (err) {
      console.warn('[versioning] approvals load failed:', err);
    }
  }, []);

  useEffect(() => { void loadAssets(); }, [loadAssets]);
  useEffect(() => { void loadApprovals(); }, [loadApprovals]);

  const openDetail = useCallback(async (assetType: string, assetId: string) => {
    setDetailLoading(true);
    setDiff(null);
    setGateResult(null);
    try {
      const data = await vcFetch<AssetDetail>(
        `/api/versioning/assets/${assetType}/${encodeURIComponent(assetId)}`);
      setDetail(data);
      setDraftJson(JSON.stringify(data.current?.content ?? data.source_content ?? {}, null, 2));
      setDraftNote('');
      const versions = data.versions.map((v) => v.version);
      setDiffFrom(versions.length > 1 ? versions[1] : versions[0] ?? null);
      setDiffTo(versions[0] ?? null);
    } catch (err) {
      toast.error(friendlyError(err, '资产详情加载失败'));
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const refreshDetail = useCallback(async () => {
    if (!detail) return;
    await openDetail(detail.asset_type, detail.asset_id);
    await loadAssets();
    await loadApprovals();
  }, [detail, openDetail, loadAssets, loadApprovals]);

  const runDiff = useCallback(async () => {
    if (!detail || diffFrom === null || diffTo === null) return;
    setBusy('diff');
    try {
      const params = new URLSearchParams({
        asset_type: detail.asset_type, asset_id: detail.asset_id,
        from_version: String(diffFrom), to_version: String(diffTo),
      });
      setDiff(await vcFetch<DiffResult>(`/api/versioning/diff?${params.toString()}`));
    } catch (err) {
      toast.error(friendlyError(err, '版本对比失败'));
    } finally {
      setBusy('');
    }
  }, [detail, diffFrom, diffTo]);

  useEffect(() => {
    if (detail && diffFrom !== null && diffTo !== null && diffFrom !== diffTo) {
      void runDiff();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail?.asset_id, diffFrom, diffTo]);

  const createDraft = async () => {
    if (!detail) return;
    let content: Record<string, unknown>;
    try {
      content = JSON.parse(draftJson) as Record<string, unknown>;
    } catch {
      toast.error('版本内容不是合法 JSON，请检查后重试');
      return;
    }
    setBusy('create');
    try {
      const data = await vcFetch<{ version: AssetVersion }>(
        `/api/versioning/assets/${detail.asset_type}/${encodeURIComponent(detail.asset_id)}/versions`,
        { method: 'POST', body: JSON.stringify({ content, note: draftNote }) });
      if (data.version.warnings?.length) {
        toast.warning(`草稿 v${data.version.version} 已创建，校验提示：${data.version.warnings.join('；')}`);
      } else {
        toast.success(`草稿 v${data.version.version} 已创建`);
      }
      await refreshDetail();
    } catch (err) {
      toast.error(friendlyError(err, '创建草稿失败'));
    } finally {
      setBusy('');
    }
  };

  const submitVersion = async (version: AssetVersion) => {
    setBusy(`submit-${version.id}`);
    try {
      const data = await vcFetch<{ blocked: boolean; message: string; gate: GateResult }>(
        `/api/versioning/versions/${version.id}/submit`, { method: 'POST' });
      setGateResult(data.gate);
      if (data.blocked) toast.error(data.message);
      else toast.success(data.message);
      await refreshDetail();
    } catch (err) {
      toast.error(friendlyError(err, '提交发布失败'));
    } finally {
      setBusy('');
    }
  };

  const rollback = async (version: AssetVersion) => {
    if (!detail) return;
    setBusy(`rollback-${version.id}`);
    try {
      const data = await vcFetch<{ message: string }>(
        `/api/versioning/assets/${detail.asset_type}/${encodeURIComponent(detail.asset_id)}/rollback`,
        { method: 'POST', body: JSON.stringify({ target_version: version.version }) });
      toast.success(data.message);
      await refreshDetail();
    } catch (err) {
      toast.error(friendlyError(err, '回滚失败'));
    } finally {
      setBusy('');
    }
  };

  const decide = async (approval: ApprovalItem, decision: 'approve' | 'reject') => {
    setBusy(`decide-${approval.id}`);
    try {
      const data = await vcFetch<{ message: string }>(
        `/api/versioning/approvals/${approval.id}/decide`,
        { method: 'POST', body: JSON.stringify({ decision }) });
      toast.success(data.message);
      await loadApprovals();
      await loadAssets();
      if (detail) await refreshDetail();
    } catch (err) {
      toast.error(friendlyError(err, '审批处理失败'));
    } finally {
      setBusy('');
    }
  };

  const lookupRun = async () => {
    if (!runId.trim()) return;
    setBusy('run');
    try {
      const data = await vcFetch<{ found: boolean; versions: Record<string, unknown>; note?: string }>(
        `/api/versioning/runs/${encodeURIComponent(runId.trim())}/versions`);
      setRunVersions(data.versions);
      if (!data.found) toast.warning(data.note ?? '该运行未记录版本');
    } catch (err) {
      toast.error(friendlyError(err, '运行版本查询失败'));
    } finally {
      setBusy('');
    }
  };

  const metrics = useMemo(() => ({
    total: assets.length,
    pending: assets.reduce((n, a) => n + a.pending_count, 0),
    drafts: assets.reduce((n, a) => n + a.draft_count, 0),
    drift: assets.filter((a) => a.drift).length,
  }), [assets]);

  return (
    <PageShell
      title="版本中心"
      description="统一版本注册表：Prompt、Skill、Agent 配置、知识库、评测集、客服政策、成本参数等资产的版本快照、发布审批与回滚"
      breadcrumb={['管理后台', 'AI 管理', '版本中心']}
      workflow="建草稿 → 评测门禁 → 发布审批 → 写回生效 → 可回滚；Agent 运行钉住所用版本"
      extra={(
        <Button variant="outline" size="sm" onClick={() => { void loadAssets(); void loadApprovals(); }}>
          <RefreshCw className="mr-1 h-4 w-4" /> 刷新
        </Button>
      )}
    >
      <div className="grid gap-4 md:grid-cols-4">
        <MetricCard title="版本化资产" value={loading ? '—' : metrics.total} hint={loading ? '正在加载版本资产…' : undefined} />
        <MetricCard title="待审批发布" value={loading ? '—' : metrics.pending} />
        <MetricCard title="草稿版本" value={loading ? '—' : metrics.drafts} />
        <MetricCard title="源内容漂移" value={loading ? '—' : metrics.drift} />
      </div>

      <div className="mt-4 flex gap-2">
        <Button variant={tab === 'assets' ? 'default' : 'outline'} size="sm"
          onClick={() => setTab('assets')}>资产总览</Button>
        <Button variant={tab === 'approvals' ? 'default' : 'outline'} size="sm"
          onClick={() => setTab('approvals')}>
          发布审批{approvals.length > 0 && <Badge variant="warning" className="ml-2">{approvals.length}</Badge>}
        </Button>
      </div>

      {tab === 'approvals' && (
        <SectionCard title="发布审批队列" description="门禁通过的版本在此审批；批准后才写回源存储生效，全部动作进审计"
          className="mt-4">
          {approvals.length === 0 ? (
            <EmptyState title="暂无待审批版本" description="提交发布并通过评测门禁的版本会出现在这里" />
          ) : (
            <div className="space-y-3">
              {approvals.map((approval) => (
                <div key={approval.id} className="flex flex-wrap items-center justify-between gap-3 rounded-md border p-3">
                  <div>
                    <div className="font-medium">{approval.title}</div>
                    <div className="text-xs text-muted-foreground">
                      {approval.type_label} · 提交人 {approval.requested_by ?? '—'} · {fmtTime(approval.requested_at)}
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <Button size="sm" variant="outline"
                      onClick={() => { setTab('assets'); void openDetail(approval.asset_type, approval.asset_id); }}>
                      查看版本
                    </Button>
                    <Button size="sm" disabled={busy === `decide-${approval.id}`}
                      onClick={() => void decide(approval, 'approve')}>批准发布</Button>
                    <Button size="sm" variant="outline" disabled={busy === `decide-${approval.id}`}
                      onClick={() => void decide(approval, 'reject')}>驳回</Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      )}

      {tab === 'assets' && !detail && (
        <>
          <SectionCard title="资产总览" description="每项资产的当前发布版本与源内容漂移状态；漂移表示源存储被绕过版本中心直接修改"
            className="mt-4">
            <div className="mb-3 flex flex-wrap gap-2">
              <Select value={typeFilter} onValueChange={setTypeFilter}>
                <SelectTrigger className="w-44"><SelectValue placeholder="全部类型" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部类型</SelectItem>
                  {types.map((t) => (
                    <SelectItem key={t.type} value={t.type}>{t.label}{t.reserved ? '（预留）' : ''}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <div className="relative">
                <Search className="absolute left-2 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input className="w-56 pl-8" placeholder="搜索资产名称或 ID"
                  value={query} onChange={(e) => setQuery(e.target.value)} />
              </div>
            </div>
            {loading ? <LoadingState label="正在加载版本资产…" />
              : error ? <ErrorState text={error} onRetry={() => void loadAssets()} />
              : assets.length === 0 ? <EmptyState title="暂无资产" description="当前筛选下没有版本化资产" />
              : (
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b text-left text-muted-foreground">
                        <th className="py-2 pr-3 font-medium">资产</th>
                        <th className="py-2 pr-3 font-medium">类型</th>
                        <th className="py-2 pr-3 font-medium">当前版本</th>
                        <th className="py-2 pr-3 font-medium">版本数</th>
                        <th className="py-2 pr-3 font-medium">状态</th>
                        <th className="py-2 pr-3 font-medium">内容哈希</th>
                        <th className="py-2 font-medium">操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {assets.map((asset) => (
                        <tr key={`${asset.asset_type}:${asset.asset_id}`} className="border-b last:border-0">
                          <td className="py-2 pr-3">
                            <div className="font-medium">{asset.name}</div>
                            <div className="text-xs text-muted-foreground">{asset.asset_id}</div>
                          </td>
                          <td className="py-2 pr-3">{asset.type_label}</td>
                          <td className="py-2 pr-3">{asset.current_version ? `v${asset.current_version}` : '—'}</td>
                          <td className="py-2 pr-3">{asset.version_count}</td>
                          <td className="py-2 pr-3">
                            <div className="flex flex-wrap gap-1">
                              {asset.pending_count > 0 && <Badge variant="warning">待审批 {asset.pending_count}</Badge>}
                              {asset.draft_count > 0 && <Badge variant="info">草稿 {asset.draft_count}</Badge>}
                              {asset.drift && <Badge variant="danger">源已漂移</Badge>}
                              {asset.reserved && <Badge variant="muted">预留类型</Badge>}
                              {!asset.pending_count && !asset.draft_count && !asset.drift && !asset.reserved
                                && <Badge variant="success">已同步</Badge>}
                            </div>
                          </td>
                          <td className="py-2 pr-3 font-mono text-xs">{asset.content_hash ?? '—'}</td>
                          <td className="py-2">
                            <Button size="sm" variant="outline"
                              onClick={() => void openDetail(asset.asset_type, asset.asset_id)}>
                              <History className="mr-1 h-4 w-4" /> 时间线
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
          </SectionCard>

          <SectionCard title="运行版本定位" description="输入运行 ID 查询该次 Agent 运行钉住的资产版本（轨迹回放定位当时版本）"
            className="mt-4">
            <div className="flex gap-2">
              <Input className="w-72" placeholder="run-…" value={runId}
                onChange={(e) => setRunId(e.target.value)} />
              <Button disabled={busy === 'run'} onClick={() => void lookupRun()}>查询</Button>
            </div>
            {runVersions && (
              <pre className="mt-3 max-h-64 overflow-auto rounded-md bg-muted/40 p-3 font-mono text-xs">
                {JSON.stringify(runVersions, null, 2)}
              </pre>
            )}
          </SectionCard>
        </>
      )}

      {tab === 'assets' && detail && (
        <div className="mt-4 space-y-4">
          <Button variant="outline" size="sm" onClick={() => setDetail(null)}>
            <ArrowLeft className="mr-1 h-4 w-4" /> 返回资产总览
          </Button>
          {detailLoading ? <LoadingState label="正在加载资产详情…" /> : (
            <>
              <SectionCard
                title={`${detail.name}（${detail.type_label}）`}
                description={`资产 ID ${detail.asset_id} · 当前版本 ${detail.current ? `v${detail.current.version}` : '—'} · 门禁子集 ${detail.gate_suites.join('/')}`}
              >
                {detail.drift && (
                  <Alert variant="destructive" className="mb-3">
                    <ShieldAlert className="h-4 w-4" />
                    <AlertTitle>源内容已漂移</AlertTitle>
                    <AlertDescription>
                      源存储内容与当前发布版本不一致（可能被绕过版本中心直接修改）。可新建版本登记源内容，或回滚恢复发布版。
                    </AlertDescription>
                  </Alert>
                )}
                {gateResult && (
                  <div className="mb-3 rounded-md border p-3">
                    <div className="mb-2 font-medium">最近一次门禁结果</div>
                    <GateView gate={gateResult} />
                  </div>
                )}
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b text-left text-muted-foreground">
                        <th className="py-2 pr-3 font-medium">版本</th>
                        <th className="py-2 pr-3 font-medium">状态</th>
                        <th className="py-2 pr-3 font-medium">说明</th>
                        <th className="py-2 pr-3 font-medium">作者 / 时间</th>
                        <th className="py-2 pr-3 font-medium">对比</th>
                        <th className="py-2 font-medium">操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.versions.map((version) => (
                        <tr key={version.id} className="border-b last:border-0">
                          <td className="py-2 pr-3 font-medium">
                            v{version.version}
                            {version.is_current && <Badge variant="success" className="ml-2">当前</Badge>}
                            {version.rollback_of && (
                              <span className="ml-2 text-xs text-muted-foreground">回滚自 v{version.rollback_of}</span>
                            )}
                          </td>
                          <td className="py-2 pr-3">
                            <Badge variant={STATUS_VARIANT[version.status] ?? 'muted'}>{version.status_label}</Badge>
                          </td>
                          <td className="py-2 pr-3">{version.note ?? '—'}</td>
                          <td className="py-2 pr-3 text-xs text-muted-foreground">
                            {version.author ?? '—'} · {fmtTime(version.created_at)}
                          </td>
                          <td className="py-2 pr-3">
                            <div className="flex gap-1">
                              <Button size="sm" variant={diffFrom === version.version ? 'default' : 'outline'}
                                onClick={() => setDiffFrom(version.version)}>旧</Button>
                              <Button size="sm" variant={diffTo === version.version ? 'default' : 'outline'}
                                onClick={() => setDiffTo(version.version)}>新</Button>
                            </div>
                          </td>
                          <td className="py-2">
                            <div className="flex gap-1">
                              {version.status === 'draft' && (
                                <Button size="sm" disabled={busy === `submit-${version.id}`}
                                  onClick={() => void submitVersion(version)}>提交发布</Button>
                              )}
                              {['published', 'superseded', 'rolled_back'].includes(version.status)
                                && !version.is_current && (
                                  <Button size="sm" variant="outline" disabled={busy === `rollback-${version.id}`}
                                    onClick={() => void rollback(version)}>
                                    <RotateCcw className="mr-1 h-4 w-4" /> 回滚
                                  </Button>
                                )}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </SectionCard>

              <SectionCard
                title={diff ? `版本对比 v${diff.from_version} → v${diff.to_version}` : '版本对比'}
                description="字段级差异逐项列示，文本字段带行级高亮（jsdiff 渲染）"
                extra={(
                  <Button size="sm" variant="outline" disabled={busy === 'diff'} onClick={() => void runDiff()}>
                    <GitCompareArrows className="mr-1 h-4 w-4" /> 重新对比
                  </Button>
                )}
              >
                {!diff ? (
                  <EmptyState title="选择两个版本对比" description="在时间线中点选「旧」「新」版本后自动对比" />
                ) : diff.summary.identical ? (
                  <EmptyState title="两版本内容一致" description="字段级对比无差异" />
                ) : (
                  <div className="space-y-4">
                    <div className="text-sm text-muted-foreground">
                      共 {diff.summary.changed_fields} 个字段变化，其中文本字段 {diff.summary.text_fields} 个
                    </div>
                    {diff.fields.map((field) => (
                      <div key={field.path} className="rounded-md border p-3">
                        <div className="mb-2 flex items-center gap-2">
                          <span className="font-mono text-sm font-medium">{field.path}</span>
                          <Badge variant={field.change === 'added' ? 'success' : field.change === 'removed' ? 'danger' : 'warning'}>
                            {CHANGE_LABEL[field.change]}
                          </Badge>
                        </div>
                        {field.is_text ? (
                          <TextDiffView before={String(field.before ?? '')} after={String(field.after ?? '')} />
                        ) : (
                          <div className="grid gap-2 text-sm md:grid-cols-2">
                            <div className="rounded bg-red-50 p-2">
                              <div className="text-xs text-red-700">旧值</div>
                              <div className="break-all">{fmtValue(field.before)}</div>
                            </div>
                            <div className="rounded bg-emerald-50 p-2">
                              <div className="text-xs text-emerald-700">新值</div>
                              <div className="break-all">{fmtValue(field.after)}</div>
                            </div>
                            {(field.added_items?.length || field.removed_items?.length) ? (
                              <div className="text-xs text-muted-foreground md:col-span-2">
                                {field.added_items?.length ? `新增项：${field.added_items.join('、')} ` : ''}
                                {field.removed_items?.length ? `删除项：${field.removed_items.join('、')}` : ''}
                              </div>
                            ) : null}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </SectionCard>

              <SectionCard title="新建草稿版本" description="编辑版本内容（JSON）后建草稿；提交发布将先跑评测门禁，审批通过才写回源存储">
                <FormField label="版本内容（JSON）">
                  <Textarea className="min-h-48 font-mono text-xs" value={draftJson}
                    onChange={(e) => setDraftJson(e.target.value)} />
                </FormField>
                <FormField label="版本说明">
                  <Input value={draftNote} onChange={(e) => setDraftNote(e.target.value)}
                    placeholder="本次改动说明" />
                </FormField>
                <Button disabled={busy === 'create'} onClick={() => void createDraft()}>建草稿版本</Button>
              </SectionCard>
            </>
          )}
        </div>
      )}
    </PageShell>
  );
}
