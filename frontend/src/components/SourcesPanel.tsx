import { useCallback, useEffect, useState } from 'react';
import type { SourceItem } from '../types';
import { normalizeSourceHealth } from '../types';
import { api, liveMode } from '../api';
import { Empty, ErrorState, ProvenanceBadge, Skeleton, fmtTime } from './shared';
import KpiCard from './KpiCard';

const TIER_COLOR: Record<string, string> = { A: '#a3e635', B: '#facc15', MCP: '#22d3ee', C: '#94a3b8' };
const HEALTH: Record<string, { label: string; color: string; bg: string }> = {
  connected: { label: '已连接', color: '#a3e635', bg: '#1a2e05' },
  needs_key: { label: '待 Key', color: '#facc15', bg: '#422006' },
  failed: { label: '请求失败', color: '#f87171', bg: '#450a0a' },
  not_configured: { label: '未配置', color: '#94a3b8', bg: '#1e293b' },
};
const UNLOCK_HINT: Record<string, string> = {
  shopme: '解锁：邮件申请 navi@shopmeagent.com 获取官方 Key，配置环境变量后自动启用（淘宝/天猫/小红书）',
  sorftime: '解锁：注册获取免费 Account-SK，配置 SORFTIME_KEY 环境变量后自动启用跨境数据',
};

