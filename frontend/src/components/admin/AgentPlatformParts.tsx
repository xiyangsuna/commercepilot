import { friendlyError } from '../../api';
import { rdApi } from '../../api';
import type {
  AgentDetail, AgentItem, ConfigItem, McpServer, McpServerDetail, McpTool,
  PromptDetail, PromptItem, Skill, SkillDetail, ToolDetail, ToolItem,
  WorkflowDetail, WorkflowItem,
} from '../../api';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight, Bot, ExternalLink, Gauge, Play, Plus,
  RefreshCw, Save, Settings2, ShieldCheck, Sparkles, Upload,
  Wand2, Wrench,
} from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Switch } from '@/components/ui/switch';

import { Textarea } from '@/components/ui/textarea';
import {
  DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState,
  MetricCard, SectionCard, fmtTime, percent, toast,
} from '../shared';
import {
  agentAdminApi, confirmConfigImpact, opsRunUrl, RUN_STATUS_LABELS,
  type ToolGovernanceItem,
} from '../../api';

// 批 4 巨型文件拆分：AgentPlatform 的八个 Tab 子视图与共享小组件迁入本文件，
// AgentPlatform.tsx 只留壳组件（Tabs 编排），行为与口径不变。
// Agent 平台管理页（refactor-rd 三段式）：六模块统一
// 「列表（搜索+状态筛选）→ 详情抽屉（schema/配置/日志）→ 抽屉内试运行」，
// 另补用量页与配置状态中心。试运行与正式运行同策略（同一权限/审计路径），
// 界面明示；错误一律 friendlyError，禁止原始异常与 [object Object]。

const STATUS_LABELS: Record<string, string> = {
  connected: '已连接', needs_key: '待配置密钥', needs_config: '待配置',
  configured_unverified: '已配置待验证', available: '可用', configured: '已配置',
  healthy: '健康', degraded: '降级', no_data: '暂无记录', active: '有使用记录',
  success: '成功', failed: '失败', skipped: '已跳过', never_run: '未运行',
  ok: '成功', enabled: '已启用', disabled: '已停用',
};
const CATEGORY_LABELS: Record<string, string> = {
  perception: '感知（只读）', execution: '执行', collaboration: '协作',
};

function statusBadge(status: string) {
  const variant = ['connected', 'healthy', 'success', 'ok', 'configured', 'active', 'enabled'].includes(status)
    ? 'success' : ['failed', 'degraded'].includes(status)
      ? 'destructive' : 'warning';
  return <Badge variant={variant}>{STATUS_LABELS[status] ?? status}</Badge>;
}

function text(v: unknown): string {
  if (v === null || v === undefined || v === '') return '-';
  if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') return String(v);
  try { return JSON.stringify(v); } catch { return '-'; }
}

function JsonBlock({ value }: { value: unknown }) {
  let rendered: string;
  if (typeof value === 'string') rendered = value;
  else {
    try { rendered = JSON.stringify(value, null, 2) ?? '-'; }
    catch { rendered = '-'; }
  }
  return (
    <pre className="max-h-64 overflow-auto whitespace-pre-wrap wrap-break-word rounded-md bg-muted p-3 text-xs leading-5">
      {rendered}
    </pre>
  );
}

// 批 6：自研 useLoader 已退场（全仓同名 loader 定义归零）；
// 本文件各 Tab 拉取一律直用 useQuery（key 规范 ['admin', <资源>, ...参数]），
// 视图层沿用 { data, loading, error, reload } 形态承接原三态呈现，文案不变。

function ListToolbar({ q, setQ, status, setStatus, statusOptions, total, onRefresh, placeholder }: {
  q: string; setQ: (v: string) => void; status: string; setStatus: (v: string) => void;
  statusOptions: { value: string; label: string }[]; total: number;
  onRefresh: () => void; placeholder: string;
}) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2">
      <Input className="w-56" value={q} onChange={(e) => setQ(e.target.value)} placeholder={placeholder} aria-label="关键词搜索" />
      <Select value={status} onValueChange={setStatus}>
        <SelectTrigger className="w-44" aria-label="状态筛选"><SelectValue /></SelectTrigger>
        <SelectContent>
          {statusOptions.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>
      <span className="text-xs text-muted-foreground">共 {total} 条（筛选在后端执行）</span>
      <Button variant="outline" size="sm" className="ml-auto" onClick={onRefresh}>
        <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新
      </Button>
    </div>
  );
}

function DetailDrawer({ open, onClose, title, description, children }: {
  open: boolean; onClose: () => void; title: string; description?: string; children: ReactNode;
}) {
  return (
    <Sheet open={open} onOpenChange={(v) => { if (!v) onClose(); }}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle>{title}</SheetTitle>
          {description && <SheetDescription>{description}</SheetDescription>}
        </SheetHeader>
        <div className="mt-4 space-y-5 pb-6">{children}</div>
      </SheetContent>
    </Sheet>
  );
}

/** 运行引用只读列表：深链运营端运行现场（管理端不执行任务）。 */
function RunRefLinks({ runs, emptyText }: {
  runs: { run_id: string; run_status?: string | null;
    created_at?: string | null; credits_used?: number; source?: string }[];
  emptyText: string;
}) {
  if (runs.length === 0) {
    return <p className="text-xs leading-5 text-muted-foreground">{emptyText}</p>;
  }
  return (
    <div className="space-y-1">
      {runs.map((r) => (
        <div key={r.run_id} className="flex flex-wrap items-center gap-2 text-xs">
          <a className="font-mono text-primary underline" href={opsRunUrl(r.run_id)}
            target="_blank" rel="noreferrer">{r.run_id}</a>
          <span>{RUN_STATUS_LABELS[r.run_status ?? ''] ?? r.run_status ?? '-'}</span>
          <span className="text-muted-foreground">{fmtTime(r.created_at ?? '')}</span>
          {r.credits_used !== undefined && (
            <span className="text-muted-foreground">credits {r.credits_used}</span>)}
          {r.source && <span className="text-muted-foreground">来源：{r.source === 'pin' ? '版本 pin' : '配置快照'}</span>}
        </div>
      ))}
      <p className="text-xs leading-5 text-muted-foreground">
        只读引用：点开在运营端查看运行现场，管理端不执行任务。
      </p>
    </div>
  );
}

/** 工具副作用徽标：显式标注按只读/草稿/写入，未标注明示。 */
function SideEffectBadge({ gov }: { gov?: ToolGovernanceItem }) {
  if (!gov) return <Badge variant="warning">未标注</Badge>;
  if (!gov.side_effect_annotated) {
    return <Badge variant="warning" title={gov.side_effect_label}>未标注</Badge>;
  }
  const variant = gov.side_effect === 'commit' ? 'destructive'
    : gov.side_effect === 'draft' ? 'warning' : 'success';
  return <Badge variant={variant}>{gov.side_effect_label}</Badge>;
}

function DrawerSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function TryResultView({ result }: { result: Record<string, unknown> | null }) {
  if (!result) return null;
  const status = text(result.status);
  const executed = result.executed;
  const label = status === 'ok' ? '试运行成功'
    : status === 'failed' ? '试运行失败（真实执行结果）'
      : status === 'needs_config' ? '待配置（未冒充执行成功）' : `状态：${status}`;
  return (
    <div className="space-y-2 rounded-lg border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={status === 'ok' ? 'success' : status === 'failed' ? 'destructive' : 'warning'}>{label}</Badge>
        {executed === false && <Badge variant="muted">未执行</Badge>}
        {result.run_id !== undefined && <span className="text-xs text-muted-foreground">运行 ID：{text(result.run_id)}</span>}
        {result.agent_version !== undefined && <span className="text-xs text-muted-foreground">固定配置版本：v{text(result.agent_version)}</span>}
      </div>
      {typeof result.note === 'string' && result.note && <p className="text-xs leading-5 text-muted-foreground">{result.note}</p>}
      {typeof result.policy_note === 'string' && result.policy_note && (
        <p className="flex items-start gap-1 text-xs leading-5 text-muted-foreground">
          <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />{result.policy_note}
        </p>
      )}
      <JsonBlock value={result.result !== undefined ? result.result : result} />
    </div>
  );
}

function ArgsTryPanel({ defaultArgs, onRun, runLabel = '执行试运行', hint }: {
  defaultArgs: string; onRun: (args: Record<string, unknown>) => Promise<Record<string, unknown>>;
  runLabel?: string; hint?: string;
}) {
  const [argsText, setArgsText] = useState(defaultArgs);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const run = async () => {
    let args: Record<string, unknown>;
    try {
      args = JSON.parse(argsText) as Record<string, unknown>;
    } catch {
      toast.error('参数不是合法 JSON，请检查后重试');
      return;
    }
    setRunning(true);
    try {
      setResult(await onRun(args));
    } catch (err) {
      toast.error(friendlyError(err, '试运行失败'));
    } finally {
      setRunning(false);
    }
  };
  return (
    <div className="space-y-3">
      <FormField label="参数 JSON" hint={hint ?? '已按 input_schema 预填样例，可修改后真实执行'}>
        <Textarea value={argsText} onChange={(e) => setArgsText(e.target.value)} rows={3} />
      </FormField>
      <Button size="sm" onClick={() => void run()} disabled={running}>
        <Play className="mr-1 h-3.5 w-3.5" />{running ? '执行中…' : runLabel}
      </Button>
      <TryResultView result={result} />
    </div>
  );
}

const SAMPLE_STRINGS: Record<string, string> = {
  keyword: '宠物用品', market: 'all', text: '我想退货', question: '宠物用品值得做吗',
  name: '示例品牌', city: '杭州', address: '杭州市西湖区', location: '120.1551,30.2741',
  tracking_no: 'SF1234567890',
};

function sampleArgs(schema: Record<string, unknown>): Record<string, unknown> {
  const props = (schema.properties ?? {}) as Record<string, Record<string, unknown>>;
  const required = new Set((schema.required as string[] | undefined) ?? []);
  const out: Record<string, unknown> = {};
  Object.entries(props).forEach(([key, spec]) => {
    if (!required.has(key) && key !== 'market' && key !== 'limit') return;
    if (Array.isArray(spec.enum) && spec.enum.length) out[key] = spec.enum[0];
    else if (spec.type === 'integer') out[key] = 5;
    else if (spec.type === 'number') out[key] = key === 'price_cny' ? 99 : key === 'cost_cny' ? 40 : 10;
    else if (spec.type === 'boolean') out[key] = false;
    else if (spec.type === 'array') out[key] = [];
    else if (spec.type === 'object') out[key] = {};
    else out[key] = SAMPLE_STRINGS[key] ?? '示例';
  });
  return out;
}

const stop = (e: { stopPropagation: () => void }) => e.stopPropagation();

// ---------------- MCP 管理 ----------------

