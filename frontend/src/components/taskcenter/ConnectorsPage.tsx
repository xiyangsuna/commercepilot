import { useCallback, useEffect, useState } from 'react';
import { ExternalLink, RefreshCw, Zap } from 'lucide-react';
import { friendlyError } from '../../api';
import { openAdmin } from '../../auth';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState, ErrorState, LoadingState, SectionCard } from '../shared';
import { statusLabel, tcGet, tcPost, type DataSourceItem, type ImConnector } from '../../api';

interface Catalog {
  im: ImConnector[]; data_sources: DataSourceItem[];
  im_configured_count: number; data_source_total: number; note: string;
}
interface TestResult { id: string; ok: boolean; status: string; detail?: string; adapter?: string }

export default function ConnectorsPage() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [results, setResults] = useState<Record<string, TestResult>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setCatalog(await tcGet<Catalog>('/api/taskcenter/connectors'));
    } catch (err) {
      setError(friendlyError(err, '连接器目录加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const test = async (kind: 'im' | 'data_source', id: string) => {
    try {
      const r = await tcPost<TestResult>(`/api/taskcenter/connectors/${kind}/${id}/test`);
      setResults((prev) => ({ ...prev, [`${kind}:${id}`]: r }));
      await load();
    } catch (err) {
      setResults((prev) => ({
        ...prev,
        [`${kind}:${id}`]: { id, ok: false, status: 'error', detail: friendlyError(err, '连接测试失败') },
      }));
    }
  };

  if (loading) return <LoadingState label="正在加载连接器目录…" />;
  if (error || !catalog) return <ErrorState text={error || '连接器目录为空'} onRetry={() => void load()} />;

  return (
    <div className="space-y-4">
      <SectionCard title="连接器目录" description={catalog.note}
        extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}>
        <p className="text-sm text-muted-foreground">
          IM 已配置 {catalog.im_configured_count} 个 · 数据源 {catalog.data_source_total} 个。
          配置修改在管理后台完成，运营端只读状态并可做连接测试。
        </p>
      </SectionCard>

      <SectionCard title="IM 平台连接器" description="钉钉/飞书/企业微信/Slack/Telegram 等：任务入口与结果出口">
        <div className="grid gap-3 lg:grid-cols-2">
          {catalog.im.map((c) => {
            const r = results[`im:${c.id}`];
            return (
              <div key={c.id} className="rounded-md border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{c.label}</span>
                  <Badge variant={c.status === 'connected' ? 'success' : c.status === 'needs_config' || c.status === 'adapter_pending' ? 'warning' : 'muted'}>
                    {statusLabel(c.status)}
                  </Badge>
                  <Badge variant="muted">{c.adapter === 'mock' ? 'mock 适配器' : '真实适配器'}</Badge>
                </div>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">{c.adapter_note}</p>
                <p className="mt-1 text-xs">
                  审批卡片：{c.supports_approval_card ? '支持' : '不支持（降级链接跳转）'} ·
                  回调：{c.supports_callback ? '支持' : '不支持'}
                  {c.missing_env.length ? ` · 缺失配置：${c.missing_env.join('、')}` : ''}
                </p>
                {r && <p className="mt-1 text-xs">{r.ok ? '✓' : '✗'} 测试结果：{statusLabel(r.status)}，{r.detail}</p>}
                <div className="mt-2 flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => void test('im', c.id)}><Zap /> 连接测试</Button>
                  <Button size="sm" variant="outline" onClick={() => openAdmin('connectors')}>
                    <ExternalLink /> 去管理后台配置
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      </SectionCard>

      <SectionCard title="数据源连接器" description="选品/热点等数据来源（与管理后台数据源同源）">
        {catalog.data_sources.length === 0 ? <EmptyState title="暂无数据源" /> : (
          <div className="space-y-2">
            {catalog.data_sources.map((s) => {
              const r = results[`data_source:${s.id}`];
              return (
                <div key={s.id} className="flex flex-wrap items-center gap-2 rounded-md border p-3">
                  <span className="font-medium">{s.label}</span>
                  <Badge variant={s.status === 'available' || s.status === 'connected' ? 'success' : 'warning'}>
                    {statusLabel(s.status)}
                  </Badge>
                  <span className="text-xs text-muted-foreground">{s.platform}</span>
                  <span className="w-full text-xs leading-5 text-muted-foreground">{s.detail}</span>
                  {r && <span className="w-full text-xs">{r.ok ? '✓' : '✗'} {statusLabel(r.status)}：{r.detail}</span>}
                  <Button size="sm" variant="outline" onClick={() => void test('data_source', s.id)}><Zap /> 连接测试</Button>
                  <Button size="sm" variant="outline" onClick={() => openAdmin('sources')}>
                    <ExternalLink /> 去管理后台配置
                  </Button>
                </div>
              );
            })}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
