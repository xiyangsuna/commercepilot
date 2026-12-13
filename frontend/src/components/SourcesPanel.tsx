import { useCallback, useEffect, useState } from 'react';
import type { SourceItem } from '../types';
import { api, liveMode } from '../api';
import { Empty } from './shared';

const TIER_COLOR: Record<string, string> = { A: '#a3e635', B: '#facc15', MCP: '#22d3ee', C: '#94a3b8' };
const STATUS: Record<string, { label: string; color: string }> = { ok: { label: '已接入', color: '#a3e635' }, disabled: { label: '默认关闭', color: '#facc15' }, not_configured: { label: '未配置', color: '#94a3b8' }, error: { label: '异常', color: '#ef4444' } };

export default function SourcesPanel() {
  const [items, setItems] = useState<SourceItem[]>([]);
  const [err, setErr] = useState('');
  const [refreshMsg, setRefreshMsg] = useState('');
  const [srcName, setSrcName] = useState('手动导入-演示');
  const [jsonText, setJsonText] = useState('[{"topic":"示例热点","heat":80}]');
  const [importMsg, setImportMsg] = useState('');
  const load = useCallback(async () => { try { setItems((await api.sources()).items); } catch (e) { setErr(e instanceof Error ? e.message : '加载失败'); } }, []);
  useEffect(() => { void load(); }, [load]);
  const refresh = async () => {
    setRefreshMsg('刷新中…');
    try { const r = await api.refreshSources(); setRefreshMsg(r.results.map((x) => `${x.source}：${x.ok ? `成功 ${x.count} 条` : `失败 ${x.error ?? ''}`}`).join('；') || '无可刷新公开源'); await load(); }
    catch (e) { setRefreshMsg(`刷新失败：${e instanceof Error ? e.message : '未知错误'}`); }
  };
  const doImport = async () => {
    setImportMsg('');
    let records: unknown;
    try { records = JSON.parse(jsonText); } catch { setImportMsg('JSON 解析失败：请粘贴合法的 records JSON 数组'); return; }
    try { const r = await api.importSource(srcName, records); setImportMsg(`导入成功 ${r.imported} 条${r.errors?.length ? `，错误：${r.errors.join('；')}` : ''}`); }
    catch (e) { setImportMsg(e instanceof Error ? e.message : '导入失败'); }
  };
  return (
    <div className="space-y-4">
      {err && <p className="text-sm" style={{ color: '#fca5a5' }}>{err}</p>}
      <div className="card p-4">
        <div className="flex flex-wrap gap-2 items-center mb-3"><h4 className="font-semibold">数据源覆盖矩阵</h4><button className="btn btn-primary ml-auto" onClick={() => void refresh()}>刷新公开源</button></div>
        {refreshMsg && <p className="text-xs text-slate-400 mb-3">{refreshMsg}</p>}
        {items.length === 0 ? <Empty text="暂无数据源信息" /> : (
          <div className="overflow-x-auto"><table className="w-full text-sm" style={{ minWidth: 700 }}>
            <thead><tr className="text-left text-xs text-slate-500 border-b border-slate-800"><th className="py-2">数据源</th><th>层级</th><th>状态</th><th>接入方式</th><th>最近验证</th><th>说明</th></tr></thead>
            <tbody>{items.map((s) => { const st = STATUS[s.status] ?? { label: s.status, color: '#94a3b8' }; return (
              <tr key={s.id} className="border-b border-slate-800/60"><td className="py-2">{s.name}<div className="text-xs text-slate-500">{s.platform}</div></td>
              <td><span className="badge" style={{ color: TIER_COLOR[s.tier] ?? '#94a3b8', borderColor: '#334155' }}>{s.tier} 层</span></td>
              <td><span className="inline-block w-2 h-2 rounded-full mr-1" style={{ background: st.color }} />{st.label}</td>
              <td className="text-slate-300">{s.method}</td><td className="text-slate-400 text-xs">{s.last_checked ? new Date(s.last_checked).toLocaleString('zh-CN') : '未验证'}</td><td className="text-slate-400 text-xs">{s.detail}</td></tr>); })}</tbody>
          </table></div>
        )}
        <p className="mt-3 text-xs text-slate-500">A 层为公开源真请求验证；B 层为用户授权适配器（仅导出文件导入兼容，默认关）；MCP 源需配置环境变量；C 层为手动导入。不绕过任何平台访问控制。</p>
      </div>
      <div className="card p-4">
        <h4 className="font-semibold mb-2">JSON 导入（C 层）</h4>
        {!liveMode && <p className="text-xs mb-2" style={{ color: '#facc15' }}>演示模式：导入需要连接后端，当前仅可预览格式。</p>}
        <div className="space-y-2">
          <input className="input" value={srcName} onChange={(e) => setSrcName(e.target.value)} placeholder="source_name" />
          <textarea className="input" rows={5} value={jsonText} onChange={(e) => setJsonText(e.target.value)} placeholder='records JSON，如 [{"topic":"...","heat":80}]' />
          <button className="btn btn-primary" onClick={() => void doImport()}>导入</button>
          {importMsg && <p className="text-sm text-slate-300">{importMsg}</p>}
        </div>
      </div>
    </div>
  );
}
