# domain-inventory-customers

## Why
CommercePilot 按正统电商业务域重组后，库存履约与客户中心仍是骨架缺口：商家没有可维护的 SKU 库存台账、低库存预警、发货扣减与变动审计，也无法按客户聚合订单与客服咨询。订单域由并行子代理建设，本域必须在订单表未就绪时也能独立可用并诚实明示。

## What Changes
- 新增库存台账：SKU 实体（编码、商品名、规格、库存数量、预警阈值、仓库/存放地、更新时间），手工建 SKU、改库存/阈值并写变动日志、CSV 导入（列名映射 + 内容哈希去重）、变动日志查询。
- 新增低库存提醒接口 GET /api/inventory/alerts，供今日待办聚合与库存页提醒区消费。
- 新增手动触发的订单发货扣减 POST /api/inventory/deduct-by-order：按 SKU 编码或商品名包含匹配，默认不自动扣减，无匹配明示未扣减清单，扣减写日志且按发货记录幂等。
- 新增发货记录视图 GET /api/inventory/shipments：防御式读取订单域发货记录表，表不存在时返回空并明示「订单模块未就绪」。
- 新增客户档案聚合 GET /api/customers 与 GET /api/customers/{key}：只读聚合订单（买家昵称）与客服工单（工单联系人），无订单表时仅工单聚合，两源皆空时真实空状态，不造假数据。
- 新增前端库存页与客户页组件；错误统一经 friendlyError 展示友好中文文案。

## Impact
- 后端：backend/app/services/inventory.py、customers.py、inventory_router.py（main.py 注册由协调者合并）。
- 前端：frontend/src/components/InventoryCenter.tsx、CustomersCenter.tsx（App.tsx/api.ts 由协调者合并）。
- 测试与证据：backend/tests/test_inventory_customers.py、backend/evidence/domain-inventory-customers/。
- 数据：新增 inventory_skus、inventory_logs、inventory_import_hashes、inventory_deductions 表（自建 schema，幂等）；订单/发货表只读防御式探测，不写订单域数据。
