// ThreadList：左侧栏——New chat / Search(⌘G) / 按域分组（选品/客服/热点/上架/复盘/对话）
// + 置顶组；thread 项含运行 spinner、待审批徽标、域标签；底部 Settings + 账号区。
import { forwardRef } from 'react';
import type { ThreadInfo } from '../types';

const STATUS_LABEL: Record<string, string> = {
  running: '运行中',
  waiting_approval: '待审批',
  completed: '已完成',
  interrupted: '已中断',
  failed: '失败',
  idle: '待开始',
};

const DOMAIN_ORDER = ['选品', '客服', '热点', '上架', '复盘'];

export interface ModuleNavGroup { label: string; items: { key: string; label: string; badge?: number; badgeTone?: 'danger' | 'warning' }[] }

const ThreadList = forwardRef<HTMLInputElement, {
  threads: ThreadInfo[];
  activeKey: string;
  query: string;
  onQuery: (q: string) => void;
  onSelect: (key: string) => void;
  onNew: () => void;
  onTogglePin: (key: string) => void;
  userName: string;
  modeLabel: string;
  onOpenPalette: () => void;
  moduleGroups?: ModuleNavGroup[];
  activeModule?: string | null;
  onSelectModule?: (key: string) => void;
}>(function ThreadList({ threads, activeKey, query, onQuery, onSelect, onNew, onTogglePin, userName, modeLabel, onOpenPalette, moduleGroups, activeModule, onSelectModule }, searchRef) {
  const filtered = threads.filter((t) => t.title.includes(query));
  const pinned = filtered.filter((t) => t.pinned);
  const groups: { label: string; items: ThreadInfo[] }[] = [];
  if (pinned.length) groups.push({ label: 'Pinned', items: pinned });
  for (const d of DOMAIN_ORDER) {
    const items = filtered.filter((t) => !t.pinned && t.domain === d);
    if (items.length) groups.push({ label: d, items });
  }
  const chats = filtered.filter((t) => !t.pinned && !t.domain);
  if (chats.length) groups.push({ label: 'Chats', items: chats });
  const otherDomains = filtered.filter((t) => !t.pinned && t.domain && !DOMAIN_ORDER.includes(t.domain));
  if (otherDomains.length) groups.push({ label: '其他业务', items: otherDomains });

  return (
    <aside className="cw-sidebar">
      <div className="cw-side-top">
        <div className="cw-brand"><span className="cw-brand-mark">C</span> CommercePilot</div>
        <button className="cw-side-btn cw-primary" onClick={onNew} data-testid="new-chat">✎ New chat</button>
        <div className="cw-side-search">
          <span>⌕</span>
          <input ref={searchRef} placeholder="Search" value={query} onChange={(e) => onQuery(e.target.value)} aria-label="搜索会话" />
          <kbd>⌘G</kbd>
        </div>
        <button className="cw-side-btn cw-ghost" onClick={onOpenPalette}>⌘K 命令面板</button>
      </div>
      {moduleGroups && moduleGroups.length > 0 && (
        <nav className="cw-module-nav" data-testid="module-nav" aria-label="业务模块">
          {moduleGroups.map((g) => (
            <div key={g.label} className="cw-module-group">
              <div className="cw-side-group-t">{g.label}</div>
              <div className="cw-module-items">
                {g.items.map((it) => (
                  <button
                    key={it.key}
                    className={`cw-module-item${activeModule === it.key ? ' cw-active' : ''}`}
                    onClick={() => onSelectModule?.(it.key)}
                    data-testid={`module-${it.key}`}
                  >
                    <span className="cw-module-label">{it.label}</span>
                    {Boolean(it.badge) && <span className={`cw-module-badge${it.badgeTone === 'danger' ? ' cw-badge-danger' : it.badgeTone === 'warning' ? ' cw-badge-warning' : ''}`}>{it.badge}</span>}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </nav>
      )}
      <div className="cw-side-scroll">
        {groups.length === 0 && <div className="cw-side-empty">暂无会话。点 New chat 开始。</div>}
        {groups.map((g) => (
          <div key={g.label} className="cw-side-group">
            <div className="cw-side-group-t">{g.label}</div>
            {g.items.map((t) => (
              <div key={t.key} className={`cw-thread-item${t.key === activeKey ? ' cw-active' : ''}`}>
                <button className="cw-thread-main" onClick={() => onSelect(t.key)}>
                  <span className="cw-thread-title">
                    {t.status === 'running' && <span className="cw-spinner" aria-label="运行中" />}
                    {t.title}
                  </span>
                  <span className="cw-thread-meta">
                    {t.domain && <span className="cw-domain-tag">{t.domain}</span>}
                    <span className={`cw-status-badge cw-${t.status}`}>{STATUS_LABEL[t.status] ?? t.status}</span>
                    {t.credits !== undefined && <span className="cw-thread-credits">{t.credits.toFixed(2)} cr</span>}
                  </span>
                </button>
                <button className="cw-pin-btn" title={t.pinned ? '取消置顶' : '置顶'} onClick={() => onTogglePin(t.key)}>
                  {t.pinned ? '★' : '☆'}
                </button>
              </div>
            ))}
          </div>
        ))}
      </div>
      <div className="cw-side-bottom">
        <div className="cw-account">
          {/* 头像：圆角方形浅紫底 + 状态点（实时=在线绿，其余=异常红，2px 侧栏底色描边由 CSS 边框实现） */}
          <span className="cw-avatar-wrap">
            <span className="cw-avatar">{(userName || 's').slice(0, 1)}</span>
            <span className={`cw-avatar-dot${modeLabel.includes('实时') ? '' : ' cw-offline'}`} aria-hidden />
          </span>
          <div className="cw-account-info">
            <div className="cw-account-name">{userName || 'sang'}</div>
            <div className="cw-account-sub">{modeLabel}</div>
          </div>
        </div>
      </div>
    </aside>
  );
});

export default ThreadList;
