import { useCallback, useEffect, useState } from 'react';
import { Copy, ExternalLink, Globe } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, PageShell, SectionCard, fmtTime, toast } from '../shared';
import { API_BASE } from '../../api';
import { isMockSession } from '../../mock/session';
import { friendlyError, govApi, withConfirm, type PublicationItem } from './govApi';

const KIND_OPTIONS = [
  { value: 'daily_report', label: '经营日报' },
  { value: 'selection', label: '选品结论页' },
  { value: 'activity', label: '活动页' },
];

/** 网页发布管理：站内真实内容一键发布为可分享链接（脱敏）。 */
export default function PublishAdmin() {
  const [items, setItems] = useState<PublicationItem[]>([]);
  const [note, setNote] = useState('');
  const [kind, setKind] = useState('daily_report');
  const [title, setTitle] = useState('');
  const [days, setDays] = useState('30');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [publishing, setPublishing] = useState(false);
  const [preview, setPreview] = useState<PublicationItem | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await govApi.publishList();
      setItems(result.items);
      setNote(result.note);
    } catch (err) {
      setError(friendlyError(err, '发布列表加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const publish = async () => {
    setPublishing(true);
    try {
      const result = await govApi.publish(kind, title.trim(), Number(days) || 30);
      toast.success(`已发布「${result.title}」，分享链接已生成（脱敏命中 ${result.sanitized_hits} 处）`);
      setTitle('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '发布失败'));
    } finally {
      setPublishing(false);
    }
  };

  const toggle = async (p: PublicationItem) => {
    try {
      if (p.status === 'published') {
        const done = await withConfirm(`下线「${p.title}」`, (confirm) => govApi.publishStatus(p.id, 'offline', confirm));
        if (done) toast.success('已下线，分享链接立即失效');
      } else {
        await govApi.publishStatus(p.id, 'published', false);
        toast.success('已重新上线');
      }
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '操作失败'));
    }
  };

  const openPreview = (p: PublicationItem) => {
    if (isMockSession()) { setPreview(p); return; }
    window.open(`${API_BASE}${p.share_path}`, '_blank');
  };

  const copyLink = async (p: PublicationItem) => {
    if (isMockSession()) { toast.info('演示模式：分享链接为展示口径，未生成可外访的真实链接'); return; }
    const url = `${window.location.origin}${API_BASE}${p.share_path}`;
    try {
      await navigator.clipboard.writeText(url);
      toast.success('分享链接已复制');
    } catch {
      toast.warning(`复制失败，请手动复制：${url}`);
    }
  };

  const columns = [
    { accessorKey: 'title', header: '页面', cell: ({ row }: { row: { original: PublicationItem } }) => <span><span className="block font-medium">{row.original.title}</span><span className="text-xs text-muted-foreground">{row.original.kind_label} · {row.original.slug}</span></span> },
    { accessorKey: 'status', header: '状态', size: 110, cell: ({ row }: { row: { original: PublicationItem } }) => row.original.expired ? <Badge variant="warning">已过期</Badge> : row.original.status === 'published' ? <Badge variant="success">已发布</Badge> : <Badge variant="danger">已下线</Badge> },
    { accessorKey: 'views', header: '访问量', size: 90 },
    { accessorKey: 'expires_at', header: '有效期至', size: 170, cell: ({ row }: { row: { original: PublicationItem } }) => fmtTime(row.original.expires_at) },
    { accessorKey: 'created_by', header: '发布人', size: 110 },
    {
      id: 'actions', header: '操作', size: 280,
      cell: ({ row }: { row: { original: PublicationItem } }) => (
        <span className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => void copyLink(row.original)}><Copy className="h-3.5 w-3.5" /> 复制链接</Button>
          <Button size="sm" variant="outline" onClick={() => openPreview(row.original)}><ExternalLink className="h-3.5 w-3.5" /> 预览</Button>
          <Button size="sm" variant="outline" onClick={() => void toggle(row.original)}>{row.original.status === 'published' ? '下线' : '上线'}</Button>
        </span>
      ),
    },
  ];

  return (
    <PageShell
      title="网页发布管理"
      description="把站内真实内容（经营日报、选品结论、活动页）一键发布为可分享链接；链接脱敏，不暴露内部 ID 与密钥。"
      breadcrumb={['CommercePilot', '管理后台', '数据与运营', '网页发布']}
      workflow="选择内容类型（1 步）→ 发布生成链接 → 分享/下线"
    >
      <div className="grid gap-4 xl:grid-cols-3">
        <SectionCard title="一键发布" description="内容来自站内真实数据，发布时自动脱敏">
          <div className="space-y-3">
            <FormField label="内容类型">
              <Select value={kind} onValueChange={setKind}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>{KIND_OPTIONS.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}</SelectContent>
              </Select>
            </FormField>
            <FormField label="标题（可选）"><Input value={title} placeholder="留空用默认标题" onChange={(e) => setTitle(e.target.value)} /></FormField>
            <FormField label="有效期（天）"><Input type="number" min={1} max={365} value={days} onChange={(e) => setDays(e.target.value)} /></FormField>
            <Button disabled={publishing} onClick={() => void publish()}><Globe /> {publishing ? '发布中…' : '发布生成链接'}</Button>
            <p className="text-xs leading-5 text-muted-foreground">选品结论页需先有分析结论、活动页需先有活动；缺数据时系统会明示缺失，不生成空页面。</p>
          </div>
        </SectionCard>
        <SectionCard title="已发布页面" description={note} className="xl:col-span-2">
          {loading ? <LoadingState label="正在加载发布列表…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
            <DataTable columns={columns as never} data={items} getRowId={(row) => String(row.id)} pageSize={10} totalLabel="个发布页面" />
          ) : <EmptyState title="暂无发布页面" description="在左侧选择内容类型，一键发布生成分享链接。" />}
        </SectionCard>
      </div>
      {preview && (
        <SectionCard title={`预览：${preview.title}`} description="演示模式页内预览（静态展示版无真实分享服务，不打开死链）" className="mt-4">
          <div className="space-y-2 text-sm leading-6">
            <p><span className="text-muted-foreground">类型：</span>{preview.kind_label} · {preview.slug}</p>
            <p><span className="text-muted-foreground">状态：</span>{preview.expired ? '已过期' : preview.status === 'published' ? '已发布' : '已下线'} · 访问量 {preview.views ?? 0} · 发布人 {preview.created_by}</p>
            <p className="rounded-md bg-muted/60 p-3">这是展示版的页内预览：真实模式下此处打开脱敏后的分享页（经营日报/选品结论/活动页正文），链接可外访且下线即失效。演示数据不生成真实外链，避免静态托管 404。</p>
            <Button variant="outline" onClick={() => setPreview(null)}>关闭预览</Button>
          </div>
        </SectionCard>
      )}
    </PageShell>
  );
}
