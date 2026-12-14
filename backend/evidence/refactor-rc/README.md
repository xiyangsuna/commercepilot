# refactor-rc 证据

- `resident-sample.json`：独立临时 DB（init_db + 示例工单 + 一条
  running 团队运行）生成的真实响应样本，含：
  - resident_products：Selector 驻场、sub_actions（Scout/
    PriceWatch）、running（Selector 调用价格带采集工具、已耗时）、
    visible=true、outputs/pending.action 字段
  - resident_customers：Support 驻场、待批准工单 pending.action
    =ticket_approve
  - resident_orders：Order Agent 驻场（映射校正）
  - resident_alias_selection：别名 selection→products
  - overview_running / overview_summary：running_count 等

测试：backend/tests/test_refactor_rc.py（8 项，独立临时 DB）。
前端：npx tsc --noEmit 通过。
