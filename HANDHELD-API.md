# CareForm WMS handheld picking API

This guide documents the compact handheld workflow implemented by this demo. Base URL is the backend origin, usually `http://localhost:8000`; prepend `/api/v1` to each path below. Quantities use the challan's `QTY IN STR./PCS.` stock unit. The attached challan confirms this is the count of sale units: for ABOVYIR-200 TAB, `Value ₹17,000 ÷ Rate ₹17 = 1,000 PCS`, while its `Pack` field says `10X10(BL)`. Thus each PCS is one complete labeled pack, not 10 strips or 100 tablets. GST is added after the line value and does not change the quantity.

## 1. Sign in

`POST /api/v1/auth/login` (`Content-Type: application/json`)

```json
{"username":"picker","password":"<WMS_DEMO_PASSWORD>"}
```

Save `access_token` and send `Authorization: Bearer <access_token>` on every protected request. The response also includes `refresh_token`, `token_type`, `expires_in`, and a `user` object containing the role, permissions, and navigation modules. Module visibility is derived from granted permissions; the API independently checks permission on every request. Refresh with `POST /api/v1/auth/refresh` and body `{"refresh_token":"..."}`. Demo picker and accountant users are seeded only when `WMS_DEMO_MODE=1` and `WMS_DEMO_PASSWORD` is configured; credentials can be viewed on the demo sign-in screen / `GET /api/v1/auth/demo-accounts`. Never enable demo mode or reuse demo credentials in production.

## 2. Find an order

`GET /api/v1/handheld/orders/search?page=1&page_size=25&search=...&status=OPEN`

The same handler is also available at `GET /api/v1/handheld/orders` for clients that prefer a list endpoint. `search` matches challan/order number, customer, product name/code, and required batch. `page_size` is 1–50. `status` accepts `OPEN` (default), `RESERVED`, `PICKING`, or `DRAFT`. `OPEN` includes active reserved/in-progress orders plus draft orders that have a recorded stock-reservation attempt but no allocation. Cancelled and dispatched orders are excluded.

Search matches challan/order number, customer, product name/code, and required batch. `page_size` is 1–50. Use `status=OPEN` for the normal picker queue. `status=RESERVED` and `status=PICKING` narrow to active allocated orders; `status=DRAFT` shows only drafts with a recorded stock-reservation attempt and no allocation. Orders cancelled or already dispatched are excluded.

```json
{
  "items": [{
    "id": 41, "order_id": 41, "order_number": "SO-...",
    "document_number": "DEMO-CH-001", "customer_name": "Aarogya Demo Pharmacy",
    "status": "RESERVED", "version": 3, "line_count": 1,
    "required_quantity": 10, "allocated_quantity": 6,
    "picked_quantity": 0, "remaining_quantity": 6,
    "lines": [{
      "id": 91, "product": "DEMO EYE DROP 10X10", "pack": "10X10",
      "batch_constraint": "DEMO-HH-LOT-06", "quantity": 10,
      "allocated_quantity": 6, "shortage_quantity": 4, "picked_quantity": 0,
      "allocations": [{
        "reservation_id": 112, "batch": "DEMO-HH-LOT-06",
        "expiry_date": "2028-...", "location": {"name": "..."},
        "carton_id": 8, "carton_epc": "...", "quantity": 6,
        "picked_quantity": 0, "remaining_quantity": 6
      }]
    }]
  }], "total": 1, "page": 1, "page_size": 25
}
```

For a current full handheld order use `GET /api/v1/handheld/orders/{order_id}`. The `version` is an optimistic concurrency value; submit the version most recently read. If an order has no reserved allocations, the picker must confirm each unallocated product line as physically checked; the server saves a zero-quantity shortage result for audit and moves the order to `PICKED` for accountant review. This is available only after stock reservation was attempted in Sales & dispatch.

## 3. Count every allocation and submit once

The picker must physically count each allocated carton/stock location and include exactly one line for every active `reservation_id`. Counts can be lower (shortage), including zero; counts above the reserved `quantity` are rejected. A scanned EPC is optional for legacy stock, but when provided it must resolve to the same product, batch, and allocated carton. `carton_epc` is the expected source-carton tag when the system has one.

**Unit boundary:** picking and accounting count whole challan PCS. The demo does not yet open one tagged pack, count inner pouches/strips/tablets, or rewrite the remaining quantity on that pack's QR/EPC. Do not enter an inner-pouch count as a whole-pack count. The challan establishes quantity per complete sale pack; it does not establish a verified conversion for opening a pack, so that separate operation must not be inferred from `10X10` alone.

`POST /api/v1/handheld/orders/{order_id}/submit`

