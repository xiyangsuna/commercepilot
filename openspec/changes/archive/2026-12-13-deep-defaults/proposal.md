# deep-defaults

## Why
用户 standing 偏好「默认所有的都帮我配置好」：开箱即用，不应面对空白配置。
同时默认参数必须诚实标注，不能冒充用户真实成本。

## What Changes
- 启动幂等播种（仅当对应表为空时写入，不覆盖用户改动）：
  商家成本三类目默认（source=default）、watchlist 默认关注词、
  客服政策默认条目（已有种子口径）、自动化默认开启、知识库基础 playbook。
- 诚实标注：用默认成本的选品结论明示「使用默认成本参数（待确认）」并降置信度；
  管理后台默认项加「默认·可改」徽章；用户改过转 source=user 且不再被播种覆盖。
- .env.example 补齐全部 env 默认值说明。

## Impact
- backend/app/services/defaults.py（新增）、selection.py（默认成本标记）、
  merchant_config.py（user 来源）、automation.py（默认开启）、main.py（启动播种）、
  前端管理后台徽章、.env.example。