export default function SourcesPanel() {
  const [items, setItems] = useState<SourceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [refreshMsg, setRefreshMsg] = useState('');
  const [refreshingId, setRefreshingId] = useState<string | null>(null);
  const [srcName, setSrcName] = useState('手动导入-演示');
  const [jsonText, setJsonText] = useState('[{"topic":"示例热点","heat":80}]');
  const [importMsg, setImportMsg] = useState('');

  const load = useCallback(async () => {
    setLoading(true); setErr('');
    try { setItems((await api.sources()).items); }
    catch (e) { setErr(e instanceof Error ? e.message : '加载失败'); }
    setLoading(false);
  }, []);
  useEffect(() => { void load(); }, [load]);

  const refreshAll = async () => {
    setRefreshMsg('刷新中…');
    try { const r = await api.refreshSources(); setRefreshMsg(r.results.map((x) => `${x.source}：${x.ok ? `成功 ${x.count} 条` : `失败 ${x.error ?? ''}`}`).join('；') || '无可刷新公开源'); await load(); }
    catch (e) { setRefreshMsg(`刷新失败：${e instanceof Error ? e.message : '未知错误'}`); }
  };

  const refreshOne = async (s: SourceItem) => {
    setRefreshingId(s.id); setRefreshMsg('');
    try {
      const r = await api.refreshSource(s.id);
      setRefreshMsg(r.ok ? `${s.name}：刷新成功，当前 ${r.count} 条` : `${s.name}：${r.error ?? '刷新失败'}`);
      await load();
    } catch (e) { setRefreshMsg(`${s.name} 刷新失败：${e instanceof Error ? e.message : '未知错误'}`); }
    setRefreshingId(null);
  };

  const doImport = async () => {
    setImportMsg('');
    let records: unknown;
    try { records = JSON.parse(jsonText); } catch { setImportMsg('JSON 解析失败：请粘贴合法的 records JSON 数组'); return; }
    try { const r = await api.importSource(srcName, records); setImportMsg(`导入成功 ${r.imported} 条${r.errors?.length ? `，错误：${r.errors.join('；')}` : ''}`); }
    catch (e) { setImportMsg(e instanceof Error ? e.message : '导入失败'); }
  };

  const connected = items.filter((s) => normalizeSourceHealth(s) === 'connected' && s.tier === 'A' && s.status === 'connected');
  const needsKey = items.filter((s) => normalizeSourceHealth(s) === 'needs_key');
  const failed = items.filter((s) => normalizeSourceHealth(s) === 'failed');
  const demoCount = items.filter((s) => s.is_demo).length;
  const totalRecords = items.reduce((sum, s) => sum + (s.last_count ?? 0), 0);

  return (
    <div className="space-y-4">
      <div className="rounded-xl px-4 py-3 text-sm" style={{ background: '#0c1a2e', border: '1px solid #164e63', color: '#bae6fd' }}>
        <span className="font-semibold">数据出境与口径说明：</span>Shopme 为第三方服务，启用后查询关键词将发送至其服务（仅淘宝/天猫/小红书，需官方 Key）；1688 价格为工厂价口径。真实源不可达时系统回退演示数据并以橙色「回退演示」标注，绝不冒充真实数据。
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <KpiCard label="已连接真实源" value={connected.length} accent="#a3e635" hint={liveMode ? '公开源真请求' : '演示模式计数'} />
        <KpiCard label="待 Key 源" value={needsKey.length} accent="#facc15" hint="配置后自动启用" />
        <KpiCard label="失败源" value={failed.length} accent="#f87171" hint="失败将回退演示并标注" />
        <KpiCard label="最近抓取总条数" value={totalRecords} hint={liveMode ? '真实抓取计数' : '演示计数'} />
      </div>

      {needsKey.length > 0 && (
        <div className="grid gap-3 md:grid-cols-2">
          {needsKey.map((s) => (
            <div key={s.id} className="card p-4" style={{ borderColor: '#713f12', background: '#1c1206' }}>
              <div className="flex flex-wrap gap-2 items-center">
                <span className="font-semibold text-slate-100">{s.name}</span>
                <span className="badge" style={{ color: '#facc15', borderColor: '#713f12', background: '#422006' }}>待 Key（非故障）</span>
                {s.is_demo && <ProvenanceBadge kind="demo" />}
              </div>
              <p className="mt-2 text-sm text-slate-300">{UNLOCK_HINT[s.id] ?? s.detail}</p>
              <p className="mt-1 text-xs text-slate-500">{s.detail}</p>
            </div>
          ))}
        </div>
      )}

      {err && <ErrorState text={`数据源加载失败：${err}`} onRetry={() => void load()} />}
      {loading && <Skeleton rows={2} label="正在读取数据源健康状态…" />}

      {!loading && !err && (
        <div className="card p-4">
          <div className="flex flex-wrap gap-2 items-center mb-3">
            <h4 className="font-semibold">数据源覆盖矩阵</h4>
            <span className="text-xs text-slate-500">真实源 {connected.length} · 待 Key {needsKey.length} · 演示标注 {demoCount}</span>
            <button className="btn btn-primary ml-auto" onClick={() => void refreshAll()}>刷新全部公开源</button>
          </div>
          {refreshMsg && <p className="text-xs text-slate-300 mb-3">{refreshMsg}</p>}
          {items.length === 0 ? <Empty text="暂无数据源信息" /> : (
            <div className="overflow-x-auto"><table className="w-full text-sm" style={{ minWidth: 820 }}>
              <thead><tr className="text-left text-xs text-slate-500 border-b border-slate-800"><th className="py-2">数据源</th><th>层级</th><th>健康状态</th><th>最近成功</th><th>条数</th><th>TTL</th><th>接入方式</th><th>操作</th></tr></thead>
              <tbody>{items.map((s) => {
                const h = HEALTH[normalizeSourceHealth(s)];
                return (
                  <tr key={s.id} className="border-b border-slate-800/60">
                    <td className="py-2"><span className="text-slate-100">{s.name}</span>{s.is_demo && <> <ProvenanceBadge kind="demo" /></>}<div className="text-xs text-slate-500">{s.platform} · {s.detail}</div></td>
                    <td><span className="badge" style={{ color: TIER_COLOR[s.tier] ?? '#94a3b8', borderColor: '#334155' }}>{s.tier} 层</span></td>
                    <td><span className="badge" style={{ color: h.color, borderColor: h.color, background: h.bg }}><span className="inline-block w-2 h-2 rounded-full mr-1" style={{ background: h.color }} />{h.label}</span></td>
                    <td className="text-slate-400 text-xs">{fmtTime(s.last_success_at ?? s.last_checked)}</td>
                    <td className="text-slate-300">{s.last_count ?? '—'}</td>
                    <td className="text-slate-400 text-xs">{s.ttl_minutes ? `${s.ttl_minutes} 分钟` : '—'}</td>
                    <td className="text-slate-300 text-xs">{s.method}</td>
                    <td><button className="btn" style={{ padding: '4px 10px', fontSize: 12 }} disabled={refreshingId === s.id} onClick={() => void refreshOne(s)}>{refreshingId === s.id ? '刷新中…' : '刷新'}</button></td>
                  </tr>);
              })}</tbody>
            </table></div>
          )}
          <p className="mt-3 text-xs text-slate-500">已确认 6 个公开真源（B站 / Hacker News / 微博 / V2EX / 少数派 / 掘金）以真请求验证并按 TTL 刷新；B 层为用户授权适配器（仅导出文件导入兼容，默认关）；C 层为手动导入。不绕过任何平台访问控制。</p>
        </div>
      )}

      <div className="card p-4">
        <h4 className="font-semibold mb-2">JSON 导入（C 层）</h4>
        {!liveMode && <p className="text-xs mb-2" style={{ color: '#facc15' }}>演示模式：导入需要连接后端，当前仅可预览格式。</p>}
        <div className="space-y-2">
          <input className="input" value={srcName} onChange={(e) => setSrcName(e.target.value)} placeholder="source_name" aria-label="导入源名称" />
          <textarea className="input" rows={5} value={jsonText} onChange={(e) => setJsonText(e.target.value)} placeholder='records JSON，如 [{"topic":"...","heat":80}]' aria-label="导入 JSON" />
          <button className="btn btn-primary" onClick={() => void doImport()}>导入</button>
          {importMsg && <p className="text-sm text-slate-300">{importMsg}</p>}
        </div>
      </div>
    </div>
  );
}
