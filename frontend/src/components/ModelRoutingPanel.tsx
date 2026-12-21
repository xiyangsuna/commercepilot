// 管理端模型选择面板（Harness 重构段3）：全局默认模型 + 四角色分别选择。
// 数据源：GET /api/admin/model-providers/presets（27 家预设+配置状态）与
// routes；保存走既有 PUT /routes（保留业务场景路由，只覆盖 default 与
// planner/executor/reflection/conclusion 键）。后端角色路由/流式档位字段
// 并行下发中：缺失时按既有字段渲染并标注「能力档位待后端下发」；保存后
// 回读 GET /routes 校验角色键是否真落库，未落库时明示，不假装已生效。
// 入口：管理后台 → AI 管理 → 模型管理 → 本面板（页内锚点 #model-routing-panel）。
import { useEffect, useMemo, useRef, useState } from 'react';
import { Cpu, KeyRound, RotateCcw, Save, Undo2 } from 'lucide-react';
import { friendlyError } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { SectionCard, toast } from './shared';
import {
  buildRoleRoutesPayload, buildRoutesPayload, connectionLabelOf, connectionStateOf,
  effectiveModelOf, modelProvidersApi, qoderPatConfigured, resolveModelRouting, streamTierOf,
  type ModelRouteSelection, type PresetsResponse, type ProviderPreset,
  type ResolvedModelRouting, type StatusResponse,
} from './modelProvidersApi';
import { streamModeBadgeVariant, streamModeHint, streamModeLabel } from './streamMode';
import { confirmConfigImpact } from './admin/agentAdminApi';

const SYSTEM_VALUE = '__system';
const INHERIT_VALUE = '__inherit';
const DEFAULT_MODEL_VALUE = '__default_model';
const CUSTOM_MODEL_VALUE = '__custom_model';

/** 流式档位徽标：档位已下发显示三档之一；未下发显示「档位待下发」（不冒充）。 */
export function StreamTierBadge({ preset, modelId }: { preset: ProviderPreset; modelId?: string }) {
  const tier = streamTierOf(preset, modelId);
  if (!tier.mode) {
    return <Badge variant="muted" title={tier.fallbackNote}>档位待下发</Badge>;
  }
  return (
    <Badge variant={streamModeBadgeVariant(tier.mode)} title={streamModeHint(tier.mode)}>
      {streamModeLabel(tier.mode)}
    </Badge>
  );
}

/** 配置状态徽标：已连接 / 已配置待验证 / 待填 Key（needs_config）。 */
export function ConnectionBadge({ preset }: { preset: ProviderPreset }) {
  const state = connectionStateOf(preset);
  const variant = state === 'connected' ? 'success' : state === 'configured_unverified' ? 'info' : 'warning';
  return <Badge variant={variant}>{connectionLabelOf(preset)}</Badge>;
}

interface SlotProps {
  title: string;
  description: string;
  sel: ModelRouteSelection;
  /** 空选择语义：global=跟随系统默认；role=继承全局默认。 */
  emptyLabel: string;
  emptyValue: string;
  items: ProviderPreset[];
  /** 继承时展示的生效预览（角色槽用全局生效摘要）。 */
  inheritPreview?: string;
  backendEffective?: string;
  onChange: (sel: ModelRouteSelection) => void;
  onConfigure: (providerId: string) => void;
}

