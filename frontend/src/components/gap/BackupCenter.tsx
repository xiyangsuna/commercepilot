import { useCallback, useEffect, useState } from 'react';
import { DatabaseBackup, RefreshCw, RotateCcw } from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatBytes, formatShopTime, friendlyError, gapApi, type BackupItem } from '../../api';

const KIND_LABELS: Record<string, string> = {
  manual: '手动', scheduled: '定时', pre_restore: '恢复前副本',
};

/** 备份与恢复：手动备份、列表、恢复须输入文件名二次确认（限管理员）。 */
export default function BackupCenter() {
  const [items, setItems] = useState<BackupItem[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [restoreTarget, setRestoreTarget] = useState<BackupItem | null>(null);
  const [confirmText, setConfirmText] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await gapApi.backups();
      setItems(data.items);
      setNotice(data.notice ?? null);
    } catch (e) {
      setError(friendlyError(e, '备份列表加载失败，请稍后重试'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const create = async () => {
    setBusy(true);
    try {
      const rec = await gapApi.createBackup();
      toast.success(`备份完成：${rec.filename}`);
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };

  const restore = async () => {
    if (!restoreTarget) return;
    setBusy(true);
    try {
      const r = await gapApi.restoreBackup(restoreTarget.filename, confirmText);
      toast.success(`已恢复 ${r.restored}（恢复前副本：${r.pre_restore_backup}）`);
      setRestoreTarget(null);
      setConfirmText('');
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <DatabaseBackup className="h-4 w-4" /> 备份与恢复
        </CardTitle>
        <div className="flex gap-2">
          <Button variant="ghost" size="sm" onClick={() => void load()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新
          </Button>
          <Button size="sm" onClick={() => void create()} disabled={busy}>
            {busy ? '备份中…' : '立即备份'}
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {error && (
          <Alert variant="destructive" className="mb-3">
            <AlertTitle>加载失败</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {loading ? (
          <div className="space-y-2">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
        ) : items.length === 0 ? (
          <EmptyState title="暂无备份" description={notice ?? '点击「立即备份」创建第一份手动备份，系统也会每日自动备份。'} />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>备份文件</TableHead><TableHead>类型</TableHead>
                <TableHead className="text-right">大小</TableHead><TableHead>时间</TableHead>
                <TableHead>备注</TableHead><TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((b) => (
                <TableRow key={b.id}>
                  <TableCell className="font-mono text-xs">{b.filename}</TableCell>
                  <TableCell><Badge variant="outline">{KIND_LABELS[b.kind] ?? b.kind}</Badge></TableCell>
                  <TableCell className="text-right">{formatBytes(b.size_bytes)}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">{formatShopTime(b.created_at)}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">{b.note || '-'}</TableCell>
                  <TableCell className="text-right">
                    <Button variant="ghost" size="sm" onClick={() => { setRestoreTarget(b); setConfirmText(''); }}>
                      <RotateCcw className="mr-1 h-3.5 w-3.5" /> 恢复
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        {restoreTarget && (
          <Alert variant="destructive" className="mt-4">
            <AlertTitle>确认恢复备份？</AlertTitle>
            <AlertDescription className="space-y-3">
              <p>
                恢复将把当前数据替换为备份 <span className="font-mono">{restoreTarget.filename}</span> 的内容。
                系统会先自动留存当前数据的副本（恢复前副本），误恢复也可回退。
                请在下方输入该备份文件名以确认：
              </p>
              <div className="flex flex-wrap items-end gap-2">
                <div className="space-y-1">
                  <Label>输入备份文件名确认</Label>
                  <Input value={confirmText} onChange={(e) => setConfirmText(e.target.value)}
                    placeholder={restoreTarget.filename} className="w-80 font-mono text-xs" />
                </div>
                <Button variant="destructive" disabled={busy || confirmText.trim() !== restoreTarget.filename}
                  onClick={() => void restore()}>
                  确认恢复
                </Button>
                <Button variant="outline" onClick={() => setRestoreTarget(null)}>取消</Button>
              </div>
            </AlertDescription>
          </Alert>
        )}
        <p className="mt-3 text-xs text-muted-foreground">
          备份与恢复限管理员；恢复前自动留存当前副本，确认文件名不一致时拒绝执行且数据不变。
        </p>
      </CardContent>
    </Card>
  );
}
