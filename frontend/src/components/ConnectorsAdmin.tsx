// 管理后台「连接器」页（deep2-notify M 线）：协作/通知平台全接入配置中心。
// 逐平台配置（密钥加密存服务端、脱敏展示）、启用开关、一键测试发送、
// 推送规则（事件→平台）、投递运行记录与重试队列、入站回调日志。
// 未配置诚实显示 needs_config，不假装已推送；错误一律中文友好文案。
// 导航接入（协调者合并）：AdminApp navGroups 增 { key:'connectors', label:'连接器'}
// 并渲染 <ConnectorsAdmin />；后端 main.py include notify_router。
import { useCallback, useEffect, useMemo, useState} from 'react';
import {
CheckCircle2, Copy, PlugZap, RefreshCw, RotateCcw, Save, Send, XCircle,
} from 'lucide-react';
import { API_BASE, ApiError, friendlyError} from '../api';
import { Badge} from '@/components/ui/badge';
import { Button} from '@/components/ui/button';
import { Checkbox} from '@/components/ui/checkbox';
import { Input} from '@/components/ui/input';
import { Switch} from '@/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger} from '@/components/ui/tabs';
import { Textarea} from '@/components/ui/textarea';
import { Alert, AlertDescription, AlertTitle} from '@/components/ui/alert';
import {
EmptyState, ErrorState, FormField, LoadingState, MetricCard,
SectionCard, StatusBadge, fmtTime, toast,
} from './shared';

// ---------- 类型与 API（与 backend notify_router 对齐） ----------

interface ConfigField {
key: string; label: string; required: boolean; secret: boolean;
help: string; placeholder: string; input_type: string; options: string[];
}
interface ConfigValue { value: string; set: boolean; source: string}
interface PlatformStatus {
platform: string; label: string; group: string; status: string;
configured: boolean; missing: string[]; enabled: boolean;
capabilities: {
send_text: boolean; send_card: boolean; approval_mode: string;
approval_callback: boolean; create_task: boolean; rate_limit_note: string;
};
borrow: { adopted?: string; license?: string; integration?: string; repo?: string};
callback_path: string;
config_fields: ConfigField[];
config: Record<string, ConfigValue>;
last_result: SendResult | null;
}
interface SendResult {
ok: boolean; status: string; detail_zh: string; category_zh: string;
platform_code: unknown; attempts: number; target: string;
}
interface PlatformsResponse {
platforms: PlatformStatus[]; configured_count: number; total: number;
rules: Record<string, { platforms: string[] | null; enabled: boolean}>;
delivery_counts: Record<string, number>; encryption: string;
}
interface Delivery {
id: string; event_kind: string; platform: string; status: string;
attempts: number; max_attempts: number; next_retry_at: string | null;
last_error_zh: string; category_zh: string; task_id: string;
created_at: string; updated_at: string;
}
interface InboundItem {
platform: string; event_type: string; task_id: string; decision: string;
actor: string; handled: boolean; detail: string; created_at: string;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
const resp = await fetch(`${API_BASE}${path}`, {
...init, credentials: 'include',
headers: { 'Content-Type': 'application/json',...(init?.headers?? {})},
});
if (!resp.ok) {
let msg = '请求失败，请稍后重试';
try {
const data = await resp.json();
msg = data?.error?.message?? msg;
} catch { /* 保持友好文案 */}
throw new ApiError(msg, resp.status);
}
return (await resp.json()) as T;
}

const notifyApi = {
platforms: () => call<PlatformsResponse>('/api/notify/platforms'),
saveConfig: (id: string, config: Record<string, string>, enabled: boolean) =>
call<PlatformStatus>(`/api/notify/platforms/${id}/config`, {
method: 'PUT', body: JSON.stringify({ config, enabled}),
}),
test: (id: string) =>
call<SendResult>(`/api/notify/platforms/${id}/test`, { method: 'POST'}),
saveRules: (rules: PlatformsResponse['rules']) =>
call<{ rules: PlatformsResponse['rules']}>('/api/notify/rules', {
method: 'PUT', body: JSON.stringify({ rules}),
}),
deliveries: () =>
call<{ items: Delivery[]; counts: Record<string, number>}>(
'/api/notify/deliveries?limit=50'),
retry: (id: string) =>
call<{ result: SendResult}>(`/api/notify/deliveries/${id}/retry`,
{ method: 'POST'}),
runRetries: () =>
call<{ retried: number}>('/api/notify/retries/run', { method: 'POST'}),
inbound: () => call<{ items: InboundItem[]}>('/api/notify/inbound?limit=20'),
};

