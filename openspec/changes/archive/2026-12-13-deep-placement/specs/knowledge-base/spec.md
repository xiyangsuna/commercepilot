# knowledge-base Specification

## MODIFIED Requirements

### Requirement: 手动导入抽取
系统 SHALL 支持粘贴文章 URL 或文本导入，规则式抽取标题与要点并
打标 scene/market，origin=imported；抽取失败 SHALL 返回明确错误。
导入入口 SHALL 位于管理后台「知识库管理」页（知识治理动作，
导入接口 admin-only）；运营端知识库页 SHALL 只保留检索与详情
查看，MUST NOT 提供导入表单，并 SHALL 明示导入位置。

#### Scenario: 粘贴文本导入
- **WHEN** 管理员在管理后台知识库管理粘贴一篇选品经验文本并指定场景
- **THEN** 生成 playbook 条目且可在知识库检索到

#### Scenario: 运营端只读检索
- **WHEN** operator 打开运营端知识库页
- **THEN** 可按关键词/场景/市场检索并查看条目详情，页面无导入入口并明示导入在管理后台

## ADDED Requirements

### Requirement: 知识治理在管理后台
管理后台 SHALL 提供「知识库管理」页，集中承载知识治理动作：
playbook 列表检索、经验导入、复盘结论沉淀审批（草稿列表 +
批准/驳回）与已沉淀记录查询。结论批准后写入 playbook 的规则
与 deep-review 沉淀要求一致；运营端经营复盘 SHALL 只展示结论
草稿预览并提示沉淀审批在管理后台，MUST NOT 提供批准按钮
（批准接口 admin-only）。

#### Scenario: 管理员批准沉淀
- **WHEN** 管理员在知识库管理对一条结论草稿点击批准并沉淀
- **THEN** 结论写入 playbook，沉淀记录含 playbook id 且可在已沉淀记录中查到

#### Scenario: 运营端复盘只预览草稿
- **WHEN** operator 在经营复盘看到结论草稿
- **THEN** 页面只读展示草稿内容并提示沉淀审批在管理后台，无批准按钮
