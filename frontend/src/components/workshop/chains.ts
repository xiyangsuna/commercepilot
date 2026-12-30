// 生产工坊五链节点表（D1）：与 kernel-workflow-design §2.3 五张节点表
// 一一对应，是工坊页的唯一呈现口径——页面里每个生成动作必须对应这里
// 的一个生成节点，页面不许存在节点表之外的生成路径。
// 骨架五段写死：触发 → 生成 → 审批 → 发布 → 回填；人工门只许设在
// 生成后（批草稿）与发布前（批不可逆动作）两处。

export type WorkshopChainKey = 'selection' | 'listing' | 'support' | 'hotspot' | 'review';

export interface WorkshopNode {
  name: string;
  type: '确定性服务' | '模型生成' | '人工门' | '写动作' | '定时' | '链间交接' | '页面手动' | '无';
  fallback: string;
  output: string;
}

export interface WorkshopChain {
  key: WorkshopChainKey;
  title: string;
  // 五段骨架在本链的落点说明（审批段无门时明示无门与理由）。
  stages: { trigger: string; generate: string; approval: string; publish: string; feedback: string };
  nodes: WorkshopNode[];
}

export const WORKSHOP_STAGES = ['触发', '生成', '审批', '发布', '回填'] as const;

export const WORKSHOP_CHAINS: Record<WorkshopChainKey, WorkshopChain> = {
  selection: {
    key: 'selection',
    title: '选品决策',
    stages: {
      trigger: '页面手动或热点链交接（loop_internal）',
      generate: '市场与利润测算（确定性）+ 可选深研补查',
      approval: '草稿审批；深研模式另有计划确认门',
      publish: '人工上架或交 Listing 链，登记外部引用',
      feedback: 'D+7 / D+14 实际销量与利润回填',
    },
    nodes: [
      { name: '触发登记（关键词/类目/热点交接）', type: '页面手动', fallback: '—', output: 'Run + 输入快照' },
      { name: '市场与利润测算', type: '确定性服务', fallback: '数据为空 → 降级产出并明示缺失项', output: '测算表' },
      { name: '深研补查（可选）', type: '模型生成', fallback: '补查失败 → 以测算表收尾，结论标 partial', output: '研究结论' },
      { name: '计划确认门（仅深研模式）', type: '人工门', fallback: '超时按不执行收尾', output: '计划确认记录（入 approvals）' },
      { name: '草稿登记', type: '写动作', fallback: '—', output: '选品草稿（登记即锁定事前预测）' },
      { name: '审批', type: '人工门', fallback: '拒绝 → 登记原因计入分母', output: '审批决策' },
      { name: '发布（人工上架/交 Listing 链）', type: '写动作', fallback: '—', output: 'external_ref 登记' },
      { name: '回填', type: '定时', fallback: '未回填 → 闭环中心提醒', output: 'D+7/D+14 回填' },
    ],
  },
  listing: {
    key: 'listing',
    title: 'Listing 素材',
    stages: {
      trigger: '选品交接或商品页手动',
      generate: '标题/描述/公告/FAQ 生成 + 敏感词与口径检',
      approval: '审批（可改稿）',
      publish: '人工粘贴/上架后登记外部链接',
      feedback: 'D+7 / D+14 曝光与转化回填',
    },
    nodes: [
      { name: '触发（选品交接/商品页手动）', type: '链间交接', fallback: '—', output: 'Run + 商品快照' },
      { name: '素材生成（标题/描述/公告/FAQ）', type: '模型生成', fallback: '生成失败 → 节点重试 1 次 → 转人工待办', output: '草稿（多版本）' },
      { name: '敏感词与口径检', type: '确定性服务', fallback: '未过 → 退回生成节点改稿，不进审批', output: '质检记录' },
      { name: '审批（可改稿）', type: '人工门', fallback: '拒绝 → 登记原因', output: '审批决策 + 改稿留痕' },
      { name: '发布（人工粘贴/上架后登记）', type: '写动作', fallback: '—', output: 'external_url 登记' },
      { name: '回填', type: '定时', fallback: '未回填 → 提醒', output: 'D+7/D+14 回填' },
    ],
  },
  support: {
    key: 'support',
    title: '客服草稿',
    stages: {
      trigger: '工单导入或异常巡检定时',
      generate: '回复草稿生成（无依据的话术不许生成）',
      approval: '审批（可改稿/批量）；interrupt 流程内暂停为演进目标形态',
      publish: '人工复制发送或站内工单回执（自动发送未开放）',
      feedback: 'D+7 / D+14 售后结果回填',
    },
    nodes: [
      { name: '触发（工单导入/异常巡检定时）', type: '页面手动', fallback: '—', output: 'Run + 会话/工单快照' },
      { name: '草稿生成', type: '模型生成', fallback: '失败 → 转人工手写待办', output: '回复草稿' },
      { name: '审批（可改稿/批量）', type: '人工门', fallback: '拒绝 → 登记原因；超时按不执行收尾（草稿保留）', output: '审批决策' },
      { name: '发布（复制发送/站内工单回执）', type: '写动作', fallback: '发送失败 → 草稿保留待重发', output: '发送登记（实际使用才计样本）' },
      { name: '回填', type: '定时', fallback: '—', output: 'D+7/D+14 售后结果回填' },
    ],
  },
  hotspot: {
    key: 'hotspot',
    title: '热点日报',
    stages: {
      trigger: '定时（automation 登记，trigger_source=schedule）',
      generate: '热点打分与排序（确定性）+ 日报成文',
      approval: '无人工门（信息产物、无外部写动作，明示）',
      publish: '推送或站内日报，未配置记 not_configured 不假装已推',
      feedback: '无回填（效果由选品链交接后的草稿回填承接，明示）',
    },
    nodes: [
      { name: '定时触发', type: '定时', fallback: '本轮失败 → 下一周期重跑并落事件', output: 'Run（trigger_source=schedule）' },
      { name: '热点打分与排序', type: '确定性服务', fallback: '数据源为空 → 本日报标「无足够信号」不硬凑', output: '热点榜' },
      { name: '日报成文', type: '模型生成', fallback: '模型摘要失败 → 只发榜单不发摘要（降级产出）', output: '日报' },
      { name: '审批', type: '无', fallback: '无人工门：日报是信息产物、无外部写动作', output: '—' },
      { name: '发布（推送/站内日报）', type: '写动作', fallback: '推送未配置 → 记 not_configured 并站内可见', output: '推送回执' },
      { name: '链间交接（点选热点）', type: '链间交接', fallback: '日报页内禁直生选品草稿', output: '以 loop_internal 交接建选品 Run' },
    ],
  },
  review: {
    key: 'review',
    title: '经营复盘',
    stages: {
      trigger: '窗口到期定时或手动',
      generate: '数据归集（确定性）+ 归因与复盘生成',
      approval: '无外部发布门；结论进闭环判定前须人工确认（入 approvals）',
      publish: '退出检查表更新（内部写动作）',
      feedback: '本链即回填承接方',
    },
    nodes: [
      { name: '触发（窗口到期定时/手动）', type: '定时', fallback: '—', output: 'Run + 窗口定义' },
      { name: '数据归集（实际销量/利润/售后）', type: '确定性服务', fallback: '数据缺失 → 该样本标缺失并计入分母披露，不剔除', output: '归集表' },
      { name: '归因与复盘生成', type: '模型生成', fallback: '归因数据不足 → 只出数据表不下结论', output: '复盘报告' },
      { name: '人工确认', type: '人工门', fallback: '未确认 → 只作草稿不进退出判定', output: '确认记录（入 approvals）' },
      { name: '发布（退出检查表更新）', type: '写动作', fallback: '—', output: '退出检查表状态' },
    ],
  },
};
