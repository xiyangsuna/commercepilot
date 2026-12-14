# customer-center Specification

## ADDED Requirements

### Requirement: Read-only customer aggregation
The system SHALL aggregate customers read-only from orders (buyer nickname) and support tickets (ticket contact), exposing purchase count, purchase amount, last order time, consultation count, last consultation time and linked ticket count, without fabricating data.

#### Scenario: Ticket-only aggregation without orders table
- **WHEN** the orders table does not exist but tickets exist
- **THEN** customers are aggregated from tickets only and the response marks the orders source as not ready

### Requirement: Customer detail
The system SHALL expose GET /api/customers/{key} returning the customer's order list and ticket list, returning 404 for an unknown key.

#### Scenario: Unknown customer
- **WHEN** a detail request uses a key with no orders and no tickets
- **THEN** the system returns 404 with a Chinese message

### Requirement: Honest empty state
The system SHALL return a real empty state when both orders and tickets are absent, with source-readiness flags instead of placeholder customers.

#### Scenario: Both sources empty
- **WHEN** there are no orders and no tickets
- **THEN** the customers response has an empty items list and total 0

### Requirement: Customer risk flags with basis
The system SHALL annotate aggregated customers with rule-based risk flags (high consultation without purchase, repeated refunds, complaint tickets), each flag showing its evidence basis such as counts and ticket or order references.

#### Scenario: Repeated refunds flagged with basis
- **WHEN** a customer has two or more refund-related tickets or refunded orders
- **THEN** the customer carries a repeated-refund flag whose basis states the ticket and order counts