export function McpTab() {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const serversQuery = useQuery({
    queryKey: ['admin', 'mcp-servers', q, status],
    queryFn: () => rdApi.mcpServers(q, status === 'all' ? '' : status),
  });
  const servers = {
    data: serversQuery.data ?? null,
    loading: serversQuery.isPending,
    error: serversQuery.error ? friendlyError(serversQuery.error, 'MCP 服务器列表加载失败') : '',
    reload: async () => { await serversQuery.refetch(); },
  };
  const [selected, setSelected] = useState<McpServer | null>(null);
  const [detail, setDetail] = useState<McpServerDetail | null>(null);
  const [tryTool, setTryTool] = useState<McpTool | null>(null);
  const [custom, setCustom] = useState({ name: '', transport: 'http', endpoint: '', command: '', env_names: '', tools: '[]' });
  const [creating, setCreating] = useState(false);

  // 批 6：详情改 query（key 带服务器 id，选中后启用）；失败走 toast 友好文案（原口径）。
  const [detailId, setDetailId] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'mcp-server-detail', detailId],
    queryFn: () => rdApi.mcpServerDetail(detailId),
    enabled: Boolean(detailId),
  });
  const detailLoading = Boolean(detailId) && detailQuery.isFetching;
  useEffect(() => { if (detailQuery.data) setDetail(detailQuery.data); }, [detailQuery.data]);
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '服务器详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = async (server: McpServer) => {
    setSelected(server);
    setDetail(null);
    setTryTool(null);
    if (server.id === detailId) { await detailQuery.refetch(); return; }
    setDetailId(server.id);
  };

  const toggleServer = async (server: McpServer, enabled: boolean) => {
    try {
      await rdApi.mcpToggle(server.id, enabled);
      toast.success(enabled ? `已启用服务器 ${server.name}` : `已停用服务器 ${server.name}`);
      await servers.reload();
      if (selected?.id === server.id) await openDetail({ ...server, enabled });
    } catch (err) {
      toast.error(friendlyError(err, '服务器启停失败'));
    }
  };

  const toggleTool = async (tool: McpTool, enabled: boolean) => {
    if (!selected) return;
    try {
      await rdApi.mcpToolToggle(selected.id, tool.name, enabled);
      toast.success(enabled ? `工具 ${tool.name} 已启用` : `工具 ${tool.name} 已停用`);
      await openDetail(selected);
    } catch (err) {
      toast.error(friendlyError(err, '工具启停失败'));
    }
  };

  const createCustom = async () => {
    if (!custom.name.trim()) { toast.error('请填写服务器名称'); return; }
    let toolsJson: unknown;
    try { toolsJson = JSON.parse(custom.tools); } catch { toast.error('工具声明不是合法 JSON'); return; }
    setCreating(true);
    try {
      const r = await rdApi.mcpCreate({
        name: custom.name.trim(), transport: custom.transport,
        endpoint: custom.endpoint.trim(), command: custom.command.trim(),
        env_names: custom.env_names.split(/[,，\s]+/).filter(Boolean),
        tools: toolsJson,
      });
      toast.success(`自定义服务器 ${r.server.name} 已保存；其工具默认停用，请在详情中逐项启用`);
      setCustom({ name: '', transport: 'http', endpoint: '', command: '', env_names: '', tools: '[]' });
      await servers.reload();
    } catch (err) {
      toast.error(friendlyError(err, '自定义服务器保存失败'));
    } finally {
      setCreating(false);
    }
  };

  if (servers.loading && !servers.data) return <LoadingState label="正在加载 MCP 服务器…" variant="table" />;
  if (servers.error && !servers.data) return <ErrorState text={servers.error} onRetry={() => void servers.reload()} />;
  const items = servers.data?.items ?? [];

  return (
    <div className="space-y-4">
      <SectionCard title="MCP 服务器列表" description="点行进详情：工具清单含 schema/权限域/幂等/审计标记与工具级开关，详情内可单工具试调用">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={servers.data?.total ?? items.length}
          onRefresh={() => void servers.reload()} placeholder="搜索服务器名称/id"
          statusOptions={[
            { value: 'all', label: '全部状态' }, { value: 'connected', label: '已连接' },
            { value: 'needs_key', label: '待配置密钥' }, { value: 'needs_config', label: '待配置' },
            { value: 'configured_unverified', label: '已配置待验证' }]} />
        <DataTable
          data={items}
          getRowId={(s) => s.id}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的服务器，请调整搜索或状态筛选' : '暂无 MCP 服务器'}
          onRowClick={(s) => void openDetail(s)}
          columns={[
            { accessorKey: 'name', header: '服务器', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.name}</p><p className="text-xs text-muted-foreground">{row.original.id} · {row.original.transport ?? row.original.kind}</p></div>) },
            { accessorKey: 'status', header: '授权/连接状态', cell: ({ row }) => statusBadge(row.original.status) },
            { accessorKey: 'tool_count', header: '工具数' },
            { accessorKey: 'enabled', header: '服务器启用', cell: ({ row }) => (
              <span onClick={stop}><Switch checked={row.original.enabled} onCheckedChange={(v) => void toggleServer(row.original, v)} aria-label={`启停服务器 ${row.original.name}`} /></span>) },
          ]}
        />
      </SectionCard>
      <SectionCard title="添加自定义 MCP 服务器" description="密钥只保存 env 变量名；新添加服务器的工具默认停用，保存后在详情中逐项启用">
        <div className="grid gap-3 md:grid-cols-2">
          <FormField label="名称"><Input value={custom.name} onChange={(e) => setCustom({ ...custom, name: e.target.value })} placeholder="如：我的数据 MCP" /></FormField>
          <FormField label="传输方式">
            <Select value={custom.transport} onValueChange={(v) => setCustom({ ...custom, transport: v })}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="http">HTTP（Streamable）</SelectItem>
                <SelectItem value="stdio">stdio（本地命令）</SelectItem>
              </SelectContent>
            </Select>
          </FormField>
          {custom.transport === 'http'
            ? <FormField label="Endpoint" hint="密钥用 {ENV_NAME} 占位"><Input value={custom.endpoint} onChange={(e) => setCustom({ ...custom, endpoint: e.target.value })} placeholder="https://example.com/mcp" /></FormField>
            : <FormField label="启动命令"><Input value={custom.command} onChange={(e) => setCustom({ ...custom, command: e.target.value })} placeholder="npx -y my-mcp-server" /></FormField>}
          <FormField label="env 变量名" hint="逗号分隔，如 MY_MCP_KEY"><Input value={custom.env_names} onChange={(e) => setCustom({ ...custom, env_names: e.target.value })} /></FormField>
          <FormField label="工具声明 JSON" hint='[{"name":"tool_a","description":"…"}]'><Textarea value={custom.tools} onChange={(e) => setCustom({ ...custom, tools: e.target.value })} rows={3} /></FormField>
        </div>
        <Button className="mt-3" size="sm" onClick={() => void createCustom()} disabled={creating}>
          <Plus className="mr-1 h-3.5 w-3.5" />{creating ? '保存中…' : '保存自定义服务器'}
        </Button>
      </SectionCard>
      <DetailDrawer open={selected !== null} onClose={() => setSelected(null)}
        title={selected ? `MCP 服务器 · ${selected.name}` : 'MCP 服务器'}
        description={selected?.detail}>
        {detailLoading || !detail ? <LoadingState label="正在加载服务器详情…" variant="list" /> : (
          <>
            <DescriptionList items={[
              { label: '连接状态', value: statusBadge(detail.server.status) },
              { label: '授权状态（密钥/端点）', value: detail.authorized ? <Badge variant="success">已授权</Badge> : <Badge variant="warning">未授权</Badge> },
              { label: '已启用工具', value: `${detail.enabled_tool_count}/${detail.total}` },
              { label: 'env 变量', value: detail.server.env ?? (detail.server.env_names?.join('、') || '无（免密钥）') },
              { label: '端点', value: detail.server.endpoint ?? detail.server.transport ?? '-' },
              { label: '配置指引', value: detail.server.apply ?? detail.server.tools_note ?? '-' },
            ]} />
            <p className="text-xs leading-5 text-muted-foreground">{detail.note}</p>
            <DrawerSection title="工具清单（工具级启停与授权分离）">
              {detail.tools.length === 0 ? (
                <EmptyState title="暂无本地工具清单" description={detail.server.tools_note ?? '该服务器工具由远端下发，配置后可见'} />
              ) : (
                <DataTable
                  data={detail.tools}
                  getRowId={(t) => t.name}
                  enableSearch={false}
                  emptyText="暂无工具"
                  columns={[
                    { accessorKey: 'name', header: '工具', cell: ({ row }) => (
                      <div><p className="font-medium">{row.original.name}</p><p className="text-xs text-muted-foreground">{row.original.description}</p></div>) },
                    { accessorKey: 'category', header: '类别/权限域', cell: ({ row }) => (
                      <span className="text-xs">{CATEGORY_LABELS[row.original.category] ?? row.original.category}<br />{row.original.permission_scope.join('、') || '不限'}</span>) },
                    { id: 'marks', header: '幂等/审计', cell: ({ row }) => (
                      <span className="flex flex-wrap gap-1">
                        <Badge variant="muted">{row.original.idempotent ? '幂等写' : '读工具'}</Badge>
                        <Badge variant="muted">{row.original.audit ? '审计留痕' : '无审计'}</Badge>
                        <Badge variant="muted">{row.original.executable ? '本地可执行' : '远端执行'}</Badge>
                      </span>) },
                    { accessorKey: 'call_count', header: '调用/错误率', cell: ({ row }) => (
                      <span className="text-xs">{row.original.call_count ?? 0} 次 · {percent(row.original.error_rate ?? 0)}</span>) },
                    { accessorKey: 'enabled', header: '工具启用', cell: ({ row }) => (
                      <span className="flex items-center gap-2" onClick={stop}>
                        <Switch checked={Boolean(row.original.enabled)} onCheckedChange={(v) => void toggleTool(row.original, v)} aria-label={`启停工具 ${row.original.name}`} />
                        {row.original.authorized ? <Badge variant="success">已授权</Badge> : <Badge variant="warning">未授权</Badge>}
                      </span>) },
                    { id: 'try', header: '试调用', cell: ({ row }) => (
                      <span onClick={stop}><Button size="sm" variant="outline" onClick={() => setTryTool(row.original)}>
                        <Play className="mr-1 h-3.5 w-3.5" />试调用</Button></span>) },
                  ]}
                  renderExpanded={(t) => <JsonBlock value={t.input_schema} />}
                />
              )}
              <p className="text-xs leading-5 text-muted-foreground">指标口径：{detail.metrics_basis}</p>
            </DrawerSection>
            {tryTool && selected && (
              <DrawerSection title={`试调用 · ${tryTool.name}`}>
                <ArgsTryPanel key={tryTool.name}
                  defaultArgs={JSON.stringify(sampleArgs(tryTool.input_schema), null, 2)}
                  onRun={(args) => rdApi.mcpTry(selected.id, tryTool.name, args)}
                  runLabel="执行试调用" />
              </DrawerSection>
            )}
          </>
        )}
      </DetailDrawer>
    </div>
  );
}

// ---------------- Skill 管理 ----------------

