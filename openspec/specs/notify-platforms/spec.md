# notify-platforms Specification

## Purpose

The connector plane that connects CommercePilot's internal events (hotspot daily, alerts, analysis reports, approval requests, task completions) to 13 external collaboration/notification platforms — DingTalk, Feishu, WeCom group bot, WeCom app messages, WeChat official-account template messages, QQ bots, Slack, Discord, Telegram, Microsoft Teams, WhatsApp Business, Email (SMTP), and a generic signed webhook — through one uniform adapter interface (connect_test / send_message / create_task / sync_status / handle_callback), a shared encrypted configuration center with push rules, and a retry queue with run records. Approval actions use native callback buttons where the platform supports them and degrade to signed in-app approval links elsewhere. Mature official SDKs and GitHub projects are integrated where they exist (slack_sdk, wechatpy, pywa, discord-webhook, cryptography); thin adapters cover only what no mature project covers, with per-platform borrow decisions recorded in docs/connectors/.

## Requirements

### Requirement: Multi-platform notification coverage
The system SHALL provide notification adapters for DingTalk, Feishu, WeCom (group bot and app message), WeChat official account template messages, QQ guild bots, Slack, Discord, Telegram, Microsoft Teams, WhatsApp Business, Email (SMTP), and a generic webhook, each implementing text and rich/card sending, hotspot-daily and alert pushing, and a one-click connection test, with per-platform borrow decisions (official SDK/MCP or GitHub project, license, activity, fit) recorded in docs/connectors/.

#### Scenario: Unconfigured platform stays honest
- **WHEN** a platform has no webhook/credentials configured
- **THEN** its status is needs_config with the missing fields named, and sends return an explicit not-configured result instead of pretending delivery

#### Scenario: Mock full-chain send
- **WHEN** a platform is configured against a mock receiver
- **THEN** the adapter builds the platform-native payload (with signature where the platform requires it), the mock accepts it, and the send result reports connected with target=mock

### Requirement: Approval actions per platform capability
The system SHALL send approval cards whose decision path matches platform capability: native callback buttons where the platform supports interaction callbacks (with signature verification), otherwise signed-URL links that land on the in-site approval endpoint, explicitly labeled as link-based approval.

#### Scenario: Callback approval decides
- **WHEN** a verified platform callback carries an approval decision
- **THEN** the approval is decided through the existing approval service and repeat decisions return conflict

#### Scenario: Forged callback rejected
- **WHEN** a callback fails signature verification
- **THEN** it is rejected with an unauthorized error and no approval state changes

### Requirement: Admin configuration with masked secrets
The system SHALL let admins configure each platform server-side (webhook/credentials, enable toggle), store secrets encrypted at rest, and only ever return masked values; secrets SHALL NOT appear in logs, responses, or run records.

#### Scenario: Config round-trip masks secret
- **WHEN** an admin saves a webhook URL and secret, then lists platform configuration
- **THEN** the response shows masked values (tail only) and the stored configuration is usable for sending

### Requirement: Push rules and retry queue
The system SHALL route events (hotspot daily, alert, analysis report, approval request, test) to platforms per admin-configured push rules, record every delivery attempt in run records with a Chinese failure reason, and retry failed deliveries with backoff up to a bounded number of attempts before marking them dead.

#### Scenario: Failed push retries then succeeds
- **WHEN** a delivery fails with a retryable error and the retry runner executes after the backoff
- **THEN** the delivery is re-attempted and its run record shows the attempt count and final status

#### Scenario: Rule restricts targets
- **WHEN** a push rule for hotspot_daily lists only one platform
- **THEN** dispatching a hotspot daily attempts delivery only to that platform and records skipped targets honestly
