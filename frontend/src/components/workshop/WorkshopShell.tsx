import type { ReactNode } from 'react';
import { Fragment } from 'react';
import { ArrowRight, Hammer } from 'lucide-react';
import { WORKSHOP_CHAINS, WORKSHOP_STAGES, type WorkshopChainKey } from './chains';

// 生产工坊统一模板（批 3b / 设计稿 ④）：五个生产者共用同一副骨架——
// 页头契约条（输入 → 生成 → 交草稿）+ 五段链路条（触发→生成→审批→
// 发布→回填，与 kernel 节点表一一对应）+ 可展开的节点表对账区。
// 页面主体（左列表 → 中产出（可编辑）→ 交草稿动作区 → 我的草稿）由各
// 页既有主体承载，本壳只统一呈现层骨架，不改各页行为与数据口径。
export default function WorkshopShell({ chain, children }: { chain: WorkshopChainKey; children: ReactNode }) {
  const def = WORKSHOP_CHAINS[chain];
  const stageNotes = [def.stages.trigger, def.stages.generate, def.stages.approval, def.stages.publish, def.stages.feedback];
  return (
    <div data-workshop-chain={chain}>
      <section aria-label={`生产工坊 · ${def.title} 链路`} className="mx-auto w-full max-w-[1600px] px-4 pt-4 lg:px-6">
        <div className="rounded-lg border bg-card p-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-sm font-medium">
              <Hammer className="h-4 w-4" /> 生产工坊
            </span>
            <span className="rounded-full border px-2 py-0.5 text-xs text-muted-foreground">{def.title}</span>
            <span className="text-xs text-muted-foreground">生产者契约：输入 → 生成 → 交草稿；草稿统一交审批中心，生产者不直接发布</span>
          </div>
          <ol className="mt-3 flex flex-wrap items-start gap-x-2 gap-y-2" aria-label="五链骨架">
            {WORKSHOP_STAGES.map((stage, index) => (
              <Fragment key={stage}>
                <li className="min-w-[150px] flex-1 rounded-md bg-muted/50 px-2.5 py-2">
                  <div className="text-xs font-semibold">{stage}</div>
                  <div className="mt-0.5 text-[11px] leading-4 text-muted-foreground">{stageNotes[index]}</div>
                </li>
                {index < WORKSHOP_STAGES.length - 1 && <ArrowRight className="mt-3 h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />}
              </Fragment>
            ))}
          </ol>
          <details className="mt-2">
            <summary className="cursor-pointer text-xs text-muted-foreground">节点表（与执行层一一对应）</summary>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b text-muted-foreground">
                    <th className="py-1 pr-3 font-medium">节点</th>
                    <th className="py-1 pr-3 font-medium">类型</th>
                    <th className="py-1 pr-3 font-medium">失败回落</th>
                    <th className="py-1 font-medium">产出物</th>
                  </tr>
                </thead>
                <tbody>
                  {def.nodes.map((node) => (
                    <tr key={node.name} className="border-b last:border-0">
                      <td className="py-1 pr-3">{node.name}</td>
                      <td className="py-1 pr-3 whitespace-nowrap">{node.type}</td>
                      <td className="py-1 pr-3">{node.fallback}</td>
                      <td className="py-1">{node.output}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </div>
      </section>
      {children}
    </div>
  );
}
