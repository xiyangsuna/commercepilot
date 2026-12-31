import { useCallback, useEffect, useRef, useState } from 'react';
import { FileUp, Play, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Textarea } from '@/components/ui/textarea';
import { formatShopTime, friendlyError, gapApi, type ImportBatch, type ImportCommitResult, type ImportPreview } from '../../api';

const TARGETS = [
  { value: 'products', label: '商品建档' },
  { value: 'orders', label: '订单补录' },
  { value: 'inventory', label: '库存 SKU' },
];

const SAMPLES: Record<string, string> = {
  products: '商品名,售价,成本,渠道\n示例收纳盒,29.9,12,taobao\n',
  orders: '订单号,商品名,数量,金额,渠道\nT20261214001,示例商品,1,29.9,taobao\n',
  inventory: 'SKU,商品名,规格,数量,预警阈值\nSKU-001,示例商品,标准款,50,10\n',
};

/** 数据导入向导：上传/粘贴 → 字段映射预览+错误报告 → 确认提交。 */
export default function ImportWizard() {
  const [target, setTarget] = useState('products');
  const [csvText, setCsvText] = useState('');
  const [filename, setFilename] = useState('');
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ImportCommitResult | null>(null);
  const [batches, setBatches] = useState<ImportBatch[]>([]);
  const [batchNotice, setBatchNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const loadBatches = useCallback(async () => {
    try {
      const data = await gapApi.importBatches();
      setBatches(data.items);
      setBatchNotice(data.notice ?? null);
    } catch { /* 批次列表失败不阻塞向导 */ }
  }, []);

  useEffect(() => { void loadBatches(); }, [loadBatches]);

  const onFile = async (file: File) => {
    const text = await file.text();
    setCsvText(text);
    setFilename(file.name);
    setPreview(null);
    setResult(null);
  };

  const doPreview = async (nextMapping?: Record<string, string>) => {
    if (!csvText.trim()) {
      toast.error('请先粘贴 CSV 或选择文件');
      return;
    }
    setBusy(true);
    try {
      const data = await gapApi.importPreview(target, csvText, nextMapping ?? {});
      setPreview(data);
      setMapping(data.mapping);
      setResult(null);
    } catch (e) {
      toast.error(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };

  const changeMapping = (field: string, column: string) => {
    const next = { ...mapping };
    if (column === '__none__') delete next[field];
    else next[field] = column;
    setMapping(next);
    void doPreview(next);
  };

  const doCommit = async () => {
    setBusy(true);
    try {
      const data = await gapApi.importCommit(target, csvText, mapping, filename);
      setResult(data);
      toast.success(`导入完成：成功 ${data.committed_rows} 行，失败 ${data.invalid_rows + data.failed_rows} 行`);
      await loadBatches();
    } catch (e) {
      toast.error(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <FileUp className="h-4 w-4" /> 数据导入向导
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <div className="space-y-1">
              <Label>导入目标</Label>
              <Select value={target} onValueChange={(v) => { setTarget(v); setPreview(null); setResult(null); }}>
                <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {TARGETS.map((t) => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <Button variant="outline" onClick={() => fileRef.current?.click()}>选择 CSV 文件</Button>
            <input ref={fileRef} type="file" accept=".csv,text/csv" className="hidden"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) void onFile(f); }} />
            <Button variant="ghost" onClick={() => { setCsvText(SAMPLES[target]); setFilename('示例.csv'); setPreview(null); }}>
              填入示例
            </Button>
            {filename && <span className="text-sm text-muted-foreground">{filename}</span>}
          </div>
          <Textarea value={csvText} onChange={(e) => { setCsvText(e.target.value); setPreview(null); }}
            placeholder="在此粘贴 CSV 内容（第一行须为表头，如：商品名,售价,成本,渠道）" rows={6} />
          <Button onClick={() => void doPreview()} disabled={busy}>
            <Play className="mr-1 h-3.5 w-3.5" /> 预览映射与校验
          </Button>

          {preview && (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2 text-sm">
                <Badge variant="outline">共 {preview.total_rows} 行</Badge>
                <Badge variant="secondary">可导入 {preview.valid_rows} 行</Badge>
                <Badge variant={preview.invalid_rows ? 'destructive' : 'outline'}>错误 {preview.invalid_rows} 行</Badge>
              </div>
              {preview.notice && (
                <Alert variant="destructive">
                  <AlertTitle>映射未完整</AlertTitle>
                  <AlertDescription>{preview.notice}</AlertDescription>
                </Alert>
              )}
              <div>
                <p className="mb-2 text-sm font-medium">字段映射（可调整，调整后自动重新校验）</p>
                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {preview.fields.map((f) => (
                    <div key={f.field} className="flex items-center gap-2">
                      <span className="w-24 shrink-0 text-sm">
                        {f.label}{f.required && <span className="text-destructive"> *</span>}
                      </span>
                      <Select value={mapping[f.field] ?? '__none__'} onValueChange={(v) => changeMapping(f.field, v)}>
                        <SelectTrigger className="flex-1"><SelectValue placeholder="未映射" /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="__none__">未映射</SelectItem>
                          {preview.headers.map((h) => <SelectItem key={h} value={h}>{h}</SelectItem>)}
                        </SelectContent>
                      </Select>
                    </div>
                  ))}
                </div>
              </div>
              <div>
                <p className="mb-2 text-sm font-medium">映射预览（前 {preview.preview.length} 行）</p>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>行</TableHead>
                      {preview.fields.map((f) => <TableHead key={f.field}>{f.label}</TableHead>)}
                      <TableHead>校验</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {preview.preview.map((row) => (
                      <TableRow key={row.row}>
                        <TableCell>{row.row}</TableCell>
                        {preview.fields.map((f) => (
                          <TableCell key={f.field}>{row.mapped[f.field] || '-'}</TableCell>
                        ))}
                        <TableCell>
                          {row.errors.length
                            ? <span className="text-sm text-destructive">{row.errors.join('；')}</span>
                            : <Badge variant="secondary">通过</Badge>}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              {preview.errors.length > 0 && (
                <div>
                  <p className="mb-2 text-sm font-medium">错误行报告（{preview.errors.length} 行）</p>
                  <ul className="max-h-40 space-y-1 overflow-auto text-sm text-destructive">
                    {preview.errors.map((e) => (
                      <li key={e.row}>第 {e.row} 行：{e.errors.join('；')}</li>
                    ))}
                  </ul>
                </div>
              )}
              <Button onClick={() => void doCommit()} disabled={busy || preview.unmapped_required.length > 0 || preview.valid_rows === 0}>
                确认导入 {preview.valid_rows} 行（错误行跳过）
              </Button>
            </div>
          )}

          {result && (
            <Alert>
              <AlertTitle>导入完成（批次 {result.batch_id}）</AlertTitle>
              <AlertDescription>
                成功 {result.committed_rows} 行，校验失败 {result.invalid_rows} 行，入库失败 {result.failed_rows} 行。
                {result.errors.length > 0 && (
                  <span className="mt-1 block">
                    {result.errors.slice(0, 5).map((e) => `第 ${e.row} 行：${e.errors.join('；')}`).join('；')}
                  </span>
                )}
              </AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="text-base">导入批次记录</CardTitle>
          <Button variant="ghost" size="sm" onClick={() => void loadBatches()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新
          </Button>
        </CardHeader>
        <CardContent>
          {batches.length === 0 ? (
            <EmptyState title="暂无导入批次" description={batchNotice ?? '完成一次导入提交后，批次记录会出现在这里。'} />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>批次</TableHead><TableHead>目标</TableHead><TableHead>文件</TableHead>
                  <TableHead className="text-right">成功/总行</TableHead><TableHead>时间</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {batches.map((b) => (
                  <TableRow key={b.id}>
                    <TableCell className="font-mono text-xs">{b.id}</TableCell>
                    <TableCell>{b.target_label}</TableCell>
                    <TableCell>{b.filename}</TableCell>
                    <TableCell className="text-right">{b.committed_rows}/{b.total_rows}</TableCell>
                    <TableCell className="text-sm text-muted-foreground">{formatShopTime(b.created_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