export function SkillsTab() {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const skillsQuery = useQuery({
    queryKey: ['admin', 'skills', q, status],
    queryFn: () => rdApi.skills(q, status === 'all' ? '' : status),
  });
  const skills = {
    data: skillsQuery.data ?? null,
    loading: skillsQuery.isPending,
    error: skillsQuery.error ? friendlyError(skillsQuery.error, 'Skill 列表加载失败') : '',
    reload: async () => { await skillsQuery.refetch(); },
  };
  // Agent 治理同步：技能 pin 版本与运行引用、评估测试结果
  const skillUsageQuery = useQuery({
    queryKey: ['admin', 'skill-usage'],
    queryFn: () => agentAdminApi.skillUsage(),
  });
  const skillUsage = {
    data: skillUsageQuery.data ?? null,
    loading: skillUsageQuery.isPending,
    error: skillUsageQuery.error ? friendlyError(skillUsageQuery.error, '技能运行引用加载失败') : '',
    reload: async () => { await skillUsageQuery.refetch(); },
  };
  const usageByName = useMemo(() => Object.fromEntries(
    (skillUsage.data?.items ?? []).map((i) => [i.skill_name, i])),
    [skillUsage.data]);
  const [selected, setSelected] = useState<Skill | null>(null);
  const [detail, setDetail] = useState<SkillDetail | null>(null);
  const [tryResult, setTryResult] = useState<Record<string, unknown> | null>(null);
  const [tryInput, setTryInput] = useState('');
  const [trying, setTrying] = useState(false);
  const [manifestText, setManifestText] = useState('');
  const [preview, setPreview] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [overwrite, setOverwrite] = useState(false);
  const [importing, setImporting] = useState(false);

  // 批 6：详情改 query（key 带 Skill 名，选中后启用）；失败走 toast 友好文案（原口径）。
  const [detailName, setDetailName] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'skill-detail', detailName],
    queryFn: () => rdApi.skillDetail(detailName),
    enabled: Boolean(detailName),
  });
  const detailLoading = Boolean(detailName) && detailQuery.isFetching;
  useEffect(() => { if (detailQuery.data) setDetail(detailQuery.data); }, [detailQuery.data]);
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, 'Skill 详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = async (skill: Skill) => {
    setSelected(skill);
    setDetail(null);
    setTryResult(null);
    if (skill.name === detailName) { await detailQuery.refetch(); return; }
    setDetailName(skill.name);
  };

  const toggle = async (skill: Skill, enabled: boolean) => {
    // 启停属配置变更：保存前影响预检（只影响新运行）
    if (!await confirmConfigImpact({
      kind: 'skill', target: skill.name,
      summary: `${enabled ? '启用' : '停用'}技能 ${skill.name}`,
    })) return;
    try {
      await rdApi.skillToggle(skill.name, enabled);
      toast.success(enabled ? `已启用 ${skill.name}` : `已停用 ${skill.name}`);
      await skills.reload();
      if (selected?.name === skill.name) await openDetail({ ...skill, enabled });
    } catch (err) {
      toast.error(friendlyError(err, '启停操作失败'));
    }
  };

  const runTry = async (body: Record<string, unknown>) => {
    if (!selected) return;
    setTrying(true);
    try {
      setTryResult(await rdApi.skillTry(selected.name, body));
      await openDetail(selected);
    } catch (err) {
      toast.error(friendlyError(err, '试运行失败'));
    } finally {
      setTrying(false);
    }
  };

  const runCustom = async () => {
    let input: Record<string, unknown>;
    try { input = JSON.parse(tryInput) as Record<string, unknown>; }
    catch { toast.error('样例输入不是合法 JSON'); return; }
    await runTry({ input });
  };

  const doPreview = async () => {
    try {
      setPreview(await rdApi.skillImportPreview(manifestText));
    } catch (err) {
      toast.error(friendlyError(err, '导入预览失败'));
    }
  };

  const doImport = async () => {
    let skillName = '';
    try { skillName = String(JSON.parse(manifestText).name ?? ''); } catch { /* 名称解析失败不阻断预检 */ }
    if (!await confirmConfigImpact({
      kind: 'skill', target: skillName, summary: '导入技能 manifest',
    })) return;
    setImporting(true);
    try {
      const r = await rdApi.skillImport(manifestText, overwrite);
      toast.success(`技能 ${r.name} 已导入，可在列表中试运行验证`);
      setPreview(null);
      setManifestText('');
      await skills.reload();
    } catch (err) {
      toast.error(friendlyError(err, '导入失败，请先看预览审查结果'));
    } finally {
      setImporting(false);
    }
  };

  if (skills.loading && !skills.data) return <LoadingState label="正在加载 Skill 注册表…" variant="table" />;
  if (skills.error && !skills.data) return <ErrorState text={skills.error} onRetry={() => void skills.reload()} />;
  const items = skills.data?.items ?? [];

  return (
    <div className="space-y-4">
      <SectionCard title="Skill 注册表" description="点行进详情：版本/入出参 schema/执行日志，详情内可样例试运行">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={skills.data?.total ?? items.length}
          onRefresh={() => void skills.reload()} placeholder="搜索技能名/标题"
          statusOptions={[
            { value: 'all', label: '全部' }, { value: 'enabled', label: '已启用' },
            { value: 'disabled', label: '已停用' }, { value: 'registry', label: '注册表' },
            { value: 'imported', label: '已导入' }]} />
        <DataTable
          data={items}
          getRowId={(s) => s.name}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的技能，请调整搜索或状态筛选' : '暂无技能'}
          onRowClick={(s) => void openDetail(s)}
          columns={[
            { accessorKey: 'name', header: '技能', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.title || row.original.name} <span className="text-xs text-muted-foreground">v{row.original.version}</span></p>
              <p className="text-xs text-muted-foreground">{row.original.description}</p></div>) },
            { accessorKey: 'tools', header: '工具集', cell: ({ row }) => row.original.tools.join('、') },
            { id: 'pin_refs', header: 'pin 版本与运行引用', cell: ({ row }) => {
              const u = usageByName[row.original.name];
              if (!u) return '暂无数据';
              const versions = u.versions.map((v) => `v${v.version}×${v.run_count}`).join('、');
              return (
                <span>
                  {u.total_refs > 0 ? `${u.total_refs} 次引用（${versions}）` : '暂无运行引用'}
                  {skillUsage.data && !skillUsage.data.pin_enabled && (
                    <span className="block text-xs text-amber-600">pin 未启用</span>)}
                </span>);
            } },
            { id: 'test_result', header: '测试结果', cell: ({ row }) => {
              const tr = usageByName[row.original.name]?.test_result;
              if (!tr) return '未测试';
              return (
                <Badge variant={tr.pass_rate >= 1 ? 'success' : tr.pass_rate > 0 ? 'warning' : 'destructive'}>
                  评估 {tr.passed}/{tr.total} 通过
                </Badge>);
            } },
            { accessorKey: 'eval_case_count', header: '评估用例' },
            { accessorKey: 'source', header: '来源', cell: ({ row }) => row.original.source === 'imported' ? '导入' : '注册表' },
            { accessorKey: 'enabled', header: '启用', cell: ({ row }) => (
              <span onClick={stop}><Switch checked={row.original.enabled} onCheckedChange={(v) => void toggle(row.original, v)} aria-label={`启停 ${row.original.name}`} /></span>) },
          ]}
        />
      </SectionCard>
      <SectionCard title="导入 Skill" description="先预览审查（结构校验 + 风险提示），审查通过后确认导入落库">
        <FormField label="manifest JSON" hint="必填：name/version/tools/prompt_points/eval_cases（≥3 条）">
          <Textarea value={manifestText} onChange={(e) => setManifestText(e.target.value)} rows={6} placeholder='{"name":"my-skill","version":"1.0.0","tools":["triage_ticket"],"prompt_points":["…"],"eval_cases":[…]}' />
        </FormField>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" onClick={() => void doPreview()} disabled={!manifestText.trim()}>
            <Upload className="mr-1 h-3.5 w-3.5" />导入前预览审查
          </Button>
          <label className="flex items-center gap-2 text-sm">
            <Switch checked={overwrite} onCheckedChange={setOverwrite} /> 覆盖同名技能
          </label>
          <Button size="sm" onClick={() => void doImport()} disabled={importing || !preview?.valid}>
            {importing ? '导入中…' : '确认导入'}
          </Button>
        </div>
        {preview && (
          <Alert className="mt-3" variant={preview.valid ? 'default' : 'destructive'}>
            <AlertTitle>{preview.valid ? '审查通过，可确认导入' : '审查未通过'}</AlertTitle>
            <AlertDescription>
              {preview.errors.map((e) => <p key={e}>错误：{e}</p>)}
              {preview.warnings.map((w) => <p key={w}>提示：{w}</p>)}
              {preview.valid && preview.warnings.length === 0 && <p>无风险提示。</p>}
            </AlertDescription>
          </Alert>
        )}
      </SectionCard>
      <DetailDrawer open={selected !== null} onClose={() => setSelected(null)}
        title={selected ? `Skill · ${selected.title || selected.name}` : 'Skill'}
        description={selected?.description}>
        {detailLoading || !detail ? <LoadingState label="正在加载 Skill 详情…" variant="list" /> : (
          <>
            <DescriptionList items={[
              { label: '版本', value: `v${detail.skill.version}` },
              { label: '来源', value: detail.skill.source === 'imported' ? '导入' : '注册表' },
              { label: '启用状态', value: statusBadge(detail.skill.enabled ? 'enabled' : 'disabled') },
              { label: '声明工具', value: detail.skill.tools.join('、') || '无' },
              { label: '评估用例', value: `${detail.skill.eval_case_count} 条` },
              { label: 'schema 来源', value: detail.skill.schema_source ?? '由评估用例推导' },
            ]} />
            <DrawerSection title="版本固定与运行引用">
              {(() => {
                const u = usageByName[detail.skill.name];
                if (!u) return <p className="text-xs leading-5 text-muted-foreground">运行引用数据暂不可用。</p>;
                return (
                  <div className="space-y-3">
                    <p className="text-xs leading-5 text-muted-foreground">
                      {skillUsage.data?.note}
                      {u.test_result && ` 测试结果（${u.test_result.basis}）：评估用例 ${u.test_result.passed}/${u.test_result.total} 通过。`}
                    </p>
                    {u.versions.length === 0 ? (
                      <EmptyState title="暂无运行引用" description="新运行固定当时技能版本后，这里会出现真实引用" />
                    ) : u.versions.map((v) => (
                      <div key={v.version} className="space-y-1">
                        <p className="text-sm font-medium">
                          v{v.version}
                          {v.is_current
                            ? <Badge variant="success" className="ml-2">当前版本</Badge>
                            : <Badge variant="warning" className="ml-2">已被新版本替代（在途运行仍按此版本）</Badge>}
                          <span className="ml-2 text-xs text-muted-foreground">{v.run_count} 次引用</span>
                        </p>
                        <RunRefLinks runs={v.runs} emptyText="该版本暂无运行引用" />
                        {v.runs_truncated && (
                          <p className="text-xs text-muted-foreground">仅展示最近 50 条。</p>)}
                      </div>
                    ))}
                  </div>
                );
              })()}
            </DrawerSection>
            <DrawerSection title="入参 schema"><JsonBlock value={detail.skill.input_schema ?? {}} /></DrawerSection>
            <DrawerSection title="出参 schema"><JsonBlock value={detail.skill.output_schema ?? {}} /></DrawerSection>
            <DrawerSection title="提示要点">
              <ul className="list-disc pl-5 text-sm leading-6">
                {(detail.skill.prompt_points ?? []).map((p) => <li key={p}>{p}</li>)}
              </ul>
            </DrawerSection>
            <DrawerSection title="评估用例（可单例试运行）">
              <DataTable
                data={detail.skill.eval_cases ?? []}
                getRowId={(c) => c.id}
                enableSearch={false}
                emptyText="暂无评估用例"
                columns={[
                  { accessorKey: 'id', header: '用例' },
                  { id: 'input', header: '样例输入', cell: ({ row }) => <span className="text-xs">{text(row.original.input)}</span> },
                  { id: 'run', header: '试运行', cell: ({ row }) => (
                    <span onClick={stop}><Button size="sm" variant="outline" disabled={trying}
                      onClick={() => void runTry({ case_id: row.original.id })}>
                      <Play className="mr-1 h-3.5 w-3.5" />运行此例</Button></span>) },
                ]}
              />
            </DrawerSection>
            <DrawerSection title="样例试运行（真实执行，与正式运行同策略）">
              <div className="flex flex-wrap gap-2">
                <Button size="sm" onClick={() => void runTry({})} disabled={trying}>
                  <Play className="mr-1 h-3.5 w-3.5" />{trying ? '运行中…' : '运行全部评估用例'}
                </Button>
              </div>
              <FormField label="自定义样例输入 JSON（可选）" hint='如 {"text":"我想退货"}'>
                <Textarea value={tryInput} onChange={(e) => setTryInput(e.target.value)} rows={2} />
              </FormField>
              <Button size="sm" variant="outline" onClick={() => void runCustom()} disabled={trying || !tryInput.trim()}>用样例输入试运行</Button>
              {tryResult && (
                <div className="space-y-2 rounded-lg border p-3">
                  <p className="text-sm">通过 {text(tryResult.passed)}/{text(tryResult.total)}（通过率 {percent(typeof tryResult.pass_rate === 'number' ? tryResult.pass_rate : 0)}）</p>
                  <p className="flex items-start gap-1 text-xs leading-5 text-muted-foreground">
                    <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />{detail.policy_note}
                  </p>
                  <JsonBlock value={tryResult.details} />
                </div>
              )}
            </DrawerSection>
            <DrawerSection title="最近执行日志">
              {detail.recent_logs.length === 0 ? (
                <EmptyState title="暂无执行记录" description="试运行或深度分析加载该技能后，这里会出现真实记录" />
              ) : (
                <DataTable
                  data={detail.recent_logs}
                  getRowId={(r, i) => `${text(r.run_id)}-${i}`}
                  enableSearch={false}
                  emptyText="暂无执行记录"
                  columns={[
                    { accessorKey: 'created_at', header: '时间', cell: ({ row }) => fmtTime(text(row.original.created_at)) },
                    { accessorKey: 'event_type', header: '事件' },
                    { accessorKey: 'agent', header: 'Agent' },
                    { accessorKey: 'run_id', header: '运行 ID' },
                  ]}
                  renderExpanded={(r) => <JsonBlock value={r.payload} />}
                />
              )}
            </DrawerSection>
          </>
        )}
      </DetailDrawer>
    </div>
  );
}

