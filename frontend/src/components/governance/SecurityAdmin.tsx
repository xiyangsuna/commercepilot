import { useCallback, useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw, ShieldCheck } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, PageShell, SectionCard, toast } from '../shared';
import { friendlyError, govApi, withConfirm, type SecurityPolicyResp } from '../../api';

type Policy = SecurityPolicyResp['policy'];

/** 安全管控：锁定/密码/会话/IP 白名单/异常告警/敏感操作二次确认。 */
export default function SecurityAdmin() {
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [saving, setSaving] = useState(false);

  // 批 6：拉取改 react-query；policy 是可编辑表单，query 数据到达后同步进本地编辑态（原 load 的 setPolicy 口径）。
  const queryClient = useQueryClient();
  const securityQuery = useQuery({
    queryKey: ['governance', 'security'],
    queryFn: async () => {
      const [p, a] = await Promise.all([govApi.policy(), govApi.alerts()]);
      return { resp: p, alerts: a };
    },
  });
  const resp: SecurityPolicyResp | null = securityQuery.data?.resp ?? null;
  const alerts = securityQuery.data?.alerts ?? null;
  const loading = securityQuery.isPending;
  const error = securityQuery.error ? friendlyError(securityQuery.error, '安全策略加载失败') : '';

  useEffect(() => {
    if (securityQuery.data) setPolicy(securityQuery.data.resp.policy);
  }, [securityQuery.data]);

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'security'] }),
    [queryClient],
  );

  const save = async () => {
    if (!policy) return;
    setSaving(true);
    try {
      const done = await withConfirm('修改安全策略', (confirm) => govApi.putPolicy(policy as unknown as Record<string, unknown>, confirm));
      if (done) {
        toast.success('安全策略已保存并写入审计');
        await load();
      }
    } catch (err) {
      toast.error(friendlyError(err, '安全策略保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const numField = (key: keyof Policy, label: string, hint?: string) => (
    <FormField label={label} hint={hint}>
      <Input type="number" value={Number(policy?.[key] ?? 0)} onChange={(e) => setPolicy({ ...(policy as Policy), [key]: Number(e.target.value) })} />
    </FormField>
  );

  const switchRow = (key: keyof Policy, label: string, desc: string) => (
    <div className="flex items-center justify-between py-2">
      <span><span className="block text-sm">{label}</span><span className="block text-xs text-muted-foreground">{desc}</span></span>
      <Switch checked={Boolean(policy?.[key])} onCheckedChange={(v) => setPolicy({ ...(policy as Policy), [key]: v })} />
    </div>
  );

  const alertColumns = [
    { accessorKey: 'level', header: '级别', size: 80, cell: ({ row }: { row: { original: { level: string } } }) => <Badge variant={row.original.level === '高' ? 'danger' : 'warning'}>{row.original.level}</Badge> },
    { accessorKey: 'actor', header: '账号', size: 140 },
    { accessorKey: 'ip', header: 'IP', size: 130 },
    { accessorKey: 'detail', header: '告警详情' },
  ];

  return (
    <PageShell kicker="SECURITY" subtitle="登录锁定、密码策略、会话超时、IP 白名单、异常登录告警与敏感操作二次确认。"
      title="安全管控"
      description="登录锁定、密码策略、会话超时、IP 白名单、异常登录告警与敏感操作二次确认。"
      breadcrumb={['CommercePilot', '管理后台', '组织与安全', '安全管控']}
      workflow="调整策略（1 步）→ 二次确认保存 → 审计可查"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载安全策略…" /> : error || !policy || !resp ? <ErrorState text={error || '加载失败'} onRetry={() => void load()} /> : (
        <div className="grid gap-6 xl:grid-cols-3">
          <SectionCard title="安全策略" description={resp.is_default ? '当前为系统默认值（待确认），保存后生效' : `最近由 ${resp.updated_by ?? '管理员'} 更新`} className="xl:col-span-2">
            <div className="grid gap-6 sm:grid-cols-2">
              {numField('login_fail_limit', '登录失败锁定阈值（次）')}
              {numField('login_lock_seconds', '锁定时长（秒）')}
              {numField('password_min_length', '密码最小长度')}
              {numField('session_ttl_hours', '会话超时（小时）')}
              {numField('anomaly_fail_threshold', '异常告警失败阈值（次/24h）')}
            </div>
            <div className="mt-2 divide-y divide-border">
              {switchRow('password_require_letter_digit', '密码须含字母和数字', '注册/改密/重置时强制校验')}
              {switchRow('anomaly_alert_enabled', '异常登录告警', '登录失败/限流/越权超阈值时在下方告警')}
              {switchRow('sensitive_confirm_enabled', '敏感操作二次确认', '清单内操作须确认后执行并写审计')}
              {switchRow('ip_whitelist_enabled', 'IP 白名单', '开启后治理接口仅允许名单内 IP/网段访问')}
            </div>
            <FormField label="IP 白名单（每行一条 IP 或网段）" hint="如 203.0.113.10 或 203.0.113.0/24">
              <Textarea rows={3} value={policy.ip_whitelist.join('\n')} onChange={(e) => setPolicy({ ...policy, ip_whitelist: e.target.value.split('\n').map((s) => s.trim()).filter(Boolean) })} />
            </FormField>
            <Button className="mt-4" disabled={saving} onClick={() => void save()}><ShieldCheck /> {saving ? '保存中…' : '保存策略（二次确认）'}</Button>
            <Alert variant="info" className="mt-4">
              <ShieldCheck className="h-4 w-4" />
              <AlertTitle>当前生效口径</AlertTitle>
              <AlertDescription>
                锁定阈值 {resp.effective.login_fail_limit} 次 / {resp.effective.login_lock_seconds} 秒，会话超时 {resp.effective.session_ttl_hours} 小时，IP 白名单：{resp.effective.ip_whitelist}。{resp.effective.note}。
              </AlertDescription>
            </Alert>
          </SectionCard>
          <div className="space-y-4">
            <SectionCard title="敏感操作二次确认清单" description="以下操作执行前须确认">
              <DescriptionList columns={1} items={resp.sensitive_actions.map((a) => ({ label: a.label, value: policy.sensitive_confirm_enabled ? '已启用确认' : '确认已关闭' }))} />
            </SectionCard>
            <SectionCard title="异常登录告警" description={alerts?.enabled ? `近 24 小时共 ${alerts.total} 条` : '告警已关闭'}>
              {alerts && alerts.items.length ? <DataTable columns={alertColumns as never} data={alerts.items} getRowId={(row, i) => `${row.kind}-${row.actor}-${i}`} pageSize={6} totalLabel="条告警" /> : <EmptyState compact title="暂无异常告警" description="登录失败、限流或越权超阈值时会在这里告警。" />}
            </SectionCard>
          </div>
        </div>
      )}
    </PageShell>
  );
}
