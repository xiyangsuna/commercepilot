import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import ActivityTimeline from './ActivityTimeline';
import BackupCenter from './BackupCenter';
import ExportCenter from './ExportCenter';
import ImportWizard from './ImportWizard';
import NotificationsCenter from './NotificationsCenter';
import ShopSettings from './ShopSettings';

/**
 * 差距补齐工作台（deep2-gap）：六项商家高频能力聚合页。
 * 协调者可先整体挂载验收，再按九域归属拆分落位：
 * 通知→今日运营、导出→数据分析、导入→商品/交易/库存共用、
 * 店铺设置/备份→管理后台、操作日志→嵌入各详情页。
 */
export default function GapWorkbench({ defaultTab = 'notifications' }: { defaultTab?: string }) {
  return (
    <div className="space-y-8">
      <div>
        <p className="bx-kicker">Merchant Workbench</p>
        <h1 className="mt-2 text-display font-bold">商家工作台补齐</h1>
        <p className="mt-2 text-body text-muted-foreground">
          通知、导出、导入、店铺设置、备份与操作日志——成熟商家后台的日常标配。
        </p>
      </div>
      <Tabs defaultValue={defaultTab}>
        <TabsList className="flex flex-wrap">
          <TabsTrigger value="notifications">通知中心</TabsTrigger>
          <TabsTrigger value="exports">导出中心</TabsTrigger>
          <TabsTrigger value="imports">导入向导</TabsTrigger>
          <TabsTrigger value="settings">店铺设置</TabsTrigger>
          <TabsTrigger value="backups">备份恢复</TabsTrigger>
          <TabsTrigger value="activity">操作日志</TabsTrigger>
        </TabsList>
        <TabsContent value="notifications"><NotificationsCenter /></TabsContent>
        <TabsContent value="exports"><ExportCenter /></TabsContent>
        <TabsContent value="imports"><ImportWizard /></TabsContent>
        <TabsContent value="settings"><ShopSettings /></TabsContent>
        <TabsContent value="backups"><BackupCenter /></TabsContent>
        <TabsContent value="activity"><ActivityTimeline /></TabsContent>
      </Tabs>
    </div>
  );
}
