# readiness-gate Specification

## ADDED Requirements

### Requirement: 就绪探针分项判定

系统 SHALL 提供 `GET /api/health/ready` 就绪探针，逐项检查数据库连通、
数据迁移与默认播种完成、后台调度运行、任务队列可用、关键配置齐备，
每项返回中文状态名与 ok 布尔；全部通过时 ready=true 且 HTTP 200，
任一项失败时 ready=false 且 HTTP 503。数据库与迁移探针 MUST 以只读
方式检查真实 schema 状态（必需表、增量迁移列、种子数据标记），不得
因探针自身的自动建表副作用掩盖迁移未完成状态。响应体 MUST NOT 包含
异常原文、文件路径或密钥值；失败分项 SHALL 记入后端日志供管理侧
排查。

#### Scenario: 全部就绪

- **WHEN** 数据库可连、迁移与播种完成、调度心跳新鲜、队列可用、
  关键配置齐备时请求 /api/health/ready
- **THEN** 返回 HTTP 200、ready=true，五分项 ok 均为 true

#### Scenario: 迁移未完成

- **WHEN** 数据库文件存在但必需表/列缺失或种子数据未播种时请求
  /api/health/ready
- **THEN** 返回 HTTP 503、ready=false，迁移分项 ok=false 并明示
  缺失项，数据库连通分项如实反映连接状态

#### Scenario: 数据库不可用

- **WHEN** 数据库文件不可达或不可读时请求 /api/health/ready
- **THEN** 返回 HTTP 503、ready=false，数据库分项 ok=false，响应体
  不含异常原文与路径

### Requirement: 未就绪只见占位页

前端静态服务 SHALL 在后端未就绪时对所有页面请求只返回「系统启动中」
占位页，不得 serve 应用页面；占位页 SHALL 为友好中文文案、自动探活
就绪探针、就绪后自动进入应用，且 MUST NOT 出现异常原文、状态码或
技术细节。API 请求在后端未就绪时 SHALL 返回友好中文提示，不得透传
代理层原始错误页。

#### Scenario: 后端未启动

- **WHEN** 后端进程未运行时访问站点首页与管理页
- **THEN** 只返回占位页，页面含「系统启动中」友好文案且自动重试，
  不含应用页面内容与技术细节

#### Scenario: 后端就绪后自动切换

- **WHEN** 后端启动完成且就绪探针全部通过后访问站点
- **THEN** 返回正常应用页面，占位页探活成功后自动跳回应用

#### Scenario: 后端运行中崩溃

- **WHEN** 后端在就绪后崩溃或被停止
- **THEN** 站点在探活周期内回到占位页，不继续 serve 旧应用页面

### Requirement: 统一启动无半启动状态

系统 SHALL 提供单一启动入口一次起全栈（后端、探活、前端静态服务）：
后端未通过就绪探针前 MUST NOT 启动前端服务；任一关键组件启动失败时
整体不就绪、启动入口以非零状态退出并在日志中给出失败分项。systemd
形态下 frontend 单元 SHALL 依赖 backend 且在启动前等待就绪探针通过，
tunnel 单元 SHALL 依赖 frontend。

#### Scenario: 一键启动成功

- **WHEN** 执行统一启动入口且后端就绪探针通过
- **THEN** 前端服务随后启动，站点返回正常应用页面

#### Scenario: 后端启动失败

- **WHEN** 后端因数据库不可用等原因未能就绪时执行统一启动入口
- **THEN** 启动入口失败退出、前端服务未启动，日志可见失败分项，
  不存在「只起了前端」的半启动状态
