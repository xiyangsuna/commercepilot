# Change: 九域契约/回归测试补强、精准回归映射更新与发布门禁样本更新（deep2-gates，F 线）

## Why

第二轮深度优化后系统已按九域划分（今日运营/商品中心/交易中心/库存履约/
客户中心/营销中心/市场洞察/数据分析/Agent 团队中心），但测试与门禁仍停在
旧划分：

- 九域端点字面覆盖虽高（盘点 162 个九域端点，仅 4 个从未被任何测试引用），
  但契约层缺口明显：空状态口径、404/422 错误形状、未登录 401、operator
  角色门控 403、导出下载链路等没有系统化契约断言；实测发现域路由错误体
  存在两种形状并存（`{"detail": str}` 与 `{"error": {code, message}}`），
  无测试钉住，统一或漂移都无感知。
- 精准回归映射（`backend/app/eval/runner.py` 的 `MODULE_MAP`）只覆盖旧
  服务模块，九域新模块（products/orders/inventory/marketing/p1/aftersale/
  approvals/team/review 等路由与服务）全部未映射，变更时一律回退全量
  评估子集，精准回归名存实亡；且映射只选评估子集，不选 pytest 测试文件。
- 发布门禁样本（`backend/evidence/gate/`）为旧划分时期的样本，门禁真跑
  数字与 needs_key 接入点（LLM Judge 等依赖 key 的门禁项）没有一键可通的
  验证路径说明。

本变更只动测试、映射/门禁配置与证据，不改业务代码；发现的业务问题在
汇报中报告，由协调者派修。

## What Changes

- 新增 `backend/tests/test_contract_domains2.py`：九域契约测试——每域空
  状态口径（items/total/notice/basis 等诚实空状态）、未覆盖端点
  （products/export/history、exports 下载、sales/records、
  hotspots/deep/explained）、404/422 错误码与错误体形状（按域钉住现状并
  明示两种形状并存）、未登录 401 全域扫描、operator 角色门控（九域运营
  端点放行、eval 门禁/结论审批/platform 管理端 403）、适配器
  needs_config 诚实口径、分页契约。
- 新增 `backend/tests/test_regression_domains2.py`：跨域关键回归——商品
  建档→改价→价格历史、订单导入→发货→库存占用/发货记录、退款中订单→
  售后同意退款→订单状态流转、低库存→告警扫描→确认→转待办、评价导入→
  改进建议→改进清单、活动创建→效果回收空口径→删除、假设登记→验证
  数据不足、客户聚合→标签/备注、团队审批批量决策守卫。
- 精准回归映射更新：`MODULE_MAP` 补九域模块→评估子集映射；新增
  `backend/eval/regression_map.json`（九域→源模块/评估子集/pytest 测试
  文件映射，机器可读）；新增映射验证测试（映射选出的子集与测试文件
  真实存在且能跑通对应子集）。
- 发布门禁样本更新：新增 `backend/evidence/deep2-gates/run_gates.py`
  一键门禁脚本（发布门禁真跑 + 精准回归选集验证 + 九域契约/回归测试
  分片运行 + needs_key 检查），产出 `gate-report.json/.md` 真跑数字
  （通过/拦截计数）；needs_key 项（LLM Judge 的 OPENAI_API_KEY/
  DEEPSEEK_API_KEY、Sorftime 等数据源 key）保持明示，脚本含
  `--check-keys` 与假传输冒烟，配置 env 后同一命令即跑通。
- `backend/tests/test_eval_gate.py` 增补：九域映射选集断言、门禁
  needs_key 明示断言（无 key 时 LLM Judge 弃权且报告明示、假 key+假
  传输时启用路径可通）。

## Impact

- 新增文件：backend/tests/test_contract_domains2.py、
  backend/tests/test_regression_domains2.py、backend/eval/regression_map.json、
  backend/evidence/deep2-gates/（run_gates.py + 报告）、
  openspec/changes/deep2-gates/。
- 修改文件：backend/app/eval/runner.py（仅 MODULE_MAP 映射表增补九域
  条目，属回归映射配置，不改运行逻辑）、backend/tests/test_eval_gate.py
  （增补映射与 needs_key 门禁断言）。
- 不改：业务代码（发现的问题只报告）、README、能力矩阵、前端、其他线
  的测试文件；不重启试用后端 8000；不推送 GitHub。
