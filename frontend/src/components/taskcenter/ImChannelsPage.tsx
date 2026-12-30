import { useCallback, useEffect, useState } from 'react';
import { Plus, RefreshCw, Send, Trash2 } from 'lucide-react';
import { friendlyError } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { EmptyState, ErrorState, FormField, LoadingState, SectionCard, fmtTime } from '../shared';
import {
  statusLabel, tcDelete, tcGet, tcPost,
  type ImBinding, type ImConnector, type ImEvent, type ImOutbox, type Suite,
} from '../../api';

interface CallbackResult {
  accepted: boolean; reason?: string; kind?: string; adapter?: string;
  task?: { id: string; status: string; approval_status: string; result?: { verdict_label?: string } | null };
}

export default function ImChannelsPage() {
  const [bindings, setBindings] = useState<ImBinding[]>([]);
  const [platforms, setPlatforms] = useState<ImConnector[]>([]);
  const [suites, setSuites] = useState<Suite[]>([]);
  const [events, setEvents] = useState<ImEvent[]>([]);
  const [outbox, setOutbox] = useState<ImOutbox[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [platform, setPlatform] = useState('mock');
  const [channelId, setChannelId] = useState('');
  const [channelName, setChannelName] = useState('');
  const [suiteId, setSuiteId] = useState('office');
  const [ownerSenderId, setOwnerSenderId] = useState('');
  const [allowedUsers, setAllowedUsers] = useState('');
  const [approvalMode, setApprovalMode] = useState('auto');
  const [simBinding, setSimBinding] = useState('');
  const [simSender, setSimSender] = useState('');
  const [simText, setSimText] = useState('@机器人 生成本周经营周报草稿');
  const [simResult, setSimResult] = useState<CallbackResult | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [bind, plat, suiteBody, ev, out] = await Promise.all([
        tcGet<{ items: ImBinding[] }>('/api/taskcenter/im/bindings'),
        tcGet<{ items: ImConnector[] }>('/api/taskcenter/im/platforms'),
        tcGet<{ items: Suite[] }>('/api/taskcenter/suites'),
        tcGet<{ items: ImEvent[] }>('/api/taskcenter/im/events?limit=20'),
        tcGet<{ items: ImOutbox[] }>('/api/taskcenter/im/outbox?limit=20'),
      ]);
      setBindings(bind.items);
      setPlatforms(plat.items);
      setSuites(suiteBody.items);
      setEvents(ev.items);
      setOutbox(out.items);
      if (!simBinding && bind.items.length) setSimBinding(bind.items[0].id);
    } catch (err) {
      setError(friendlyError(err, 'IM 频道加载失败'));
    } finally {
      setLoading(false);
    }
  }, [simBinding]);

  useEffect(() => { void load(); }, [load]);

  const createBinding = async () => {
    try {
      await tcPost('/api/taskcenter/im/bindings', {
        platform, channel_id: channelId, channel_name: channelName, suite_id: suiteId,
        owner_sender_id: ownerSenderId,
        allowed_users: allowedUsers.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
        require_mention: true, approval_mode: approvalMode,
      });
      setNotice('频道绑定已创建：群内 @机器人 即可下任务（仅所有者/授权成员）');
      setChannelId('');
      await load();
    } catch (err) { setNotice(friendlyError(err, '绑定创建失败')); }
  };

  const simulate = async (kind: 'message' | 'approval_decision', taskId?: string, decision?: string) => {
    const binding = bindings.find((b) => b.id === simBinding);
    if (!binding) { setNotice('请先选择一个频道绑定'); return; }
    try {
      const body = await tcPost<CallbackResult>('/api/taskcenter/im/simulate', {
        platform: binding.platform, channel_id: binding.channel_id,
        sender_id: simSender || binding.owner_sender_id, sender_name: '模拟成员',
        text: simText, mentioned_bot: true,
        ...(kind === 'approval_decision' ? { kind, task_id: taskId, decision } : {}),
      });
      setSimResult(body);
      setNotice(body.accepted
        ? `回调已受理（${body.adapter || 'mock'} 适配器）：任务 ${body.task?.id || ''} ${body.task ? statusLabel(body.task.status) : ''}`
        : `回调未受理：${body.reason || ''}`);
      await load();
    } catch (err) { setNotice(friendlyError(err, '模拟回调失败')); }
  };

  if (loading) return <LoadingState label="正在加载 IM 频道…" />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <div className="space-y-4">
      <SectionCard title="IM 频道绑定" description="群/频道 ↔ 专家套件与授权成员；仅所有者/授权成员可下任务，越权拒绝并审计"
        extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}>
        {notice && <p className="mb-3 text-sm text-muted-foreground">{notice}</p>}
        {bindings.length === 0 ? <EmptyState title="暂无频道绑定" description="在下方新建绑定后，群内 @机器人 即可下任务" /> : (
          <div className="grid gap-3 lg:grid-cols-2">
            {bindings.map((b) => (
              <div key={b.id} className="rounded-md border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{b.channel_name || b.channel_id}</span>
                  <Badge variant="muted">{b.platform}</Badge>
                  <Badge variant={b.enabled ? 'success' : 'muted'}>{b.enabled ? '已启用' : '已停用'}</Badge>
                  <Badge variant="muted">{b.adapter === 'mock' ? 'mock 适配器' : '真实适配器'}</Badge>
                </div>
                <p className="mt-1 text-xs text-muted-foreground">{b.adapter_note}</p>
                <p className="mt-1 text-xs">
                  套件：{b.suite_label || b.suite_id} · 所有者 {b.owner_sender_id || '—'} ·
                  授权成员 {b.allowed_users.join('、') || '—'} ·
                  审批 {b.approval_mode === 'link' ? '链接跳转（降级）' : '卡片优先'}
                </p>
                <div className="mt-2">
                  <Button size="sm" variant="outline" onClick={() => void tcDelete(`/api/taskcenter/im/bindings/${b.id}`).then(load)}>
                    <Trash2 /> 删除绑定
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
        <div className="mt-4 grid gap-3 md:grid-cols-3">
          <FormField label="平台">
            <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
              value={platform} onChange={(e) => setPlatform(e.target.value)}>
              {platforms.map((p) => <option key={p.id} value={p.id}>{p.label}（{statusLabel(p.status)}）</option>)}
            </select>
          </FormField>
          <FormField label="群/频道 ID">
            <Input value={channelId} onChange={(e) => setChannelId(e.target.value)} placeholder="例如 group-1" />
          </FormField>
          <FormField label="群/频道名称">
            <Input value={channelName} onChange={(e) => setChannelName(e.target.value)} placeholder="例如 运营群" />
          </FormField>
          <FormField label="绑定套件">
            <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
              value={suiteId} onChange={(e) => setSuiteId(e.target.value)}>
              {suites.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
            </select>
          </FormField>
          <FormField label="所有者平台 ID">
            <Input value={ownerSenderId} onChange={(e) => setOwnerSenderId(e.target.value)} placeholder="频道所有者的平台用户 ID" />
          </FormField>
          <FormField label="授权成员（逗号分隔）">
            <Input value={allowedUsers} onChange={(e) => setAllowedUsers(e.target.value)} placeholder="member-1, member-2" />
          </FormField>
          <FormField label="审批方式">
            <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
              value={approvalMode} onChange={(e) => setApprovalMode(e.target.value)}>
              <option value="auto">卡片优先（不支持时降级链接）</option>
              <option value="card">卡片审批</option>
              <option value="link">链接跳转审批</option>
            </select>
          </FormField>
        </div>
        <Button className="mt-3" disabled={!channelId.trim()} onClick={() => void createBinding()}>
          <Plus /> 新建绑定
        </Button>
      </SectionCard>

      <SectionCard title="模拟 IM 回调" description="站内模拟群内 @机器人 下任务与卡片审批（与真实回调同一处理路径，mock 适配器回推落 outbox）">
        <div className="grid gap-3 md:grid-cols-3">
          <FormField label="频道绑定">
            <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
              value={simBinding} onChange={(e) => setSimBinding(e.target.value)}>
              <option value="">选择绑定</option>
              {bindings.map((b) => <option key={b.id} value={b.id}>{b.platform} / {b.channel_name || b.channel_id}</option>)}
            </select>
          </FormField>
          <FormField label="发送者平台 ID（留空用所有者）">
            <Input value={simSender} onChange={(e) => setSimSender(e.target.value)} placeholder="member-1" />
          </FormField>
          <FormField label="消息内容">
            <Input value={simText} onChange={(e) => setSimText(e.target.value)} />
          </FormField>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button onClick={() => void simulate('message')}><Send /> 发送模拟回调</Button>
          {simResult?.task && simResult.task.approval_status === 'pending' && (
            <>
              <Button variant="outline" onClick={() => void simulate('approval_decision', simResult.task?.id, 'approve')}>
                模拟卡片批准
              </Button>
              <Button variant="outline" onClick={() => void simulate('approval_decision', simResult.task?.id, 'reject')}>
                模拟卡片驳回
              </Button>
            </>
          )}
        </div>
        {simResult && (
          <p className="mt-2 text-sm text-muted-foreground">
            {simResult.accepted
              ? `已受理：任务 ${simResult.task?.id}（${simResult.task ? statusLabel(simResult.task.status) : ''}，${simResult.task?.result?.verdict_label || ''}）`
              : `未受理：${simResult.reason}`}
          </p>
        )}
      </SectionCard>

      <div className="grid gap-4 lg:grid-cols-2">
        <SectionCard title="入站事件" description="回调、权限拒绝与审批决策记录">
          {events.length === 0 ? <EmptyState title="暂无入站事件" /> : (
            <ul className="space-y-2 text-xs">
              {events.map((e) => (
                <li key={e.id} className="rounded border p-2">
                  <Badge variant={e.kind === 'denied' ? 'danger' : 'muted'}>{e.kind}</Badge>{' '}
                  {e.platform}/{e.channel_id} · {e.sender_name || e.sender_id} · {fmtTime(e.created_at)}
                  <div className="mt-0.5">{e.text}</div>
                  {e.detail?.reason ? <div className="text-muted-foreground">{String(e.detail.reason)}</div> : null}
                </li>
              ))}
            </ul>
          )}
        </SectionCard>
        <SectionCard title="回推记录（outbox）" description="结果与审批卡片的回推留痕（mock 明示）">
          {outbox.length === 0 ? <EmptyState title="暂无回推记录" /> : (
            <ul className="space-y-2 text-xs">
              {outbox.map((o) => (
                <li key={o.id} className="rounded border p-2">
                  <Badge variant="muted">{o.kind}</Badge>{' '}
                  <Badge variant={o.status === 'sent_mock' || o.status === 'sent' ? 'success' : 'warning'}>{statusLabel(o.status)}</Badge>{' '}
                  {o.platform}/{o.channel_id} · {o.adapter} · {fmtTime(o.created_at)}
                  <div className="mt-0.5">{String(o.payload.body || o.payload.title || '')}</div>
                  {o.payload.approval_note ? <div className="text-muted-foreground">{String(o.payload.approval_note)}</div> : null}
                </li>
              ))}
            </ul>
          )}
        </SectionCard>
      </div>
    </div>
  );
}
