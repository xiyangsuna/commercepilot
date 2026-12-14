# Tasks: deep2-gates

## 1. OpenSpec
- [x] 1.1 proposal + spec delta（observability-eval）+ tasks
- [x] 1.2 openspec validate deep2-gates --strict 通过

## 2. 覆盖缺口盘点
- [x] 2.1 九域端点清单与既有测试引用盘点（未覆盖端点、契约层缺口）
- [x] 2.2 探针实测：空状态/404/422/401/403 真实响应形状落盘证据

## 3. 契约与回归测试
- [x] 3.1 backend/tests/test_contract_domains2.py：空状态口径、未覆盖端点、错误形状、401/403 门控、needs_config、分页契约
- [x] 3.2 backend/tests/test_regression_domains2.py：跨域关键回归流（商品/订单/库存/售后/告警/评价/营销/假设/客户/团队审批）
- [x] 3.3 分片运行新测试全绿，记录通过数

## 4. 精准回归映射
- [x] 4.1 runner.py MODULE_MAP 补九域模块映射；新增 backend/eval/regression_map.json（域→模块/子集/测试文件）
- [x] 4.2 映射验证测试：选集非全量回退、测试文件存在、选集真跑用例数一致

## 5. 发布门禁
- [x] 5.1 backend/evidence/deep2-gates/run_gates.py：一键真跑（发布门禁+精准回归+九域测试分片+needs_key 检查）
- [x] 5.2 真跑产出 gate-report.json/.md（通过/拦截数字、needs_key 接入点清单）
- [x] 5.3 test_eval_gate.py 增补映射与 needs_key 断言并跑通

## 6. 收尾
- [x] 6.1 相关既有测试分片回归（test_contract/test_eval/test_eval_gate/test_evidence_gate）无回归
- [x] 6.2 openspec archive deep2-gates -y + validate --all --strict
