/**
 * 自动填充提示条（15:44 标准）：后端按推荐值/默认假设自动继续时明示
 * 「已按推荐值 X 继续，可改」；「改一下」展开输入，提交后以 steer 形式影响后续步骤。
 * 模式来源：Qoder Quest「让 Quest 自动选择默认答案」+ 默认值明示（借模式，
 * 见 docs/agent-ux-research.md §2.5）；数据来自后端 scope.assumptions /
 * clarification.timeout（真实事件，不编造）。
 */
import { useState } from 'react';
import { CornerDownLeft, Loader2, Sparkles, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { AssumedNotice } from './runReducer';

export function AssumedBanner({
  notice,
  modifying,
  onModify,
  onDismiss,
}: {
  notice: AssumedNotice;
  modifying: boolean;
  onModify: (notice: AssumedNotice, value: string) => void;
  onDismiss: (id: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState('');
  const prefix = notice.kind === 'plan-default' ? '已按默认值继续' : '已按推荐值继续';
  // 后端标签可能带枚举后缀（如「市场默认国内外双源 (both)」），展示时去掉机器枚举。
  const label = notice.label.replace(/\s*[（(](both|domestic|overseas|rule|llm)[）)]\s*/gi, '').trim();
  return (
    <div
      id={`assumed-${notice.id}`}
      className="my-2 rounded-xl border border-info-border/30 bg-info-subtle/5 px-4 py-2.5"
      role="status"
    >
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles className="size-3.5 shrink-0 text-accent-foreground" aria-hidden />
        <p className="min-w-0 flex-1 text-sm">
          {prefix}：<span className="font-medium">{label}</span>
          <span className="text-muted-foreground">，可改</span>
        </p>
        {!editing && (
          <Button type="button" size="sm" variant="secondary" onClick={() => setEditing(true)}>
            改一下
          </Button>
        )}
        <Button
          type="button"
          size="sm"
          variant="ghost"
          aria-label="知道了，关闭提示"
          onClick={() => onDismiss(notice.id)}
        >
          <X className="size-3.5" aria-hidden />
          知道了
        </Button>
      </div>
      {notice.question && (
        <p className="mt-1 text-xs text-muted-foreground">对应问题：{notice.question}</p>
      )}
      {editing && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Input
            autoFocus
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && value.trim() && !modifying) onModify(notice, value.trim());
            }}
            placeholder="填新值，如：近 30 天 / 指定店铺名 / 成本 60 元"
            className="min-w-0 flex-1 text-sm"
            aria-label="修改后的值"
          />
          <Button
            type="button"
            size="sm"
            disabled={!value.trim() || modifying}
            onClick={() => onModify(notice, value.trim())}
          >
            {modifying ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <CornerDownLeft className="size-3.5" aria-hidden />}
            按新值继续
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(false)}>
            取消
          </Button>
        </div>
      )}
      {editing && (
        <p className="mt-1 text-[11px] text-muted-foreground">提交后以插话形式生效：后续步骤按新值执行，已完成步骤不重跑</p>
      )}
    </div>
  );
}
