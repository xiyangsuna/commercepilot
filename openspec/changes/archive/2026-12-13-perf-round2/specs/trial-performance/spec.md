# trial-performance Specification

## ADDED Requirements

### Requirement: Aggregated overview bootstrap
The backend SHALL provide GET /api/overview/bootstrap returning summary, tickets,
runs and hotspots in one response, and GET /api/overview/status returning automation
proposals plus connector and source status (null for operator role).

#### Scenario: Bootstrap returns all core sections
- **WHEN** an authenticated user requests /api/overview/bootstrap
- **THEN** the response contains summary, tickets, runs and hotspots sections

#### Scenario: Status hides admin sections from operator
- **WHEN** an operator requests /api/overview/status
- **THEN** connectors and sources are null while proposals are present

### Requirement: Frontend GET caching
The frontend API layer SHALL cache GET responses for 30 seconds and revalidate in
the background, so route switches render from cache without a network round trip.

#### Scenario: Route switch uses cache
- **WHEN** a user revisits a page within 30 seconds
- **THEN** data renders from cache immediately and refreshes silently
