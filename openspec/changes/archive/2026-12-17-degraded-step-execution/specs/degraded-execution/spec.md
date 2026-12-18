# degraded-execution Specification

## Purpose

证据缺项时计划步降级执行而非整步跳过；终态前穷尽自动手段并逐
项留痕；预算为结论步预留。数据面供给（新源/抽取代理）保证穷尽
手段真实可执行。

## ADDED Requirements

### Requirement: 步骤降级执行

计划步因证据缺项不能全量执行时 SHALL 记步状态 degraded 并产出
降级产物（区间测算/草稿/方向性判断），不得以 step.skipped 整步
消失；skipped SHALL 仅保留给约束禁止步。降级产物 SHALL 明示所
依据的假设与缺口。

#### Scenario: 利润步降级产出区间

- **WHEN** 选品任务缺售价带但有成本与需求信号
- **THEN** profit 步以 degraded 状态产出利润区间产物（数字标假
  设·待确认），decision 步基于区间给出方向性判断，不整步跳过

#### Scenario: 约束禁止步才 skipped

- **WHEN** 计划步被约束禁止执行
- **THEN** 步状态为 skipped 并记录约束原因；其余缺项步均为
  degraded 而非 skipped

### Requirement: 假设区间利润测算

缺售价带时系统 SHALL 以已取到的需求/竞争信号与成本假设做利润
区间测算：售价取同类目可得价格带，或以用户成本反推盈亏平衡价；
全部假设数字 SHALL 标「假设·待确认」，相关主张置信度封顶中，
区间产物 SHALL 逐项列出假设来源（记忆/配置/默认/反推）。

#### Scenario: 缺售价反推盈亏平衡

- **WHEN** 品类无带价样本但用户给了成本 45 元
- **THEN** 测算产出盈亏平衡价与利润区间，假设逐项标注，结论为
  方向性判断而非精确利润断言

### Requirement: 预算预留给结论步

修复轮与路线尝试 SHALL 设子预算上限（合计 ≤总预算 60%）；预算
将尽时系统 SHALL 停止新补查并优先产出降级结论，结论步 SHALL
NOT 因预算耗尽被截断为未执行。

#### Scenario: 预算将尽保结论

- **WHEN** 修复+路线已消耗总预算 60%
- **THEN** 系统停止新补查，进入结论步产出降级结论与回执，不出现
  结论步未执行的收尾

### Requirement: 穷尽自动手段逐项留痕

终态前系统 SHALL 按序尝试并留痕 9 项自动手段：扩词补查、换数据
源、公开网页抽取、缓存刷新重试、成本自动填充、假设区间测算、
子任务分解探路、模型角色重试、预算预留；每项失败原因 SHALL 写
入缺口清单（已尝试路线），全部失败才进降级结论。抽取路线 SHALL
真实执行并产出带价条目才记 evidence_added；抽取失败记
extraction_failed 缺因，不得虚报收益。

#### Scenario: 抽取失败如实记因

- **WHEN** Crawl4AI 抽取目标站返回验证码墙
- **THEN** 路线 outcome 记 extraction_failed 并写入缺口清单，
  不记 evidence_added，结论走其余手段或降级

#### Scenario: 手段穷尽后降级

- **WHEN** 9 项手段全部尝试仍缺必需证据
- **THEN** 任务以 partial 收尾，缺口清单逐项列明每项手段的尝试
  结果

### Requirement: GDELT 新源真实接入

GDELT 全球新闻源 SHALL 以免费公开 API 接入（5s 节流+缓存防
429），真实请求验证通过后注册为 connected；证据落库 SHALL 带
source/data_time/content_hash，truth_tier 与既有源口径一致；请
求失败 SHALL 诚实降级（缓存/空状态），不得伪造条目。

#### Scenario: GDELT 真实查询

- **WHEN** 热点/舆情任务触发 GDELT 查询
- **THEN** 返回真实新闻条目并落库带三字段，节流间隔 ≥5s

### Requirement: Crawl4AI 链式代理服务化

Crawl4AI 链式代理 SHALL 以 systemd 服务常驻（unit 副本存
hidden_files），试用守望自愈清单 SHALL 纳入该服务：VM 替换或
服务 inactive 时守望自动恢复并验证可达，抽取路线不因代理死亡
静默失效。

#### Scenario: 代理服务自愈

- **WHEN** VM 替换后链式代理服务不存在
- **THEN** 守望复制 unit 并 enable --now，抽取探活恢复 connected
