# Tasks

- [x] 1.1 商家成本配置模块 merchant_config.py：建表、CRUD、按平台+类目+产品键解析、供应商报价 CSV 导入与校验
- [x] 1.2 selection.py 真实候选聚合：真实商品标题聚类、簇价格带与样本统计、无真实结果返回数据不足
- [x] 1.3 信号评分：demand/competition/trend/risk/margin 真实信号计算，缺失维度明示并计入置信度
- [x] 1.4 取消演示回退：无带价样本或无拿货价拒绝 go，insufficient_data 结论与缺失项清单；利润全链路改用商家配置并标注成本口径
- [x] 1.5 测试：聚合、信号评分、拒绝逻辑、成本配置 CRUD 与导入；更新旧演示语义断言；全量测试全绿
- [x] 1.6 真实运行证据：现有真实源跑一个品类，输出聚合候选与结论样本（无 key 源如实标注）
- [x] 2.1 淘宝联盟 TOP 薄客户端：MD5 签名、tbk.dg.material.optional 搜索（券后价/佣金/近30天销量）、tbk.item.info.get 详情，needs_key 状态
- [x] 2.2 京东联盟薄客户端：jd.union.open.goods.query，关键词权限未获批时降级 jingfen 精选并明示，needs_key 状态
- [x] 2.3 多多进宝薄客户端：pdd.ddk.goods.search，价格分转元、销量文本解析，needs_key 状态
- [x] 2.4 1688 官方 API 骨架：needs_license 状态与企业认证说明，批发价走商家成本配置
- [x] 2.5 注册表与回退链：联盟三家为主源、Shopme 降补充源、联盟无结果作信号呈现；摘除 MediaCrawler 适配器注册并文档标注
- [x] 2.6 联盟契约测试：签名向量、响应解析、空结果信号、needs_key/needs_license、京东降级；全量测试全绿
