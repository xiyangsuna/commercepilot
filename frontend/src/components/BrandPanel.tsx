import { useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Eye, TriangleAlert } from 'lucide-react';
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { Brand, BrandDetail } from '../types';
import { api, friendlyError } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { DataTable, DescriptionList, EmptyState, LoadingState, MarketBadge, ProvenanceBadge, ScoreBar, percent, toast } from './shared';

function SentimentBar({ brand }: { brand: Brand }) {
  const { positive, neutral, negative } = brand.sentiment;
  return (
    <div className="min-w-[150px]">
      <div className="flex h-2 overflow-hidden rounded-full bg-muted">
        <span className="bg-success" style={{ width: `${positive * 100}%` }} />
        <span className="bg-muted-foreground/40" style={{ width: `${neutral * 100}%` }} />
        <span className="bg-destructive" style={{ width: `${negative * 100}%` }} />
      </div>
      <p className="mt-1 text-xs text-muted-foreground">正 {percent(positive, 0)} · 中 {percent(neutral, 0)} · 负 {percent(negative, 0)}</p>
    </div>
  );
}

export default function BrandPanel({ brands }: { brands: Brand[] }) {
  const [detail, setDetail] = useState<BrandDetail | null>(null);
  const [loadingName, setLoadingName] = useState('');
  const allSeed = brands.length > 0 && brands.every((brand) => brand.is_demo);
  const maxSov = Math.max(...brands.map((brand) => brand.sov), 0.01);

  const openDetail = async (name: string) => {
    setLoadingName(name);
    try {
      setDetail(await api.brandDetail(name));
    } catch (err) {
      toast.error(friendlyError(err, '品牌详情加载失败'));
    } finally {
      setLoadingName('');
    }
  };

  const columns: ColumnDef<Brand, unknown>[] = useMemo(() => [
    {
      accessorKey: 'name',
      header: '品牌',
      size: 220,
      cell: ({ row }) => (
        <span>
          <span className="flex flex-wrap items-center gap-2"><span className="font-medium">{row.original.name}</span><ProvenanceBadge item={row.original} /></span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.category}</span>
        </span>
      ),
    },
    { accessorKey: 'market', header: '市场', size: 90, cell: ({ row }) => <MarketBadge m={row.original.market} /> },
    {
      accessorKey: 'sov',
      header: '声量份额 SOV',
      size: 150,
      cell: ({ row }) => (
        <span className="block min-w-[110px]">
          <span className="font-semibold tabular-nums">{percent(row.original.sov)}</span>
          <span className="mt-1 block"><ScoreBar value={(row.original.sov / maxSov) * 100} /></span>
        </span>
      ),
    },
    { accessorKey: 'volume', header: '声量', size: 100, cell: ({ row }) => row.original.volume.toLocaleString('zh-CN') },
    { id: 'sentiment', accessorFn: (row) => row.sentiment.positive, header: '情感结构', size: 190, cell: ({ row }) => <SentimentBar brand={row.original} /> },
    { accessorKey: 'price_band', header: '价格带', size: 130 },
    { accessorKey: 'hotspot_count', header: '关联热点', size: 100 },
    {
      id: 'actions',
      header: '操作',
      size: 110,
      enableSorting: false,
      cell: ({ row }) => <Button variant="outline" size="sm" disabled={loadingName === row.original.name} onClick={(event) => { event.stopPropagation(); void openDetail(row.original.name); }}><Eye /> 详情</Button>,
    },
  ], [loadingName, maxSov]);

  if (!brands.length) return <EmptyState title="暂无品牌数据" description="品牌真实数据源未接入或当前市场暂无数据：接通数据源并刷新后这里会展示声量与情感；未接入时不展示模拟品牌。" />;

  return (
    <div className="space-y-4">
      {allSeed && (
        <Alert variant="warning">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>品牌真实数据未接入</AlertTitle>
          <AlertDescription>当前品牌 SOV、情感与价格带为后端标记的离线种子品牌（仅开发环境），只能用于验证页面流程，不能作为定价、投放或竞品结论依据。接通真实品牌数据源后将自动切换为真实数据。</AlertDescription>
        </Alert>
      )}
      <DataTable columns={columns} data={brands} getRowId={(row) => row.name} searchPlaceholder="搜索品牌/类目…" pageSize={10} totalLabel="个品牌" />

      <Sheet open={!!detail} onOpenChange={(open) => { if (!open) setDetail(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
          <SheetHeader>
            <SheetTitle>{detail ? `${detail.name} 品牌详情` : '品牌详情'}</SheetTitle>
            <SheetDescription>查看情感趋势、相关热点与竞品矩阵；数据来源已在页内明确标注。</SheetDescription>
          </SheetHeader>
          {detail ? (
            <div className="mt-5 space-y-5">
              <DescriptionList items={[
                { label: '品牌', value: <span className="flex items-center gap-2"><strong>{detail.name}</strong><ProvenanceBadge item={detail} /></span> },
                { label: '类目', value: detail.category },
                { label: '市场', value: <MarketBadge m={detail.market} /> },
                { label: '价格带', value: detail.price_band },
                { label: '声量', value: detail.volume.toLocaleString('zh-CN') },
                { label: 'SOV', value: percent(detail.sov) },
                { label: '正面情感', value: percent(detail.sentiment.positive) },
                { label: '负面情感', value: percent(detail.sentiment.negative) },
              ]} />
              <div>
                <p className="mb-2 text-sm font-medium">情感趋势</p>
                {detail.sentiment_trend.length ? (
                  <ResponsiveContainer width="100%" height={230}>
                    <LineChart data={detail.sentiment_trend} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
                      <CartesianGrid stroke="#E7E8F0" strokeDasharray="3 3" />
                      <XAxis dataKey="date" tick={{ fill: '#5B5E75', fontSize: 11 }} />
                      <YAxis tick={{ fill: '#5B5E75', fontSize: 11 }} />
                      <Tooltip />
                      <Legend />
                      <Line type="monotone" dataKey="positive" name="正面" stroke="#027a48" strokeWidth={2} dot={false} />
                      <Line type="monotone" dataKey="negative" name="负面" stroke="#b42318" strokeWidth={2} dot={false} />
                    </LineChart>
                  </ResponsiveContainer>
                ) : <EmptyState compact title="暂无情感趋势" description="该品牌暂无情感趋势序列，数据源刷新后查看。" />}
              </div>
              <div>
                <p className="mb-2 text-sm font-medium">相关热点</p>
                {detail.related_hotspots.length ? (
                  <div className="flex flex-wrap gap-2">
                    {detail.related_hotspots.map((hotspot) => <Badge key={hotspot.topic} variant="secondary">{hotspot.topic} · 共现 {hotspot.cooccurrence}</Badge>)}
                  </div>
                ) : <EmptyState compact title="暂无相关热点" description="该品牌暂无关联热点，热点日报更新后查看。" />}
              </div>
              <div>
                <p className="mb-2 text-sm font-medium">竞品矩阵</p>
                {detail.competitors.length ? (
                  <DataTable
                    enableSearch={false}
                    pageSize={10}
                    data={detail.competitors}
                    getRowId={(row) => row.name}
                    columns={[
                      { accessorKey: 'name', header: '竞品' },
                      { accessorKey: 'volume', header: '声量', cell: ({ row }) => row.original.volume.toLocaleString('zh-CN') },
                      { accessorKey: 'sov', header: 'SOV', cell: ({ row }) => percent(row.original.sov) },
                      { accessorKey: 'sentiment_positive', header: '正面情感', cell: ({ row }) => percent(row.original.sentiment_positive) },
                      { accessorKey: 'price_band', header: '价格带' },
                    ]}
                  />
                ) : <EmptyState compact title="暂无竞品矩阵" description="该品牌暂无竞品对比数据，数据源刷新后查看。" />}
              </div>
            </div>
          ) : <LoadingState label="正在加载品牌详情…" variant="list" />}
        </SheetContent>
      </Sheet>
    </div>
  );
}
