import { useCallback, useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import type { Playbook } from '../types';
import { PLAYBOOK_SCENES } from '../types';
import { api, liveMode } from '../api';
import { DemoBanner, Empty, ErrorState, MarketBadge, ProvenanceBadge, Skeleton } from './shared';

const ORIGIN_META: Record<string, { label: string; color: string }> = {
  fetched: { label: '抓取摄入', color: '#22d3ee' },
  curated: { label: '精选种子', color: '#a3e635' },
  imported: { label: '用户导入', color: '#facc15' },
};

export default function KnowledgePanel() {
  const [items, setItems] = useState<Playbook[]>([]);
  const [q, setQ] = useState('');
  const [scene, setScene] = useState('全部');
  const [market, setMarket] = useState('both');
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [importUrl, setImportUrl] = useState('');
  const [importText, setImportText] = useState('');
  const [importScene, setImportScene] = useState('选品');
  const [importMarket, setImportMarket] = useState('both');
  const [importMsg, setImportMsg] = useState('');
  const [importBusy, setImportBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true); setErr('');
    try { setItems((await api.playbooks(q, scene, market)).items); }
    catch (e) { setErr(e instanceof Error ? e.message : '知识库加载失败'); }
    setLoading(false);
  }, [q, scene, market]);

  useEffect(() => { void load(); }, [load]);

  const doImport = async () => {
    if (!importUrl.trim() && !importText.trim()) { setImportMsg('请粘贴 URL 或文本内容'); return; }
    setImportBusy(true); setImportMsg('');
    try {
      const pb = await api.importPlaybook({ url: importUrl.trim() || undefined, text: importText.trim() || undefined, scene: importScene, market: importMarket });
      setImportMsg(`已导入「${pb.title}」，Agent 后续分析将自动引用。`);
      setImportUrl(''); setImportText('');
      await load();
    } catch (e) { setImportMsg(`导入失败：${e instanceof Error ? e.message : '未知错误'}`); }
    setImportBusy(false);
  };

  return (
    <div className="space-y-4">
      <div className="card p-4">
        <h3 className="text-lg font-bold">知识库 · Agent 的经验记忆</h3>
        <p className="mt-1 text-sm text-slate-400">这里沉淀选品、定价、Listing、客服等场景的 playbook。深度分析时，Agent 会按场景与市场自动检索命中条目，并作为证据（kind=playbook）引用进证据链——知识库不是文档柜，而是分析的记忆。</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <input className="input" style={{ flex: '1 1 220px' }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索 playbook 标题或步骤…" aria-label="搜索知识库" />
          <select className="input" style={{ flex: '0 1 150px' }} value={scene} onChange={(e) => setScene(e.target.value)} aria-label="场景筛选">
            <option value="全部">全部场景</option>
            {PLAYBOOK_SCENES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <select className="input" style={{ flex: '0 1 150px' }} value={market} onChange={(e) => setMarket(e.target.value)} aria-label="市场筛选">
            <option value="both">双市场</option><option value="cross_border">跨境</option><option value="domestic">国内</option>
          </select>
        </div>
      </div>

      {!liveMode && <DemoBanner text="演示模式：以下为内置演示 playbook（标注演示），连接后端后将显示真实摄入的经验条目" />}
      {err && <ErrorState text={`知识库加载失败：${err}`} onRetry={() => void load()} />}
      {loading && <Skeleton rows={2} label="正在检索 Agent 经验记忆…" />}

      {!loading && !err && items.length === 0 && <Empty text="暂无命中 playbook，换个关键词或场景试试，或在下方导入新经验" />}
      <div className="grid gap-4 md:grid-cols-2">
        {items.map((p, i) => {
          const origin = ORIGIN_META[p.origin] ?? { label: p.origin, color: '#94a3b8' };
          return (
            <motion.div key={p.id} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.05, 0.4) }} className="card p-4">
              <div className="flex flex-wrap gap-2 items-center">
                <span className="font-semibold text-slate-100">{p.title}</span>
                {p.is_demo && <ProvenanceBadge kind="demo" />}
              </div>
              <div className="mt-2 flex flex-wrap gap-1">
                <span className="badge" style={{ color: '#22d3ee', borderColor: '#164e63' }}>{p.scene}</span>
                <MarketBadge m={p.market} />
                <span className="badge" style={{ color: origin.color, borderColor: '#334155' }}>{origin.label}</span>
                {p.source_type && <span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>{p.source_type}</span>}
              </div>
              <ol className="mt-3 space-y-1">
                {p.steps.map((s, j) => <li key={j} className="text-sm text-slate-300"><span style={{ color: '#22d3ee' }}>{j + 1}.</span> {s}</li>)}
              </ol>
              {p.evidence && <p className="mt-2 text-xs text-slate-500">证据/出处说明：{p.evidence}</p>}
              {p.source_url && (p.source_url.startsWith('http')
                ? <a className="mt-2 inline-block text-xs font-semibold" style={{ color: '#22d3ee' }} href={p.source_url} target="_blank" rel="noreferrer">来源链接 ↗</a>
                : <span className="mt-2 inline-block text-xs text-slate-500">来源：{p.source_url}</span>)}
            </motion.div>
          );
        })}
      </div>

      <div className="card p-4">
        <h4 className="font-semibold mb-1">导入经验（URL / 文本）</h4>
        <p className="text-xs text-slate-500 mb-3">粘贴文章链接或经验文本，选择场景后导入；系统抽取要点生成 playbook，后续分析自动引用。{!liveMode && '演示模式下导入仅在本页生效并标注演示。'}</p>
        <div className="space-y-2">
          <input className="input" value={importUrl} onChange={(e) => setImportUrl(e.target.value)} placeholder="粘贴 URL（可选，与文本二选一或同时填写）" aria-label="导入 URL" />
          <textarea className="input" rows={4} value={importText} onChange={(e) => setImportText(e.target.value)} placeholder="粘贴经验文本（可选）：如课程笔记、复盘要点…" aria-label="导入文本" />
          <div className="flex flex-wrap gap-2">
            <select className="input" style={{ flex: '0 1 150px' }} value={importScene} onChange={(e) => setImportScene(e.target.value)} aria-label="导入场景">
              {PLAYBOOK_SCENES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <select className="input" style={{ flex: '0 1 150px' }} value={importMarket} onChange={(e) => setImportMarket(e.target.value)} aria-label="导入市场">
              <option value="both">双市场</option><option value="cross_border">跨境</option><option value="domestic">国内</option>
            </select>
            <button className="btn btn-primary" disabled={importBusy} onClick={() => void doImport()}>{importBusy ? '导入中…' : '导入到知识库'}</button>
          </div>
          {importMsg && <p className="text-sm text-slate-300">{importMsg}</p>}
        </div>
      </div>
    </div>
  );
}