```json
{
  "client_event_id": "device-7:order-41:count-001",
  "expected_order_version": 3,
  "device_id": "warehouse-handheld-07",
  "verified_zero_stock_line_ids": [],
  "lines": [
    {"reservation_id": 112, "actual_quantity": 6, "scanned_epc": "optional-EPC"}
  ]
}
```

`verified_zero_stock_line_ids` must contain every order-line ID with no active allocation; for a normal order with stock allocated on every line it is an empty array. `lines` must contain exactly one final counted quantity per active `reservation_id`. The final count means the total quantity picked from that allocation, not an additional quantity to add. Use a new unique `client_event_id` for a new submission; retry the identical body with the same ID after a network timeout. The server persists the count and append-only audit, releases the unpicked portion of each reservation, then the handheld client dispatches any non-zero picked quantity. Inventory is deducted once at dispatch, not when the count form is edited. With non-zero picks the status becomes `PICKED` then `DISPATCHED`; with all-zero picks it remains `PICKED` and is queued for accountant review without creating an empty dispatch. A 10 requested / 6 available order will show requested 10, supplied 6, shortage 4.

## 4. Read handheld audit

`GET /api/v1/handheld/orders/{order_id}/audit`

```json
{
  "order_id": 41,
  "items": [{
    "id": 501, "action": "HANDHELD_ALLOCATION_CONFIRMED",
    "line_id": 91, "reservation_id": 112, "carton_id": 8,
    "quantity_delta": 6,
    "before": {"allocated": 6, "picked": 0},
    "after": {"picked": 6, "released": 0},
    "actor": "picker", "source": "HANDHELD",
    "device_id": "warehouse-handheld-07",
    "reason": "Physical count submitted from handheld",
    "operation_id": "device-7:order-41:count-001",
    "created_at": "2026-12-10T..."
  }],
  "total": 1
}
```

The endpoint returns the latest 500 order events, including reserve attempts, per-allocation confirmations, verified no-stock lines, corrections, and dispatch-related workflow events. The same general event history can also be read at `GET /api/v1/sales/orders/{order_id}/events`. Both require `sales.read`.

## 5. Confirm dispatch (server side)

`POST /api/v1/sales/orders/{order_id}/dispatch`

```json
{
  "client_operation_id": "device-7:order-41:dispatch-001",
  "expected_order_version": 4,
  "operator_confirmation": true
}
```

The dispatch response includes `dispatch_number`, `status: "DISPATCHED"`, and label `Dispatch to Party`. Dispatch is idempotent by operation ID and will not deduct inventory twice. The handheld UI performs this call after count submission; an API client should do the same only after it receives the saved pick result. If dispatch fails after a successful submit, reload the order and retry dispatch with its latest version and a fresh operation ID.

## 6. Accountant review and billing

Accounting is a separate post-pick workflow. The handheld picker does not call accountant endpoints and its `picker` role cannot issue bills. After the handheld submits, a user with the `accountant` role reads `GET /api/v1/accounting/orders?search=...&page=1&page_size=100`; the accountant page shows orders in `PICKED`/`DISPATCHED` status with requested, supplied, shortage, HSN, MRP, rate, discount, CGST, SGST, and links to the uploaded source challan. `GET /api/v1/sales/orders` provides the general register.

Issue one invoice from the reviewed challan values and actual picked quantity:

`POST /api/v1/sales/orders/{order_id}/invoice`

```json
{
  "client_operation_id": "accounting:order-41:invoice-001",
  "expected_order_version": 5,
  "invoice_number": "CF-DEMO-CH-001"
}
```

The response contains `{ "order": ..., "invoice": {"requested_quantity":10,"fulfilled_quantity":6,"shortage_quantity":4,"subtotal_paise":8400,"tax_total_paise":420,"grand_total_paise":8820,"lines":[...]}}` for the seeded ₹14 rate / 5% GST example. Amounts are integer paise. The operation is idempotent; invoice numbers are unique and an issued bill cannot be issued again. Download it with `GET /api/v1/sales/orders/{order_id}/invoice.pdf` (PDF response). This PDF is a demo tax invoice built from challan fields and confirmed quantities; have accounting validate statutory formatting before real use.

## Errors and safe retry

- `401`: sign in again or refresh the access token.
- `403`: account role lacks the endpoint permission; picker needs sales read/pick/dispatch, accountant needs sales read/invoice/export.
- `404`: order/allocation/EPC not found.
- `409`: stale order version, allocation changed, invalid order state, duplicate conflicting operation, EPC mismatch, or stock changed; reload before retrying.
- `422`: malformed values, missing allocation line, negative/non-integer count, or quantity above allocation.
- `429`: account lockout after repeated invalid login attempts.

The API uses bearer authentication, server-side permission checks, unique operation IDs, order versions, database transactions, and movement/audit records. Do not use client-side counts as the inventory ledger; only the server's successful submit and dispatch responses are authoritative.

