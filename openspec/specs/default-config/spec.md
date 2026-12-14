# default-config Specification

## Purpose

默认配置包：商家成本、关注词、客服政策、自动化开关与知识库 playbook 在启动时幂等播种默认值，默认项明示「默认·待确认」且用户修改后不再被覆盖，使用默认成本的结论降置信度并明示。

## Requirements

### Requirement: Idempotent default seeding
On startup the system SHALL seed default merchant costs, watchlist terms,
support policies, automation switches and knowledge playbooks only when the
corresponding store is empty, and SHALL NOT overwrite user-modified entries.

#### Scenario: Fresh start seeds defaults
- **WHEN** the backend starts with empty config tables
- **THEN** default merchant costs, watchlist terms and policies are queryable via API

#### Scenario: User edits survive restart
- **WHEN** a user edits a default entry and the backend restarts
- **THEN** the edited value remains and its source is user

### Requirement: Honest labeling of default-cost conclusions
Selection conclusions computed with default merchant costs SHALL be labeled
「使用默认成本参数（待确认）」and SHALL carry reduced confidence versus
user-confirmed costs.

#### Scenario: Default cost conclusion is labeled
- **WHEN** selection analysis resolves costs from a default config
- **THEN** the candidate carries cost_basis merchant_default, the label text,
  and lower confidence than the same candidate with user costs