function ModelSlot({
  title, description, sel, emptyLabel, emptyValue, items,
  inheritPreview, backendEffective, onChange, onConfigure,
}: SlotProps) {
  const preset = items.find((i) => i.id === sel.provider);
  const customModel = preset && sel.model && !preset.models.some((m) => m.id === sel.model)
    ? sel.model : '';
  const selectModelValue = !preset
    ? DEFAULT_MODEL_VALUE
    : customModel
      ? CUSTOM_MODEL_VALUE
      : sel.model || DEFAULT_MODEL_VALUE;
  const effectiveModel = effectiveModelOf(preset, sel);
  const needsConfig = preset ? connectionStateOf(preset) === 'needs_config' : false;
  const tier = preset ? streamTierOf(preset, effectiveModel) : null;

  return (
    <div className="rounded-lg border p-3">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <span className="font-medium">{title}</span>
        {!sel.provider && <Badge variant="muted">{emptyLabel}</Badge>}
        {preset && <ConnectionBadge preset={preset} />}
        {preset && <StreamTierBadge preset={preset} modelId={effectiveModel} />}
      </div>
      <p className="mb-2 text-xs leading-5 text-muted-foreground">{description}</p>
      <div className="flex flex-col gap-2">
        <Select
          value={sel.provider || emptyValue}
          onValueChange={(v) => onChange(
            v === emptyValue ? { provider: '', model: '' } : { provider: v, model: '' },
          )}
        >
          <SelectTrigger aria-label={`${title}提供商`}><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={emptyValue}>{emptyLabel}</SelectItem>
            {items.map((p) => (
              <SelectItem key={p.id} value={p.id}>
                {p.name}{connectionStateOf(p) === 'needs_config' ? ` · ${connectionLabelOf(p)}` : ''}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {preset && (
          <>
            <Select
              value={selectModelValue}
              onValueChange={(v) => onChange({
                provider: preset.id,
                model: v === DEFAULT_MODEL_VALUE ? '' : v === CUSTOM_MODEL_VALUE ? customModel : v,
              })}
            >
              <SelectTrigger aria-label={`${title}模型`}><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={DEFAULT_MODEL_VALUE}>
                  提供商默认模型{preset.status.model ? `（${preset.status.model}）` : ''}
                </SelectItem>
                {preset.models.map((m) => (
                  <SelectItem key={m.id} value={m.id}>
                    {m.label || m.id}{m.note ? `（${m.note}）` : ''}
                  </SelectItem>
                ))}
                {customModel && (
                  <SelectItem value={CUSTOM_MODEL_VALUE}>自定义：{customModel}</SelectItem>
                )}
              </SelectContent>
            </Select>
            <Input
              value={customModel}
              onChange={(e) => onChange({ provider: preset.id, model: e.target.value.trim() })}
              placeholder="自定义模型 ID（可选，不在目录里的模型直接填）"
              aria-label={`${title}自定义模型 ID`}
            />
          </>
        )}
      </div>
      <div className="mt-2 text-xs leading-5 text-muted-foreground">
        {preset ? (
          <>
            生效：{preset.name} / {effectiveModel || '提供商默认模型'}
            {preset.id === 'qoder' && (
              <> · PAT 个人令牌：{qoderPatConfigured(preset) ? '已配置' : '未配置'}（令牌不回显）</>
            )}
            {tier && !tier.mode && <> · {tier.fallbackNote}</>}
            {tier?.mode === 'staged' && <> · {streamModeHint('staged')}</>}
          </>
        ) : (
          <>生效：{inheritPreview || emptyLabel}</>
        )}
        {backendEffective && <div>后端当前生效：{backendEffective}</div>}
      </div>
      {preset && needsConfig && (
        <div className="mt-2 flex flex-wrap items-center gap-2 rounded-md border border-amber-200 bg-amber-50/60 px-2.5 py-2 text-xs leading-5 text-amber-800">
          <span className="min-w-0 flex-1">
            {preset.id === 'qoder' ? (
              <>
                Qoder PAT 个人令牌未配置（needs_config）：请在本地 env 配置
                QODER_PERSONAL_ACCESS_TOKEN，或点「去配置 PAT」经既有配置流程填入
                （令牌提交后不回显、前端不存储）；本机已登录 qodercli 时也可启用本机登录。
                配置完成前新任务先回退既有链。
              </>
            ) : (
              <>
                {preset.name} 尚未配置{preset.needs_key ? ' API Key' : ''}（needs_config）：
                保存后新任务会先回退既有链，配置完成并通过连接测试后自动按此模型执行。
              </>
            )}
          </span>
          <Button size="sm" variant="outline" onClick={() => onConfigure(preset.id)}>
            <KeyRound className="mr-1 h-3.5 w-3.5" />
            {preset.id === 'qoder' ? '去配置 PAT' : `去${preset.needs_key ? '填 Key ' : ''}配置`}
          </Button>
        </div>
      )}
    </div>
  );
}

function selectionEqual(a: ModelRouteSelection, b: ModelRouteSelection): boolean {
  return a.provider === b.provider && (a.model === b.model || !a.model || !b.model);
}

export default function ModelRoutingPanel({ data, status, onConfigure, onSaved }: {
  data: PresetsResponse;
  status: StatusResponse | null;
  onConfigure: (providerId: string) => void;
  onSaved: () => Promise<void> | void;
}) {
  const server = useMemo<ResolvedModelRouting>(() => resolveModelRouting(data), [data]);
  const [draft, setDraft] = useState<ResolvedModelRouting>(server);
  const [saving, setSaving] = useState(false);
  const [persistNotice, setPersistNotice] = useState('');
  const serverKey = useMemo(
    () => JSON.stringify({ g: server.global, r: server.roles }),
    [server],
  );
  const prevServerKeyRef = useRef(serverKey);

  // 服务端数据刷新时：草稿未改动则跟随新值；已改动则保留草稿不被覆盖。
  useEffect(() => {
    if (serverKey === prevServerKeyRef.current) return;
    const prevKey = prevServerKeyRef.current;
    prevServerKeyRef.current = serverKey;
    setDraft((d) => (JSON.stringify({ g: d.global, r: d.roles }) === prevKey ? server : d));
  }, [serverKey, server]);

  const dirty = JSON.stringify({ g: draft.global, r: draft.roles }) !== serverKey;
  const qoder = data.items.find((i) => i.id === 'qoder');

  const globalPreset = data.items.find((i) => i.id === draft.global.provider);
  const globalPreview = globalPreset
    ? `${globalPreset.name} / ${effectiveModelOf(globalPreset, draft.global) || '提供商默认模型'}`
    : '跟随系统默认（Qoder CLI 优先）';

  async function save(next: ResolvedModelRouting, summary: string) {
    const nextNeedsConfig = data.items
      .filter((p) => [next.global.provider, ...Object.values(next.roles).map((s) => s.provider)].includes(p.id)
        && connectionStateOf(p) === 'needs_config')
      .map((p) => (p.id === 'qoder' ? 'Qoder（PAT 未配置）' : p.name));
    const warn = nextNeedsConfig.length
      ? `。以下提供商尚未配置，保存后新任务先回退既有链：${nextNeedsConfig.join('、')}`
      : '';
    if (!await confirmConfigImpact({
      kind: 'model', target: '', summary: `${summary}${warn}`,
    })) return;
    setSaving(true);
    setPersistNotice('');
    try {
      const payload = buildRoutesPayload(data.routes ?? {}, next.global, next.roles);
      const rolePayload = buildRoleRoutesPayload(next.global, next.roles);
      const r = await modelProvidersApi.saveRoutes(payload, rolePayload);
      // 回读校验：角色键真落库才宣称角色生效；后端未下发时明示（不假装）。
      let notice = '';
      try {
        const back = await modelProvidersApi.getRoutes();
        const resolved = resolveModelRouting(back);
        const allInherit = server.roleDefs.every((def) => !next.roles[def.id]?.provider);
        const rolesPersisted = server.roleDefs.every(
          (def) => selectionEqual(next.roles[def.id], resolved.roles[def.id]),
        ) && (resolved.rolesSupported || allInherit);
        const globalPersisted = selectionEqual(next.global, resolved.global);
        if (!rolesPersisted) {
          notice = '全局默认已保存并对新任务生效；四角色路由后端尚未下发（保存后回读未见角色键落库），'
            + '角色选择将在后端支持后自动生效，当前四角色仍跟随全局默认。';
        } else if (!globalPersisted) {
          notice = '已保存，但回读的全局默认与所选不一致，请刷新页面核对后再保存一次。';
        }
      } catch {
        notice = '已保存（回读校验暂不可用，请刷新页面核对）；新任务按所选模型生效。';
      }
      if (notice) setPersistNotice(notice);
      toast.success(notice
        ? '模型选择已保存 · 新任务生效（角色生效情况见下方明示）'
        : `${r.message || '模型选择已保存'} · 新任务生效（在途任务保持启动时模型）`);
      await onSaved();
    } catch (e) {
      toast.error(friendlyError(e, '模型选择保存失败'));
    } finally {
      setSaving(false);
    }
  }

  function restoreQoderDefault() {
    if (!qoder) {
      toast.error('未找到 Qoder CLI 预设，无法恢复默认');
      return;
    }
    const model = qoder.status.model
      || qoder.models.find((m) => m.id === 'Ultimate')?.id
      || qoder.models[0]?.id
      || '';
    const next: ResolvedModelRouting = {
      ...draft,
      global: { provider: 'qoder', model },
      roles: Object.fromEntries(server.roleDefs.map((d) => [d.id, { provider: '', model: '' }])),
    };
    setDraft(next);
    void save(next, '恢复默认模型（Qoder CLI 全局默认，四角色继承全局）');
  }

  return (
    <SectionCard
      title="模型选择（全局默认 + 四角色）"
      description="为新任务选择模型：全局默认兜底，规划/执行/反思/结论四角色可分别指定或继承全局。保存后新任务生效，在途任务固定启动时模型，不会被中途切换。"
      extra={dirty ? <Badge variant="warning">有未保存修改</Badge> : undefined}
    >
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs leading-5 text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <Cpu className="h-3.5 w-3.5" aria-hidden />
          当前系统生效：{status?.effective_mode ?? '—'}
          {status?.llm.provider ? ` · ${status.llm.provider} / ${status.llm.model ?? ''}` : '（未配置 LLM 时为规则模式）'}
        </span>
        <span className="flex flex-wrap items-center gap-1.5" aria-label="流式档位图例">
          流式档位：
          <Badge variant="success" title={streamModeHint('stream_full')}>真流式</Badge>
          <Badge variant="info" title={streamModeHint('stream_text')}>文本流</Badge>
          <Badge variant="warning" title={streamModeHint('staged')}>分阶段摘要</Badge>
          <Badge variant="muted">档位待下发</Badge>
        </span>
      </div>

      <div className="rounded-xl border border-primary/30 bg-primary/5 p-1">
        <ModelSlot
          title="全局默认模型"
          description="所有未单配角色的任务默认使用；未选择时跟随系统默认链（Qoder CLI 优先，其次环境变量链）。"
          sel={draft.global}
          emptyLabel="跟随系统默认（Qoder CLI 优先）"
          emptyValue={SYSTEM_VALUE}
          items={data.items}
          onChange={(sel) => setDraft({ ...draft, global: sel })}
          onConfigure={onConfigure}
        />
      </div>

      <div className="mt-3 grid gap-3 md:grid-cols-2">
        {server.roleDefs.map((def) => {
          const backendRole = status?.roles?.[def.id];
          return (
            <ModelSlot
              key={def.id}
              title={`${def.label}角色（${def.id}）`}
              description={def.description}
              sel={draft.roles[def.id] ?? { provider: '', model: '' }}
              emptyLabel="继承全局默认"
              emptyValue={INHERIT_VALUE}
              items={data.items}
              inheritPreview={globalPreview}
              backendEffective={backendRole?.provider
                ? `${backendRole.provider} / ${backendRole.model ?? ''}（${backendRole.source}）`
                : undefined}
              onChange={(sel) => setDraft({
                ...draft, roles: { ...draft.roles, [def.id]: sel },
              })}
              onConfigure={onConfigure}
            />
          );
        })}
      </div>

      {persistNotice && (
        <Alert className="mt-3">
          <AlertTitle>保存结果明示</AlertTitle>
          <AlertDescription>{persistNotice}</AlertDescription>
        </Alert>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button onClick={() => void save(draft, '保存模型选择（全局默认 + 四角色）')} disabled={saving || !dirty}>
          <Save className="mr-1 h-4 w-4" />{saving ? '保存中…' : '保存模型选择'}
        </Button>
        <Button variant="outline" onClick={restoreQoderDefault} disabled={saving}>
          <RotateCcw className="mr-1 h-4 w-4" />一键恢复默认（Qoder）
        </Button>
        {dirty && (
          <Button variant="ghost" onClick={() => setDraft(server)} disabled={saving}>
            <Undo2 className="mr-1 h-4 w-4" />放弃修改
          </Button>
        )}
        <span className="text-xs text-muted-foreground">
          保存后新任务生效；角色路由与流式档位以后端下发为准，保存后自动回读校验。
        </span>
      </div>
    </SectionCard>
  );
}
