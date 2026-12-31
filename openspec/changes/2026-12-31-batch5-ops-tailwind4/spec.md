# Spec：批 5 运营收尾 + Tailwind v4（定稿 · 2026-12-31）

> 行为规格增量。批 5 不改后端接口语义、不改 Run/SSE 语义、不新增功能（功能缺口 F1–F3 只登记）。

## 场景 1：Tailwind v4 下视觉等价
- 迁移后全站逐页截图与迁移前基线对照：布局、间距、边框色、阴影档位、圆角档位无未登记差异。
- v3→v4 改名类（shadow-sm→shadow-xs、shadow→shadow-sm、rounded-sm→rounded-xs、rounded→rounded-sm、outline-none→outline-hidden）逐处已转换；未转换处必须在差异清单中逐条登记理由。
- 裸 `border` 的边框色不因 v4 默认 currentColor 而变黑：呈现仍为 tokens 分割线色（#E5E8EE 口径）。

## 场景 2：tokens 单一真源在 @theme
- 设计 tokens（主色 #2563EB、成功 #059669、警告 #D97706、危险 #DC2626、正文 #0F172A、次级 #64748B、页面底 #F7F8FA、分割线 #E5E8EE、--radius 派生圆角、阴影两档、字体栈）只在 index.css 的 @theme 中定义；tailwind.config.js 不再承载 theme（删除或仅剩兼容空壳并注明）。
- 既有工具类名（bg-primary/text-muted-foreground/bg-card 等）在迁移后继续可用，调用方不因 tokens 搬家而改名。

## 场景 3：焦点与动效不退化
- 表单与按钮的焦点环在键盘 Tab 下可见（outline-hidden 替换不吞焦点）；Radix 浮层（Select/Sheet/Dialog）的入场/退场动效与迁移前等价，tailwindcss-animate 退场后无动效丢失页。
- `dark:` 现有 10 处行为与迁移前一致（class 策略经 @custom-variant 保住）；产品仍为浅色单皮肤，不新增深色皮肤。

## 场景 4：浏览器下限明示
- v4 上线后，Safari <16.4 / Chrome <111 / Firefox <128 的设备呈现不受支持；交付说明与（如有）登录页提示须明示该下限，不许静默白屏——不支持环境下至少给出友好提示页（仓库「页面异常不抛给用户」口径）。

## 场景 5：日常运营四页表格规范同源
- 订单/售后/库存/发货四页：表格行高、表头样式、数值右对齐且 tabular-nums、状态列用 pill、正常/加载/空三态齐全且同源于批 1 规范；发货页（InventoryCenter shipments tab）与库存页规范一致、深链可达。
- 四页页头均有平台直连状态位（两态：已直连 / 未直连·人工导入），未直连态文案如实，不冒充直连数据。

## 场景 6：账本归位与入口收尾
- 证据账本、成本账本从闭环中心二级可达（运营端内），不再必须跳管理端；旧入口（LoopCenter 的 openAdmin 跳转）去向明确（保留重定向或下线并登记）。
- TeamCenter 残余 legacy tab 逐项有归位/保留/下线结论；营销入口保持生产工坊组内，不新增一级导航。

## 场景 7：管理端与运营端视觉同源
- 管理端逐页：状态色只出现在状态语境、数字全 tabular-nums、表头/分割线走 tokens；与运营端并排截图核对无「两张皮」。图表色板等必须用 hex 的位置有豁免清单及理由。

## 场景 8：门禁与回滚
- `npm run build`（tsc 零错误）、test:login-errors、test:artifact-presenter 全过，oxlint 0 errors 且 warnings 不涨。
- Tailwind 迁移为独立提交点；回滚 = revert 该提交 + 按旧 lockfile `npm ci`，回滚后 build 复验通过即恢复 3.4.19 呈现。
