import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, KeyRound, RefreshCw, Webhook } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, PageShell, SectionCard, fmtTime, toast } from '../shared';
import { gapApi } from '../../api';
import { friendlyError, govApi, withConfirm } from '../../api';

type OpenResp = Awaited<ReturnType<typeof govApi.openplatform>>;

/** 开放平台：API 令牌（复用 J 线）、Webhook 订阅、开放 API 文档。 */
export default function OpenPlatformAdmin() {
  const [tokenName, setTokenName] = useState('');
  const [newToken, setNewToken] = useState('');
  const [whName, setWhName] = useState('');
  const [whEvent, setWhEvent] = useState('report.daily');
  const [whUrl, setWhUrl] = useState('');
  const [newSecret, setNewSecret] = useState('');

  // 批 6：拉取改 react-query。
  const queryClient = useQueryClient();
  const openQuery = useQuery({ queryKey: ['governance', 'openplatform'], queryFn: () => govApi.openplatform() });
  const data: OpenResp | null = openQuery.data ?? null;
  const loading = openQuery.isPending;
  const error = openQuery.error ? friendlyError(openQuery.error, '开放平台数据加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'openplatform'] }),
    [queryClient],
  );

  const createToken = async () => {
    try {
      const result = await gapApi.createToken(tokenName.trim(), 90);
      setNewToken((result as { token?: string }).token ?? '');
      toast.success('令牌已创建，明文仅显示一次，请立即保存');
      setTokenName('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '创建令牌失败'));
    }
  };

  const revokeToken = async (id: number) => {
    if (!window.confirm('吊销该令牌？吊销后使用该令牌的对接将立即失效。')) return;
    try {
      await gapApi.revokeToken(id);
      toast.success('令牌已吊销');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '吊销失败'));
    }
  };

  const createWebhook = async () => {
    try {
      const result = await govApi.createWebhook(whName.trim(), whEvent, whUrl.trim());
      setNewSecret(result.signing_secret_once);
      toast.success('Webhook 订阅已创建，签名密钥仅显示一次');
      setWhName('');
      setWhUrl('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '创建订阅失败'));
    }
  };

  const testWebhook = async (id: number) => {
    try {
      const result = await govApi.testWebhook(id);
      if (result.ok) toast.success(`测试投递成功：${result.status}`);
      else toast.warning(`测试投递未成功：${result.status}，请检查回调地址`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '测试投递失败'));
    }
  };

  const deleteWebhook = async (id: number) => {
    try {
      const done = await withConfirm('删除 Webhook 订阅', (confirm) => govApi.deleteWebhook(id, confirm));
      if (done) {
        toast.success('订阅已删除');
        await load();
      }
    } catch (err) {
      toast.error(friendlyError(err, '删除失败'));
    }
  };

  const tokenColumns = [
    { accessorKey: 'name', header: '令牌', cell: ({ row }: { row: { original: Record<string, unknown> } }) => <span><span className="block font-medium">{String(row.original.name ?? '')}</span><span className="text-xs text-muted-foreground">{String(row.original.masked ?? '')} · 权限域 read/write（治理标注）</span></span> },
    { accessorKey: 'status', header: '状态', size: 100, cell: ({ row }: { row: { original: Record<string, unknown> } }) => <Badge variant={row.original.status === 'active' ? 'success' : 'muted'}>{String(row.original.status ?? '')}</Badge> },
    { accessorKey: 'expires_at', header: '过期', size: 170, cell: ({ row }: { row: { original: Record<string, unknown> } }) => fmtTime(String(row.original.expires_at ?? '')) },
    { accessorKey: 'created_by', header: '创建人', size: 110 },
    { id: 'actions', header: '操作', size: 90, cell: ({ row }: { row: { original: Record<string, unknown> } }) => <Button size="sm" variant="outline" onClick={() => void revokeToken(Number(row.original.id))}>吊销</Button> },
  ];

  const webhookColumns = [
    { accessorKey: 'name', header: '订阅', cell: ({ row }: { row: { original: Record<string, unknown> } }) => <span><span className="block font-medium">{String(row.original.name ?? '')}</span><span className="text-xs text-muted-foreground">{String(row.original.event ?? '')} → {String(row.original.url ?? '')}</span></span> },
    { accessorKey: 'secret_prefix', header: '签名密钥', size: 140 },
    { accessorKey: 'enabled', header: '状态', size: 90, cell: ({ row }: { row: { original: Record<string, unknown> } }) => row.original.enabled ? <Badge variant="success">启用</Badge> : <Badge variant="muted">停用</Badge> },
    { accessorKey: 'last_status', header: '最近投递', size: 170, cell: ({ row }: { row: { original: Record<string, unknown> } }) => String(row.original.last_status ?? '未投递') },
    {
      id: 'actions', header: '操作', size: 260,
      cell: ({ row }: { row: { original: Record<string, unknown> } }) => (
        <span className="flex gap-2">
          <Button size="sm" variant="outline" onClick={() => void testWebhook(Number(row.original.id))}>测试投递</Button>
          <Button size="sm" variant="outline" onClick={() => void govApi.toggleWebhook(Number(row.original.id), !row.original.enabled).then(load).catch((e) => toast.error(friendlyError(e, '操作失败')))}>{row.original.enabled ? '停用' : '启用'}</Button>
          <Button size="sm" variant="outline" onClick={() => void deleteWebhook(Number(row.original.id))}>删除</Button>
        </span>
      ),
    },
  ];

  return (
    <PageShell kicker="OPEN PLATFORM" subtitle="API 令牌管理、Webhook 订阅（签名投递）与开放 API 文档。"
      title="开放平台"
      description="API 令牌管理、Webhook 订阅（签名投递）与开放 API 文档。"
      breadcrumb={['CommercePilot', '管理后台', '开放与集成', '开放平台']}
      workflow="创建令牌/订阅（1 步）→ 保存一次性密钥 → 对接方调用"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载开放平台…" /> : error || !data ? <ErrorState text={error || '加载失败'} onRetry={() => void load()} /> : (
        <div className="space-y-8">
          <div className="grid gap-6 xl:grid-cols-3">
            <SectionCard title="API 令牌" description={data.note} className="xl:col-span-2">
              {newToken && (
                <Alert variant="warning" className="mb-3">
                  <KeyRound className="h-4 w-4" />
                  <AlertTitle>新令牌明文（仅显示一次）</AlertTitle>
                  <AlertDescription className="break-all">{newToken}</AlertDescription>
                </Alert>
              )}
              {data.tokens.items.length ? <DataTable columns={tokenColumns as never} data={data.tokens.items} getRowId={(row) => String(row.id)} pageSize={8} totalLabel="个令牌" /> : <EmptyState compact title="暂无令牌" description="在右侧创建令牌供 ERP 等外部系统对接。" />}
            </SectionCard>
            <SectionCard title="创建令牌" description="明文仅返回一次，服务端只存哈希">
              <div className="space-y-3">
                <FormField label="令牌名称"><Input value={tokenName} placeholder="如 ERP 对接" onChange={(e) => setTokenName(e.target.value)} /></FormField>
                <Button disabled={!tokenName.trim()} onClick={() => void createToken()}><KeyRound /> 创建令牌</Button>
                <p className="text-xs leading-5 text-muted-foreground">权限域：{data.token_scopes.join(' / ')}。列表永不回显明文，仅显示脱敏前缀。</p>
              </div>
            </SectionCard>
          </div>
          <div className="grid gap-6 xl:grid-cols-3">
            <SectionCard title="Webhook 订阅" description={data.docs.webhook_signature} className="xl:col-span-2">
              {newSecret && (
                <Alert variant="warning" className="mb-3">
                  <Webhook className="h-4 w-4" />
                  <AlertTitle>签名密钥（仅显示一次）</AlertTitle>
                  <AlertDescription className="break-all">{newSecret}</AlertDescription>
                </Alert>
              )}
              {data.webhooks.items.length ? <DataTable columns={webhookColumns as never} data={data.webhooks.items} getRowId={(row) => String(row.id)} pageSize={8} totalLabel="个订阅" /> : <EmptyState compact title="暂无订阅" description="在右侧创建订阅，事件发生时签名投递到你的回调地址。" />}
            </SectionCard>
            <SectionCard title="创建订阅" description="事件 → 外部 URL（HMAC 签名）">
              <div className="space-y-3">
                <FormField label="订阅名称"><Input value={whName} placeholder="如 日报推送" onChange={(e) => setWhName(e.target.value)} /></FormField>
                <FormField label="事件">
                  <Select value={whEvent} onValueChange={setWhEvent}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>{data.webhooks.events.map((e) => <SelectItem key={e} value={e}>{e}</SelectItem>)}</SelectContent>
                  </Select>
                </FormField>
                <FormField label="回调 URL"><Input value={whUrl} placeholder="https://example.com/hook" onChange={(e) => setWhUrl(e.target.value)} /></FormField>
                <Button disabled={!whName.trim() || !whUrl.trim()} onClick={() => void createWebhook()}><Webhook /> 创建订阅</Button>
              </div>
            </SectionCard>
          </div>
          <SectionCard title="开放 API 文档" description={data.docs.auth}>
            <div className="space-y-3">
              {data.docs.endpoints.map((e) => (
                <div key={`${e.method}-${e.path}`} className="bx-card p-5">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="info">{e.method}</Badge>
                    <code className="text-sm">{e.path}</code>
                    <span className="text-sm text-muted-foreground">{e.desc}</span>
                  </div>
                  <code className="mt-2 block break-all rounded bg-muted px-2 py-1 text-xs">{e.example}</code>
                </div>
              ))}
              <p className="flex items-start gap-2 text-xs leading-5 text-muted-foreground"><BookOpen className="mt-0.5 h-4 w-4 shrink-0" /> Webhook 验签：{data.docs.webhook_signature}。事件清单：{data.webhooks.events.join('、')}。</p>
            </div>
          </SectionCard>
        </div>
      )}
    </PageShell>
  );
}
