// 运行现场兼容入口：旧 #/agent/runs/{run_id} 深链重定向到新工作台，
// 并定位到对应线程与运行（刷新/分享链接可恢复同一运行）。
import { loadSession } from '../../auth';
import CodexWorkbench from './CodexWorkbench';

export default function AgentRunDetail({ runId, onBack }: {
  runId: string;
  onBack?: () => void;
}) {
  const session = loadSession();
  return (
    <CodexWorkbench
      initialRunId={runId}
      onOpenRun={(id) => {
        const target = `/agent/runs/${encodeURIComponent(id)}`;
        if (window.location.hash !== `#${target}`) window.location.hash = target;
      }}
      onNewTask={onBack}
      userLabel={session?.user.displayName ?? session?.user.username ?? ''}
    />
  );
}
