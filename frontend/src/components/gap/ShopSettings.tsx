import { useCallback, useEffect, useState } from 'react';
import { Copy, KeyRound, Plug, RefreshCw, Save, Store, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';
import {
  formatShopTime, friendlyError, gapApi, setShopTimezone,
  type ApiToken, type IntegrationItem, type ShopSettings as SettingsData,
} from '../../api';

const CHANNEL_LABELS: Record<string, string> = {
  taobao: '淘宝', tmall: '天猫', jd: '京东', pinduoduo: '拼多多',
  douyin: '抖音', xiaohongshu: '小红书', amazon: 'Amazon',
  shopify: 'Shopify', other: '其他',
};

function DefaultBadge({ isDefault }: { isDefault?: boolean }) {
  return isDefault ? <Badge variant="outline">默认·待确认</Badge> : null;
}

/** 店铺设置：店铺资料/默认渠道/时区货币 + API 令牌 + 接入状态（needs_key 显形）。 */
export default function ShopSettings() {
  const [data, setData] = useState<SettingsData | null>(null);
  const [form, setForm] = useState({ shop_name: '', default_channel: 'taobao', timezone: 'Asia/Shanghai', currency: 'CNY', contact: '', announcement: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tokens, setTokens] = useState<ApiToken[]>([]);
  const [tokenNotice, setTokenNotice] = useState<string | null>(null);
  const [tokenName, setTokenName] = useState('');
  const [newToken, setNewToken] = useState<string | null>(null);
  const [integrations, setIntegrations] = useState<IntegrationItem[]>([]);
  const [integrationNotice, setIntegrationNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const s = await gapApi.settings();
      setData(s);
      setForm(s.settings);
      setShopTimezone(s.settings.timezone);
    } catch (e) {
      setError(friendlyError(e, '店铺设置加载失败，请稍后重试'));
    }
    try {
      const t = await gapApi.tokens();
      setTokens(t.items);
      setTokenNotice(t.notice ?? null);
    } catch { /* 令牌区失败不阻塞设置 */ }
    try {
      const i = await gapApi.integrations();
      setIntegrations(i.items);
      setIntegrationNotice(i.notice ?? null);
    } catch { /* 接入状态失败不阻塞设置 */ }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const save = async () => {
    setSaving(true);
    try {
      const s = await gapApi.updateSettings(form);
      setData(s);
      setShopTimezone(s.settings.timezone);
      toast.success('店铺设置已保存');
    } catch (e) {
      toast.error(friendlyError(e));
    } finally {
      setSaving(false);
    }
  };

  const createToken = async () => {
    if (!tokenName.trim()) {
      toast.error('请填写令牌名称');
      return;
    }
    try {
      const r = await gapApi.createToken(tokenName.trim(), 90);
      setNewToken(r.token);
      setTokenName('');
      toast.success('令牌已创建，明文仅显示一次');
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    }
  };

  const revoke = async (id: number) => {
    try {
      await gapApi.revokeToken(id);
      toast.success('令牌已吊销');
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    }
  };

  const copyToken = async () => {
    if (!newToken) return;
    try {
      await navigator.clipboard.writeText(newToken);
      toast.success('已复制令牌');
    } catch {
      toast.error('复制失败，请手动选中复制');
    }
  };

  if (!data && !error) {
    return <div className="space-y-2">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-12 w-full" />)}</div>;
  }

  return (
    <div className="space-y-4">
      {error && (
        <Alert variant="destructive">
          <AlertTitle>加载失败</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      <Tabs defaultValue="shop">
        <TabsList>
          <TabsTrigger value="shop"><Store className="mr-1 h-3.5 w-3.5" /> 店铺资料</TabsTrigger>
          <TabsTrigger value="tokens"><KeyRound className="mr-1 h-3.5 w-3.5" /> API 令牌</TabsTrigger>
          <TabsTrigger value="integrations"><Plug className="mr-1 h-3.5 w-3.5" /> 接入状态</TabsTrigger>
        </TabsList>

        <TabsContent value="shop">
          <Card>
            <CardHeader><CardTitle className="text-base">店铺设置</CardTitle></CardHeader>
            <CardContent className="space-y-4">
              {data?.notice && (
                <Alert><AlertTitle>待确认</AlertTitle><AlertDescription>{data.notice}</AlertDescription></Alert>
              )}
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1">
                  <Label className="flex items-center gap-2">店铺名称 <DefaultBadge isDefault={data?.is_default.shop_name} /></Label>
                  <Input value={form.shop_name} onChange={(e) => setForm({ ...form, shop_name: e.target.value })} placeholder="如：XX 汽车用品旗舰店" />
                </div>
                <div className="space-y-1">
                  <Label className="flex items-center gap-2">默认渠道 <DefaultBadge isDefault={data?.is_default.default_channel} /></Label>
                  <Select value={form.default_channel} onValueChange={(v) => setForm({ ...form, default_channel: v })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {(data?.options.channels ?? []).map((c) => (
                        <SelectItem key={c} value={c}>{CHANNEL_LABELS[c] ?? c}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label className="flex items-center gap-2">时区 <DefaultBadge isDefault={data?.is_default.timezone} /></Label>
                  <Select value={form.timezone} onValueChange={(v) => setForm({ ...form, timezone: v })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {(data?.options.timezones ?? []).map((tz) => <SelectItem key={tz} value={tz}>{tz}</SelectItem>)}
                    </SelectContent>
                  </Select>
                  <p className="text-xs text-muted-foreground">通知、导出、日志等时间按此时区展示。</p>
                </div>
                <div className="space-y-1">
                  <Label className="flex items-center gap-2">货币 <DefaultBadge isDefault={data?.is_default.currency} /></Label>
                  <Select value={form.currency} onValueChange={(v) => setForm({ ...form, currency: v })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {(data?.options.currencies ?? []).map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label>联系方式</Label>
                  <Input value={form.contact} onChange={(e) => setForm({ ...form, contact: e.target.value })} placeholder="客服电话/微信（选填）" />
                </div>
              </div>
              <div className="space-y-1">
                <Label>店铺公告（内部备忘）</Label>
                <Textarea value={form.announcement} onChange={(e) => setForm({ ...form, announcement: e.target.value })} rows={2} />
              </div>
              <Button onClick={() => void save()} disabled={saving}>
                <Save className="mr-1 h-3.5 w-3.5" /> {saving ? '保存中…' : '保存设置'}
              </Button>
              <p className="text-xs text-muted-foreground">保存限管理员；运营账号可查看当前口径。</p>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="tokens">
          <Card>
            <CardHeader><CardTitle className="text-base">API 令牌（个人访问令牌）</CardTitle></CardHeader>
            <CardContent className="space-y-4">
              <p className="text-sm text-muted-foreground">
                供自有脚本或 ERP 对接使用。服务端仅存哈希，列表脱敏展示；明文仅创建时显示一次。
              </p>
              <div className="flex flex-wrap items-end gap-2">
                <div className="space-y-1">
                  <Label>令牌名称</Label>
                  <Input value={tokenName} onChange={(e) => setTokenName(e.target.value)} placeholder="如：ERP 对接" className="w-56" />
                </div>
                <Button onClick={() => void createToken()}>创建令牌（90 天）</Button>
              </div>
              {newToken && (
                <Alert>
                  <AlertTitle>新令牌（仅显示一次）</AlertTitle>
                  <AlertDescription className="flex flex-wrap items-center gap-2">
                    <code className="break-all font-mono text-xs">{newToken}</code>
                    <Button variant="outline" size="sm" onClick={() => void copyToken()}>
                      <Copy className="mr-1 h-3.5 w-3.5" /> 复制
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setNewToken(null)}>我已保存，关闭</Button>
                  </AlertDescription>
                </Alert>
              )}
              {tokens.length === 0 ? (
                <EmptyState title="暂无 API 令牌" description={tokenNotice ?? '创建后会出现在这里。'} />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>名称</TableHead><TableHead>令牌</TableHead><TableHead>状态</TableHead>
                      <TableHead>创建</TableHead><TableHead>最近使用</TableHead><TableHead className="text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {tokens.map((t) => (
                      <TableRow key={t.id}>
                        <TableCell>{t.name}</TableCell>
                        <TableCell className="font-mono text-xs">{t.masked}</TableCell>
                        <TableCell>
                          <Badge variant={t.status === 'active' ? 'secondary' : 'outline'}>{t.status_label}</Badge>
                        </TableCell>
                        <TableCell className="text-sm text-muted-foreground">{formatShopTime(t.created_at)}</TableCell>
                        <TableCell className="text-sm text-muted-foreground">{formatShopTime(t.last_used_at)}</TableCell>
                        <TableCell className="text-right">
                          {t.status === 'active' && (
                            <Button variant="ghost" size="sm" onClick={() => void revoke(t.id)}>
                              <Trash2 className="mr-1 h-3.5 w-3.5" /> 吊销
                            </Button>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="integrations">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <CardTitle className="text-base">数据源接入状态</CardTitle>
              <Button variant="ghost" size="sm" onClick={() => void load()}>
                <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新
              </Button>
            </CardHeader>
            <CardContent>
              {integrationNotice && (
                <Alert className="mb-3"><AlertTitle>接入提示</AlertTitle><AlertDescription>{integrationNotice}</AlertDescription></Alert>
              )}
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>数据源</TableHead><TableHead>状态</TableHead><TableHead>影响</TableHead><TableHead>配置入口</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {integrations.map((i) => (
                    <TableRow key={i.id}>
                      <TableCell>
                        <div className="font-medium">{i.name}</div>
                        <div className="text-xs text-muted-foreground">{i.platform}</div>
                      </TableCell>
                      <TableCell>
                        <Badge variant={i.needs_key ? 'destructive' : 'secondary'}>
                          {i.needs_key ? '待接入' : i.status}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-sm text-muted-foreground">{i.impact}</TableCell>
                      <TableCell className="text-sm">{i.config_entry}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <p className="mt-3 text-xs text-muted-foreground">
                密钥在管理后台填写（不进运营端）；配置后自动启用，未接入期间相关结论明示缺失，不使用演示数据冒充。
              </p>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
