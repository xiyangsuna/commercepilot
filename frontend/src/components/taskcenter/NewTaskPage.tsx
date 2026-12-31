import { useCallback, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Paperclip, Play, RefreshCw, Route, X } from 'lucide-react';
import { createAgentTask, friendlyError } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { EmptyState, ErrorState, FormField, LoadingState, SectionCard, fmtTime } from '../shared';
import {
  LOOP_KIND_LABELS, ROUTE_SOURCE_LABELS, statusLabel, tcGet, tcPost,
  type RouteResult, type Suite, type TcTask, type Template,
} from '../../api';

interface PendingAttachment { filename: string; content_base64: string; content_type: string; size: number }

function readFile(file: File): Promise<PendingAttachment> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || '');
      resolve({ filename: file.name, content_base64: dataUrl.split(',')[1] || '', content_type: file.type, size: file.size });
    };
    reader.onerror = () => reject(new Error('附件读取失败'));
    reader.readAsDataURL(file);
  });
}

const EMPTY_TEMPLATES: Template[] = [];
const EMPTY_SUITES: Suite[] = [];
const EMPTY_TASKS: TcTask[] = [];

async function fetchBootstrap(): Promise<{ templates: Template[]; suites: Suite[] }> {
  const [tpl, suiteBody] = await Promise.all([
    tcGet<{ items: Template[] }>('/api/taskcenter/templates'),
    tcGet<{ items: Suite[] }>('/api/taskcenter/suites'),
  ]);
  return { templates: tpl.items, suites: suiteBody.items };
}

