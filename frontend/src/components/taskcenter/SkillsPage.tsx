import { useCallback, useEffect, useRef, useState } from 'react';
import { FlaskConical, RefreshCw, Upload } from 'lucide-react';
import { friendlyError } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { EmptyState, ErrorState, FormField, LoadingState, SectionCard, fmtTime } from '../shared';
import { tcGet, tcPost, type SkillImport, type SkillItem } from '../../api';

interface TrialResult {
  skill: string; source?: string; passed: number; total: number; skipped?: number;
  pass_rate?: number; error?: string; trial_note?: string;
  details?: { case: string; status: string; note: string }[];
}

export default function SkillsPage() {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [imports, setImports] = useState<SkillImport[]>([]);
  const [sourceNote, setSourceNote] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [trial, setTrial] = useState<TrialResult | null>(null);
  const [manifestText, setManifestText] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [skillBody, importBody] = await Promise.all([
        tcGet<{ items: SkillItem[]; source_note: string }>('/api/taskcenter/skills'),
        tcGet<{ items: SkillImport[] }>('/api/taskcenter/skills/imports'),
      ]);
      setSkills(skillBody.items);
      setSourceNote(skillBody.source_note);
      setImports(importBody.items);
    } catch (err) {
      setError(friendlyError(err, '技能列表加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const toggle = async (skill: SkillItem) => {
    try {
      await tcPost(`/api/taskcenter/skills/${skill.name}/toggle`, { enabled: !skill.enabled });
      await load();
    } catch (err) { setNotice(friendlyError(err, '技能启停失败')); }
  };

  const runTrial = async (name: string) => {
    try {
      setTrial(await tcPost<TrialResult>(`/api/taskcenter/skills/${name}/trial`));
    } catch (err) { setNotice(friendlyError(err, '样例试运行失败')); }
  };

  const submitImport = async (filename = '') => {
    try {
      const imp = await tcPost<SkillImport>('/api/taskcenter/skills/import',
        { manifest_text: manifestText, filename });
      setNotice(imp.review.valid
        ? `技能「${imp.name}」导入审查通过，等待批准后进入可用列表`
        : `技能「${imp.name}」审查未通过，请按审查明细修正后重新导入`);
      setManifestText('');
      await load();
    } catch (err) { setNotice(friendlyError(err, '技能导入失败')); }
  };

  const decideImport = async (id: string, decision: 'approve' | 'reject') => {
    try {
      await tcPost(`/api/taskcenter/skills/imports/${id}/decide`, { decision });
      await load();
    } catch (err) { setNotice(friendlyError(err, '导入审查决策失败')); }
  };

  if (loading) return <LoadingState label="正在加载技能…" />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <div className="space-y-4">
      <SectionCard title="技能" description={sourceNote || '已装技能与管理后台 Skill 管理同源'}
        extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}>
        {notice && <p className="mb-3 text-sm text-muted-foreground">{notice}</p>}
        {skills.length === 0 ? <EmptyState title="暂无技能" /> : (
          <div className="grid gap-3 lg:grid-cols-2">
            {skills.map((s) => (
              <div key={s.name} className="rounded-md border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{s.title || s.name}</span>
                  <Badge variant="muted">{s.name} v{s.version || '—'}</Badge>
                  <Badge variant={s.enabled ? 'success' : 'muted'}>{s.enabled ? '已启用' : '已停用'}</Badge>
                  <Badge variant="muted">{s.source === 'imported' ? '文件导入' : '注册表'}</Badge>
                </div>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">{s.description || s.error || ''}</p>
                <p className="mt-1 text-xs">工具：{(s.tools || []).join('、') || '—'} · 评估用例 {s.eval_case_count ?? 0} 条</p>
                <div className="mt-2 flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => void toggle(s)}>{s.enabled ? '停用' : '启用'}</Button>
                  <Button size="sm" variant="outline" onClick={() => void runTrial(s.name)}>
                    <FlaskConical /> 样例试运行
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
        {trial && (
          <div className="mt-3 rounded-md border bg-muted/40 p-3 text-sm">
            <p className="font-medium">
              试运行 {trial.skill}：通过 {trial.passed}/{trial.total}
              {trial.skipped ? `，跳过 ${trial.skipped}` : ''}
              {trial.pass_rate !== undefined ? `（通过率 ${(trial.pass_rate * 100).toFixed(0)}%）` : ''}
            </p>
            {trial.trial_note && <p className="text-xs text-muted-foreground">{trial.trial_note}</p>}
            {trial.error && <p className="text-xs text-destructive">{trial.error}</p>}
            <ul className="mt-1 space-y-0.5 text-xs">
              {(trial.details || []).map((d) => (
                <li key={d.case}>{d.case}：{d.status === 'passed' ? '通过' : d.status === 'skipped' ? '跳过' : '未通过'}（{d.note}）</li>
              ))}
            </ul>
          </div>
        )}
      </SectionCard>

      <SectionCard title="从文件导入技能" description="粘贴或上传技能 manifest（JSON），经审查（字段/用例数/工具已知性）后批准进入可用列表">
        <div className="space-y-3">
          <FormField label="技能 manifest（JSON）">
            <Textarea value={manifestText} onChange={(e) => setManifestText(e.target.value)} rows={5}
              placeholder='{"name":"my-skill","version":"0.1.0","tools":["search_hotspots"],"prompt_points":["..."],"eval_cases":[...]}' />
          </FormField>
          <div className="flex gap-2">
            <Button disabled={!manifestText.trim()} onClick={() => void submitImport()}>
              <Upload /> 提交导入审查
            </Button>
            <Button variant="outline" onClick={() => fileRef.current?.click()}>选择 manifest 文件</Button>
            <input ref={fileRef} type="file" className="hidden" accept=".json"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void file.text().then((text) => { setManifestText(text); });
                e.target.value = '';
              }} />
          </div>
        </div>
      </SectionCard>

      <SectionCard title="导入审查" description="待审查的技能批准后进入可用技能列表（来源标注为文件导入）">
        {imports.length === 0 ? <EmptyState title="暂无导入记录" /> : (
          <div className="space-y-3">
            {imports.map((imp) => (
              <div key={imp.id} className="rounded-md border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{imp.name} v{imp.version}</span>
                  <Badge variant={imp.status === 'approved' ? 'success' : imp.status === 'rejected' ? 'danger' : 'warning'}>
                    {imp.status === 'pending_review' ? '待审查' : imp.status === 'approved' ? '已批准' : '已驳回'}
                  </Badge>
                  <span className="text-xs text-muted-foreground">{fmtTime(imp.created_at)}</span>
                </div>
                <ul className="mt-1 space-y-0.5 text-xs">
                  {(imp.review.checks || []).map((c) => (
                    <li key={c.check}>{c.ok ? '✓' : '✗'} {c.check}：{c.detail}</li>
                  ))}
                </ul>
                {imp.review.note && <p className="mt-1 text-xs text-muted-foreground">{imp.review.note}</p>}
                {imp.status === 'pending_review' && (
                  <div className="mt-2 flex gap-2">
                    <Button size="sm" disabled={!imp.review.valid} onClick={() => void decideImport(imp.id, 'approve')}>批准</Button>
                    <Button size="sm" variant="outline" onClick={() => void decideImport(imp.id, 'reject')}>驳回</Button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
