import { isMockSession } from '../../mock/session';
import { useCallback, useEffect, useState } from 'react';
import { Download, FileDown, RefreshCw, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatShopTime, friendlyError, gapApi, type ExportJob } from './gapApi';

/** 导出中心：统一 CSV 导出任务、下载与下载记录。 */
export default function ExportCenter() {
  const [items, setItems] = useState<ExportJob[]>([]);
  const [kinds, setKinds] = useState<{ value: string; label: string }[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyKind, setBusyKind] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await gapApi.exports();
      setItems(data.items);
      setKinds(data.kinds);
      setNotice(data.notice ?? null);
    } catch (e) {
      setError(friendlyError(e, '导出记录加载失败，请稍后重试'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const create = async (kind: string, label: string) => {
    setBusyKind(kind);
    try {
      const job = await gapApi.createExport(kind);
      toast.success(`${label}导出完成：${job.row_count} 行`);
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    } finally {
      setBusyKind(null);
    }
  };

  const download = async (job: ExportJob) => {
    try {
      await gapApi.downloadExport(job.id, job.filename);
      toast.success('已开始下载');
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    }
  };

  const remove = async (job: ExportJob) => {
    try {
      await gapApi.deleteExport(job.id);
      toast.success('导出记录已删除');
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    }
  };

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <FileDown className="h-4 w-4" /> 导出中心
        </CardTitle>
        <Button variant="ghost" size="sm" onClick={() => void load()}>
          <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新
        </Button>
      </CardHeader>
      <CardContent>
        <div className="mb-4 flex flex-wrap gap-2">
          {kinds.map((k) => (
            <Button key={k.value} variant="outline" size="sm"
              disabled={busyKind === k.value}
              onClick={() => void create(k.value, k.label)}>
              <Download className="mr-1 h-3.5 w-3.5" />
              {busyKind === k.value ? '生成中…' : `导出${k.label}`}
            </Button>
          ))}
        </div>
        {error && (
          <Alert variant="destructive" className="mb-3">
            <AlertTitle>加载失败</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {loading ? (
          <div className="space-y-2">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
        ) : items.length === 0 ? (
          <EmptyState title="暂无导出记录" description={notice ?? '发起一次导出后，任务与下载记录会出现在这里。'} />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>文件</TableHead>
                <TableHead>类型</TableHead>
                <TableHead className="text-right">行数</TableHead>
                <TableHead>创建</TableHead>
                <TableHead>下载记录</TableHead>
                <TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((job) => (
                <TableRow key={job.id}>
                  <TableCell className="font-mono text-xs">{job.filename}</TableCell>
                  <TableCell><Badge variant="outline">{job.kind_label}</Badge></TableCell>
                  <TableCell className="text-right">{job.row_count}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {formatShopTime(job.created_at)} · {job.created_by || '商家'}
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    {job.download_count > 0
                      ? `已下载 ${job.download_count} 次 · ${formatShopTime(job.downloaded_at)}`
                      : '未下载'}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button variant="ghost" size="sm" onClick={() => void download(job)}>
                      <Download className="mr-1 h-3.5 w-3.5" /> 下载
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => void remove(job)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <p className="mt-3 text-xs text-muted-foreground">
          {isMockSession() ? '演示模式：导出为演示台账数据（展示口径，不代表真实经营数据）；导出完成会进入通知中心。' : '导出为真实台账数据（无数据时生成仅表头文件并明示 0 行）；导出完成会进入通知中心。'}
        </p>
      </CardContent>
    </Card>
  );
}
