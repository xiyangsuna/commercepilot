# inventory-fulfillment Specification

## ADDED Requirements

### Requirement: SKU inventory ledger
The system SHALL maintain SKU ledger entries with sku code, product name, spec, quantity, alert threshold, optional warehouse/location and updated_at, supporting manual creation and quantity/threshold updates that write change logs.

#### Scenario: Manual SKU creation and update with log
- **WHEN** a merchant creates a SKU and then updates its quantity
- **THEN** the ledger shows the new quantity with a low-stock flag when quantity is at or below threshold, and the change log records before/after quantities

### Requirement: CSV inventory import with mapping and dedupe
The system SHALL import inventory CSV with column-alias mapping for SKU/product/quantity/threshold and content-hash dedupe so re-importing the same file does not duplicate rows, and SHALL report imported, deduped and failed rows.

#### Scenario: Re-import is idempotent
- **WHEN** the same inventory CSV is imported twice
- **THEN** the second import reports all rows deduped and the ledger row count is unchanged

### Requirement: Low-stock alerts
The system SHALL expose GET /api/inventory/alerts returning SKUs at or below their alert threshold for the today-todo aggregation and the inventory page alert area.

#### Scenario: Alert lists low stock only
- **WHEN** SKUs exist above and below threshold
- **THEN** alerts contain only the below-threshold SKUs with shortage amounts

### Requirement: Manual shipment deduction
The system SHALL deduct inventory only when POST /api/inventory/deduct-by-order is manually triggered, matching shipment lines by SKU code or product-name containment, recording deductions idempotently per shipment record and listing unmatched lines explicitly.

#### Scenario: Unmatched line is reported, not silently dropped
- **WHEN** a shipment line matches no SKU
- **THEN** the response lists it under unmatched with a reason and no quantity changes for it

### Requirement: Defensive shipment view
The system SHALL read shipment records from the orders domain defensively: when the shipment table does not exist, GET /api/inventory/shipments returns an empty list with an explicit orders-module-not-ready notice instead of failing.

#### Scenario: Orders module not ready
- **WHEN** no shipment table exists in the database
- **THEN** the shipments response has ready=false, an empty items list and a Chinese notice naming the missing orders module

### Requirement: Replenishment forecast from order sales
The system SHALL expose GET /api/inventory/forecast computing per-SKU turnover days and suggested reorder quantity from the last 30 days of order sales (daily average, safety stock = daily average × lead time), and SHALL state missing order data explicitly instead of fabricating numbers when orders are unavailable.

#### Scenario: Forecast without order data
- **WHEN** the orders table is missing or has no orders in the window
- **THEN** the forecast response has ready=false, lists what data is missing, and contains no invented sales figures

#### Scenario: Forecast with order sales
- **WHEN** orders with SKU-matched sales exist in the window
- **THEN** each SKU reports sales quantity, daily average, turnover days, safety stock and a suggested reorder quantity with the computation basis

### Requirement: Suppliers and purchase orders
The system SHALL manage supplier profiles (name, contact, main categories, payment terms) and purchase orders (supplier, SKU, quantity, unit price, status draft/ordered/received), where receiving a purchase order stocks the quantity into inventory with a change log entry, idempotently.

#### Scenario: Receiving stocks inventory once
- **WHEN** a purchase order transitions to received
- **THEN** the SKU quantity increases by the purchase quantity with a purchase_receive log, and receiving again is rejected

### Requirement: Channel scope for inventory
The system SHALL support an optional channel on SKUs (empty means universal) and channel filtering on the inventory list, where a channel filter includes universal SKUs.

#### Scenario: Channel filter includes universal SKUs
- **WHEN** SKUs exist for channel taobao and universal
- **THEN** filtering by taobao returns both, and filtering by douyin returns only universal ones
