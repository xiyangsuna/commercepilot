import { useCallback, useEffect, useState } from 'react';
import { CalendarClock, MessagesSquare, Package, Plug, Sparkles, Wand2 } from 'lucide-react';
import { friendlyError } from '../../api';
import { ErrorState, LoadingState, MetricCard, PageShell } from '../shared';
import { tcGet, type Overview } from '../../api';
import NewTaskPage from './NewTaskPage';
import SuitesPage from './SuitesPage';
import SkillsPage from './SkillsPage';
import ConnectorsPage from './ConnectorsPage';
import SchedulesPage from './SchedulesPage';
import ImChannelsPage from './ImChannelsPage';

// 千问办公式任务中心（deep2-taskcenter）：归入运营端「Agent 团队中心/办公」区域。
// 协调者接入片段见汇报：App.tsx 增加 lazy import 与 team Tab（或独立 route 'taskcenter'），
// 菜单命名与千问办公截图对齐：新任务 / 专家套件 / 技能 / 连接器 / 定时任务 / IM 频道。
export type TaskCenterTab = 'new-task' | 'suites' | 'skills' | 'connectors' | 'schedules' | 'im';

const TABS: { key: TaskCenterTab; label: string; icon: typeof Sparkles }[] = [
  { key: 'new-task', label: '新任务', icon: Sparkles },
  { key: 'suites', label: '专家套件', icon: Package },
  { key: 'skills', label: '技能', icon: Wand2 },
  { key: 'connectors', label: '连接器', icon: Plug },
  { key: 'schedules', label: '定时任务', icon: CalendarClock },
  { key: 'im', label: 'IM 频道', icon: MessagesSquare },
];

export default function TaskCenter({ initialTab = 'new-task' }: { initialTab?: TaskCenterTab }) {
  const [tab, setTab] = useState<TaskCenterTab>(initialTab);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setOverview(await tcGet<Overview>('/api/taskcenter/overview'));
    } catch (err) {
      setError(friendlyError(err, '任务中心总览加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { setTab(initialTab); }, [initialTab]);

  return (
    <PageShell
      title="任务中心"
      description="一句话交代任务，专家套件循环执行，产出待批准；定时与 IM 群聊同为任务入口"
      breadcrumb={['Agent 团队中心', '办公', '任务中心']}
      workflow="新任务 → 自动路由 → 循环执行 → 待批准"
    >
      <div className="space-y-4">
        {loading ? <LoadingState label="正在加载任务中心总览…" /> : error ? (
          <ErrorState text={error} onRetry={() => void load()} />
        ) : overview && (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <MetricCard title="待批准任务" value={overview.tasks?.pending_approval ?? 0} hint={`共 ${overview.tasks?.total ?? 0} 个任务`} />
            <MetricCard title="执行中" value={overview.tasks?.running ?? 0} hint="循环执行中" />
            <MetricCard title="专家套件" value={`${overview.suites?.enabled ?? 0}/${overview.suites?.total ?? 0}`} hint="已启用/总数" />
            <MetricCard title="可用技能" value={`${overview.skills?.enabled ?? 0}/${overview.skills?.total ?? 0}`} hint="已启用/总数" />
            <MetricCard title="定时任务" value={`${overview.schedules?.enabled ?? 0}/${overview.schedules?.total ?? 0}`} hint="已启用/总数" />
            <MetricCard title="IM 绑定" value={`${overview.im_bindings?.enabled ?? 0}/${overview.im_bindings?.total ?? 0}`} hint={`IM 已配置 ${overview.connectors?.im_configured ?? 0} 个`} />
          </div>
        )}
        <div className="flex flex-wrap gap-1 border-b pb-2">
          {TABS.map(({ key, label, icon: Icon }) => (
            <button key={key} type="button"
              className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm ${tab === key ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted'}`}
              onClick={() => setTab(key)}>
              <Icon className="h-4 w-4" /> {label}
            </button>
          ))}
        </div>
        {tab === 'new-task' && <NewTaskPage />}
        {tab === 'suites' && <SuitesPage />}
        {tab === 'skills' && <SkillsPage />}
        {tab === 'connectors' && <ConnectorsPage />}
        {tab === 'schedules' && <SchedulesPage />}
        {tab === 'im' && <ImChannelsPage />}
      </div>
    </PageShell>
  );
}