// ---------------- Agent 团队配置 ----------------

export function AgentsTab() {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const agentsQuery = useQuery({
    queryKey: ['admin', 'agents', q, status],
    queryFn: () => rdApi.agents(q, status === 'all' ? '' : status),
  });
  const agents = {
    data: agentsQuery.data ?? null,
    loading: agentsQuery.isPending,
    error: agentsQuery.error ? friendlyError(agentsQuery.error, 'Agent 名册加载失败') : '',
    reload: async () => { await agentsQuery.refetch(); },
  };
  const allToolsQuery = useQuery({
    queryKey: ['admin', 'tools-all'],
    queryFn: () => rdApi.tools(),
  });
  const allTools = {
    data: allToolsQuery.data ?? null,
    loading: allToolsQuery.isPending,
    error: allToolsQuery.error ? friendlyError(allToolsQuery.error, '工具目录加载失败') : '',
    reload: async () => { await allToolsQuery.refetch(); },
  };
  // Agent 治理同步：角色/套件配置版本运行引用
  const agentUsageQuery = useQuery({
    queryKey: ['admin', 'agent-usage'],
    queryFn: () => agentAdminApi.agentUsage(),
  });
  const agentUsage = {
    data: agentUsageQuery.data ?? null,
    loading: agentUsageQuery.isPending,
    error: agentUsageQuery.error ? friendlyError(agentUsageQuery.error, 'Agent 运行引用加载失败') : '',
    reload: async () => { await agentUsageQuery.refetch(); },
  };
  const usageByRole = useMemo(() => {
    const map: Record<string, { runCount: number; inFlight: number }> = {};
    (agentUsage.data?.agents ?? []).forEach((g) => {
      const cur = map[g.agent_role] ?? { runCount: 0, inFlight: 0 };
      cur.runCount += g.run_count;
      cur.inFlight += g.in_flight_count;
      map[g.agent_role] = cur;
    });
    return map;
  }, [agentUsage.data]);
  const [selected, setSelected] = useState<AgentItem | null>(null);
  const [detail, setDetail] = useState<AgentDetail | null>(null);
  const [allowlist, setAllowlist] = useState<string[]>([]);
  const [modelPref, setModelPref] = useState('');
  const [saving, setSaving] = useState(false);
  const [tryToolName, setTryToolName] = useState('');

  // 批 6：详情改 query（key 带 Agent id，选中后启用）；数据到达后同步抽屉编辑态（原 openDetail 口径）。
  const [detailId, setDetailId] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'agent-detail', detailId],
    queryFn: () => rdApi.agentDetail(detailId),
    enabled: Boolean(detailId),
  });
  const detailLoading = Boolean(detailId) && detailQuery.isFetching;
  useEffect(() => {
    if (!detailQuery.data) return;
    const d = detailQuery.data;
    setDetail(d);
    setAllowlist(d.agent.tools);
    setModelPref(d.agent.model_pref);
    setTryToolName(d.triable_tools[0]?.name ?? '');
  }, [detailQuery.data]);
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, 'Agent 详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = async (agent: AgentItem) => {
    setSelected(agent);
    setDetail(null);
    if (agent.id === detailId) { await detailQuery.refetch(); return; }
    setDetailId(agent.id);
  };

  const save = async () => {
    if (!selected) return;
    // 保存前影响预检：新版本只影响新运行，在途运行固定启动版本
    if (!await confirmConfigImpact({
      kind: 'agent', target: selected.id,
      summary: `保存 Agent ${selected.id} 配置（建新版本）`,
    })) return;
    setSaving(true);
    try {
      const r = await rdApi.agentConfig(selected.id, { tool_allowlist: allowlist, model_pref: modelPref });
      toast.success(`已保存为 v${r.version}：${r.version_summary}`);
      await agents.reload();
      await openDetail(r.agent);
    } catch (err) {
      toast.error(friendlyError(err, '配置保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const toolGroups = useMemo(() => {
    const groups: Record<string, ToolItem[]> = {};
    (allTools.data?.items ?? []).forEach((t) => {
      (groups[t.category] ??= []).push(t);
    });
    return groups;
  }, [allTools.data]);

  if (agents.loading && !agents.data) return <LoadingState label="正在加载 Agent 团队…" variant="table" />;
  if (agents.error && !agents.data) return <ErrorState text={agents.error} onRetry={() => void agents.reload()} />;
  const items = agents.data?.items ?? [];
  const routing = items[0]?.model_routing;
  const tryTool = detail?.triable_tools.find((t) => t.name === tryToolName);

  return (
    <div className="space-y-4">
      {routing && (
        <Alert>
          <Bot className="h-4 w-4" />
          <AlertTitle>模型路由：{routing.mode_label}（{routing.model}）</AlertTitle>
          <AlertDescription>{routing.note}</AlertDescription>
        </Alert>
      )}
      <SectionCard title="Agent 名册" description="点行进详情：工具白名单勾选表、模型路由、版本历史与单 Agent 试运行">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={agents.data?.total ?? items.length}
          onRefresh={() => void agents.reload()} placeholder="搜索 Agent/角色"
          statusOptions={[
            { value: 'all', label: '全部' }, { value: 'configured', label: '已配置白名单' },
            { value: 'default', label: '权限域默认' }]} />
        <DataTable
          data={items}
          getRowId={(a) => a.id}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的 Agent，请调整搜索或状态筛选' : '暂无 Agent'}
          onRowClick={(a) => void openDetail(a)}
          columns={[
            { accessorKey: 'id', header: 'Agent', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.id} · {row.original.role}</p>
              <p className="text-xs text-muted-foreground">{row.original.responsibilities}</p></div>) },
            { accessorKey: 'tools', header: '可用工具', cell: ({ row }) => (
              <span>{row.original.tools.length} 个{row.original.tools_configured ? '（已配置白名单）' : '（权限域默认）'}</span>) },
            { accessorKey: 'current_version', header: '配置版本', cell: ({ row }) => `v${row.original.current_version}` },
            { id: 'run_refs', header: '运行引用', cell: ({ row }) => {
              const u = usageByRole[row.original.id];
              if (!u) return '暂无引用';
              return `${u.runCount} 次（在途 ${u.inFlight}）`;
            } },
            { accessorKey: 'model_pref', header: '模型偏好', cell: ({ row }) => row.original.model_pref || '跟随全局路由' },
            { accessorKey: 'service_capabilities', header: '服务能力', cell: ({ row }) => row.original.service_capabilities.join('、') },
          ]}
        />
      </SectionCard>
      <SectionCard title="套件配置版本运行引用"
        description="运行固定启动时套件版本；套件更新只影响新运行或显式重规划">
        {(agentUsage.data?.suites ?? []).length === 0 ? (
          <EmptyState title="暂无套件运行引用" description="带套件创建的统一运行会出现在这里" />
        ) : (
          <DataTable
            data={agentUsage.data?.suites ?? []}
            getRowId={(s) => `${s.suite_id}-${String(s.version)}`}
            enableSearch={false}
            emptyText="暂无套件运行引用"
            columns={[
              { accessorKey: 'label', header: '套件', cell: ({ row }) => (
                <span>{row.original.label}
                  <span className="ml-1 text-xs text-muted-foreground">{row.original.suite_id}</span></span>) },
              { id: 'version', header: '固定版本', cell: ({ row }) => (
                <span>
                  {row.original.recorded ? `v${String(row.original.version)}` : '未记录'}
                  {row.original.is_current && <Badge variant="success" className="ml-2">当前版本</Badge>}
                </span>) },
              { accessorKey: 'run_count', header: '运行引用' },
              { accessorKey: 'in_flight_count', header: '在途运行' },
            ]}
            renderExpanded={(s) => <RunRefLinks runs={s.runs} emptyText="该套件版本暂无运行引用" />}
          />
        )}
      </SectionCard>
      <DetailDrawer open={selected !== null} onClose={() => setSelected(null)}
        title={selected ? `Agent · ${selected.id}（${selected.role}）` : 'Agent'}
        description={selected?.responsibilities}>
        {detailLoading || !detail ? <LoadingState label="正在加载 Agent 详情…" variant="list" /> : (
          <>
            <DescriptionList items={[
              { label: '当前配置版本', value: `v${detail.agent.current_version}${detail.agent.current_version === 0 ? '（未保存过配置，权限域默认）' : ''}` },
              { label: '模型路由', value: `${detail.agent.model_routing.mode_label} · ${detail.agent.model_routing.model}` },
              { label: '模型偏好', value: detail.agent.model_pref || '跟随全局路由' },
              { label: '权限域默认工具', value: detail.agent.default_tools.join('、') || '无' },
              { label: '最近保存', value: detail.agent.config_updated_at ? `${fmtTime(detail.agent.config_updated_at)} · ${detail.agent.config_updated_by ?? '-'}` : '未保存过' },
            ]} />
            <DrawerSection title="配置版本运行引用">
              {(() => {
                const groups = (agentUsage.data?.agents ?? [])
                  .filter((g) => g.agent_role === detail.agent.id);
                if (groups.length === 0) {
                  return <EmptyState title="暂无运行引用" description="该 Agent 参与统一运行后，这里会按固定配置版本列出引用" />;
                }
                return (
                  <div className="space-y-3">
                    <p className="text-xs leading-5 text-muted-foreground">{agentUsage.data?.note}</p>
                    {groups.map((g) => (
                      <div key={`${g.agent_role}-${String(g.config_version)}`} className="space-y-1">
                        <p className="text-sm font-medium">
                          {g.recorded ? `配置 v${String(g.config_version)}` : '配置版本未记录'}
                          {g.is_current && <Badge variant="success" className="ml-2">当前版本</Badge>}
                          {g.recorded && !g.is_current && (
                            <Badge variant="warning" className="ml-2">旧版本（在途运行仍按此版本）</Badge>)}
                          <span className="ml-2 text-xs text-muted-foreground">
                            {g.run_count} 次引用（在途 {g.in_flight_count}）
                          </span>
                        </p>
                        <RunRefLinks runs={g.runs} emptyText="该版本暂无运行引用" />
                      </div>
                    ))}
                  </div>
                );
              })()}
            </DrawerSection>
            <DrawerSection title="工具白名单勾选表（按类别分组，保存建新版本并立即生效）">
              {Object.entries(toolGroups).map(([category, tools]) => (
                <div key={category} className="space-y-1.5">
                  <p className="text-xs font-medium text-muted-foreground">{CATEGORY_LABELS[category] ?? category}</p>
                  <div className="flex flex-wrap gap-2">
                    {tools.map((t) => (
                      <label key={t.name} className="flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
                        <input type="checkbox" checked={allowlist.includes(t.name)}
                          onChange={(e) => setAllowlist(e.target.checked ? [...allowlist, t.name] : allowlist.filter((x) => x !== t.name))} />
                        {t.name}
                        {!t.enabled && <Badge variant="muted">工具已停用</Badge>}
                      </label>
                    ))}
                  </div>
                </div>
              ))}
              <FormField label="模型偏好" hint="留空跟随全局路由">
                <Input value={modelPref} onChange={(e) => setModelPref(e.target.value)} placeholder="如 deepseek-chat" />
              </FormField>
              <Button size="sm" onClick={() => void save()} disabled={saving}>
                <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存配置（建新版本）'}
              </Button>
            </DrawerSection>
            <DrawerSection title="版本历史（运行固定启动版本）">
              {detail.versions.length === 0 ? (
                <EmptyState title="暂无保存版本" description="当前为权限域默认配置（v0）；保存一次白名单后这里会出现版本记录" />
              ) : (
                <DataTable
                  data={detail.versions}
                  getRowId={(v) => String(v.version)}
                  enableSearch={false}
                  emptyText="暂无版本记录"
                  columns={[
                    { accessorKey: 'version', header: '版本', cell: ({ row }) => `v${row.original.version}` },
                    { accessorKey: 'created_at', header: '保存时间', cell: ({ row }) => fmtTime(row.original.created_at) },
                    { accessorKey: 'actor', header: '操作者' },
                    { accessorKey: 'summary', header: '变更摘要' },
                  ]}
                  renderExpanded={(v) => (
                    <DescriptionList items={[
                      { label: '工具白名单', value: v.tool_allowlist.join('、') || '无' },
                      { label: '模型偏好', value: v.model_pref || '跟随全局路由' },
                    ]} />
                  )}
                />
              )}
            </DrawerSection>
            <DrawerSection title="单 Agent 试运行（与正式运行同策略）">
              <p className="flex items-start gap-1 text-xs leading-5 text-muted-foreground">
                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />{detail.policy_note}；试运行固定当前配置版本 v{detail.agent.current_version}。
              </p>
              {detail.triable_tools.length === 0 ? (
                <div className="space-y-3">
                  <Alert>
                    <AlertTitle>当前无可试运行工具</AlertTitle>
                    <AlertDescription>该 Agent 的有效工具均未启用、不在权限域、本地不可执行或有外部副作用。可点击试运行查看后端的诚实返回，或先在白名单中启用只读工具。</AlertDescription>
                  </Alert>
                  <ArgsTryPanel defaultArgs="{}" runLabel="试运行（查看诚实返回）"
                    onRun={() => rdApi.agentTry(detail.agent.id, {})} />
                </div>
              ) : (
                <div className="space-y-3">
                  <FormField label="试运行工具（只读/本地确定性工具）">
                    <Select value={tryToolName} onValueChange={setTryToolName}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {detail.triable_tools.map((t) => (
                          <SelectItem key={t.name} value={t.name}>{t.name} · {t.description}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </FormField>
                  {tryTool && (
                    <ArgsTryPanel key={tryTool.name}
                      defaultArgs={JSON.stringify(tryTool.sample_args, null, 2)}
                      onRun={(args) => rdApi.agentTry(detail.agent.id, { tool: tryTool.name, args })} />
                  )}
                </div>
              )}
            </DrawerSection>
            <DrawerSection title="最近运行记录">
              {detail.recent_runs.length === 0 ? (
                <EmptyState title="暂无运行记录" description="该 Agent 参与分析或试运行后会出现真实记录" />
              ) : (
                <DataTable
                  data={detail.recent_runs}
                  getRowId={(r) => text(r.run_id)}
                  enableSearch={false}
                  emptyText="暂无运行记录"
                  columns={[
                    { accessorKey: 'run_id', header: '运行 ID' },
                    { accessorKey: 'kind', header: '类型' },
                    { accessorKey: 'agent_version', header: '固定版本', cell: ({ row }) => row.original.agent_version === null || row.original.agent_version === undefined ? '-' : `v${text(row.original.agent_version)}` },
                    { accessorKey: 'events', header: '事件数' },
                    { accessorKey: 'status', header: '状态', cell: ({ row }) => text(row.original.status) },
                    { accessorKey: 'last_at', header: '最近活动', cell: ({ row }) => fmtTime(text(row.original.last_at)) },
                  ]}
                />
              )}
              <p className="text-xs leading-5 text-muted-foreground">指标口径：{detail.metrics_basis}</p>
            </DrawerSection>
          </>
        )}
      </DetailDrawer>
    </div>
  );
}

// ---------------- 工具目录 ----------------

export function ToolsTab() {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const toolsQuery = useQuery({
    queryKey: ['admin', 'tools', q, status],
    queryFn: () => rdApi.tools(q, status === 'all' ? '' : status),
  });
  const tools = {
    data: toolsQuery.data ?? null,
    loading: toolsQuery.isPending,
    error: toolsQuery.error ? friendlyError(toolsQuery.error, '工具目录加载失败') : '',
    reload: async () => { await toolsQuery.refetch(); },
  };
  // Agent 治理同步：工具治理元数据（副作用/风险/审批/运行引用）
  const governanceQuery = useQuery({
    queryKey: ['admin', 'tool-governance'],
    queryFn: () => agentAdminApi.toolGovernance(),
  });
  const governance = {
    data: governanceQuery.data ?? null,
    loading: governanceQuery.isPending,
    error: governanceQuery.error ? friendlyError(governanceQuery.error, '工具治理数据加载失败') : '',
    reload: async () => { await governanceQuery.refetch(); },
  };
  const govByName = useMemo(() => Object.fromEntries(
    (governance.data?.items ?? []).map((t) => [t.name, t])),
    [governance.data]);
  const [selected, setSelected] = useState<ToolItem | null>(null);
  const [detail, setDetail] = useState<ToolDetail | null>(null);

  // 批 6：详情改 query（key 带工具名，选中后启用）；失败走 toast 友好文案（原口径）。
  const [detailName, setDetailName] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'tool-detail', detailName],
    queryFn: () => rdApi.toolDetail(detailName),
    enabled: Boolean(detailName),
  });
  const detailLoading = Boolean(detailName) && detailQuery.isFetching;
  useEffect(() => { if (detailQuery.data) setDetail(detailQuery.data); }, [detailQuery.data]);
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '工具详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = async (tool: ToolItem) => {
    setSelected(tool);
    setDetail(null);
    if (tool.name === detailName) { await detailQuery.refetch(); return; }
    setDetailName(tool.name);
  };

  if (tools.loading && !tools.data) return <LoadingState label="正在加载工具目录…" variant="table" />;
  if (tools.error && !tools.data) return <ErrorState text={tools.error} onRetry={() => void tools.reload()} />;
  const items = tools.data?.items ?? [];
  const totalCalls = items.reduce((sum, t) => sum + t.call_count, 0);

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-4">
        <MetricCard title="工具总数" value={items.length} hint="内置 API / 连接器 MCP / 国内 MCP" icon={<Wrench />} />
        <MetricCard title="真实调用次数" value={totalCalls} hint="来自 tool_audit 审计记录" />
        <MetricCard title="健康工具" value={items.filter((t) => t.health === 'healthy').length} tone="success" hint="错误率 ≤50% 且有调用记录" />
        <MetricCard title="副作用未标注" value={governance.data?.unannotated ?? '-'}
          tone={(governance.data?.unannotated ?? 0) > 0 ? 'warning' : 'success'}
          hint="未显式标注 side_effect 的工具（推导值不冒充标注）" />
      </div>
      <SectionCard title="工具目录" description="点行进详情：最近调用审计与试调用；健康/延迟/错误率均来自真实审计">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={tools.data?.total ?? items.length}
          onRefresh={() => void tools.reload()} placeholder="搜索工具名/服务器"
          statusOptions={[
            { value: 'all', label: '全部健康状态' }, { value: 'healthy', label: '健康' },
            { value: 'degraded', label: '降级' }, { value: 'no_data', label: '暂无记录' },
            { value: 'needs_key', label: '待配置密钥' }, { value: 'needs_config', label: '待配置' }]} />
        <DataTable
          data={items}
          getRowId={(t) => t.name}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的工具，请调整搜索或状态筛选' : '暂无工具'}
          onRowClick={(t) => void openDetail(t)}
          columns={[
            { accessorKey: 'name', header: '工具', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.name}</p>
              <p className="text-xs text-muted-foreground">{row.original.server_name} · {CATEGORY_LABELS[row.original.category] ?? row.original.category}</p></div>) },
            { id: 'side_effect', header: '副作用', cell: ({ row }) => (
              <span title={govByName[row.original.name]?.side_effect_label ?? '未标注'}>
                <SideEffectBadge gov={govByName[row.original.name]} />
              </span>) },
            { id: 'risk', header: '风险', cell: ({ row }) => {
              const g = govByName[row.original.name];
              if (!g || !g.risk_annotated) return '未标注';
              return g.risk_label;
            } },
            { id: 'approval', header: '审批要求', cell: ({ row }) => (
              govByName[row.original.name]?.approval_required
                ? <Badge variant="warning">须人工审批</Badge> : '—') },
            { id: 'scope', header: '权限域', cell: ({ row }) => (
              govByName[row.original.name]?.permission_scope.join('、')
              || row.original.permission_scope.join('、') || '不限') },
            { id: 'run_refs', header: '运行引用', cell: ({ row }) => {
              const g = govByName[row.original.name];
              if (!g) return '暂无数据';
              return `${g.run_ref_count} 次执行 · ${g.run_count} 个运行`;
            } },
            { accessorKey: 'health', header: '健康', cell: ({ row }) => statusBadge(row.original.health) },
            { accessorKey: 'enabled', header: '启用/授权', cell: ({ row }) => (
              <span className="flex flex-wrap gap-1">
                {statusBadge(row.original.enabled ? 'enabled' : 'disabled')}
                {row.original.authorized ? <Badge variant="success">已授权</Badge> : <Badge variant="warning">未授权</Badge>}
              </span>) },
            { accessorKey: 'call_count', header: '调用次数' },
            { accessorKey: 'error_rate', header: '错误率', cell: ({ row }) => percent(row.original.error_rate) },
            { accessorKey: 'avg_latency_ms', header: '平均延迟', cell: ({ row }) => row.original.avg_latency_ms === null ? '-' : `${row.original.avg_latency_ms} ms` },
            { accessorKey: 'last_called_at', header: '最近调用', cell: ({ row }) => fmtTime(row.original.last_called_at) },
          ]}
        />
        <p className="mt-2 text-xs leading-5 text-muted-foreground">指标口径：{tools.data?.metrics_basis ?? '统计来自 tool_audit 真实记录'}</p>
      </SectionCard>
      <DetailDrawer open={selected !== null} onClose={() => setSelected(null)}
        title={selected ? `工具 · ${selected.name}` : '工具'}
        description={selected?.description}>
        {detailLoading || !detail ? <LoadingState label="正在加载工具详情…" variant="list" /> : (
          <>
            <DescriptionList items={[
              { label: '所属服务器', value: detail.tool.server_name },
              { label: '健康', value: statusBadge(detail.tool.health) },
              { label: '启用状态', value: statusBadge(detail.tool.enabled ? 'enabled' : 'disabled') },
              { label: '授权状态', value: detail.tool.authorized ? <Badge variant="success">已授权</Badge> : <Badge variant="warning">未授权</Badge> },
              { label: '权限域', value: detail.tool.permission_scope.join('、') || '不限' },
              { label: '副作用', value: (() => {
                const g = govByName[detail.tool.name];
                return g ? (
                  <span className="flex items-center gap-2">
                    <SideEffectBadge gov={g} />
                    <span className="text-xs text-muted-foreground">{g.side_effect_label}</span>
                  </span>) : '未标注';
              })() },
              { label: '风险等级', value: govByName[detail.tool.name]?.risk_annotated
                ? govByName[detail.tool.name].risk_label : '未标注' },
              { label: '审批要求', value: govByName[detail.tool.name]?.approval_required
                ? '执行前须人工批准' : '无审批门（仍受权限域与预算约束）' },
              { label: '运行引用', value: (() => {
                const g = govByName[detail.tool.name];
                if (!g) return '暂无数据';
                const statuses = Object.entries(g.execution_statuses)
                  .map(([k, v]) => `${k} ${v}`).join('、');
                return `${g.run_ref_count} 次执行 · ${g.run_count} 个运行`
                  + (g.last_run_at ? ` · 最近 ${fmtTime(g.last_run_at)}` : '')
                  + (statuses ? `（${statuses}）` : '');
              })() },
              { label: '幂等/审计', value: `${detail.tool.idempotent ? '幂等写' : '读工具'} · ${detail.tool.audit ? '审计留痕' : '无审计'}` },
              { label: '超时/重试', value: `${detail.tool.timeout_s ?? '-'}s / ${detail.tool.max_retries ?? '-'} 次` },
              { label: '调用/错误率', value: `${detail.tool.call_count} 次 · ${percent(detail.tool.error_rate)}` },
              { label: '平均延迟', value: detail.tool.avg_latency_ms === null ? '-' : `${detail.tool.avg_latency_ms} ms` },
              { label: '最近调用', value: fmtTime(detail.tool.last_called_at) },
            ]} />
            <p className="text-xs leading-5 text-muted-foreground">指标口径：{detail.metrics_basis}</p>
            <DrawerSection title="入参 schema"><JsonBlock value={detail.tool.input_schema} /></DrawerSection>
            <DrawerSection title="试调用（与正式运行同策略）">
              <ArgsTryPanel key={detail.tool.name}
                defaultArgs={JSON.stringify(detail.sample_args, null, 2)}
                onRun={(args) => rdApi.toolTry(detail.tool.name, args)}
                runLabel="执行试调用" />
            </DrawerSection>
            <DrawerSection title="最近调用审计">
              {detail.recent_calls.length === 0 ? (
                <EmptyState title="暂无调用记录" description="试调用一次后，这里会出现真实审计记录" />
              ) : (
                <DataTable
                  data={detail.recent_calls}
                  getRowId={(c, i) => `${text(c.run_id)}-${i}`}
                  enableSearch={false}
                  emptyText="暂无调用记录"
                  columns={[
                    { accessorKey: 'created_at', header: '时间', cell: ({ row }) => fmtTime(text(row.original.created_at)) },
                    { accessorKey: 'agent', header: 'Agent' },
                    { accessorKey: 'outcome', header: '结果' },
                    { accessorKey: 'retries', header: '重试' },
                    { accessorKey: 'duration_ms', header: '耗时', cell: ({ row }) => `${text(row.original.duration_ms)} ms` },
                    { accessorKey: 'run_id', header: '运行 ID' },
                  ]}
                />
              )}
            </DrawerSection>
          </>
        )}
      </DetailDrawer>
    </div>
  );
}