const EVENT_LABELS: Record<string, string> = {
hotspot_daily: '热点日报', alert: '告警', analysis_report: '分析报告',
approval_request: '待审批', task_done: '任务完成', test: '连接测试',
};
const DELIVERY_STATUS: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'muted'}> = {
sent: { label: '已送达', variant: 'success'},
retry_wait: { label: '待重试', variant: 'warning'},
dead: { label: '已放弃', variant: 'danger'},
skipped: { label: '已跳过', variant: 'muted'},
queued: { label: '排队中', variant: 'info'},
};
const APPROVAL_LABELS: Record<string, string> = {
callback: '按钮回调审批', link: '链接站内审批', callback_or_link: '回调/链接审批',
};
const SOURCE_LABELS: Record<string, string> = {
store: '页面保存', env: '环境变量',
};

function platformStatusLabel(p: PlatformStatus): string {
if (!p.enabled) return 'disabled';
return p.status;
}

export default function ConnectorsAdmin() {
const [data, setData] = useState<PlatformsResponse | null>(null);
const [deliveries, setDeliveries] = useState<Delivery[]>([]);
const [inbound, setInbound] = useState<InboundItem[]>([]);
const [loading, setLoading] = useState(true);
const [error, setError] = useState('');
const [selectedId, setSelectedId] = useState('slack');
const [form, setForm] = useState<Record<string, string>>({});
const [enabled, setEnabled] = useState(true);
const [saving, setSaving] = useState(false);
const [testing, setTesting] = useState(false);
const [testResult, setTestResult] = useState<SendResult | null>(null);
const [rulesDraft, setRulesDraft] = useState<PlatformsResponse['rules']>({});
const [savingRules, setSavingRules] = useState(false);

const selected = useMemo(
() => data?.platforms.find((p) => p.platform === selectedId)?? null,
[data, selectedId]);

const load = useCallback(async () => {
setLoading(true);
setError('');
try {
const [platforms, dels, inb] = await Promise.all([
notifyApi.platforms(), notifyApi.deliveries(), notifyApi.inbound(),
]);
setData(platforms);
setDeliveries(dels.items);
setInbound(inb.items);
setRulesDraft(platforms.rules);
} catch (err) {
setError(friendlyError(err, '连接器状态加载失败'));
} finally {
setLoading(false);
}
}, []);

useEffect(() => { void load();}, [load]);

useEffect(() => {
if (selected) {
setForm({});
setEnabled(selected.enabled);
setTestResult(null);
}
}, [selectedId, selected?.platform]);

const save = async () => {
if (!selected) return;
setSaving(true);
try {
const updated = await notifyApi.saveConfig(selected.platform, form, enabled);
setData((prev) => prev? {
...prev,
platforms: prev.platforms.map((p) =>
p.platform === updated.platform? updated: p),
configured_count: prev.platforms.filter((p) =>
(p.platform === updated.platform? updated: p).configured).length,
}: prev);
setForm({});
toast('配置已保存：密钥已加密存服务端，页面仅显示脱敏值');
} catch (err) {
toast(friendlyError(err, '配置保存失败，请稍后重试'));
} finally {
setSaving(false);
}
};

const runTest = async () => {
if (!selected) return;
setTesting(true);
setTestResult(null);
try {
const result = await notifyApi.test(selected.platform);
setTestResult(result);
await load();
} catch (err) {
setTestResult({
ok: false, status: 'error', detail_zh: friendlyError(err, '测试发送失败'),
category_zh: '', platform_code: null, attempts: 0, target: '',
});
} finally {
setTesting(false);
}
};

const saveRules = async () => {
setSavingRules(true);
try {
const res = await notifyApi.saveRules(rulesDraft);
setRulesDraft(res.rules);
toast('推送规则已保存：后续事件将按新规则路由');
} catch (err) {
toast(friendlyError(err, '规则保存失败，请稍后重试'));
} finally {
setSavingRules(false);
}
};

const retryOne = async (id: string) => {
try {
await notifyApi.retry(id);
await load();
} catch (err) {
toast(friendlyError(err, '重试失败，请稍后重试'));
}
};

const runRetries = async () => {
try {
const res = await notifyApi.runRetries();
toast(`重试队列已执行：本次重试 ${res.retried} 条`);
await load();
} catch (err) {
toast(friendlyError(err, '重试队列执行失败'));
}
};

if (loading) return <LoadingState label="正在加载连接器状态…" variant="list" />;
if (error) return <ErrorState text={error} onRetry={() => void load()} />;
if (!data) return <EmptyState title="暂无连接器数据" description="刷新后重试。" />;

const counts = data.delivery_counts?? {};
const callbackUrl = selected
? `${window.location.origin}${selected.callback_path}`: '';

return (
<div className="space-y-4">
<div className="grid gap-3 sm:grid-cols-4">
<MetricCard title="已配置平台" value={`${data.configured_count}/${data.total}`}
hint="未配置平台会明示缺失项，不假装推送"
tone={data.configured_count? 'success': 'warning'} />
<MetricCard title="投递成功" value={counts.sent?? 0} hint="累计送达条数" tone="success" />
<MetricCard title="待重试" value={counts.retry_wait?? 0}
hint="失败自动退避重试" tone={counts.retry_wait? 'warning': 'success'} />
<MetricCard title="已放弃" value={counts.dead?? 0}
hint="重试耗尽或不可重试" tone={counts.dead? 'warning': 'success'} />
</div>

<Tabs defaultValue="platforms">
<TabsList>
<TabsTrigger value="platforms">平台配置</TabsTrigger>
<TabsTrigger value="rules">推送规则</TabsTrigger>
<TabsTrigger value="deliveries">运行记录</TabsTrigger>
</TabsList>

<TabsContent value="platforms">
<div className="grid gap-4 lg:grid-cols-[340px_1fr]">
<SectionCard title="平台列表" description="国内 / 国际 / 通用共 13 家"
extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}>
<div className="space-y-2">
{data.platforms.map((p) => (
<button key={p.platform} type="button"
onClick={() => setSelectedId(p.platform)}
className={`flex w-full items-center justify-between rounded-md border px-3 py-2 text-left text-sm ${p.platform === selectedId? 'border-primary bg-primary/5': 'border-border hover:bg-muted/50'}`}>
<span>
<span className="font-medium">{p.label}</span>
<span className="ml-2 text-xs text-muted-foreground">{p.group}</span>
</span>
<StatusBadge status={platformStatusLabel(p)} />
</button>
))}
</div>
</SectionCard>

{selected && (
<SectionCard title={`${selected.label} 配置`}
description={`审批方式：${APPROVAL_LABELS[selected.capabilities.approval_mode]?? selected.capabilities.approval_mode}；${selected.capabilities.rate_limit_note}`}
extra={<StatusBadge status={platformStatusLabel(selected)} />}>
<div className="space-y-4">
<div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
<Badge variant="muted">借用：{selected.borrow.adopted?? '官方 API'}</Badge>
{selected.borrow.license && <Badge variant="muted">许可证 {selected.borrow.license}</Badge>}
{selected.capabilities.send_card && <Badge variant="muted">支持卡片</Badge>}
{selected.capabilities.approval_callback && <Badge variant="muted">支持回调审批</Badge>}
</div>
{selected.borrow.integration && (
<p className="text-xs leading-5 text-muted-foreground">{selected.borrow.integration}</p>
)}
{!selected.configured && (
<Alert>
<AlertTitle>尚未配置完整</AlertTitle>
<AlertDescription>
缺少：{selected.missing.join('、')}。配置完成前该平台不会发送任何消息。
</AlertDescription>
</Alert>
)}

<div className="flex items-center justify-between rounded-md border px-3 py-2">
<div>
<p className="text-sm font-medium">启用该平台</p>
<p className="text-xs text-muted-foreground">停用后事件不再推送到该平台，运行记录记为已跳过</p>
</div>
<Switch checked={enabled} onCheckedChange={setEnabled} />
</div>

{selected.config_fields.map((f) => {
const current = selected.config[f.key];
return (
<FormField key={f.key} label={`${f.label}${f.required? ' *': ''}`}
hint={f.help || undefined}>
<div className="flex items-center gap-2">
{f.input_type === 'textarea'? (
<Textarea rows={3}
placeholder={current?.set? current.value: f.placeholder}
value={form[f.key]?? ''}
onChange={(e) => setForm({...form, [f.key]: e.target.value})} />
): f.input_type === 'select'? (
<select className="h-9 w-full rounded-md border bg-background px-2 text-sm"
value={form[f.key]?? (current?.set? current.value: f.options[0]?? '')}
onChange={(e) => setForm({...form, [f.key]: e.target.value})}>
{f.options.map((o) => <option key={o} value={o}>{o}</option>)}
</select>
): (
<Input type={f.secret? 'password': 'text'}
placeholder={current?.set? current.value: f.placeholder}
value={form[f.key]?? ''}
onChange={(e) => setForm({...form, [f.key]: e.target.value})} />
)}
{current?.set && (
<Badge variant="muted">{SOURCE_LABELS[current.source]?? '已保存'}</Badge>
)}
</div>
{current?.set && (
<p className="text-xs text-muted-foreground">
当前：{current.value}（留空不修改，填新值覆盖）
</p>
)}
</FormField>
);
})}

<div className="rounded-md border px-3 py-2">
<p className="text-sm font-medium">回调地址（填到平台后台）</p>
<div className="mt-1 flex items-center gap-2">
<code className="break-all text-xs">{callbackUrl}</code>
<Button variant="outline" size="sm"
onClick={() => { void navigator.clipboard?.writeText(callbackUrl); toast('回调地址已复制到剪贴板');}}>
<Copy /> 复制
</Button>
</div>
<p className="mt-1 text-xs text-muted-foreground">
审批按钮回调与平台校验都走这个地址；签名校验在服务端完成。
</p>
</div>

<div className="flex flex-wrap gap-2">
<Button onClick={() => void save()} disabled={saving}>
<Save /> {saving? '保存中…': '保存配置'}
</Button>
<Button variant="outline" onClick={() => void runTest()} disabled={testing}>
<PlugZap /> {testing? '发送中…': '发送测试消息'}
</Button>
</div>

{testResult && (
<Alert variant={testResult.ok? 'default': 'destructive'}>
{testResult.ok
? <CheckCircle2 className="h-4 w-4" />
: <XCircle className="h-4 w-4" />}
<AlertTitle>{testResult.ok? '测试发送成功': '测试发送失败'}</AlertTitle>
<AlertDescription>
{testResult.detail_zh}
{testResult.category_zh && `（${testResult.category_zh}）`}
{testResult.target === 'mock' && '；目标为本地 Mock 接收端'}
{testResult.target === 'tenant' && '；目标为真实平台'}
</AlertDescription>
</Alert>
)}
{selected.last_result &&!testResult && (
<p className="text-xs text-muted-foreground">
最近一次发送：{selected.last_result.ok? '成功': `失败（${selected.last_result.detail_zh}）`}
</p>
)}
</div>
</SectionCard>
)}
</div>
</TabsContent>

<TabsContent value="rules">
<SectionCard title="推送规则" description="站内事件按规则路由到平台；默认全部已启用平台"
extra={<Button onClick={() => void saveRules()} disabled={savingRules}><Save /> {savingRules? '保存中…': '保存规则'}</Button>}>
<div className="space-y-4">
{Object.entries(EVENT_LABELS).map(([kind, label]) => {
const rule = rulesDraft[kind]?? { platforms: null, enabled: true};
const allMode = rule.platforms === null;
return (
<div key={kind} className="rounded-md border px-3 py-3">
<div className="flex flex-wrap items-center justify-between gap-2">
<p className="text-sm font-medium">{label}
<span className="ml-2 text-xs text-muted-foreground">{kind}</span>
</p>
<div className="flex items-center gap-4">
<label className="flex items-center gap-2 text-sm">
<Checkbox checked={allMode}
onCheckedChange={(v) => setRulesDraft({
...rulesDraft,
[kind]: {...rule, platforms: v? null: []},
})} />
全部已启用平台
</label>
<label className="flex items-center gap-2 text-sm">
<Switch checked={rule.enabled}
onCheckedChange={(v) => setRulesDraft({
...rulesDraft, [kind]: {...rule, enabled: v},
})} />
启用
</label>
</div>
</div>
{!allMode && (
<div className="mt-3 flex flex-wrap gap-3">
{data.platforms.map((p) => {
const checked = (rule.platforms?? []).includes(p.platform);
return (
<label key={p.platform} className="flex items-center gap-2 text-sm">
<Checkbox checked={checked}
onCheckedChange={(v) => {
const cur = new Set(rule.platforms?? []);
if (v) cur.add(p.platform); else cur.delete(p.platform);
setRulesDraft({
...rulesDraft,
[kind]: {...rule, platforms: [...cur]},
});
}} />
{p.label}
</label>
);
})}
</div>
)}
</div>
);
})}
</div>
</SectionCard>
</TabsContent>

<TabsContent value="deliveries">
<SectionCard title="投递运行记录" description="每次发送都有记录；失败自动退避重试（30 秒→2 分→10 分→30 分→1 小时，最多 5 次）"
extra={(
<div className="flex gap-2">
<Button variant="outline" size="sm" onClick={() => void runRetries()}>
<Send /> 执行到期重试
</Button>
<Button variant="outline" size="sm" onClick={() => void load()}>
<RefreshCw /> 刷新
</Button>
</div>
)}>
{deliveries.length === 0? (
<EmptyState title="暂无投递记录" description="发送测试消息或触发日报/告警后，这里会显示每条投递的中文结果。" />
): (
<div className="overflow-x-auto">
<table className="w-full text-sm">
<thead>
<tr className="border-b text-left text-xs text-muted-foreground">
<th className="py-2 pr-3">时间</th><th className="py-2 pr-3">事件</th>
<th className="py-2 pr-3">平台</th><th className="py-2 pr-3">状态</th>
<th className="py-2 pr-3">尝试</th><th className="py-2 pr-3">结果</th>
<th className="py-2">操作</th>
</tr>
</thead>
<tbody>
{deliveries.map((d) => {
const st = DELIVERY_STATUS[d.status]?? { label: d.status, variant: 'muted' as const};
const platform = data.platforms.find((p) => p.platform === d.platform);
return (
<tr key={d.id} className="border-b last:border-0">
<td className="py-2 pr-3 whitespace-nowrap">{fmtTime(d.created_at)}</td>
<td className="py-2 pr-3">{EVENT_LABELS[d.event_kind]?? d.event_kind}</td>
<td className="py-2 pr-3">{platform?.label?? d.platform}</td>
<td className="py-2 pr-3"><Badge variant={st.variant}>{st.label}</Badge></td>
<td className="py-2 pr-3">{d.attempts}/{d.max_attempts}</td>
<td className="py-2 pr-3 text-xs leading-5">
{d.status === 'sent'? '已送达': (
<span>{d.category_zh && ``}{d.last_error_zh}
{d.next_retry_at && `；下次重试 ${fmtTime(d.next_retry_at)}`}</span>
)}
</td>
<td className="py-2">
{(d.status === 'retry_wait' || d.status === 'dead') && (
<Button variant="outline" size="sm" onClick={() => void retryOne(d.id)}>
<RotateCcw /> 重试
</Button>
)}
</td>
</tr>
);
})}
</tbody>
</table>
</div>
)}
{inbound.length > 0 && (
<div className="mt-4">
<p className="mb-2 text-sm font-medium">最近入站回调</p>
<ul className="space-y-1 text-xs leading-5 text-muted-foreground">
{inbound.slice(0, 8).map((i, idx) => (
<li key={idx}>
{fmtTime(i.created_at)} · {i.platform} · {i.event_type}
{i.decision && ` · ${i.decision === 'approve'? '批准': '驳回'}`}
{i.actor && ` · ${i.actor}`}
{i.handled? ' · 已落状态机': ' · 未处理'}
</li>
))}
</ul>
</div>
)}
</SectionCard>
</TabsContent>
</Tabs>
</div>
);
}
