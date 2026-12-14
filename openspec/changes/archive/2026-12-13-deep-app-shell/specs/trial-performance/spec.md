# trial-performance Specification

## ADDED Requirements

### Requirement: HTML-embedded bootstrap for signed-in users
The backend SHALL serve GET /app-shell returning index.html with the overview
bootstrap payload embedded as window.__CP_BOOTSTRAP__ when the request carries a
valid session cookie, and plain index.html otherwise. Embedded JSON MUST be
escaped so payload content cannot break out of the script element.

#### Scenario: Signed-in request gets embedded data
- **WHEN** a request with a valid session cookie hits /app-shell
- **THEN** the HTML contains window.__CP_BOOTSTRAP__ with summary/tickets/runs/hotspots

#### Scenario: Anonymous request gets plain shell
- **WHEN** a request without a session cookie hits /app-shell
- **THEN** the HTML contains no embedded bootstrap payload

#### Scenario: Frontend consumes embedded data without a bootstrap request
- **WHEN** the frontend starts with window.__CP_BOOTSTRAP__ present
- **THEN** the first overview bootstrap call resolves from cache with no network request