// ---------------- Prompt 模板库 ----------------

export function PromptsTab() {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const promptsQuery = useQuery({
    queryKey: ['admin', 'prompts', q, status],
    queryFn: () => rdApi.prompts(q, status === 'all' ? '' : status),
  });
  const prompts = {
    data: promptsQuery.data ?? null,
    loading: promptsQuery.isPending,
    error: promptsQuery.error ? friendlyError(promptsQuery.error, 'Prompt 模板加载失败') : '',
    reload: async () => { await promptsQuery.refetch(); },
  };
  const [selected, setSelected] = useState<PromptItem | null>(null);
  const [detail, setDetail] = useState<PromptDetail | null>(null);
  const [form, setForm] = useState({ scene: 'general', name: '', template: '' });
  const [saving, setSaving] = useState(false);
  const [vars, setVars] = useState<Record<string, string>>({});
  const [preview, setPreview] = useState<Record<string, unknown> | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [createForm, setCreateForm] = useState({ id: '', scene: 'general', name: '', template: '' });
  const [creating, setCreating] = useState(false);

  // 批 6：详情改 query（key 带模板 id，选中后启用）；数据到达后同步表单/变量编辑态（原 openDetail 口径）。
  const [detailId, setDetailId] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'prompt-detail', detailId],
    queryFn: () => rdApi.promptDetail(detailId),
    enabled: Boolean(detailId),
  });
  const detailLoading = Boolean(detailId) && detailQuery.isFetching;
  useEffect(() => {
    if (!detailQuery.data) return;
    const d = detailQuery.data;
    setDetail(d);
    setForm({ scene: d.prompt.scene, name: d.prompt.name, template: d.prompt.template });
    setVars(Object.fromEntries(d.prompt.variables.map((v) => [v, ''])));
  }, [detailQuery.data]);
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '模板详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = async (p: PromptItem) => {
    setSelected(p);
    setDetail(null);
    setPreview(null);
    if (p.id === detailId) { await detailQuery.refetch(); return; }
    setDetailId(p.id);
  };

  const save = async () => {
    if (!selected) return;
    if (!form.name.trim() || !form.template.trim()) { toast.error('模板名称与内容不能为空'); return; }
    setSaving(true);
    try {
      const r = await rdApi.promptUpdate(selected.id, form);
      toast.success(`模板已更新到 v${r.prompt.version}（旧版本已入历史）`);
      await prompts.reload();
      await openDetail(r.prompt);
    } catch (err) {
      toast.error(friendlyError(err, '模板保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const create = async () => {
    if (!createForm.name.trim() || !createForm.template.trim()) { toast.error('模板名称与内容不能为空'); return; }
    setCreating(true);
    try {
      const r = await rdApi.promptCreate(createForm);
      toast.success(`模板 ${r.prompt.name} 已创建`);
      setCreateForm({ id: '', scene: 'general', name: '', template: '' });
      await prompts.reload();
      await openDetail(r.prompt);
    } catch (err) {
      toast.error(friendlyError(err, '模板创建失败'));
    } finally {
      setCreating(false);
    }
  };

  const runPreview = async (runLlm: boolean) => {
    if (!selected) return;
    setPreviewing(true);
    try {
      setPreview(await rdApi.promptPreview(selected.id, vars, runLlm));
    } catch (err) {
      toast.error(friendlyError(err, '预览失败'));
    } finally {
      setPreviewing(false);
    }
  };

  if (prompts.loading && !prompts.data) return <LoadingState label="正在加载 Prompt 模板…" variant="table" />;
  if (prompts.error && !prompts.data) return <ErrorState text={prompts.error} onRetry={() => void prompts.reload()} />;
  const items = prompts.data?.items ?? [];
  const missingVars = Array.isArray(preview?.missing_variables)
    ? (preview.missing_variables as string[]) : [];

  return (
    <div className="space-y-4">
      <SectionCard title="模板库" description="点行进详情：变量/版本历史/编辑，详情内可预览试运行">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={prompts.data?.total ?? items.length}
          onRefresh={() => void prompts.reload()} placeholder="搜索模板名/场景"
          statusOptions={[
            { value: 'all', label: '全部来源' }, { value: 'default', label: '系统默认' },
            { value: 'user', label: '用户创建' }]} />
        <DataTable
          data={items}
          getRowId={(p) => p.id}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的模板，请调整搜索或状态筛选' : '暂无模板'}
          onRowClick={(p) => void openDetail(p)}
          columns={[
            { accessorKey: 'name', header: '模板', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.name} <span className="text-xs text-muted-foreground">v{row.original.version}</span>
              {row.original.is_default && <Badge variant="muted" className="ml-2">系统默认</Badge>}</p>
              <p className="text-xs text-muted-foreground">{row.original.scene} · 变量：{row.original.variables.join('、') || '无'}</p></div>) },
            { accessorKey: 'updated_at', header: '更新时间', cell: ({ row }) => fmtTime(row.original.updated_at) },
          ]}
        />
      </SectionCard>
      <SectionCard title="新建模板" description="变量用 {{变量名}} 占位，保存时自动提取">
        <div className="grid gap-3 md:grid-cols-3">
          <FormField label="模板 id" hint="可留空自动生成"><Input value={createForm.id} onChange={(e) => setCreateForm({ ...createForm, id: e.target.value })} /></FormField>
          <FormField label="场景"><Input value={createForm.scene} onChange={(e) => setCreateForm({ ...createForm, scene: e.target.value })} placeholder="selection / support / hotspot…" /></FormField>
          <FormField label="名称"><Input value={createForm.name} onChange={(e) => setCreateForm({ ...createForm, name: e.target.value })} /></FormField>
        </div>
        <FormField label="模板内容"><Textarea value={createForm.template} onChange={(e) => setCreateForm({ ...createForm, template: e.target.value })} rows={4} /></FormField>
        <Button className="mt-3" size="sm" onClick={() => void create()} disabled={creating}>
          <Plus className="mr-1 h-3.5 w-3.5" />{creating ? '创建中…' : '创建模板'}
        </Button>
      </SectionCard>
      <DetailDrawer open={selected !== null} onClose={() => setSelected(null)}
        title={selected ? `模板 · ${selected.name}` : '模板'}
        description={selected ? `场景 ${selected.scene} · v${selected.version}` : undefined}>
        {detailLoading || !detail ? <LoadingState label="正在加载模板详情…" variant="list" /> : (
          <>
            <DescriptionList items={[
              { label: '当前版本', value: `v${detail.prompt.version}` },
              { label: '来源', value: detail.prompt.is_default ? '系统默认（可编辑）' : '用户创建' },
              { label: '变量', value: detail.variable_details.map((v) => `${v.name}×${v.occurrences}`).join('、') || '无' },
              { label: '最近更新', value: `${fmtTime(detail.prompt.updated_at)} · ${detail.prompt.updated_by ?? '-'}` },
            ]} />
            <DrawerSection title="编辑模板（保存后版本 +1，旧版本入历史）">
              <div className="grid gap-3 md:grid-cols-2">
                <FormField label="场景"><Input value={form.scene} onChange={(e) => setForm({ ...form, scene: e.target.value })} /></FormField>
                <FormField label="名称"><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></FormField>
              </div>
              <FormField label="模板内容"><Textarea value={form.template} onChange={(e) => setForm({ ...form, template: e.target.value })} rows={6} /></FormField>
              <Button size="sm" onClick={() => void save()} disabled={saving}>
                <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存模板'}
              </Button>
            </DrawerSection>
            <DrawerSection title="变量填充预览试运行">
              <p className="flex items-start gap-1 text-xs leading-5 text-muted-foreground">
                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />{detail.policy_note}
              </p>
              <div className="grid gap-3 md:grid-cols-2">
                {detail.prompt.variables.map((v) => (
                  <FormField key={v} label={v}>
                    <Input value={vars[v] ?? ''} onChange={(e) => setVars({ ...vars, [v]: e.target.value })} />
                  </FormField>
                ))}
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={() => void runPreview(false)} disabled={previewing}>
                  <Wand2 className="mr-1 h-3.5 w-3.5" />渲染预览
                </Button>
                <Button size="sm" onClick={() => void runPreview(true)} disabled={previewing}>
                  <Sparkles className="mr-1 h-3.5 w-3.5" />LLM 试运行
                </Button>
              </div>
              {preview && (
                <div className="space-y-2">
                  {missingVars.length > 0 && (
                    <Alert><AlertTitle>变量未填齐</AlertTitle>
                      <AlertDescription>缺少：{missingVars.join('、')}（渲染结果保留占位符）</AlertDescription></Alert>
                  )}
                  <JsonBlock value={text(preview.rendered)} />
                  <p className="text-xs text-muted-foreground">{text(preview.llm_note)}</p>
                  {Boolean(preview.llm_output) && <JsonBlock value={text(preview.llm_output)} />}
                </div>
              )}
            </DrawerSection>
            <DrawerSection title="版本历史">
              {detail.history.length === 0 ? (
                <EmptyState title="暂无历史版本" description="更新模板后，被替换的旧版本会出现在这里" />
              ) : (
                <DataTable
                  data={detail.history}
                  getRowId={(h) => String(h.version)}
                  enableSearch={false}
                  emptyText="暂无历史版本"
                  columns={[
                    { accessorKey: 'version', header: '版本', cell: ({ row }) => `v${row.original.version}` },
                    { accessorKey: 'created_at', header: '被替换时间', cell: ({ row }) => fmtTime(row.original.created_at) },
                    { accessorKey: 'actor', header: '操作者' },
                    { accessorKey: 'name', header: '名称' },
                  ]}
                  renderExpanded={(h) => <JsonBlock value={h.template} />}
                />
              )}
            </DrawerSection>
          </>
        )}
      </DetailDrawer>
    </div>
  );
}

