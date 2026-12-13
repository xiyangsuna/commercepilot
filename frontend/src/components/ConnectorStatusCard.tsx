import { useEffect, useState } from 'react';
import type { ConnectorStatus } from '../types';
import { api, liveMode } from '../api';
import { DemoBadge } from './shared';

const STATUS_META: Record<string, { label: string; color: string; bg: string; border: string; dot: string }> = {
  connected: { label: '已连接', color: '#4d7c0f', bg: '#f7fee7', border: '#bef264', dot: '#65a30d' },
  configured: { label: '已配置', color: '#0369a1', bg: '#f0f9ff', border: '#7dd3fc', dot: '#0284c7' },
  configured_unverified: { label: '已配置未验证', color: '#0369a1', bg: '#f0f9ff', border: '#7dd3fc', dot: '#0284c7' },
  needs_config: { label: '待配置', color: '#b45309', bg: '#fffbeb', border: '#fcd34d', dot: '#d97706' },
  needs_key: { label: '待 Key', color: '#b45309', bg: '#fffbeb', border: '#fcd34d', dot: '#d97706' },
  error: { label: '异常', color: '#b91c1c', bg: '#fef2f2', border: '#fca5a5', dot: '#dc2626' },
  offline: { label: '未连接', color: '#64748b', bg: '#f8fafc', border: '#cbd5e1', dot: '#94a3b8' },
};

function StatusBadge({ status }: { status: string }) {
  const m = STATUS_META[status] ?? STATUS_META.offline;
  return <span className="badge" style={{ color: m.color, borderColor: m.border, background: m.bg }}>{m.label}</span>;
}

function Dot({ status }: { status: string }) {
  const m = STATUS_META[status] ?? STATUS_META.offline;
  return <span className="inline-block w-2.5 h-2.5 rounded-full shrink-0" style={{ background: m.dot, boxShadow: status === 'connected' ? `0 0 8px ${m.dot}` : 'none' }} />;
}

const OFFLINE_PLATFORMS = ['钉钉', '飞书', '企业微信', '通用 Webhook'];

export default function ConnectorStatusCard() {
  const [data, setData] = useState<ConnectorStatus | null>(null);
  const [offline, setOffline] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      try {
        setData(await api.connectorsStatus());
        setOffline(false);
      } catch {
        setOffline(true);
      }
      setLoading(false);
    })();
  }, []);

  return (
    <div className="card p-4">
      <div className="card-head">
        <span className="card-title">连接器状态</span>
        <span className="card-sub">IM 通知与审批通道 · 国内 MCP</span>
        <span className="card-actions">
          {data && data.pending_approvals > 0 && (
            <span className="badge" style={{ color: '#b45309', borderColor: '#fcd34d', background: '#fffbeb' }}>待审批 {data.pending_approvals}</span>
          )}
          {offline
            ? <span className="badge" style={{ color: '#64748b', borderColor: '#cbd5e1', background: '#f8fafc' }}>后端未连接</span>
            : <DemoBadge show={!liveMode} />}
        </span>
      </div>

      {loading ? (
        <div className="space-y-2"><div className="skel" style={{ height: 18 }} /><div className="skel" style={{ height: 18 }} /><div className="skel" style={{ height: 18 }} /></div>
      ) : offline || !data ? (
        <div>
          <p className="text-sm text-slate-500 mb-3">后端未连接，连接器状态暂不可用；启动后端后将自动显示真实状态。</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {OFFLINE_PLATFORMS.map((p) => (
              <div key={p} className="flex items-center gap-2 rounded-xl p-3" style={{ background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <Dot status="offline" /><span className="text-sm font-medium text-slate-700">{p}</span>
                <span className="ml-auto"><StatusBadge status="offline" /></span>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div>
          <div className="grid gap-2 sm:grid-cols-2">
            {data.connectors.map((c) => (
              <div key={c.id} className="rounded-xl p-3" style={{ background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div className="flex items-center gap-2">
                  <Dot status={c.status} />
                  <span className="text-sm font-semibold text-slate-900">{c.platform}</span>
                  <span className="ml-auto"><StatusBadge status={c.status} /></span>
                </div>
                <p className="mt-1 text-xs text-slate-500">
                  {c.configured
                    ? (c.last_ok === true ? '最近一次发送成功' : c.last_ok === false ? '最近一次发送失败' : '已配置，尚未发送验证')
                    : `缺少环境变量：${c.missing_env.join('、') || '未配置'}`}
                  {c.supports_approval_card ? ' · 支持审批卡' : ''}
                  {c.supports_callback ? ' · 支持回调' : ''}
                </p>
              </div>
            ))}
          </div>

          <h5 className="mt-4 mb-2 text-sm font-semibold text-slate-800">国内 MCP</h5>
          <div className="space-y-2">
            {data.domestic_mcp.map((m) => (
              <div key={m.id} className="flex flex-wrap items-center gap-2 rounded-xl p-3" style={{ background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <Dot status={m.status} />
                <span className="text-sm font-medium text-slate-900">{m.name}</span>
                <span className="text-xs text-slate-500">工具 {m.tools.length} 个{m.env ? ` · env ${m.env}` : ' · 免密钥'}</span>
                <span className="ml-auto"><StatusBadge status={m.status} /></span>
                {m.status !== 'connected' && m.apply && <p className="w-full text-xs text-slate-500">开通：{m.apply}</p>}
              </div>
            ))}
          </div>

          <p className="mt-3 text-xs text-slate-500">
            IM 连接器已配置 {data.configured_count}/{data.total} · URL 审批 {data.url_approval_enabled ? '已启用' : '未启用'} · 待审批 {data.pending_approvals} 条
          </p>
        </div>
      )}
    </div>
  );
}
