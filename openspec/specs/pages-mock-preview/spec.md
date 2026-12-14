# pages-mock-preview Specification

## Purpose

GitHub Pages 静态展示版的后端连接模式（2026-12-14 enterprise-pg-demock
取代原 contract-mock 本地模拟数据层）：展示版不注入任何模拟数据，
API 基址运行时可配，未连接时呈现真实空状态与连接指引，连接真实后端后
走真实注册/登录与真实数据。

## Requirements

### Requirement: Static preview connects to a real backend
The frontend SHALL NOT inject mock data in production builds. The API base
SHALL be runtime-configurable (window.__CP_API_BASE__, localStorage
cp_api_base, or build-time VITE_API_BASE), and all data requests SHALL go
to the configured real backend.

#### Scenario: Pages visit without backend
- **WHEN** a visitor opens the GitHub Pages build with no backend configured
- **THEN** pages render honest empty states with connection guidance, and no demonstration data or demo accounts are offered

#### Scenario: Backend connected
- **WHEN** the visitor saves a reachable backend address in connection settings
- **THEN** login and registration use the real backend, and pages render real data with no mock indicators

### Requirement: No simulated write operations
Write operations SHALL only execute against the real backend; when
disconnected the UI SHALL state that login, registration and writes are
unavailable until a backend is connected.

#### Scenario: Disconnected write attempt
- **WHEN** the backend is unreachable
- **THEN** the UI shows the connection banner and guidance instead of simulating persistence