// ---------------- 工作流 ----------------

export function WorkflowsTab() {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const workflowsQuery = useQuery({
    queryKey: ['admin', 'workflows', q, status],
    queryFn: () => rdApi.workflows(q, status === 'all' ? '' : status),
  });
  const workflows = {
    data: workflowsQuery.data ?? null,
    loading: workflowsQuery.isPending,
    error: workflowsQuery.error ? friendlyError(workflowsQuery.error, '工作流列表加载失败') : '',
    reload: async () => { await workflowsQuery.refetch(); },
  };
  const [selected, setSelected] = useState<WorkflowItem | null>(null);
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [params, setParams] = useState({ category: '', market: 'both', budget_cny: '10000' });
  const [triggering, setTriggering] = useState('');
  const [lastResult, setLastResult] = useState<Record<string, unknown> | null>(null);

  // 批 6：详情改 query（key 带工作流 id，选中后启用）；失败走 toast 友好文案（原口径）。
  const [detailId, setDetailId] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'workflow-detail', detailId],
    queryFn: () => rdApi.workflowDetail(detailId),
    enabled: Boolean(detailId),
  });
  const detailLoading = Boolean(detailId) && detailQuery.isFetching;
  useEffect(() => { if (detailQuery.data) setDetail(detailQuery.data); }, [detailQuery.data]);
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '工作流详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = async (w: WorkflowItem) => {
    setSelected(w);
    setDetail(null);
    setLastResult(null);
    if (w.id === detailId) { await detailQuery.refetch(); return; }
    setDetailId(w.id);
  };

  const trigger = async (w: WorkflowItem) => {
    setTriggering(w.id);
    try {
      const body: Record<string, unknown> = w.id === 'selection-pipeline'
        ? { category: params.category.trim(), market: params.market, budget_cny: Number(params.budget_cny) || 10000 }
        : {};
      const r = await rdApi.workflowTrigger(w.id, body);
      setLastResult(r);
      toast.success(`工作流「${w.name}」已触发`);
      await workflows.reload();
      if (selected?.id === w.id) {
        // 批 6：触发后详情刷新走 detailQuery.refetch（原为命令式重拉详情）。
        await detailQuery.refetch();
      }
    } catch (err) {
      toast.error(friendlyError(err, '工作流触发失败'));
    } finally {
      setTriggering('');
    }
  };

  if (workflows.loading && !workflows.data) return <LoadingState label="正在加载工作流…" variant="table" />;
  if (workflows.error && !workflows.data) return <ErrorState text={workflows.error} onRetry={() => void workflows.reload()} />;
  const items = workflows.data?.items ?? [];

  return (
    <div className="space-y-4">
      <SectionCard title="工作流" description="点行进详情：链路视图/触发与运行状态，详情内可手动触发">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={workflows.data?.total ?? items.length}
          onRefresh={() => void workflows.reload()} placeholder="搜索工作流"
          statusOptions={[
            { value: 'all', label: '全部类型' }, { value: 'automation', label: '自动化任务' },
            { value: 'pipeline', label: '业务流水线' }, { value: 'business', label: '业务闭环' }]} />
        <DataTable
          data={items}
          getRowId={(w) => w.id}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的工作流，请调整搜索或状态筛选' : '暂无工作流'}
          onRowClick={(w) => void openDetail(w)}
          columns={[
            { accessorKey: 'name', header: '工作流', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.name}</p>
              <p className="text-xs text-muted-foreground">{row.original.kind} · {row.original.trigger_mode}{row.original.schedule ? ` · ${row.original.schedule}` : ''}</p></div>) },
            { accessorKey: 'enabled', header: '调度', cell: ({ row }) => row.original.enabled ? '已启用' : '已停用' },
            { accessorKey: 'last_run', header: '最近运行', cell: ({ row }) => {
              const lr = row.original.last_run;
              if (!lr) return '未运行';
              return <span>{statusBadge(text(lr.status))} <span className="text-xs text-muted-foreground">{fmtTime(text(lr.finished_at ?? lr.updated_at))}</span></span>;
            } },
            { id: 'trigger', header: '触发', cell: ({ row }) => (
              <span onClick={stop}><Button size="sm" variant="outline" disabled={triggering === row.original.id}
                onClick={() => void trigger(row.original)}>
                <Play className="mr-1 h-3.5 w-3.5" />{triggering === row.original.id ? '运行中…' : '立即触发'}
              </Button></span>) },
          ]}
        />
      </SectionCard>
      <DetailDrawer open={selected !== null} onClose={() => setSelected(null)}
        title={selected ? `工作流 · ${selected.name}` : '工作流'}
        description={selected?.note}>
        {detailLoading || !detail ? <LoadingState label="正在加载工作流详情…" variant="list" /> : (
          <>
            <DescriptionList items={[
              { label: '类型', value: detail.workflow.kind },
              { label: '触发方式', value: `${detail.workflow.trigger_mode}${detail.workflow.schedule ? ` · ${detail.workflow.schedule}` : ''}` },
              { label: '调度', value: detail.workflow.enabled ? '已启用' : '已停用' },
              { label: '触发参数', value: detail.workflow.trigger_params.join('、') || '无' },
              { label: '审批门', value: detail.gates.join('、') || '无' },
            ]} />
            <DrawerSection title="链路视图">
              <div className="flex flex-wrap items-center gap-1.5">
                {detail.chain.map((c, i) => (
                  <span key={c.index} className="flex items-center gap-1.5">
                    {i > 0 && <ArrowRight className="h-3.5 w-3.5 text-muted-foreground" />}
                    <Badge variant="muted">{c.index}. {c.step}</Badge>
                  </span>
                ))}
              </div>
              {detail.gates.length > 0 && (
                <p className="text-xs text-muted-foreground">人工审批门：{detail.gates.join(' → ')}（审批在运营端完成，触发不自动批准）</p>
              )}
              <p className="text-xs leading-5 text-muted-foreground">{detail.note}</p>
            </DrawerSection>
            <DrawerSection title="手动触发">
              {detail.workflow.id === 'selection-pipeline' && (
                <div className="grid gap-3 md:grid-cols-3">
                  <FormField label="品类/关键词"><Input value={params.category} onChange={(e) => setParams({ ...params, category: e.target.value })} placeholder="如：宠物用品" /></FormField>
                  <FormField label="市场">
                    <Select value={params.market} onValueChange={(v) => setParams({ ...params, market: v })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="both">双市场</SelectItem>
                        <SelectItem value="domestic">国内</SelectItem>
                        <SelectItem value="cross_border">跨境</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="预算（元）"><Input value={params.budget_cny} onChange={(e) => setParams({ ...params, budget_cny: e.target.value })} inputMode="numeric" /></FormField>
                </div>
              )}
              <Button size="sm" onClick={() => void trigger(detail.workflow)} disabled={triggering === detail.workflow.id}>
                <Play className="mr-1 h-3.5 w-3.5" />{triggering === detail.workflow.id ? '运行中…' : '立即触发'}
              </Button>
              {lastResult && <JsonBlock value={lastResult} />}
            </DrawerSection>
            <DrawerSection title="运行历史">
              {detail.runs.length === 0 ? (
                <EmptyState title="暂无运行记录" description="手动触发或调度运行后，这里会出现真实记录" />
              ) : (
                <DataTable
                  data={detail.runs}
                  getRowId={(r, i) => `${text(r.id ?? r.pipeline_id)}-${i}`}
                  enableSearch={false}
                  emptyText="暂无运行记录"
                  columns={[
                    { accessorKey: 'status', header: '状态', cell: ({ row }) => statusBadge(text(row.original.status)) },
                    { id: 'time', header: '时间', cell: ({ row }) => fmtTime(text(row.original.finished_at ?? row.original.updated_at ?? row.original.started_at)) },
                    { id: 'rid', header: '记录 ID', cell: ({ row }) => text(row.original.id ?? row.original.pipeline_id) },
                    { id: 'extra', header: '摘要', cell: ({ row }) => text(row.original.category ?? row.original.current_gate ?? row.original.task) },
                  ]}
                  renderExpanded={(r) => <JsonBlock value={r} />}
                />
              )}
            </DrawerSection>
          </>
        )}
      </DetailDrawer>
    </div>
  );
}

