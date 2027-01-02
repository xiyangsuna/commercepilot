/* v3 共享组件（openspec 2027-01-02-v3-design-implementation 批 1 地基）。
   接口贴合现有 api.ts/types.ts 与 react-query 体系：纯呈现 + 回调，不另起状态系统。 */
export { default as SentenceHeader } from './SentenceHeader';
export { default as DecisionItem, type DecisionResult } from './DecisionItem';
export { DocDraft, DocDraftEditor } from './DocDraft';
export { default as SealStamp, type SealChar } from './SealStamp';
export { FactRail, FactItem, type FactDot } from './FactRail';
export { default as FilterTabs, type FilterTab } from './FilterTabs';
export { default as HonestEmpty } from './HonestEmpty';
export { default as PlanRow, type PlanStep } from './PlanRow';
export { default as Timeline, type TimelineNode, type TimelineNodeState } from './Timeline';
