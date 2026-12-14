import { useCallback, useEffect, useMemo, useState } from 'react';
import { CheckCircle2, ClipboardList, Link2, MessageSquarePlus, RefreshCw, Save, Send, ShieldAlert, TriangleAlert } from 'lucide-react';
import { API_BASE, friendlyError } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, SectionCard, fmtTime, toast } from './shared';
import type { ColumnDef } from '@tanstack/react-table';

// 项目平台连接器（deep2-pm / O 线）：逐平台配置（token 脱敏）、连接测试、
// 默认项目选择、行动队列一键建任务、同步链接与同步记录（重试/中文原因）。
// 协调者合并：在 AdminApp 导航增加「项目平台」入口渲染 <PmConnectorsAdmin />。

interface PmField {
  key: string;
  label: string;
  secret: boolean;
  required: boolean;
  placeholder: string;
  hint: string;
  value: string;
  masked: string;
  configured: boolean;
}

interface PmConfig {
  platform: string;
  label: string;
  status: string;
  missing: string[];
  fields: PmField[];
  default_project_id: string;
  default_project_name: string;
  sync_enabled: boolean;
  webhook_enabled: boolean;
  poll_enabled: boolean;
  conflict_policy: string;
  sync_mode: string;
}

interface PmProject {
  id: string;
  name: string;
  url?: string;
}

interface PmActionItem {
  id: string;
  kind: string;
  kind_label: string;
  title: string;
  detail: string;
  agent: string;
  created_at: string;
  expired: boolean;
}

interface PmLink {
  id: string;
  platform: string;
  action_id: string;
  action_kind: string;
  action_kind_label: string;
  title: string;
  external_id: string;
  external_url: string;
  project_id: string;
  station_status: string;
  station_status_label: string;
  external_status: string;
  created_at: string;
  last_synced_at: string;
}

interface PmLog {
  id: number;
  platform: string;
  action: string;
  link_id: string;
  ok: boolean;
  detail: string;
  error: { category?: string; message?: string; recovery?: string } | null;
  attempts: number;
  target: string;
  created_at: string;
}

const SYNC_MODE_LABELS: Record<string, string> = {
  webhook: 'Webhook 回调',
  polling: '轮询回同步',
  both: 'Webhook + 轮询',
};

const ACTION_LABELS: Record<string, string> = {
  connect_test: '连接测试',
  list_projects: '项目列表',
  create_task: '创建任务',
  sync_status: '状态回同步',
  comment: '评论回写',
  webhook: 'Webhook 回调',
  config_save: '保存配置',
};

async function pmFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  const data = (await response.json().catch(() => ({}))) as T & {
    error?: { message?: string };
  };
  if (!response.ok) {
    throw new Error(data?.error?.message || '操作失败，请稍后重试');
  }
  return data;
}

function statusBadge(status: string) {
  if (status === 'needs_config') return <Badge variant="warning">待配置</Badge>;
  if (status === 'connected') return <Badge variant="success">已连接</Badge>;
  if (status === 'error') return <Badge variant="danger">连接异常</Badge>;
  return <Badge variant="info">已配置</Badge>;
}

