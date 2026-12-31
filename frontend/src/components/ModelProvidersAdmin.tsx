// 管理后台「模型配置」页（deep2-models L 线）。
// 流程：选提供商 → 填 key（密码框，保存后只显示脱敏尾号）→ 一键连接测试
// （中文错误分类+恢复动作）→ 选模型 → 按场景路由 → 成本按提供商归集。
// 无 key 时明示当前生效模式（规则模式/桥接），不抛原始异常。
// 导航接入（协调者合并）：AdminApp navGroups 增 { key:'models', label:'模型配置' }
// 并渲染 <ModelProvidersAdmin />；后端 main.py include model_providers_router。
import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import { CheckCircle2, KeyRound, PlugZap, RefreshCw, Save, Trash2, XCircle } from 'lucide-react';
import { friendlyError } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import {
  DescriptionList, EmptyState, ErrorState, FormField,
  LoadingState, MetricCard, PageShell, SectionCard, toast,
} from './shared';
import {
  modelProvidersApi, qoderPatConfigured, type CostsResponse, type PresetsResponse,
  type ProviderPreset, type StatusResponse, type TestResult,
} from '../api';
import ModelRoutingPanel, { ConnectionBadge, StreamTierBadge } from './ModelRoutingPanel';
import {
  agentAdminApi, confirmConfigImpact, opsRunUrl, RUN_STATUS_LABELS,
  type ModelUsageResp,
} from '../api';

const SOURCE_LABELS: Record<string, string> = {
  env: '环境变量', stored: '页面保存', none: '未配置', bridge: '桥接启用', cli: '本机 CLI 登录',
};

