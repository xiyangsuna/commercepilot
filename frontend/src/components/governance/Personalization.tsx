import { useCallback, useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Save } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { ErrorState, FormField, LoadingState, PageShell, SectionCard, toast } from '../shared';
import { friendlyError, govApi } from '../../api';

const THEME_LABELS: Record<string, string> = { light: '浅色', dark: '深色', system: '跟随系统' };
const CHANNEL_LABELS: Record<string, string> = {
  taobao: '淘宝', tmall: '天猫', jd: '京东', pinduoduo: '拼多多',
  douyin: '抖音', xiaohongshu: '小红书', amazon: '亚马逊', shopify: 'Shopify', other: '其他',
};

/** 个性化配置：用户级偏好（自助）+ 站点品牌（admin），运营端读取生效。 */
export default function Personalization() {
  const [prefs, setPrefs] = useState<Record<string, unknown> | null>(null);
  const [prefsDefault, setPrefsDefault] = useState(false);
  const [options, setOptions] = useState<{ themes: string[]; languages: string[]; timezones: string[]; channels: string[] } | null>(null);
  const [brand, setBrand] = useState<{ site_name: string; logo_text: string; theme_color: string; slogan: string } | null>(null);
  const [brandDefault, setBrandDefault] = useState(false);
  const [saving, setSaving] = useState('');

  // 批 6：拉取改 react-query；prefs/brand 是可编辑表单，query 数据到达后同步进本地编辑态（原 load 口径）。
  const queryClient = useQueryClient();
  const personalQuery = useQuery({
    queryKey: ['governance', 'personalization'],
    queryFn: async () => {
      const [p, b] = await Promise.all([govApi.prefs(), govApi.brand()]);
      return { prefsResp: p, brandResp: b };
    },
  });
  const loading = personalQuery.isPending;
  const error = personalQuery.error ? friendlyError(personalQuery.error, '个性化配置加载失败') : '';

  useEffect(() => {
    if (!personalQuery.data) return;
    setPrefs(personalQuery.data.prefsResp.prefs);
    setPrefsDefault(personalQuery.data.prefsResp.is_default);
    setOptions(personalQuery.data.prefsResp.options);
    setBrand(personalQuery.data.brandResp.brand);
    setBrandDefault(personalQuery.data.brandResp.is_default);
  }, [personalQuery.data]);

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'personalization'] }),
    [queryClient],
  );

  const savePrefs = async () => {
    if (!prefs) return;
    setSaving('prefs');
    try {
      await govApi.putPrefs(prefs);
      toast.success('偏好已保存，运营端将按新偏好生效');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '偏好保存失败'));
    } finally {
      setSaving('');
    }
  };

  const saveBrand = async () => {
    if (!brand) return;
    setSaving('brand');
    try {
      await govApi.putBrand(brand);
      toast.success('站点品牌已保存，运营端与管理后台标题区将更新');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '品牌保存失败'));
    } finally {
      setSaving('');
    }
  };

  const prefSelect = (key: string, label: string, values: string[], labels?: Record<string, string>) => (
    <FormField label={label}>
      <Select value={String(prefs?.[key] ?? '')} onValueChange={(v) => setPrefs({ ...(prefs ?? {}), [key]: v })}>
        <SelectTrigger><SelectValue /></SelectTrigger>
        <SelectContent>
          {values.map((v) => <SelectItem key={v} value={v}>{labels?.[v] ?? v}</SelectItem>)}
        </SelectContent>
      </Select>
    </FormField>
  );

  const notifySwitch = (key: string, label: string) => (
    <div className="flex items-center justify-between py-2">
      <span className="text-sm">{label}</span>
      <Switch checked={Boolean(prefs?.[key])} onCheckedChange={(v) => setPrefs({ ...(prefs ?? {}), [key]: v })} />
    </div>
  );

  return (
    <PageShell kicker="PERSONALIZATION" subtitle="用户级偏好由本人自助维护并在运营端生效；站点品牌由管理员维护，运营端与管理后台共同读取。"
      title="个性化配置"
      description="用户级偏好由本人自助维护并在运营端生效；站点品牌由管理员维护，运营端与管理后台共同读取。"
      breadcrumb={['CommercePilot', '管理后台', '用户与体验', '个性化配置']}
      workflow="修改偏好或品牌（1 步）→ 保存生效"
    >
      {loading ? <LoadingState label="正在加载配置…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <div className="grid gap-6 xl:grid-cols-2">
          <SectionCard title="我的偏好" description="仅影响当前登录账号" extra={prefsDefault ? <Badge variant="warning">默认·待确认</Badge> : undefined}>
            {prefs && options && (
              <div className="space-y-8">
                <div className="grid gap-6 sm:grid-cols-2">
                  {prefSelect('theme', '主题', options.themes, THEME_LABELS)}
                  {prefSelect('language', '语言', options.languages, { 'zh-CN': '简体中文', 'en-US': 'English' })}
                  {prefSelect('timezone', '时区', options.timezones)}
                  {prefSelect('default_channel', '默认渠道', options.channels, CHANNEL_LABELS)}
                </div>
                <div className="divide-y divide-border">
                  {notifySwitch('notify_daily_report', '日报通知')}
                  {notifySwitch('notify_approval', '审批待办通知')}
                  {notifySwitch('notify_anomaly', '异常告警通知')}
                </div>
                <Button disabled={saving === 'prefs'} onClick={() => void savePrefs()}><Save /> {saving === 'prefs' ? '保存中…' : '保存偏好'}</Button>
              </div>
            )}
          </SectionCard>
          <SectionCard title="站点品牌" description="全站生效（运营端与管理后台）" extra={brandDefault ? <Badge variant="warning">默认·待确认</Badge> : undefined}>
            {brand && (
              <div className="space-y-4">
                <div className="grid gap-6 sm:grid-cols-2">
                  <FormField label="站点名称"><Input value={brand.site_name} onChange={(e) => setBrand({ ...brand, site_name: e.target.value })} /></FormField>
                  <FormField label="Logo 文案"><Input value={brand.logo_text} maxLength={8} onChange={(e) => setBrand({ ...brand, logo_text: e.target.value })} /></FormField>
                  <FormField label="主题色" hint="格式 #RRGGBB">
                    <div className="flex items-center gap-2">
                      <Input type="color" className="h-10 w-14 p-1" value={brand.theme_color} onChange={(e) => setBrand({ ...brand, theme_color: e.target.value })} />
                      <Input value={brand.theme_color} onChange={(e) => setBrand({ ...brand, theme_color: e.target.value })} />
                    </div>
                  </FormField>
                  <FormField label="标语"><Input value={brand.slogan} onChange={(e) => setBrand({ ...brand, slogan: e.target.value })} /></FormField>
                </div>
                <div className="flex items-center gap-3 bx-card p-5">
                  <span className="flex h-10 w-10 items-center justify-center rounded-md text-sm font-bold text-white" style={{ backgroundColor: brand.theme_color }}>{brand.logo_text}</span>
                  <span><span className="block font-semibold">{brand.site_name}</span><span className="block text-xs text-muted-foreground">{brand.slogan}</span></span>
                </div>
                <Button disabled={saving === 'brand'} onClick={() => void saveBrand()}><Save /> {saving === 'brand' ? '保存中…' : '保存品牌'}</Button>
              </div>
            )}
          </SectionCard>
        </div>
      )}
    </PageShell>
  );
}
