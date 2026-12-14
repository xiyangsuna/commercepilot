# Change: 客服处理深度优化（模块 C）

## Why

深度优化方案第 3 节：现有客服已有状态机、真实 SLA、批量导入与
AI 草稿+人工批准，但政策写死在种子与模板里不可编辑、草稿引用
不可追溯版本；同类问题反复手写回复；审批只能逐条或前端循环；
超时工单没有主动升级提醒；分类对错没有回填统计，无法量化
分类质量。单商家日常处理需要这五件闭环深化。

## What Changes

- 政策库可编辑：政策条目落库（id/分类/标题/文本/版本/更新人/
  时间），管理端 CRUD，每次修改写版本历史；工单创建时按当前
  政策版本渲染模板草稿并记录 `policy_version`/`policy_refs`
  可追溯；政策写接口 admin-only（路由内按登录态校验，并请
  协调者在 auth ADMIN_ONLY 增加模式）。
- 相似工单复用：字符 ngram TF-IDF 余弦相似度检索历史已批准/
  已发送回复，相似度 ≥ 阈值（默认 0.35）给出复用推荐（引用
  原工单 id 与相似度）；支持一键采用为当前草稿（经护栏）。
- 批量审批：批量 approve/reject 接口，逐个走现有状态机，
  返回逐个成功/失败结果，单条失败不阻断整批。
- SLA 超时升级：扫描 pending 超时工单生成升级事件（站内落库
  + 工单升级标记），并尝试经连接器 notify 推送；连接器未配置
  时如实记录 needs_config，不假装已推送；同工单同级别不重复
  升级。
- 分类回填统计：人工改类（或确认分类）记录
  original→corrected，统计接口输出分类准确率与混淆对
  （按工单最新一次回填口径）。
- 前端：客服台增加复用推荐区、批量操作（接批量接口）、
  升级标记、分类统计卡与改类入口；管理后台新增政策库管理页。

## Impact

- Affected specs: customer-service（政策库、相似复用、批量审批、
  SLA 升级、分类回填统计新增）。
- Affected code: backend/app/services/support.py（政策版本引用、
  批量审批、升级扫描、改类）、新增
  backend/app/services/support_policy.py（政策存储/版本/相似
  检索/回填统计）、新增
  backend/app/services/support_deep_router.py
  （/api/support/deep/* 与 /api/support/policies*）、
  frontend/src/components/SupportDesk.tsx、新增
  frontend/src/components/admin/PolicyAdmin.tsx。
- 协调者合并：main.py 注册 support_deep_router 一行、auth
  ADMIN_ONLY 增加政策写模式、api.ts 补方法签名、AdminApp 增加
  政策页路由（本模块不改这些共享文件）。
- 兼容：模板草稿在政策 v1 时与既有 DRAFTS 文本逐字一致，
  既有客服测试口径不变；旧工单无 policy_version 时按 null
  呈现。
