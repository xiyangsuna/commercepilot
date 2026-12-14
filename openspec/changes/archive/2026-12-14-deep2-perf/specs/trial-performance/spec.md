## ADDED Requirements

### Requirement: Nine-domain endpoint latency budget
The backend SHALL keep hot (repeat) GET responses for the nine-domain page data endpoints under 50ms median on a warm local instance, measured on an isolated port with a temporary database, so repeat page opens are millisecond-level and first-open latency is bounded only by transport.

#### Scenario: Hot repeat request is fast
- **WHEN** the same nine-domain GET endpoint is requested repeatedly on a warm instance
- **THEN** the median latency is under 50ms

#### Scenario: Slow endpoint root-caused and optimized
- **WHEN** an endpoint median exceeds 200ms in baseline measurement
- **THEN** its root cause is identified, an optimization is applied within the service layer, and before/after medians are recorded

### Requirement: Concurrency re-run
Core endpoints SHALL sustain concurrency 5 and 10 load runs with success rate and p95 reported, compared against the previous round (concurrency 5 at 100% success).

#### Scenario: Concurrency 5 and 10 reported
- **WHEN** the load re-run executes at concurrency 5 and 10
- **THEN** success rate and p95 are recorded for each tier
