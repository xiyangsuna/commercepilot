import { PlugZap, Unplug } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * 平台直连状态位（批 5 O5，两态）：已直连 / 未直连·人工导入。
 * 呈现层组件：linked 由调用方按真实连接状态传入；未直连时如实标注
 * 当前数据来自平台导出表导入 / 手工补录，不冒充直连数据（功能缺口 F1）。
 */
export default function PlatformLinkBadge({ linked = false, className }: { linked?: boolean; className?: string }) {
  return linked ? (
    <span
      className={cn('inline-flex items-center gap-1.5 rounded-full border border-success/30 bg-success-subtle px-2.5 py-1 text-xs font-medium text-success', className)}
      title="平台接口已直连，数据自动同步"
    >
      <PlugZap className="h-3.5 w-3.5" /> 平台直连：已直连
    </span>
  ) : (
    <span
      className={cn('inline-flex items-center gap-1.5 rounded-full border bg-muted px-2.5 py-1 text-xs font-medium text-muted-foreground', className)}
      title="平台接口尚未直连，当前数据来自平台导出表导入 / 手工补录"
    >
      <Unplug className="h-3.5 w-3.5" /> 平台直连：未直连 · 人工导入
    </span>
  );
}
