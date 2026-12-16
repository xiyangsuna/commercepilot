# self-update Specification

## Purpose

自我更新流水线协议：系统自动侦察 GitHub 成熟项目作为能力候选，
在沙箱中测试后产出集成提案（解决什么问题、如何集成、风险），人
工批准后才集成并跑回归；借用决策落 borrow-list。未批准的候选不
得进入产品代码路径。

## ADDED Requirements

### Requirement: 侦察与沙箱测试
流水线 SHALL 定期侦察 GitHub 候选（许可证、活跃度、契合度评分），
对入围候选在沙箱中安装/运行测试并记录证据（scout-report）。

#### Scenario: 侦察轮产出候选清单
- **WHEN** 侦察轮运行完成
- **THEN** 产出带评分与风险的候选清单，数据来自 GitHub 真实响应

### Requirement: 提案与人工批准门
集成提案 SHALL 明确写清解决的问题、集成方式、许可证与风险；提案
SHALL 经人工批准后才可集成，集成后 SHALL 跑回归测试并把借用决
策写入 borrow-list。

#### Scenario: 未批准不集成
- **WHEN** 提案处于待批准状态
- **THEN** 产品代码不引入该候选，管理端可见提案详情与批准入口
