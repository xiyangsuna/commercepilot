// Agent 工作台入口：两栏工作台（统一边栏 / 对话流，成果走抽屉）。
// 保留既有 props 契约，业务页与 AgentEntry 的跳转不变；深链筛选由 App 注入。
import { loadSession, openAdmin } from '../../auth';
import { THREAD_ID_STORAGE_KEY } from '../agentHandoff';
import CodexWorkbench from './CodexWorkbench';
import type { SidebarNavGroup, ThreadFilter } from './ThreadSidebar';

function stashedThreadId(): string {
  try { return sessionStorage.getItem(THREAD_ID_STORAGE_KEY) ?? ''; } catch { return ''; }
}

export default function AgentWorkspace({
  onOpenRun, initialRunId, initialThreadId, refreshKey,
  initialFilter, filterNonce, initialDomainFilter, businessNavGroups, activeRoute, onNavigateRoute,
}: {
  onOpenRun: (runId: string) => void;
  onOpenApprovals?: () => void;
  initialRunId?: string;
  initialThreadId?: string;
  refreshKey?: number;
  initialFilter?: ThreadFilter;
  filterNonce?: number;
  initialDomainFilter?: string;
  businessNavGroups?: SidebarNavGroup[];
  activeRoute?: string;
  onNavigateRoute?: (key: string) => void;
}) {
  const session = loadSession();
  return (
    <CodexWorkbench
      initialRunId={initialRunId}
      initialThreadId={initialThreadId ?? (initialRunId ? undefined : stashedThreadId() || undefined)}
      onOpenRun={onOpenRun}
      onNewTask={() => { window.location.hash = 'agent'; }}
      onOpenAdmin={() => openAdmin('overview')}
      userLabel={session?.user.displayName ?? session?.user.username ?? ''}
      refreshKey={refreshKey}
      initialFilter={initialFilter}
      filterNonce={filterNonce}
      initialDomainFilter={initialDomainFilter}
      businessNavGroups={businessNavGroups}
      activeRoute={activeRoute}
      onNavigateRoute={onNavigateRoute}
    />
  );
}
