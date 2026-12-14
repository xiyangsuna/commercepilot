## ADDED Requirements

### Requirement: Provider preset registry
The system SHALL provide a preset registry covering mainstream model platforms (international, domestic, gateway, local self-hosted, custom OpenAI-compatible endpoint, and the owner-only Muse bridge), each preset declaring base URL, auth env name, LiteLLM model prefix, and a model catalog with capability flags (tool calling, streaming, structured output) verified against official documentation.

#### Scenario: Presets listed without secrets
- **WHEN** an admin requests the preset list
- **THEN** every preset is returned with its models and capability flags, and no API key material is present in the response (only a masked tail such as ••••1234 when configured)

#### Scenario: Custom endpoint is first-class
- **WHEN** an admin configures the custom preset with an arbitrary base URL, key, and model name
- **THEN** the configuration is stored server-side and usable for connection testing and scene routing like any other preset

### Requirement: Connection test with Chinese error classification
The system SHALL run a minimal live probe (models list or minimal chat) for a chosen provider/model and classify failures into Chinese categories (密钥无效/网络不通/模型不存在/限流/额度不足/服务端错误) each with a recovery action, without ever logging the API key.

#### Scenario: Probe succeeds
- **WHEN** the probe request returns success
- **THEN** the result reports ok with latency and the checked model

#### Scenario: Probe fails with invalid key
- **WHEN** the provider returns an authentication error
- **THEN** the result category is 密钥无效 with a Chinese recovery action, and the key does not appear in logs or the response

### Requirement: Scene routing
The system SHALL allow different models per scene (深度分析/客服/物料/热点/默认), persist the routing server-side, and have LLMClient resolve the model by scene, falling back to the existing env-based configuration and then to rule mode with honest labeling when nothing is configured.

#### Scenario: Scene route resolves
- **WHEN** a scene route points at a configured provider/model and a call is made for that scene
- **THEN** the call uses that provider/model

#### Scenario: No key configured
- **WHEN** no provider key and no bridge are configured
- **THEN** the effective mode is reported as rule mode and the model configuration page states this explicitly

### Requirement: Cost aggregation by provider
The system SHALL aggregate the llm_usage cost ledger by provider (in addition to existing per-agent/per-model views) for display on the model configuration page.

#### Scenario: Costs grouped by provider
- **WHEN** usage entries exist from multiple providers
- **THEN** the costs endpoint returns per-provider token and cost totals that sum to the overall total