export function PmConnectorsAdmin() {
  const initialTab = useMemo(() => {
    try {
      return new URLSearchParams(window.location.search).get('pm_tab') === 'sync' ? 'sync' : 'config';
    } catch {
      return 'config';
    }
  }, []);
  const [tab, setTab] = useState<'config' | 'sync'>(initialTab as 'config' | 'sync');
  const [configs, setConfigs] = useState<PmConfig[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<string>('notion');
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [defaultProject, setDefaultProject] = useState('');
  const [defaultProjectName, setDefaultProjectName] = useState('');
  const [syncEnabled, setSyncEnabled] = useState(true);
  const [webhookEnabled, setWebhookEnabled] = useState(true);
  const [pollEnabled, setPollEnabled] = useState(true);
  const [conflictPolicy, setConflictPolicy] = useState('external_wins');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; detail: string; recovery?: string } | null>(null);
  const [projects, setProjects] = useState<PmProject[]>([]);
  const [loadingProjects, setLoadingProjects] = useState(false);
  const [actions, setActions] = useState<PmActionItem[]>([]);
  const [customTitle, setCustomTitle] = useState('');
  const [customKind, setCustomKind] = useState('selection_todo');
  const [customDetail, setCustomDetail] = useState('');
  const [links, setLinks] = useState<PmLink[]>([]);
  const [logs, setLogs] = useState<PmLog[]>([]);
  const [commentText, setCommentText] = useState<Record<string, string>>({});
  const [busyLink, setBusyLink] = useState('');

  const current = configs.find((c) => c.platform === selected);

  const loadConfigs = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await pmFetch<{ items: PmConfig[] }>('/api/pm/configs');
      setConfigs(data.items);
    } catch (err) {
      setError(friendlyError(err, '项目平台配置加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadSync = useCallback(async () => {
    try {
      const [linksData, logsData, queueData] = await Promise.all([
        pmFetch<{ items: PmLink[] }>('/api/pm/links'),
        pmFetch<{ items: PmLog[] }>('/api/pm/sync-logs?limit=100'),
        pmFetch<{ items: PmActionItem[] }>('/api/pm/action-queue'),
      ]);
      setLinks(linksData.items);
      setLogs(logsData.items);
      setActions(queueData.items);
    } catch (err) {
      toast.error(friendlyError(err, '同步记录加载失败'));
    }
  }, []);

  useEffect(() => {
    void loadConfigs();
    void loadSync();
  }, [loadConfigs, loadSync]);

  useEffect(() => {
    if (!current) return;
    const values: Record<string, string> = {};
    current.fields.forEach((f) => {
      values[f.key] = f.secret ? '' : f.value || '';
    });
    setFormValues(values);
    setDefaultProject(current.default_project_id || '');
    setDefaultProjectName(current.default_project_name || '');
    setSyncEnabled(current.sync_enabled);
    setWebhookEnabled(current.webhook_enabled);
    setPollEnabled(current.poll_enabled);
    setConflictPolicy(current.conflict_policy || 'external_wins');
    setTestResult(null);
    setProjects([]);
  }, [selected, configs]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = async () => {
    if (!current) return;
    setSaving(true);
    try {
      const saved = await pmFetch<PmConfig>(`/api/pm/configs/${selected}`, {
        method: 'PUT',
        body: JSON.stringify({
          values: formValues,
          default_project_id: defaultProject,
          default_project_name: defaultProjectName,
          sync_enabled: syncEnabled,
          webhook_enabled: webhookEnabled,
          poll_enabled: pollEnabled,
          conflict_policy: conflictPolicy,
        }),
      });
      setConfigs((prev) => prev.map((c) => (c.platform === selected ? saved : c)));
      toast.success(`${current.label} 配置已保存，密钥仅脱敏展示`);
      await loadSync();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const runTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const result = await pmFetch<{ ok: boolean; detail: string; error?: { recovery?: string } }>(
        `/api/pm/configs/${selected}/test`,
        { method: 'POST' },
      );
      setTestResult({ ok: result.ok, detail: result.detail, recovery: result.error?.recovery });
      if (result.ok) toast.success('连接测试通过');
      else toast.warning('连接测试未通过，原因见下方');
      await loadSync();
    } catch (err) {
      setTestResult({ ok: false, detail: friendlyError(err, '连接测试失败') });
    } finally {
      setTesting(false);
    }
  };

  const loadProjects = async () => {
    setLoadingProjects(true);
    try {
      const result = await pmFetch<{ ok: boolean; detail: string; data?: { items?: PmProject[] } }>(
        `/api/pm/${selected}/projects`,
      );
      if (result.ok) {
        setProjects(result.data?.items || []);
        toast.success(`已拉取 ${(result.data?.items || []).length} 个项目/看板`);
      } else {
        toast.warning(result.detail || '项目列表拉取失败');
      }
      await loadSync();
    } catch (err) {
      toast.error(friendlyError(err, '项目列表拉取失败'));
    } finally {
      setLoadingProjects(false);
    }
  };

  const createFromAction = async (action: { id: string; kind: string; title: string; detail: string; agent?: string }) => {
    try {
      const result = await pmFetch<{ ok: boolean; created?: boolean; detail: string }>(
        '/api/pm/tasks/create-from-action',
        {
          method: 'POST',
          body: JSON.stringify({ platform: selected, project_id: defaultProject, action }),
        },
      );
      if (result.ok) {
        toast.success(result.created ? `已在 ${current?.label} 创建外部任务` : '该行动项已创建过外部任务，未重复创建');
        setTab('sync');
      } else {
        toast.warning(result.detail || '创建外部任务失败');
      }
      await loadSync();
    } catch (err) {
      toast.error(friendlyError(err, '创建外部任务失败'));
    }
  };

  const createCustom = async () => {
    if (!customTitle.trim()) {
      toast.warning('请填写行动项标题');
      return;
    }
    await createFromAction({
      id: `custom-${Date.now()}`,
      kind: customKind,
      title: customTitle.trim(),
      detail: customDetail.trim(),
      agent: 'CommercePilot',
    });
    setCustomTitle('');
    setCustomDetail('');
  };

  const syncOne = async (link: PmLink) => {
    setBusyLink(link.id);
    try {
      const result = await pmFetch<{ ok: boolean; detail: string }>(`/api/pm/links/${link.id}/sync`, { method: 'POST' });
      if (result.ok) toast.success(`回同步完成：${result.detail}`);
      else toast.warning(result.detail || '回同步失败');
      await loadSync();
    } catch (err) {
      toast.error(friendlyError(err, '回同步失败'));
    } finally {
      setBusyLink('');
    }
  };

  const postComment = async (link: PmLink) => {
    const text = (commentText[link.id] || '').trim();
    if (!text) {
      toast.warning('请填写要贴回的 Agent 摘要');
      return;
    }
    setBusyLink(link.id);
    try {
      const result = await pmFetch<{ ok: boolean; detail: string }>(`/api/pm/links/${link.id}/comment`, {
        method: 'POST',
        body: JSON.stringify({ text }),
      });
      if (result.ok) toast.success(result.detail || '评论已贴回外部任务');
      else toast.warning(result.detail || '评论回写失败');
      setCommentText((prev) => ({ ...prev, [link.id]: '' }));
      await loadSync();
    } catch (err) {
      toast.error(friendlyError(err, '评论回写失败'));
    } finally {
      setBusyLink('');
    }
  };

  const pollAll = async () => {
    try {
      const result = await pmFetch<{ ok: boolean; synced: number; total: number; detail?: string }>(
        `/api/pm/${selected}/poll`,
        { method: 'POST' },
      );
      toast.success(`轮询回同步完成：${result.synced}/${result.total} 条成功`);
      await loadSync();
    } catch (err) {
      toast.error(friendlyError(err, '轮询回同步失败'));
    }
  };

  const configuredCount = configs.filter((c) => c.status !== 'needs_config').length;
  const failedLogs = logs.filter((l) => !l.ok);

  const configColumns: ColumnDef<PmConfig, unknown>[] = [
    {
      id: 'platform',
      header: '平台',
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.label}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{SYNC_MODE_LABELS[row.original.sync_mode] || row.original.sync_mode}</span>
        </span>
      ),
    },
    { id: 'status', header: '状态', size: 110, cell: ({ row }) => statusBadge(row.original.status) },
    {
      id: 'missing',
      header: '待补配置',
      cell: ({ row }) => (row.original.missing.length ? row.original.missing.join('、') : '—'),
    },
    {
      id: 'default',
      header: '默认项目/看板',
      cell: ({ row }) => row.original.default_project_name || row.original.default_project_id || '未选择',
    },
    {
      id: 'action',
      header: '操作',
      size: 110,
      enableSorting: false,
      cell: ({ row }) => (
        <Button size="sm" variant={selected === row.original.platform ? 'default' : 'outline'} onClick={() => setSelected(row.original.platform)}>
          配置
        </Button>
      ),
    },
  ];

  const linkColumns: ColumnDef<PmLink, unknown>[] = [
    {
      id: 'title',
      header: '行动项 → 外部任务',
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.title}</span>
          <span className="mt-1 block text-xs text-muted-foreground">
            {row.original.action_kind_label} · 外部 ID {row.original.external_id || '—'}
            {row.original.external_url ? (
              <>
                {' · '}
                <a className="text-primary underline" href={row.original.external_url} target="_blank" rel="noreferrer">
                  打开外部任务
                </a>
              </>
            ) : null}
          </span>
        </span>
      ),
    },
    { id: 'platform', header: '平台', size: 110, cell: ({ row }) => configs.find((c) => c.platform === row.original.platform)?.label || row.original.platform },
    {
      id: 'status',
      header: '站内 / 外部状态',
      size: 170,
      cell: ({ row }) => (
        <span className="flex flex-wrap gap-1">
          <Badge variant={row.original.station_status === 'done' ? 'success' : row.original.station_status === 'doing' ? 'info' : 'muted'}>
            站内：{row.original.station_status_label}
          </Badge>
          <Badge variant="muted">外部：{row.original.external_status || '—'}</Badge>
        </span>
      ),
    },
    { accessorKey: 'last_synced_at', header: '最近同步', size: 150, cell: ({ row }) => fmtTime(row.original.last_synced_at) },
    {
      id: 'actions',
      header: '操作',
      size: 260,
      enableSorting: false,
      cell: ({ row }) => (
        <span className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" disabled={busyLink === row.original.id} onClick={() => void syncOne(row.original)}>
            <RefreshCw /> 回同步
          </Button>
          <Input
            className="h-8 w-[180px]"
            placeholder="Agent 摘要贴回评论"
            value={commentText[row.original.id] || ''}
            onChange={(event) => setCommentText((prev) => ({ ...prev, [row.original.id]: event.target.value }))}
          />
          <Button size="sm" variant="outline" disabled={busyLink === row.original.id} onClick={() => void postComment(row.original)}>
            <MessageSquarePlus /> 贴回
          </Button>
        </span>
      ),
    },
  ];

  const logColumns: ColumnDef<PmLog, unknown>[] = [
    { accessorKey: 'created_at', header: '时间', size: 150, cell: ({ row }) => fmtTime(row.original.created_at) },
    { id: 'platform', header: '平台', size: 110, cell: ({ row }) => configs.find((c) => c.platform === row.original.platform)?.label || row.original.platform },
    { id: 'action', header: '动作', size: 120, cell: ({ row }) => ACTION_LABELS[row.original.action] || row.original.action },
    {
      id: 'result',
      header: '结果',
      cell: ({ row }) => (
        <span>
          {row.original.ok ? <Badge variant="success">成功</Badge> : <Badge variant="danger">失败</Badge>}
          <span className="mt-1 block text-xs text-muted-foreground">
            {row.original.detail}
            {row.original.error?.category ? `（${row.original.error.category}）` : ''}
            {row.original.error?.recovery ? ` · 恢复：${row.original.error.recovery}` : ''}
          </span>
        </span>
      ),
    },
    { accessorKey: 'attempts', header: '尝试次数', size: 90 },
    { id: 'target', header: '目标', size: 90, cell: ({ row }) => (row.original.target === 'mock' ? '本地验证' : '真实平台') },
  ];

  return (
    <PageShell
      title="项目平台"
      description="把站内行动队列（选品待办、客服跟进、复盘行动项）一键落到团队的项目平台，外部状态回同步、Agent 摘要贴回任务评论。未配置平台明示待配置，不假装已接入。"
      breadcrumb={['CommercePilot', '管理后台', '项目平台']}
      workflow="逐平台填凭证并连接测试（1 步）→ 选择默认项目/看板（1 步）→ 行动队列一键建任务 → 回同步与评论贴回"
      extra={
        <span className="flex gap-2">
          <Button variant={tab === 'config' ? 'default' : 'outline'} onClick={() => setTab('config')}>
            <Link2 /> 平台配置
          </Button>
          <Button variant={tab === 'sync' ? 'default' : 'outline'} onClick={() => setTab('sync')}>
            <ClipboardList /> 同步记录
          </Button>
          <Button variant="outline" disabled={loading} onClick={() => { void loadConfigs(); void loadSync(); }}>
            <RefreshCw /> 刷新
          </Button>
        </span>
      }
    >
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="已配置平台" value={`${configuredCount}/${configs.length || 14}`} hint="未配置平台在列表中明示待补项" tone={configuredCount ? 'success' : 'warning'} />
        <MetricCard title="同步链接" value={String(links.length)} hint="行动项与外部任务的对应关系" tone="primary" />
        <MetricCard title="同步失败记录" value={String(failedLogs.length)} hint={failedLogs.length ? '失败原因与恢复动作见同步记录' : '暂无失败记录'} tone={failedLogs.length ? 'danger' : 'success'} />
        <MetricCard title="行动队列" value={String(actions.length)} hint="待批准集合可一键建外部任务" tone="primary" />
      </div>

      {tab === 'config' ? (
        <>
          <SectionCard title="平台清单" description="14 个项目平台统一接入；点「配置」在下方逐平台填写凭证" className="mt-4">
            {loading ? (
              <LoadingState label="正在加载项目平台配置…" variant="table" />
            ) : error ? (
              <ErrorState text={error} onRetry={() => void loadConfigs()} />
            ) : (
              <DataTable columns={configColumns} data={configs} getRowId={(row) => row.platform} searchPlaceholder="搜索平台…" pageSize={14} totalLabel="个平台" />
            )}
          </SectionCard>

          {current && (
            <div className="mt-4 grid gap-4 xl:grid-cols-3">
              <SectionCard title={`${current.label} 配置`} description={`同步方式：${SYNC_MODE_LABELS[current.sync_mode] || current.sync_mode}；密钥只存服务端，页面仅显示脱敏尾号`} className="xl:col-span-2">
                <Alert variant="info">
                  <ShieldAlert className="h-4 w-4" />
                  <AlertTitle>密钥安全</AlertTitle>
                  <AlertDescription>已保存的密钥不会回显明文；留空保存表示不修改已有密钥。同步失败会自动重试并在同步记录中给出中文原因与恢复动作。</AlertDescription>
                </Alert>
                <div className="mt-4 grid gap-4 sm:grid-cols-2">
                  {current.fields.map((field) => (
                    <FormField
                      key={field.key}
                      label={`${field.label}${field.required ? ' *' : ''}`}
                      hint={field.secret && field.configured ? `已保存：${field.masked}（留空不修改）` : field.hint}
                    >
                      <Input
                        type={field.secret ? 'password' : 'text'}
                        autoComplete="off"
                        placeholder={field.secret && field.configured ? '留空保持已保存密钥' : field.placeholder}
                        value={formValues[field.key] || ''}
                        onChange={(event) => setFormValues((prev) => ({ ...prev, [field.key]: event.target.value }))}
                      />
                    </FormField>
                  ))}
                  <FormField label="默认项目/看板 ID" hint="可先拉取项目列表后点选，或手动填写">
                    <Input value={defaultProject} placeholder="项目/看板/列表 ID" onChange={(event) => setDefaultProject(event.target.value)} />
                  </FormField>
                  <FormField label="默认项目名称" hint="仅用于展示">
                    <Input value={defaultProjectName} placeholder="如 运营项目" onChange={(event) => setDefaultProjectName(event.target.value)} />
                  </FormField>
                  <FormField label="冲突策略" hint="双向状态冲突时以哪边为准，决策会留痕">
                    <Select value={conflictPolicy} onValueChange={setConflictPolicy}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="external_wins">外部为准（默认，留痕）</SelectItem>
                        <SelectItem value="station_wins">站内为准（回写外部）</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="同步开关" hint="关闭后该平台不自动同步">
                    <Select value={syncEnabled ? 'on' : 'off'} onValueChange={(v) => setSyncEnabled(v === 'on')}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="on">启用同步</SelectItem>
                        <SelectItem value="off">关闭同步</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="Webhook 回调" hint="平台支持回调时接收状态变更">
                    <Select value={webhookEnabled ? 'on' : 'off'} onValueChange={(v) => setWebhookEnabled(v === 'on')}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="on">启用回调</SelectItem>
                        <SelectItem value="off">关闭回调</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="轮询回同步" hint="无回调或回调兜底时定时拉取状态">
                    <Select value={pollEnabled ? 'on' : 'off'} onValueChange={(v) => setPollEnabled(v === 'on')}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="on">启用轮询</SelectItem>
                        <SelectItem value="off">关闭轮询</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                  <Button disabled={saving} onClick={() => void save()}>
                    <Save /> {saving ? '保存中…' : '保存配置'}
                  </Button>
                  <Button variant="outline" disabled={testing} onClick={() => void runTest()}>
                    <CheckCircle2 /> {testing ? '测试中…' : '连接测试'}
                  </Button>
                  <Button variant="outline" disabled={loadingProjects} onClick={() => void loadProjects()}>
                    <RefreshCw /> {loadingProjects ? '拉取中…' : '拉取项目/看板'}
                  </Button>
                </div>
                {testResult && (
                  <Alert variant={testResult.ok ? 'success' : 'warning'} className="mt-4">
                    {testResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <TriangleAlert className="h-4 w-4" />}
                    <AlertTitle>{testResult.ok ? '连接测试通过' : '连接测试未通过'}</AlertTitle>
                    <AlertDescription>
                      {testResult.detail}
                      {testResult.recovery ? ` · 恢复动作：${testResult.recovery}` : ''}
                    </AlertDescription>
                  </Alert>
                )}
                {projects.length > 0 && (
                  <div className="mt-4 space-y-2">
                    <p className="text-sm font-medium">项目/看板（点选设为默认）</p>
                    <div className="flex flex-wrap gap-2">
                      {projects.map((p) => (
                        <Button
                          key={p.id}
                          size="sm"
                          variant={defaultProject === p.id ? 'default' : 'outline'}
                          onClick={() => {
                            setDefaultProject(p.id);
                            setDefaultProjectName(p.name);
                          }}
                        >
                          {p.name}
                        </Button>
                      ))}
                    </div>
                  </div>
                )}
              </SectionCard>

              <SectionCard title="行动队列一键建任务" description={`目标平台：${current.label}；同行动项重复点击不会重复创建`}>
                <div className="space-y-3">
                  <FormField label="行动类型">
                    <Select value={customKind} onValueChange={setCustomKind}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="selection_todo">选品待办</SelectItem>
                        <SelectItem value="support_followup">客服跟进</SelectItem>
                        <SelectItem value="review_action">复盘行动项</SelectItem>
                        <SelectItem value="today_todo">今日待办</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="行动项标题">
                    <Input value={customTitle} placeholder="如 选品待办：核对收纳盒报价" onChange={(event) => setCustomTitle(event.target.value)} />
                  </FormField>
                  <FormField label="详情（写入外部任务描述）">
                    <Textarea rows={3} value={customDetail} placeholder="背景、验收标准、相关链接" onChange={(event) => setCustomDetail(event.target.value)} />
                  </FormField>
                  <Button onClick={() => void createCustom()}>
                    <Send /> 一键建外部任务
                  </Button>
                </div>
                <div className="mt-5 space-y-2">
                  <p className="text-sm font-medium">待批准集合（{actions.length}）</p>
                  {actions.length === 0 ? (
                    <EmptyState compact title="行动队列暂空" description="选品、客服、提案产生待办后会出现在这里，可一键建外部任务。" />
                  ) : (
                    actions.slice(0, 8).map((a) => (
                      <div key={a.id} className="flex items-start justify-between gap-3 rounded-md border border-border p-3">
                        <span>
                          <span className="block text-sm font-medium">{a.title}</span>
                          <span className="mt-1 block text-xs text-muted-foreground">
                            {a.kind_label} · {a.agent}
                            {a.expired ? ' · 已过期' : ''}
                          </span>
                        </span>
                        <Button size="sm" variant="outline" onClick={() => void createFromAction(a)}>
                          建任务
                        </Button>
                      </div>
                    ))
                  )}
                </div>
              </SectionCard>
            </div>
          )}
        </>
      ) : (
        <>
          <SectionCard
            title="同步链接"
            description="站内行动项与外部任务的对应关系；回同步按平台冲突策略执行并留痕"
            className="mt-4"
          >
            <div className="mb-3 flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => void pollAll()}>
                <RefreshCw /> 轮询回同步当前平台（{current?.label || selected}）
              </Button>
            </div>
            {links.length ? (
              <DataTable columns={linkColumns} data={links} getRowId={(row) => row.id} searchPlaceholder="搜索行动项/外部任务…" pageSize={10} totalLabel="条同步链接" />
            ) : (
              <EmptyState title="还没有同步链接" description="在「平台配置」页用行动队列一键建外部任务后，同步链接会出现在这里。" />
            )}
          </SectionCard>
          <SectionCard title="同步记录" description="每次连接测试、建任务、回同步与评论回写都留痕；失败显示中文原因、尝试次数与恢复动作" className="mt-4">
            {logs.length ? (
              <DataTable columns={logColumns} data={logs} getRowId={(row) => String(row.id)} searchPlaceholder="搜索平台/动作/原因…" pageSize={12} totalLabel="条同步记录" />
            ) : (
              <EmptyState title="暂无同步记录" description="执行连接测试或建任务后，记录会出现在这里。" />
            )}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}

export default PmConnectorsAdmin;
