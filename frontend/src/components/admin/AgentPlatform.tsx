import { useMemo, useState } from 'react';
import { Bot, Braces, Gauge, Server, Settings2, ShieldCheck, Sparkles, Workflow, Wrench } from 'lucide-react';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { PageShell } from '../shared';
import { AgentGovernance, type GovernanceTab } from './AgentGovernance';
import { AgentsTab, ConfigTab, McpTab, PromptsTab, SkillsTab, ToolsTab, UsageTab, WorkflowsTab } from './AgentPlatformParts';

export function AgentPlatform() {
  // 深链：admin.html?ptab=governance&gov=threads#platform（截图/书签直达）
  const params = new URLSearchParams(window.location.search);
  const govParam = params.get('gov');
  const govTabs: GovernanceTab[] = ['threads', 'grants', 'two-tier', 'crawl4ai', 'browser', 'freefall', 'mcp', 'resilience', 'tool-health'];
  const initialGov: GovernanceTab = govTabs.includes(govParam as GovernanceTab)
    ? (govParam as GovernanceTab) : 'threads';
  const [tab, setTab] = useState(params.get('ptab') ?? (govParam ? 'governance' : 'mcp'));
  const tabs = useMemo(() => [
    { value: 'mcp', label: 'MCP 管理', icon: Server },
    { value: 'skills', label: 'Skill 管理', icon: Braces },
    { value: 'agents', label: 'Agent 团队', icon: Bot },
    { value: 'tools', label: '工具目录', icon: Wrench },
    { value: 'prompts', label: 'Prompt 模板', icon: Sparkles },
    { value: 'workflows', label: '工作流', icon: Workflow },
    { value: 'usage', label: '用量', icon: Gauge },
    { value: 'config', label: '配置状态', icon: Settings2 },
    { value: 'governance', label: '运行治理', icon: ShieldCheck },
  ], []);

  return (
    <PageShell kicker="AGENT PLATFORM" subtitle="六模块统一三段式：列表筛选 → 详情抽屉看完整 schema/配置/日志 → 抽屉内试运行看真实结果（与正式运行同策略）。另有用量归集与配置状态中心。"
      title="Agent 平台"
      description="六模块统一三段式：列表筛选 → 详情抽屉看完整 schema/配置/日志 → 抽屉内试运行看真实结果（与正式运行同策略）。另有用量归集与配置状态中心。"
      breadcrumb={['管理后台', 'Agent 平台']}
      workflow="查 MCP 工具 → 试调用验证 → Skill 试运行 → Agent 版本与试运行 → 用量复盘 → 配置补齐"
    >
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4 flex h-auto flex-wrap">
          {tabs.map((t) => (
            <TabsTrigger key={t.value} value={t.value}>
              <t.icon className="mr-1.5 h-4 w-4" />{t.label}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="mcp"><McpTab /></TabsContent>
        <TabsContent value="skills"><SkillsTab /></TabsContent>
        <TabsContent value="agents"><AgentsTab /></TabsContent>
        <TabsContent value="tools"><ToolsTab /></TabsContent>
        <TabsContent value="prompts"><PromptsTab /></TabsContent>
        <TabsContent value="workflows"><WorkflowsTab /></TabsContent>
        <TabsContent value="usage"><UsageTab /></TabsContent>
        <TabsContent value="config"><ConfigTab onJumpTab={setTab} /></TabsContent>
        <TabsContent value="governance"><AgentGovernance initialTab={initialGov} /></TabsContent>
      </Tabs>
    </PageShell>
  );
}

export default AgentPlatform;
