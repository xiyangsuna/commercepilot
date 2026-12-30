// 批 4 巨型文件拆分：AssistantChat 上下文单独成文件（纯 .ts，无组件导出）。
import { createContext, useContext } from 'react';
import type { AgentEvidence, AgentPlan } from '../../types';
import type { AssumedNotice, RunViewState, ToolCallState } from './runReducer';

export interface AssistantChatContextValue {
  state: RunViewState;
  active: boolean;
  planEditable: boolean;
  confirming: boolean;
  planConflict: string;
  onConfirmPlan: (plan: AgentPlan) => void;
  onRefresh: () => void;
  threadId?: string;
  onApprovalDecided: () => void;
  onEvidenceClick?: (evidenceId: string) => void;
  evidenceById: Map<string, AgentEvidence>;
  /** 规则引擎路径：计划卡与结论卡明示「规则执行」徽标。 */
  ruleEngine?: boolean;
  /** 回答待答问题（选项点击/自由输入统一通道）。 */
  onAnswerQuestion: (text: string) => void;
  answering?: boolean;
  /** 完成回执的下一步 chips / 失败恢复：以追问文本开启新一轮。 */
  onFollowup: (text: string) => void;
  /** 重新执行本轮（run retry 命令）。 */
  onRetryRun?: () => void;
  /** 工具失败步级恢复：让 Agent 重试该步。 */
  onRetryStep?: (call: ToolCallState) => void;
  /** 打开成果抽屉（完成回执的成果入口）。 */
  onOpenResults?: () => void;
  /** 自动填充提示条「改一下」：以 steer 形式修改默认假设。 */
  onModifyAssumption: (notice: AssumedNotice, value: string) => void;
  modifyingAssumptionId?: string | null;
  onDismissAssumption: (id: string) => void;
}

export const ChatCtx = createContext<AssistantChatContextValue | null>(null);
export function useChatCtx(): AssistantChatContextValue {
  const ctx = useContext(ChatCtx);
  if (!ctx) throw new Error('AssistantChat context missing');
  return ctx;
}
