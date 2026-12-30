import { useState } from 'react';
import { Bot, Globe, HeartPulse, KeyRound, MessagesSquare, MonitorSmartphone, Route, Server } from 'lucide-react';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { AgentResilience } from './AgentResilience';
import { ToolHealthPanel } from './ToolHealthPanel';
import { BrowserTab, Crawl4aiTab, FreefallTab, GrantsTab, McpExposureTab, ThreadsTab, TwoTierTab, type GovernanceTab } from './AgentGovernanceParts';

export type { GovernanceTab } from './AgentGovernanceParts';
export function AgentGovernance({ initialTab = 'threads' }: {
  initialTab?: GovernanceTab;
}) {
  const [tab, setTab] = useState<GovernanceTab>(initialTab);
  const tabs = [
    { value: 'threads' as const, label: '线程审计', icon: MessagesSquare },
    { value: 'grants' as const, label: '会话授权', icon: KeyRound },
    { value: 'two-tier' as const, label: '两级模型', icon: Bot },
    { value: 'crawl4ai' as const, label: 'Crawl4AI 数据源', icon: Globe },
    { value: 'browser' as const, label: '浏览器工具', icon: Globe },
    { value: 'freefall' as const, label: 'Freefall 连接器', icon: MonitorSmartphone },
    { value: 'mcp' as const, label: 'MCP 暴露', icon: Server },
    { value: 'resilience' as const, label: '执行韧性', icon: Route },
    { value: 'tool-health' as const, label: '工具健康', icon: HeartPulse },
  ];
  return (
    <div>
      <p className="mb-3 text-sm text-muted-foreground">
        运行治理：线程级审计与会话授权只读追溯；两级模型、数据源、浏览器
        工具与 MCP 暴露为治理配置，变更只影响新运行并全程落审计。
      </p>
      <Tabs value={tab} onValueChange={(v) => setTab(v as GovernanceTab)}>
        <TabsList className="mb-4 flex h-auto flex-wrap">
          {tabs.map((t) => (
            <TabsTrigger key={t.value} value={t.value}>
              <t.icon className="mr-1.5 h-4 w-4" />{t.label}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="threads"><ThreadsTab /></TabsContent>
        <TabsContent value="grants"><GrantsTab /></TabsContent>
        <TabsContent value="two-tier"><TwoTierTab /></TabsContent>
        <TabsContent value="crawl4ai"><Crawl4aiTab /></TabsContent>
        <TabsContent value="browser"><BrowserTab /></TabsContent>
        <TabsContent value="freefall"><FreefallTab /></TabsContent>
        <TabsContent value="mcp"><McpExposureTab /></TabsContent>
        <TabsContent value="resilience"><AgentResilience /></TabsContent>
        <TabsContent value="tool-health"><ToolHealthPanel /></TabsContent>
      </Tabs>
    </div>
  );
}

export default AgentGovernance;
