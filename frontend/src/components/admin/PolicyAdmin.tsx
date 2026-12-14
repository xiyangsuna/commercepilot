import { friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../../api';
import { useCallback, useEffect, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { History, RefreshCw, Save, ShieldAlert } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, SectionCard, fmtTime, toast } from '../shared';

// 客服政策库管理页（模块 C）：政策 CRUD + 版本历史，admin-only。
// 本地 fetch 封装（相对路径 + credentials）；协调者合并 api.ts 后可替换。

interface Policy {
  id: string; category: string; title: string; text: string;
  version: number; status: string; created_by: string | null;
  updated_by: string | null; created_at: string; updated_at: string;
}

interface PolicyVersion {
  policy_id: string; version: number; category: string; title: string;
  text: string; changed_by: string | null; change_note: string | null;
  created_at: string;
}

const CATEGORY_LABELS: Record<string, string> = {
  order_status: '订单状态', return: '退货', address_change: '改地址',
  complaint: '投诉', pre_sale: '售前咨询',
};
const CATEGORIES = Object.keys(CATEGORY_LABELS);

async function policyFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[policies] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[policies] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

const policyApi = {
  list: (includeArchived: boolean) => policyFetch<{ items: Policy[]; total: number }>(`/api/support/policies?include_archived=${includeArchived}`),
  create: (body: { id?: string; category: string; title: string; text: string; change_note?: string }) =>
    policyFetch<Policy>('/api/support/policies', { method: 'POST', body: JSON.stringify(body) }),
  update: (id: string, body: { category?: string; title?: string; text?: string; change_note?: string }) =>
    policyFetch<Policy>(`/api/support/policies/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  remove: (id: string) => policyFetch<{ deleted: boolean; id: string }>(`/api/support/policies/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  versions: (id: string) => policyFetch<{ items: PolicyVersion[]; total: number }>(`/api/support/policies/${encodeURIComponent(id)}/versions`),
};

interface PolicyForm { id: string; category: string; title: string; text: string; change_note: string }
const EMPTY_FORM: PolicyForm = { id: '', category: 'return', title: '', text: '', change_note: '' };

export function PolicyAdmin() {
  const [items, setItems] = useState<Policy[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [includeArchived, setIncludeArchived] = useState(false);
  const [form, setForm] = useState<PolicyForm>(EMPTY_FORM);
  const [editingId, setEditingId] = useState('');
  const [formErrors, setFormErrors] = useState<Partial<Record<keyof PolicyForm, string>>>({});
  const [saving, setSaving] = useState(false);
  const [versionPolicy, setVersionPolicy] = useState<Policy | null>(null);
  const [versions, setVersions] = useState<PolicyVersion[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await policyApi.list(includeArchived);
      setItems(result.items);
    } catch (err) {
      setError(friendlyError(err, '政策库加载失败'));
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [includeArchived]);

  useEffect(() => { void load(); }, [load]);

  const edit = (policy: Policy) => {
    setEditingId(policy.id);
    setForm({ id: policy.id, category: policy.category, title: policy.title, text: policy.text, change_note: '' });
    setFormErrors({});
  };

  const save = async () => {
    const errors: Partial<Record<keyof PolicyForm, string>> = {};
    if (!form.title.trim()) errors.title = '标题不能为空';
    if (!form.text.trim()) errors.text = '政策文本不能为空（草稿将引用此文本）';
    if (form.text.length > 1000) errors.text = '政策文本不能超过 1000 字';
    if (!editingId && form.id.trim() && !/^[A-Za-z0-9][A-Za-z0-9\-_]{1,63}$/.test(form.id.trim())) {
      errors.id = 'ID 只能含字母/数字/连字符/下划线，长度 2-64';
    }
    setFormErrors(errors);
    if (Object.keys(errors).length) return;
    setSaving(true);
    try {
      if (editingId) {
        const saved = await policyApi.update(editingId, {
          category: form.category, title: form.title.trim(), text: form.text.trim(),
          change_note: form.change_note.trim(),
        });
        toast.success(`政策 ${saved.id} 已更新到 v${saved.version}，新工单草稿将引用新版本`);
      } else {
        const saved = await policyApi.create({
          id: form.id.trim() || undefined, category: form.category,
          title: form.title.trim(), text: form.text.trim(),
          change_note: form.change_note.trim(),
        });
        toast.success(`政策 ${saved.id} 已创建（v1）`);
      }
      setForm(EMPTY_FORM);
      setEditingId('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (policy: Policy) => {
    if (!window.confirm(`停用政策「${policy.id} · ${policy.title}」？停用后新工单不再引用该政策，版本历史保留。`)) return;
    try {
      await policyApi.remove(policy.id);
      toast.success(`政策 ${policy.id} 已停用`);
      if (editingId === policy.id) { setEditingId(''); setForm(EMPTY_FORM); }
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '停用失败'));
    }
  };

  const showVersions = async (policy: Policy) => {
    setVersionPolicy(policy);
    setVersionsLoading(true);
    try {
      const result = await policyApi.versions(policy.id);
      setVersions(result.items);
    } catch (err) {
      toast.error(friendlyError(err, '版本历史加载失败'));
      setVersions([]);
    } finally {
      setVersionsLoading(false);
    }
  };

  const activeCount = items.filter((policy) => policy.status === 'active').length;
  const maxVersion = items.reduce((max, policy) => Math.max(max, policy.version), 0);

  const columns: ColumnDef<Policy, unknown>[] = [
    {
      id: 'policy',
      header: '政策',
      cell: ({ row }) => (
        <span>
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{row.original.id}</span>
            <Badge variant="secondary">{CATEGORY_LABELS[row.original.category] ?? row.original.category}</Badge>
            <Badge variant="info">v{row.original.version}</Badge>
            {row.original.created_by === 'system_seed' && row.original.version === 1 && <Badge variant="warning">默认·可改</Badge>}
            {row.original.status !== 'active' && <Badge variant="danger">已停用</Badge>}
          </span>
          <span className="mt-1 block text-sm">{row.original.title}</span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.text}</span>
        </span>
      ),
    },
    { accessorKey: 'updated_by', header: '更新人', size: 110, cell: ({ row }) => row.original.updated_by ?? '—' },
    { accessorKey: 'updated_at', header: '更新时间', size: 160, cell: ({ row }) => fmtTime(row.original.updated_at) },
    {
      id: 'actions',
      header: '操作',
      size: 220,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => edit(row.original)}>编辑</Button>
          <Button size="sm" variant="outline" onClick={() => void showVersions(row.original)}><History /> 版本</Button>
          {row.original.status === 'active' && (
            <Button size="sm" variant="outline" onClick={() => void remove(row.original)}>停用</Button>
          )}
        </div>
      ),
    },
  ];

  return (
    <PageShell
      title="客服政策库"
      description="客服回复引用的政策条目在此维护：每次修改生成新版本，新工单草稿引用当前版本并记录版本号，历史工单的引用可追溯。"
      breadcrumb={['CommercePilot', '管理后台', '客服政策库']}
      workflow="编辑政策文本（1 步）→ 保存生成新版本（1 步）→ 运营端新工单草稿自动引用新版本"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      <Alert variant="info">
        <ShieldAlert className="h-4 w-4" />
        <AlertTitle>政策保存在系统数据库（仅管理员可改）</AlertTitle>
        <AlertDescription>政策修改只影响之后新建的工单；已创建工单记录其引用时的政策版本（policy_version），不会被后续修改改写。停用政策后新工单回退模板原文并在引用中标注版本缺失。</AlertDescription>
      </Alert>

      <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="生效政策" value={activeCount} hint={`共 ${items.length} 条（含停用 ${items.length - activeCount}）`} tone="success" />
        <MetricCard title="最高版本" value={maxVersion ? `v${maxVersion}` : '—'} hint="修改一次递增一版" />
        <MetricCard title="覆盖分类" value={`${new Set(items.filter((p) => p.status === 'active').map((p) => p.category)).size}/${CATEGORIES.length}`} hint="五类工单各有默认政策" />
        <MetricCard title="草稿引用" value="版本可追溯" hint="工单详情展示政策 id 与版本号" />
      </div>

      <SectionCard title="政策列表" description="编辑回填下方表单；版本按钮查看历史版本与变更说明" className="mt-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Button size="sm" variant={includeArchived ? 'default' : 'outline'} onClick={() => setIncludeArchived((value) => !value)}>
            {includeArchived ? '隐藏已停用' : '显示已停用'}
          </Button>
        </div>
        {loading ? <LoadingState label="正在加载政策库…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
          <DataTable columns={columns} data={items} getRowId={(row) => row.id} searchPlaceholder="搜索政策 ID/标题/文本…" pageSize={10} totalLabel="条政策" />
        ) : <EmptyState title="还没有政策" description="在下方表单填写政策文本并创建第一条政策；默认政策会在首次使用客服功能时自动生成。" />}
      </SectionCard>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <SectionCard title={editingId ? `编辑政策 ${editingId}` : '新增政策'} description="政策文本会进入对应分类的回复草稿；保存即生成新版本并记录修改人" className="xl:col-span-2">
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="政策 ID" error={formErrors.id} hint={editingId ? 'ID 不可修改' : '留空自动生成 POL-CUSTOM-XXXXXX'}>
              <Input value={form.id} disabled={!!editingId} placeholder="如 POL-RETURN-02" onChange={(event) => setForm({ ...form, id: event.target.value })} />
            </FormField>
            <FormField label="适用分类">
              <Select value={form.category} onValueChange={(value) => setForm({ ...form, category: value })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {CATEGORIES.map((cat) => <SelectItem key={cat} value={cat}>{CATEGORY_LABELS[cat]}</SelectItem>)}
                </SelectContent>
              </Select>
            </FormField>
            <FormField label="标题" error={formErrors.title}>
              <Input value={form.title} placeholder="如 七天无理由退货" onChange={(event) => setForm({ ...form, title: event.target.value })} />
            </FormField>
            <FormField label="变更说明" hint="写入版本历史，便于追溯">
              <Input value={form.change_note} placeholder="如 退货期延长至 15 天" onChange={(event) => setForm({ ...form, change_note: event.target.value })} />
            </FormField>
            <FormField label="政策文本" error={formErrors.text} hint={`${form.text.length}/1000，草稿将以「政策 ID vN：文本」引用`} className="sm:col-span-2">
              <Textarea rows={4} value={form.text} placeholder="如 签收后 7 天内可申请无理由退货，退款原路返回" onChange={(event) => setForm({ ...form, text: event.target.value })} />
            </FormField>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button disabled={saving} onClick={() => void save()}><Save /> {saving ? '保存中…' : editingId ? '保存并生成新版本' : '创建政策'}</Button>
            <Button variant="outline" onClick={() => { setForm(EMPTY_FORM); setEditingId(''); setFormErrors({}); }}>清空表单</Button>
          </div>
        </SectionCard>

        <SectionCard title="版本历史" description={versionPolicy ? `${versionPolicy.id} · ${versionPolicy.title}` : '在列表点「版本」查看'}>
          {versionsLoading ? <LoadingState label="正在加载版本历史…" variant="list" /> : versionPolicy ? (
            versions.length ? (
              <ul className="space-y-3">
                {versions.map((version) => (
                  <li key={version.version} className="rounded-md border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={version.version === versionPolicy.version ? 'success' : 'muted'}>v{version.version}{version.version === versionPolicy.version ? '（当前）' : ''}</Badge>
                      <span className="text-xs text-muted-foreground">{version.changed_by ?? '—'} · {fmtTime(version.created_at)}</span>
                    </div>
                    <p className="mt-2 text-sm leading-6">{version.text}</p>
                    {version.change_note && <p className="mt-1 text-xs text-muted-foreground">变更说明：{version.change_note}</p>}
                  </li>
                ))}
              </ul>
            ) : <EmptyState compact title="暂无版本记录" description="该政策保存修改后，历史版本会记录在这里。" />
          ) : <EmptyState compact title="尚未选择政策" description="在左侧列表点「版本」，查看该政策的全部版本。" />}
        </SectionCard>
      </div>
    </PageShell>
  );
}

export default PolicyAdmin;