// ---------------- 用量页 ----------------

export function UsageTab() {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const usageQuery = useQuery({
    queryKey: ['admin', 'platform-usage', q, status],
    queryFn: () => rdApi.usage(q, status === 'all' ? '' : status),
  });
  const usage = {
    data: usageQuery.data ?? null,
    loading: usageQuery.isPending,
    error: usageQuery.error ? friendlyError(usageQuery.error, '用量数据加载失败') : '',
    reload: async () => { await usageQuery.refetch(); },
  };

  if (usage.loading && !usage.data) return <LoadingState label="正在加载用量…" variant="kpi" />;
  if (usage.error && !usage.data) return <ErrorState text={usage.error} onRetry={() => void usage.reload()} />;
  const data = usage.data;
  if (!data) return null;
  const t = data.totals;

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-4">
        <MetricCard title="LLM 调用" value={t.llm_calls} hint="llm_usage 台账记录数" icon={<Gauge />} />
        <MetricCard title="Token（入/出）" value={`${t.tokens_in} / ${t.tokens_out}`} hint="台账累计" />
        <MetricCard title="费用" value={`¥${t.cost_cny.toFixed(4)}`} hint={`USD ${t.cost_usd.toFixed(4)}`} />
        <MetricCard title="工具调用" value={t.tool_calls} hint="tool_audit 累计" />
      </div>
      <p className="text-xs leading-5 text-muted-foreground">统计口径：{data.metrics_basis}。{data.note}</p>
      {t.llm_calls === 0 && (
        <EmptyState title="暂无 LLM 用量记录" description="当前为规则引擎模式或尚未产生模型调用；配置 LLM 并产生真实调用后，这里会出现按 Agent/模型的归集" />
      )}
      <SectionCard title="按 Agent 归集" description="含状态、模型与最后使用时间；无记录标「暂无记录」">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={data.by_agent.length}
          onRefresh={() => void usage.reload()} placeholder="搜索 Agent"
          statusOptions={[
            { value: 'all', label: '全部状态' }, { value: 'active', label: '有使用记录' },
            { value: 'no_data', label: '暂无记录' }]} />
        <DataTable
          data={data.by_agent}
          getRowId={(a) => a.agent}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的 Agent，请调整搜索或状态筛选' : '暂无 Agent'}
          columns={[
            { accessorKey: 'agent', header: 'Agent' },
            { accessorKey: 'status', header: '状态', cell: ({ row }) => statusBadge(row.original.status) },
            { accessorKey: 'calls', header: '调用量' },
            { id: 'tokens', header: 'Token 入/出', cell: ({ row }) => `${row.original.tokens_in} / ${row.original.tokens_out}` },
            { id: 'cost', header: '费用', cell: ({ row }) => `¥${row.original.cost_cny.toFixed(4)}` },
            { accessorKey: 'models', header: '模型', cell: ({ row }) => row.original.models.join('、') || '-' },
            { accessorKey: 'last_used_at', header: '最后使用', cell: ({ row }) => fmtTime(row.original.last_used_at) },
          ]}
        />
      </SectionCard>
      <SectionCard title="按模型归集">
        <DataTable
          data={data.by_model}
          getRowId={(m) => m.model}
          enableSearch={false}
          emptyText="暂无模型调用记录"
          columns={[
            { accessorKey: 'model', header: '模型' },
            { accessorKey: 'calls', header: '调用量' },
            { id: 'tokens', header: 'Token 入/出', cell: ({ row }) => `${row.original.tokens_in} / ${row.original.tokens_out}` },
            { id: 'cost', header: '费用', cell: ({ row }) => `¥${row.original.cost_cny.toFixed(4)}（USD ${row.original.cost_usd.toFixed(4)}）` },
            { accessorKey: 'last_used_at', header: '最后使用', cell: ({ row }) => fmtTime(row.original.last_used_at) },
          ]}
        />
      </SectionCard>
      <SectionCard title="按工具归集" description="调用量/错误率/延迟来自 tool_audit">
        <DataTable
          data={data.by_tool}
          getRowId={(x) => x.tool}
          enableSearch={false}
          emptyText="暂无工具"
          columns={[
            { accessorKey: 'tool', header: '工具', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.tool}</p><p className="text-xs text-muted-foreground">{row.original.server_name}</p></div>) },
            { accessorKey: 'status', header: '状态', cell: ({ row }) => statusBadge(row.original.status) },
            { accessorKey: 'calls', header: '调用量' },
            { accessorKey: 'error_rate', header: '错误率', cell: ({ row }) => percent(row.original.error_rate) },
            { accessorKey: 'avg_latency_ms', header: '平均延迟', cell: ({ row }) => row.original.avg_latency_ms === null ? '-' : `${row.original.avg_latency_ms} ms` },
            { accessorKey: 'last_used_at', header: '最后使用', cell: ({ row }) => fmtTime(row.original.last_used_at) },
          ]}
        />
      </SectionCard>
    </div>
  );
}

