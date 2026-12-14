// 店铺/渠道切换（refactor-framework P0-2）：渠道为横切作用域，切换写入 localStorage 并广播。
import { useEffect, useState } from 'react';
import { Store } from 'lucide-react';
import { api } from '../api';

export const CHANNEL_EVENT = 'cp-channel-changed';
export const CHANNEL_KEY = 'cp-channel';

export function currentChannel(): string {
  try { return localStorage.getItem(CHANNEL_KEY) ?? 'all'; } catch { return 'all'; }
}

const FALLBACK = [
  { key: 'all', label: '全部渠道' },
  { key: 'taobao', label: '淘宝' },
  { key: 'pinduoduo', label: '拼多多' },
  { key: 'douyin', label: '抖音' },
  { key: 'jd', label: '京东' },
];

export default function ChannelSwitcher() {
  const [channels, setChannels] = useState(FALLBACK);
  const [value, setValue] = useState(currentChannel);

  useEffect(() => {
    let cancelled = false;
    api.teamChannels()
      .then((r) => {
        const items = (r.channels ?? r.items ?? []) as { key?: string; id?: string; label?: string; name?: string }[];
        if (!cancelled && items.length) {
          setChannels([{ key: 'all', label: '全部渠道' }, ...items.map((c) => ({ key: c.key ?? c.id ?? '', label: c.label ?? c.name ?? c.key ?? '' })).filter((c) => c.key)]);
        }
      })
      .catch(() => { /* 渠道接口不可用时用内置四渠道 */ });
    return () => { cancelled = true; };
  }, []);

  const change = (next: string) => {
    setValue(next);
    try { localStorage.setItem(CHANNEL_KEY, next); } catch { /* ignore */ }
    window.dispatchEvent(new CustomEvent(CHANNEL_EVENT, { detail: next }));
  };

  return (
    <label className="flex items-center gap-1.5 text-sm">
      <Store className="h-4 w-4 text-muted-foreground" />
      <select
        value={value}
        onChange={(e) => change(e.target.value)}
        className="h-9 rounded-md border border-input bg-background px-2 text-sm"
        aria-label="店铺渠道切换"
      >
        {channels.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
      </select>
    </label>
  );
}
