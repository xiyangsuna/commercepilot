import { useCallback, useEffect, useState } from 'react';
import { History, RefreshCw } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { formatShopTime, friendlyError, gapApi, type ActivityEvent } from '../../api';

const TARGETS = [
  { value: 'global', label: '全站最近操作' },
  { value: 'order', label: '订单' },
  { value: 'product', label: '商品' },
  { value: 'inventory', label: '库存 SKU' },
  { value: 'customer', label: '客户' },
];

/**
 * 业务操作日志时间线（可嵌入详情页）：
 * <ActivityTimeline targetType="order" targetId={orderId} embedded />
 * 不传 props 时为独立查询页（选对象类型+填 ID）。
 */
export default function ActivityTimeline({
  targetType: fixedType,
  targetId: fixedId,
  embedded = false,
}: {
  targetType?: string;
  targetId?: string;
  embedded?: boolean;
}) {
  const [targetType, setTargetType] = useState(fixedType ?? 'global');
  const [targetId, setTargetId] = useState(fixedId ?? '');
  const [items, setItems] = useState<ActivityEvent[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (type: string, id: string) => {
    setLoading(true);
    setError(null);
    try {
      const data = await gapApi.activity(type, id);
      setItems(data.items);
      setNotice(data.notice ?? null);
    } catch (e) {
      setError(friendlyError(e, '操作日志加载失败，请稍后重试'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(fixedType ?? targetType, fixedId ?? targetId);
    // 嵌入模式固定对象；独立模式由查询按钮触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fixedType, fixedId]);

  const body = (
    <>
      {!embedded && (
        <div className="mb-4 flex flex-wrap items-end gap-2">
          <div className="space-y-1">
            <Label>对象类型</Label>
            <Select value={targetType} onValueChange={setTargetType}>
              <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
              <SelectContent>
                {TARGETS.map((t) => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label>对象 ID（全站模式可留空）</Label>
            <Input value={targetId} onChange={(e) => setTargetId(e.target.value)} placeholder="如订单 ID" className="w-56" />
          </div>
          <Button onClick={() => void load(targetType, targetId)}>查询</Button>
        </div>
      )}
      {error && (
        <Alert variant="destructive" className="mb-3">
          <AlertTitle>加载失败</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {loading ? (
        <div className="space-y-2">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-12 w-full" />)}</div>
      ) : items.length === 0 ? (
        <EmptyState title="暂无操作记录" description={notice ?? '产生发货、改价、审批等操作后，记录会出现在这里。'} />
      ) : (
        <ol className="relative space-y-4 border-l pl-5">
          {items.map((ev, i) => (
            <li key={`${ev.at}-${i}`} className="relative">
              <span className="absolute -left-[25px] top-1 h-2.5 w-2.5 rounded-full bg-primary" />
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{ev.action_label}</span>
                <Badge variant="outline">{ev.source}</Badge>
                <span className="text-xs text-muted-foreground">
                  {ev.actor} · {formatShopTime(ev.at)}
                </span>
              </div>
              {ev.detail && <p className="mt-0.5 text-sm text-muted-foreground">{ev.detail}</p>}
            </li>
          ))}
        </ol>
      )}
    </>
  );

  if (embedded) return <div>{body}</div>;

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <History className="h-4 w-4" /> 操作日志
        </CardTitle>
        <Button variant="ghost" size="sm" onClick={() => void load(targetType, targetId)}>
          <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新
        </Button>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
