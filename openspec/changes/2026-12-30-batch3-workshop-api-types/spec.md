# Spec：批 3 接口层与类型层收编（3a）+ 工坊模板（3b）

## 结构验收场景（3a）

### 场景 1：门面唯一入口
- 前端 src 根下不再存在 api-r*.ts；frontend/src/api/ 下按领域命名模块文件
  承载原分片与内嵌 *Api.ts 的全部导出符号。
- frontend/src/api.ts 为唯一公开入口，再导出 api/ 领域模块全部符号；
  原从 api.ts 导入的符号集合不增不减（新增的 fetch 归零门面函数除外，见场景 3）。

### 场景 2：内嵌 Api 模块归零
- components/ 下不再存在 *Api.ts 文件（agentAdminApi / memoryApi / threadApi /
  gapApi / govApi / modelProvidersApi 六个删除）；同类的
  components/taskcenter/api.ts 一并收编删除。
- 上述模块的原调用方改为从 api.ts 门面（或与原相对层级等价的门面路径）导入，
  符号名不变。

### 场景 3：组件直连 fetch 归零（口径为本提案定版）
- 归零范围：frontend/src/components/ 与 frontend/src/shells/ 下全部 .ts/.tsx。
- 判定：上述范围内不出现裸 `fetch(`。
- **排除项（仅此三类，不扩大）**：
  1. frontend/src/api.ts 与 frontend/src/api/ 领域模块——请求实现层本身；
  2. frontend/src/live/ 实时层——批 4 收编范围，本批不动；
  3. frontend/src/auth.ts——会话层（登录/注册/会话校验/注销），其 fetch 属
     会话协议而非业务接口，保留。
- 迁移方式：组件内本地 fetch helper 与内联 fetch 调用逐个迁为 api/ 领域模块
  中的门面函数（缺函数则在对应领域模块新增并经门面导出），请求路径、方法、
  请求头、错误映射口径与迁移前逐字一致，不借搬移改行为。

### 场景 4：types 桶文件兼容
- frontend/src/types.ts 改为桶文件，仅再导出 frontend/src/types/ 下领域模块
  的全部符号；原 152 个导出符号（含 normalize* 运行时函数）一个不少，
  64 个 import 方零改动。

### 场景 5：构建与门禁
- `cd frontend && npm run build` 通过、tsc 零错误。
- 前端专项测试：test:login-errors 3/3、test:artifact-presenter 4/4。
- oxlint：0 errors，warnings 不超过基线 227。

## 行为等价场景（3a）

- 任一页面在迁移前后发出的请求（路径/方法/头/凭据模式）与错误呈现口径不变；
  本批不做运行时点测（8790 实例由另一条验收线使用，不重启），运行时验证
  随 3b 统一执行并在本提案 tasks.md 留痕。

## 工坊模板场景（3b，另行派发时细化）

- 工坊五页（客服草稿/选品/Listing/热点/复盘）共用同一页面骨架（输入→生成→
  交草稿契约一致），五页并排截图核对骨架一致；每迁一页同页完成对应巨型
  文件拆分，逐页行为等价验收。
