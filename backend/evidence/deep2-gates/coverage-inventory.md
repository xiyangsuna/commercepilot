# 九域端点覆盖盘点（deep2-gates，实测生成）

生成时间：2026-12-14T01:31:25.787627+00:00。口径：路由文件正则提取端点；「已引用」= 端点路径前缀出现在任一 backend/tests/test_*.py 中（字面引用，不等同于契约断言深度）。

- 九域端点总数：162
- 已被测试引用：162
- 未被引用：0

| 域（路由） | 端点数 | 未引用端点 |
|---|---|---|
| products | 21 | — |
| orders | 21 | — |
| inventory_customers | 38 | — |
| marketing | 17 | — |
| p1_alerts_reviews | 15 | — |
| aftersale | 3 | — |
| approvals | 3 | — |
| team | 12 | — |
| review | 12 | — |
| review_deep | 20 | — |

注：deep2-gates 之前未引用端点为 4 个（products/export/history、
exports/{id}/download、sales/records、hotspots/deep/explained），
已由 test_contract_domains2.py 补齐契约断言；本表为补齐后实测。
契约层缺口（空状态口径/错误形状/401/403 门控）由同一文件系统化钉住。