// ---------------- 配置状态中心 ----------------

export function ConfigTab({ onJumpTab }: { onJumpTab: (tab: string) => void }) {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const configQuery = useQuery({
    queryKey: ['admin', 'config-status', q, status],
    queryFn: () => rdApi.configStatus(q, status === 'all' ? '' : status),
  });
  const config = {
    data: configQuery.data ?? null,
    loading: configQuery.isPending,
    error: configQuery.error ? friendlyError(configQuery.error, '配置状态加载失败') : '',
    reload: async () => { await configQuery.refetch(); },
  };

  const jump = (item: ConfigItem) => {
    if (item.entry.kind === 'platform_tab') {
      onJumpTab(item.entry.target);
      return;
    }
    window.location.hash = item.entry.target;
    window.location.reload();
  };

  if (config.loading && !config.data) return <LoadingState label="正在加载配置状态…" variant="list" />;
  if (config.error && !config.data) return <ErrorState text={config.error} onRetry={() => void config.reload()} />;
  const items = config.data?.items ?? [];
  const missing = items.filter((i) => i.status === 'needs_config').length;

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <MetricCard title="配置项" value={config.data?.total ?? items.length} hint="LLM/数据源/渠道/MCP" icon={<Settings2 />} />
        <MetricCard title="待配置" value={config.data?.needs_config_count ?? missing} tone="warning" hint="未配置项的影响见列表" />
        <MetricCard title="已配置" value={(config.data?.total ?? items.length) - (config.data?.needs_config_count ?? missing)} tone="success" hint="状态来自真实 env 核查" />
      </div>
      <SectionCard title="配置状态中心" description="集中暴露未配置项与各自影响；只显示 env 变量名，不显示密钥值">
        <ListToolbar q={q} setQ={setQ} status={status} setStatus={setStatus} total={items.length}
          onRefresh={() => void config.reload()} placeholder="搜索配置项"
          statusOptions={[
            { value: 'all', label: '全部状态' }, { value: 'needs_config', label: '待配置' },
            { value: 'configured', label: '已配置' }]} />
        <DataTable
          data={items}
          getRowId={(i) => i.key}
          enableSearch={false}
          emptyText={q || status !== 'all' ? '无符合筛选的配置项，请调整搜索或状态筛选' : '暂无配置项'}
          columns={[
            { accessorKey: 'name', header: '配置项', cell: ({ row }) => (
              <div><p className="font-medium">{row.original.name}</p>
              <p className="text-xs text-muted-foreground">{row.original.category} · {row.original.env_names.join('、')}</p></div>) },
            { accessorKey: 'status', header: '状态', cell: ({ row }) => statusBadge(row.original.status) },
            { accessorKey: 'impact', header: '未配置影响', cell: ({ row }) => (
              <span className="text-xs leading-5">{row.original.status === 'configured' ? '已配置，无降级影响' : row.original.impact}</span>) },
            { id: 'entry', header: '配置入口', cell: ({ row }) => (
              <Button size="sm" variant="outline" onClick={() => jump(row.original)}>
                <ExternalLink className="mr-1 h-3.5 w-3.5" />{row.original.entry.label}
              </Button>) },
          ]}
          renderExpanded={(i) => (
            <DescriptionList items={[
              { label: 'env 变量名', value: i.env_names.join('、') },
              { label: '状态明细', value: i.detail || '-' },
              { label: '未配置影响', value: i.impact, span: true },
            ]} />
          )}
        />
        <p className="mt-2 text-xs leading-5 text-muted-foreground">{config.data?.note}</p>
      </SectionCard>
    </div>
  );
}

// ---------------- 主组件 ----------------