export default function ModelProvidersAdmin() {
  const [data, setData] = useState<PresetsResponse | null>(null);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [costs, setCosts] = useState<CostsResponse | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState('deepseek');
  const [apiKey, setApiKey] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [customModel, setCustomModel] = useState('');
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<TestResult | null>(null);
  const [routes, setRoutes] = useState<Record<string, { provider: string; model: string }>>({});
  const [search, setSearch] = useState('');
  // Agent 治理同步：模型版本运行引用（快照聚合）+ 本会话连接测试结果
  const [usage, setUsage] = useState<ModelUsageResp | null>(null);
  const [testResults, setTestResults] = useState<Record<string, TestResult>>({});
  const [expandedModel, setExpandedModel] = useState('');

  // quiet=true 时静默刷新（不整页闪 LoadingState，保留模型选择面板草稿与保存明示）
  const load = useCallback(async (quiet = false) => {
    if (!quiet) { setLoading(true); setError(''); }
    try {
      const [p, s, c] = await Promise.all([
        modelProvidersApi.presets(), modelProvidersApi.status(), modelProvidersApi.costs(),
      ]);
      setData(p); setStatus(s); setCosts(c); setRoutes(p.routes ?? {});
      // 运行引用为治理视图：加载失败不阻断模型配置主流程
      agentAdminApi.modelUsage().then(setUsage).catch(() => setUsage(null));
    } catch (e) {
      if (quiet) toast.error(friendlyError(e, '刷新失败，页面仍显示上次数据'));
      else setError(friendlyError(e));
    } finally { if (!quiet) setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // 模型选择面板「去配置」：选中提供商并滚到既有配置表单（填 Key 入口复用）
  const openProviderConfig = useCallback((providerId: string) => {
    setSelectedId(providerId);
    window.setTimeout(() => {
      document.getElementById('model-provider-config')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      document.getElementById('model-provider-api-key')?.focus({ preventScroll: true });
    }, 80);
  }, []);

  const selected: ProviderPreset | undefined = useMemo(
    () => data?.items.find((i) => i.id === selectedId), [data, selectedId]);

  useEffect(() => {
    if (!selected) return;
    setApiKey(''); setTestResult(null);
    setBaseUrl(selected.status.base_url || selected.base_url);
    setModel(selected.status.model || selected.models[0]?.id || '');
    setCustomModel('');
  }, [selectedId]); // eslint-disable-line react-hooks/exhaustive-deps

  const effectiveModel = customModel.trim() || model;

  // 模型版本运行引用（治理视图）：按 provider/model 匹配快照聚合组
  const usageFor = (provider: string, modelId?: string) => {
    const groups = (usage?.items ?? []).filter((g) =>
      g.recorded && g.provider === provider
      && (modelId === undefined || g.model === modelId));
    return {
      groups,
      runCount: groups.reduce((sum, g) => sum + g.run_count, 0),
      inFlight: groups.reduce((sum, g) => sum + g.in_flight_count, 0),
      credits: groups.reduce((sum, g) => sum + g.credits_used, 0),
      configVersions: [...new Set(groups.map((g) => g.config_version).filter(Boolean))],
    };
  };

  async function onTest() {
    if (!selected) return;
    setTesting(true); setTestResult(null);
    try {
      const r = await modelProvidersApi.test({
        provider: selected.id, api_key: apiKey || undefined,
        base_url: baseUrl || undefined, model: effectiveModel || undefined,
      });
      setTestResult(r);
      setTestResults((prev) => ({ ...prev, [selected.id]: r }));
    } catch (e) { toast(friendlyError(e)); }
    finally { setTesting(false); }
  }

  async function onSave() {
    if (!selected) return;
    // 保存前影响预检：明示只影响新运行，在途运行固定启动快照
    if (!await confirmConfigImpact({
      kind: 'model', target: selected.id,
      summary: `保存 ${selected.name} 配置（模型 ${effectiveModel}）`,
    })) return;
    try {
      const r = await modelProvidersApi.saveConfig({
        provider: selected.id, api_key: apiKey || undefined,
        base_url: baseUrl, model: effectiveModel,
      });
      toast(r.message); setApiKey(''); await load(true);
    } catch (e) { toast(friendlyError(e)); }
  }

  async function onClear() {
    if (!selected) return;
    if (!await confirmConfigImpact({
      kind: 'model', target: selected.id,
      summary: `清除 ${selected.name} 页面保存配置`,
    })) return;
    try {
      const r = await modelProvidersApi.clearConfig(selected.id);
      toast(r.message); await load(true);
    } catch (e) { toast(friendlyError(e)); }
  }

  async function onSaveRoutes() {
    if (!await confirmConfigImpact({
      kind: 'model', target: '', summary: '保存场景路由',
    })) return;
    try {
      const r = await modelProvidersApi.saveRoutes(routes);
      toast(r.message); await load(true);
    } catch (e) { toast(friendlyError(e)); }
  }

  if (loading) return <PageShell kicker="MODEL PROVIDERS" title="模型配置" description="" breadcrumb={['管理后台', '模型配置']} workflow=""><LoadingState /></PageShell>;
  if (error) return <PageShell kicker="MODEL PROVIDERS" title="模型配置" description="" breadcrumb={['管理后台', '模型配置']} workflow=""><ErrorState text={error} onRetry={() => void load()} /></PageShell>;
  if (!data) return <PageShell kicker="MODEL PROVIDERS" title="模型配置" description="" breadcrumb={['管理后台', '模型配置']} workflow=""><EmptyState title="暂无提供商预设" /></PageShell>;

  const filtered = data.items.filter((i) =>
    !search || i.name.includes(search) || i.id.includes(search) || i.category.includes(search));
  const configuredCount = data.items.filter((i) => i.status.configured).length;

  return (
    <PageShell kicker="MODEL PROVIDERS" subtitle="全平台模型接入：预设注册表经 LiteLLM 网关调用，密钥只存服务端" title="模型配置" description="全平台模型接入：预设注册表经 LiteLLM 网关调用，密钥只存服务端" breadcrumb={['管理后台', '模型配置']} workflow="选提供商 → 填 Key → 连接测试 → 场景路由">
      <div className="grid gap-6 md:grid-cols-4">
        <MetricCard title="当前生效模式" value={status?.effective_mode ?? '-'}
          hint={status?.llm.provider ? `${status.llm.provider} / ${status.llm.model ?? ''}` : '未配置 LLM 时为规则模式'} />
        <MetricCard title="提供商预设" value={String(data.counts?.providers ?? data.items.length)} hint={`代表模型 ${data.counts?.models ?? data.items.reduce((sum, i) => sum + (i.models?.length ?? 0), 0)} 个`} />
        <MetricCard title="已配置" value={String(configuredCount)} hint="env 或页面保存均可" />
        <MetricCard title="密钥存储" value={data.encryption === 'fernet' ? 'Fernet 加密' : '600 权限文件'}
          hint="永不回显明文，仅脱敏尾号" />
      </div>

      {status && !status.llm.enabled && (
        <Alert>
          <AlertTitle>当前为规则模式（未配置 LLM）</AlertTitle>
          <AlertDescription>
            深度分析/客服/物料将由确定性规则服务处理并明示降级。在下方选一家提供商填入 API Key 并通过连接测试后，
            保存场景路由即可切换为 LLM 模式；所有者也可启用 Muse 桥接过渡。
          </AlertDescription>
        </Alert>
      )}

      <div id="model-routing-panel" className="scroll-mt-4">
        <ModelRoutingPanel
          data={data}
          status={status}
          onConfigure={openProviderConfig}
          onSaved={() => load(true)}
        />
      </div>

      <SectionCard title="选择提供商">
        <div className="mb-3 flex items-center gap-2">
          <Input placeholder="搜索提供商（名称/分类）" value={search}
            onChange={(e) => setSearch(e.target.value)} className="max-w-xs" />
          <Button variant="outline" size="sm" onClick={() => void load(true)}><RefreshCw className="mr-1 h-4 w-4" />刷新</Button>
        </div>
        <div className="grid gap-2 md:grid-cols-3">
          {filtered.map((p) => (
            <button key={p.id} onClick={() => setSelectedId(p.id)}
              className={`bx-card p-5 text-left ${p.id === selectedId ? 'border-primary ring-1 ring-primary' : ''}`}>
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium">{p.name}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <StreamTierBadge preset={p} />
                  <ConnectionBadge preset={p} />
                </span>
              </div>
              <div className="mt-1 text-xs text-muted-foreground">
                {p.category} · LiteLLM {p.litellm_prefix}/ · {p.models.length} 个代表模型
                {p.id === 'qoder'
                  ? ` · PAT 个人令牌：${qoderPatConfigured(p) ? '已配置' : '未配置'}（令牌不回显）`
                  : p.status.key_masked && ` · ${p.status.key_masked}（${SOURCE_LABELS[p.status.key_source] ?? p.status.key_source}）`}
              </div>
              <div className="mt-1 text-xs text-muted-foreground">
                实际生效版本：{p.status.model || '未配置模型'}
                {usageFor(p.id).configVersions.length > 0
                  && `（配置版本 ${usageFor(p.id).configVersions.join('、')}）`}
                {' · '}测试结果：{testResults[p.id]
                  ? (testResults[p.id].ok ? '连接成功' : `失败：${testResults[p.id].category_label}`)
                  : '未测试'}
                {' · '}运行引用：{usage ? `${usageFor(p.id).runCount} 次（在途 ${usageFor(p.id).inFlight}）` : '暂无数据'}
              </div>
              {p.status.bridge_source && (
                <div className="mt-1 text-xs text-muted-foreground">
                  {p.status.bridge_source.healthy
                    ? '源头健康'
                    : (p.status.bridge_source.fallback_notice || '桥接源头不可达，已回退规则模式')}
                  {p.status.bridge_source.last_call_latency_ms != null
                    && ` · 最近延迟 ${p.status.bridge_source.last_call_latency_ms}ms`}
                  {p.status.bridge_source.pending_requests != null
                    && ` · 待处理 ${p.status.bridge_source.pending_requests}`}
                </div>
              )}
              {p.status.qoder_cli && (
                <div className="mt-1 text-xs text-muted-foreground">
                  {p.status.qoder_cli.hint}
                </div>
              )}
            </button>
          ))}
        </div>
      </SectionCard>

      {selected && (
        <div id="model-provider-config" className="scroll-mt-4">
        <SectionCard title={`配置：${selected.name}`}>
          <DescriptionList items={[
            { label: '鉴权环境变量', value: selected.needs_key ? selected.auth_env : '无需单 Key（本地/云凭证/桥接）' },
            { label: '当前状态', value: selected.id === 'qoder'
              ? `PAT 个人令牌：${qoderPatConfigured(selected) ? '已配置' : '未配置'}（令牌不回显）${selected.status.qoder_cli?.local_login_enabled ? '；已启用本机 CLI 登录' : ''}`
              : selected.status.configured
                ? `已配置（${SOURCE_LABELS[selected.status.key_source] ?? selected.status.key_source}${selected.status.key_masked ? `，${selected.status.key_masked}` : ''}）`
                : '未配置' },
            { label: '计费口径', value: selected.billing },
            { label: '借用方案', value: selected.borrow },
            ...(selected.status.bridge_source ? [{
              label: '源头服务',
              value: selected.status.bridge_source.healthy
                ? `健康（${selected.status.bridge_source.base_url}，探活 ${selected.status.bridge_source.latency_ms ?? '—'}ms，最近调用延迟 ${selected.status.bridge_source.last_call_latency_ms ?? '—'}ms，待处理 ${selected.status.bridge_source.pending_requests ?? '—'}）`
                : `${selected.status.bridge_source.fallback_notice || '桥接源头不可达，已回退规则模式'}（${selected.status.bridge_source.error || '无响应'}）`,
            }] : []),
            ...(selected.status.qoder_cli ? [{
              label: 'qodercli',
              value: selected.status.qoder_cli.found
                ? `已检测到（${selected.status.qoder_cli.path}）；${selected.status.qoder_cli.token_configured ? 'PAT 个人令牌已配置（令牌不回显）' : selected.status.qoder_cli.local_login_enabled ? '已启用本机登录，请测试连接确认有效' : 'PAT 未配置：请在本地 env 配置 QODER_PERSONAL_ACCESS_TOKEN，或在下方填入 PAT（提交后不回显）'}`
                : '未检测到：npm install -g @qoder-ai/qodercli 后重试（或设 QODER_CLI_PATH）',
            }] : []),
          ]} />
          <div className="mt-4 grid gap-6 md:grid-cols-2">
            <FormField label="API 基址" hint={selected.id === 'custom' ? '任意 OpenAI 兼容端点，如 https://example.com/v1' : '默认已按官方文档预填，可按地域/资源改'}>
              <Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder={selected.base_url} />
            </FormField>
            <FormField label={selected.id === 'qoder' ? 'PAT 个人令牌' : 'API Key'} hint={selected.id === 'qoder'
              ? qoderPatConfigured(selected)
                ? 'PAT 已配置（令牌不回显、前端不存储）；留空表示不修改，填入新 PAT 保存后替换'
                : selected.status.qoder_cli?.local_login_enabled
                  ? '已启用本机 Qoder CLI 登录，可留空；填写 PAT 时优先使用 PAT，实际调用消耗对应账号 credits'
                  : '未配置：请在本地 env 配置 QODER_PERSONAL_ACCESS_TOKEN，或在此填入 PAT 保存（令牌提交后不回显、前端不存储，页面只显示已配置/未配置）'
              : selected.status.key_source === 'env'
                ? `已由环境变量 ${selected.auth_env} 提供（${selected.status.key_masked}），页面保存不覆盖 env 生效值`
                : '密码框输入，保存后只显示脱敏尾号；留空表示不修改已存密钥'}>
              <Input id="model-provider-api-key" type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)}
                placeholder={selected.id === 'qoder' ? '粘贴 PAT（pt- 开头）' : selected.needs_key ? '粘贴 API Key' : '该提供商无需 Key'} disabled={!selected.needs_key} />
            </FormField>
            <FormField label="模型">
              <Select value={model} onValueChange={setModel}>
                <SelectTrigger><SelectValue placeholder="选择模型" /></SelectTrigger>
                <SelectContent>
                  {selected.models.map((m) => (
                    <SelectItem key={m.id} value={m.id}>
                      {m.id}{m.note ? `（${m.note}）` : ''}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </FormField>
            <FormField label="自定义模型 ID（可选）" hint="不在目录里的模型直接填，优先于上方选择">
              <Input value={customModel} onChange={(e) => setCustomModel(e.target.value)} placeholder="如 my-model-v2" />
            </FormField>
          </div>

          {selected.models.length > 0 && (
            <div className="mt-3">
              <table className="w-full text-sm">
                <thead><tr className="border-b text-left text-muted-foreground">
                  <th className="py-1 pr-2">模型</th><th className="py-1 pr-2">工具调用</th>
                  <th className="py-1 pr-2">流式</th><th className="py-1 pr-2">结构化输出</th>
                  <th className="py-1 pr-2">实际生效版本</th><th className="py-1 pr-2">测试结果</th>
                  <th className="py-1 pr-2">运行引用</th><th className="py-1">备注</th>
                </tr></thead>
                <tbody>{selected.models.map((m) => {
                  const mu = usageFor(selected.id, m.id);
                  const tr = testResults[selected.id];
                  const expanded = expandedModel === m.id;
                  return (
                    <Fragment key={m.id}>
                      <tr className="border-b last:border-0">
                        <td className="py-1 pr-2 font-mono text-xs">{m.id}</td>
                        <td className="py-1 pr-2">{m.tools ? '支持' : '不支持'}</td>
                        <td className="py-1 pr-2">
                          <StreamTierBadge preset={selected} modelId={m.id} />
                          <span className="ml-1 text-xs text-muted-foreground">{m.streaming ? '流式支持' : '流式不支持'}</span>
                        </td>
                        <td className="py-1 pr-2">{m.structured ? '支持' : '不支持'}</td>
                        <td className="py-1 pr-2">
                          {selected.status.model === m.id
                            ? <Badge variant="success">当前生效</Badge> : '-'}
                          {mu.configVersions.length > 0
                            && <span className="ml-1 text-xs text-muted-foreground">配置版本 {mu.configVersions.join('、')}</span>}
                        </td>
                        <td className="py-1 pr-2">
                          {tr && tr.model_checked === m.id
                            ? (tr.ok ? <Badge variant="success">连接成功</Badge>
                              : <Badge variant="danger">失败：{tr.category_label}</Badge>)
                            : '未测试'}
                        </td>
                        <td className="py-1 pr-2">
                          {usage ? (
                            <button className="text-primary underline"
                              onClick={() => setExpandedModel(expanded ? '' : m.id)}>
                              {mu.runCount} 次（在途 {mu.inFlight}）
                            </button>
                          ) : '暂无数据'}
                        </td>
                        <td className="py-1">{m.note || '-'}</td>
                      </tr>
                      {expanded && (
                        <tr className="border-b last:border-0">
                          <td colSpan={8} className="py-2">
                            {mu.groups.flatMap((g) => g.runs).length === 0 ? (
                              <span className="text-xs text-muted-foreground">
                                暂无运行引用该模型版本（引用来自运行创建时固定的配置快照）。
                              </span>
                            ) : (
                              <div className="space-y-1">
                                <p className="text-xs text-muted-foreground">
                                  引用运行（只读引用：点开在运营端查看运行现场，管理端不执行任务）：
                                </p>
                                {mu.groups.flatMap((g) => g.runs).map((r) => (
                                  <div key={r.run_id} className="flex flex-wrap items-center gap-2 text-xs">
                                    <a className="font-mono text-primary underline"
                                      href={opsRunUrl(r.run_id)} target="_blank" rel="noreferrer">
                                      {r.run_id}
                                    </a>
                                    <span>{RUN_STATUS_LABELS[r.run_status] ?? r.run_status}</span>
                                    <span className="text-muted-foreground">{r.created_at ?? ''}</span>
                                    <span className="text-muted-foreground">credits {r.credits_used}</span>
                                  </div>
                                ))}
                                {mu.groups.some((g) => g.runs_truncated) && (
                                  <p className="text-xs text-muted-foreground">仅展示最近 50 条引用运行。</p>
                                )}
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}</tbody>
              </table>
              {usage && usage.unrecorded_runs > 0 && (
                <p className="mt-2 text-xs text-muted-foreground">
                  另有 {usage.unrecorded_runs} 个运行未记录模型快照（不按当前配置倒推归属）。
                </p>
              )}
            </div>
          )}

          <div className="mt-4 flex flex-wrap gap-2">
            <Button onClick={onTest} disabled={testing}>
              <PlugZap className="mr-1 h-4 w-4" />{testing ? '测试中…' : '一键连接测试'}
            </Button>
            <Button variant="secondary" onClick={onSave}><Save className="mr-1 h-4 w-4" />保存配置</Button>
            <Button variant="outline" onClick={onClear}><Trash2 className="mr-1 h-4 w-4" />清除页面配置</Button>
            {selected.docs_url && (
              <a className="inline-flex items-center text-sm text-primary underline" href={selected.docs_url} target="_blank" rel="noreferrer">
                <KeyRound className="mr-1 h-4 w-4" />官方文档/取 Key
              </a>
            )}
          </div>

          {testResult && (
            <Alert className="mt-4" variant={testResult.ok ? 'default' : 'destructive'}>
              {testResult.ok
                ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
              <AlertTitle>
                {testResult.ok ? '连接成功' : `连接失败：${testResult.category_label}`}
                {testResult.latency_ms !== null && `（${testResult.latency_ms}ms）`}
              </AlertTitle>
              <AlertDescription>
                {testResult.message}
                {testResult.detail && <div className="mt-1 text-xs">详情（已脱敏）：{testResult.detail}</div>}
              </AlertDescription>
            </Alert>
          )}
        </SectionCard>
        </div>
      )}

      <SectionCard title="场景路由（不同场景可用不同模型）" description="业务场景维度的路由（深度分析/客服/物料等）；全局默认与四角色模型在上方「模型选择」面板维护，两处保存互不覆盖。">
        <div className="grid gap-5 md:grid-cols-2">
          {data.scenes.map((s) => {
            const route = routes[s.id] ?? { provider: '', model: '' };
            const preset = data.items.find((i) => i.id === route.provider);
            const sceneStatus = status?.scenes[s.id];
            return (
              <div key={s.id} className="bx-card p-5">
                <div className="mb-2 flex items-center justify-between">
                  <span className="font-medium">{s.label}</span>
                  <span className="text-xs text-muted-foreground">
                    当前：{sceneStatus?.provider ?? '规则模式'}{sceneStatus?.model ? ` / ${sceneStatus.model}` : ''}
                  </span>
                </div>
                <div className="flex gap-2">
                  <Select value={route.provider || '__none'}
                    onValueChange={(v) => setRoutes({ ...routes, [s.id]: { provider: v === '__none' ? '' : v, model: '' } })}>
                    <SelectTrigger><SelectValue placeholder="跟随默认" /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__none">跟随默认（env 链）</SelectItem>
                      {data.items.map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                  <Select value={route.model || '__default'}
                    onValueChange={(v) => setRoutes({ ...routes, [s.id]: { ...route, model: v === '__default' ? '' : v } })}>
                    <SelectTrigger><SelectValue placeholder="提供商默认模型" /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__default">提供商默认模型</SelectItem>
                      {(preset?.models ?? []).map((m) => <SelectItem key={m.id} value={m.id}>{m.id}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
                {sceneStatus?.note && <div className="mt-1 text-xs text-warning-foreground-deep">{sceneStatus.note}</div>}
              </div>
            );
          })}
        </div>
        <Button className="mt-3" onClick={onSaveRoutes}><Save className="mr-1 h-4 w-4" />保存场景路由</Button>
      </SectionCard>

      <SectionCard title="成本台账（按提供商归集）">
        {costs && costs.by_provider.length > 0 ? (
          <>
            <table className="w-full text-sm">
              <thead><tr className="border-b text-left text-muted-foreground">
                <th className="py-1 pr-2">提供商</th><th className="py-1 pr-2">调用次数</th>
                <th className="py-1 pr-2">输入 token</th><th className="py-1 pr-2">输出 token</th>
                <th className="py-1 pr-2">费用 ¥</th><th className="py-1">费用 $</th>
              </tr></thead>
              <tbody>{costs.by_provider.map((b) => (
                <tr key={b.provider} className="border-b last:border-0">
                  <td className="py-1 pr-2">{b.name}</td><td className="py-1 pr-2">{b.calls}</td>
                  <td className="py-1 pr-2">{b.prompt_tokens}</td><td className="py-1 pr-2">{b.completion_tokens}</td>
                  <td className="py-1 pr-2">{b.cost_cny.toFixed(4)}</td><td className="py-1">{b.cost_usd.toFixed(4)}</td>
                </tr>))}</tbody>
            </table>
            <div className="mt-2 text-xs text-muted-foreground">
              合计：{costs.total.calls} 次 · ¥{costs.total.cost_cny.toFixed(4)} · {costs.basis}
            </div>
          </>
        ) : (
          <EmptyState title="暂无 LLM 用量记录" description="产生 LLM 调用后，这里按提供商归集 token 与费用（规则模式下为 0）" />
        )}
      </SectionCard>
    </PageShell>
  );
}