export default function NewTaskPage() {
  const queryClient = useQueryClient();
  const [instruction, setInstruction] = useState('');
  const [templateId, setTemplateId] = useState('');
  const [suiteId, setSuiteId] = useState('');
  const [route, setRoute] = useState<RouteResult | null>(null);
  const [attachments, setAttachments] = useState<PendingAttachment[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  const bootstrapQuery = useQuery({ queryKey: ['taskcenter', 'bootstrap'], queryFn: fetchBootstrap });
  // 执行中任务轮询：原 2.5s setInterval 改 refetchInterval 函数式——
  // 存在 queued/running 任务时 2500ms 轮询，全部到达终态后自动停。
  const tasksQuery = useQuery({
    queryKey: ['taskcenter', 'tasks'],
    queryFn: async () => (await tcGet<{ items: TcTask[] }>('/api/taskcenter/tasks?limit=30')).items,
    refetchInterval: (query) => ((query.state.data ?? EMPTY_TASKS).some((t) => t.status === 'queued' || t.status === 'running') ? 2500 : false),
  });
  const templates = bootstrapQuery.data?.templates ?? EMPTY_TEMPLATES;
  const suites = bootstrapQuery.data?.suites ?? EMPTY_SUITES;
  const tasks = tasksQuery.data ?? EMPTY_TASKS;
  const loading = bootstrapQuery.isPending || tasksQuery.isPending;
  // 轮询刷新失败静默保留旧数据（原 setInterval 拉取 catch 吞错口径）：已有数据时不翻整页错误态。
  const loadError = bootstrapQuery.error ?? (tasksQuery.data ? null : tasksQuery.error);
  const error = loadError ? friendlyError(loadError, '任务中心加载失败') : '';

  const loadTasks = () => queryClient.invalidateQueries({ queryKey: ['taskcenter', 'tasks'] });
  const load = () => queryClient.invalidateQueries({ queryKey: ['taskcenter'] });

  const previewRoute = useCallback(async () => {
    if (instruction.trim().length < 4) { setRoute(null); return; }
    try {
      const r = await tcPost<RouteResult>('/api/taskcenter/route-preview', {
        instruction, template_id: templateId || null, suite_id: suiteId || null,
        attachment_names: attachments.map((a) => a.filename),
      });
      setRoute(r);
    } catch (err) {
      setRoute(null);
      setNotice(friendlyError(err, '路由预览失败'));
    }
  }, [instruction, templateId, suiteId, attachments]);

  // 路由预览改为手动触发，避免逐字输入触发可能收费的模型调用（方案 §5.3）

  const submit = async () => {
    setSubmitting(true);
    setNotice('');
    try {
      const created = await createAgentTask({
        instruction,
        suite_id: suiteId || undefined,
        context: { domain: 'general', resource_ids: [] },
        constraints: { allow_external_send: false, allow_purchase: false, allow_listing: false, forbidden_actions: [] },
        budget: { max_steps: 12, max_wall_seconds: 300, max_credits: 3, max_tool_calls: 40 },
        expected_artifacts: [],
        idempotency_key: `tc-newtask-${Date.now()}`,
      });
      setNotice('任务已受理，正在进入运行现场…');
      setInstruction('');
      setAttachments([]);
      window.location.hash = `#/agent/runs/${created.run_id}`;
    } catch (err) {
      setNotice(friendlyError(err, '任务提交失败'));
    } finally {
      setSubmitting(false);
    }
  };

  const decide = async (taskId: string, decision: 'approve' | 'reject') => {
    try {
      await tcPost(`/api/taskcenter/tasks/${taskId}/decide`, { decision });
      await loadTasks();
    } catch (err) {
      setNotice(friendlyError(err, '审批失败'));
    }
  };

  if (loading) return <LoadingState label="正在加载任务中心…" />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <div className="space-y-4">
      <SectionCard title="新任务" description="一句话交代任务，自动路由到合适的专家套件循环执行，产出进入待批准">
        <div className="space-y-3">
          <FormField label="任务指令">
            <Textarea value={instruction} onChange={(e) => setInstruction(e.target.value)}
              placeholder="例如：宠物智能喂食器现在入场晚不晚，利润空间如何" rows={3} />
          </FormField>
          <div className="grid gap-3 md:grid-cols-3">
            <FormField label="任务模板（可选）">
              <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
                <option value="">不使用模板</option>
                {templates.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
              </select>
            </FormField>
            <FormField label="专家套件（默认自动路由）">
              <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                value={suiteId} onChange={(e) => setSuiteId(e.target.value)}>
                <option value="">自动路由</option>
                {suites.map((s) => (
                  <option key={s.id} value={s.id} disabled={!s.enabled}>
                    {s.label}{s.enabled ? '' : '（已停用）'}
                  </option>
                ))}
              </select>
            </FormField>
            <FormField label="附件（表格/文档/图片，≤5MB）">
              <div className="flex items-center gap-2">
                <Button type="button" variant="outline" size="sm" onClick={() => fileRef.current?.click()}>
                  <Paperclip /> 添加附件
                </Button>
                <input ref={fileRef} type="file" className="hidden" multiple
                  accept=".csv,.xlsx,.xls,.txt,.md,.json,.png,.jpg,.jpeg,.webp,.pdf,.docx"
                  onChange={(e) => {
                    const files = Array.from(e.target.files || []);
                    void Promise.all(files.map(readFile)).then((items) =>
                      setAttachments((prev) => [...prev, ...items])).catch(() => setNotice('附件读取失败'));
                    e.target.value = '';
                  }} />
                <span className="text-xs text-muted-foreground">{attachments.length} 个附件</span>
              </div>
            </FormField>
          </div>
          {attachments.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {attachments.map((a, i) => (
                <Badge key={`${a.filename}-${i}`} variant="muted">
                  {a.filename}（{Math.ceil(a.size / 1024)}KB）
                  <button type="button" className="ml-1" aria-label={`移除 ${a.filename}`}
                    onClick={() => setAttachments((prev) => prev.filter((_, j) => j !== i))}>
                    <X className="h-3 w-3" />
                  </button>
                </Badge>
              ))}
            </div>
          )}
          {route && (
            <div className="rounded-md border bg-muted/40 p-3 text-sm">
              <div className="flex items-center gap-2 font-medium"><Route className="h-4 w-4" />
                路由预览：{route.suite_label}
                <Badge variant="muted">{ROUTE_SOURCE_LABELS[route.route_source] ?? route.route_source}</Badge>
                <Badge variant="muted">{LOOP_KIND_LABELS[route.loop_kind ?? ''] ?? route.loop_kind}</Badge>
              </div>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                {route.matched_rule}
                {route.llm_used ? '（LLM 辅助分类已明示）' : route.llm_note ? `；${route.llm_note}` : ''}
                {route.fallback_note ? `；${route.fallback_note}` : ''}
                {route.agents?.length ? `；执行 Agent：${route.agents.join('、')}` : ''}
                {route.disabled_skills?.length ? `；已停用技能不参与：${route.disabled_skills.join('、')}` : ''}
              </p>
            </div>
          )}
          {notice && <p className="text-sm text-muted-foreground">{notice}</p>}
          <div className="flex gap-2">
            <Button variant="outline" disabled={instruction.trim().length < 4} onClick={() => void previewRoute()}>
              <Route /> 预览路由
            </Button>
            <Button disabled={submitting || instruction.trim().length < 4} onClick={() => void submit()}>
              <Play /> {submitting ? '提交中…' : '提交任务'}
            </Button>
          </div>
        </div>
      </SectionCard>

      <SectionCard title="我的任务" description="执行进度与待批准产出（批准前不作为最终结论）"
        extra={<Button variant="outline" size="sm" onClick={() => void loadTasks()}><RefreshCw /> 刷新</Button>}>
        {tasks.length === 0 ? (
          <EmptyState title="暂无任务" description="在上方提交第一个任务，或从定时任务/IM 频道发起" />
        ) : (
          <div className="space-y-3">
            {tasks.map((t) => (
              <div key={t.id} className="rounded-md border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{t.title}</span>
                  <Badge variant={t.status === 'failed' ? 'danger' : t.status === 'completed' ? 'success' : 'muted'}>
                    {statusLabel(t.status)}
                  </Badge>
                  <Badge variant={t.approval_status === 'approved' ? 'success' : t.approval_status === 'rejected' ? 'danger' : 'warning'}>
                    {statusLabel(t.approval_status)}
                  </Badge>
                  <span className="text-xs text-muted-foreground">
                    {t.route.suite_label} · {fmtTime(t.created_at)} · 来源 {t.source}
                  </span>
                </div>
                {t.result?.conclusion && (
                  <p className="mt-2 text-sm leading-6">{t.result.conclusion}</p>
                )}
                {t.result && (
                  <p className="mt-1 text-xs text-muted-foreground">
                    循环 {t.result.loop_run_id} · {t.result.steps} 步 · 证据 {t.result.evidence_count} 条 ·
                    模式 {t.result.mode} · 停止原因 {t.result.stop_reason}
                    {t.result.gate_passed === false ? ` · 门禁未通过：${(t.result.gate_reasons || []).join('；')}` : ''}
                  </p>
                )}
                {t.result?.draft_excerpt && (
                  <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted/50 p-2 text-xs">{t.result.draft_excerpt}</pre>
                )}
                {t.status === 'completed' && t.approval_status === 'pending' && (
                  <div className="mt-2 flex gap-2">
                    <Button size="sm" onClick={() => void decide(t.id, 'approve')}><Check /> 批准</Button>
                    <Button size="sm" variant="outline" onClick={() => void decide(t.id, 'reject')}><X /> 驳回</Button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </SectionCard>
      <Input className="hidden" aria-hidden tabIndex={-1} />
    </div>
  );
}
