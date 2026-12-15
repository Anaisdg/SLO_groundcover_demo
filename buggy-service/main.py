"""
Order Service — POST /orders latency fix for the SLO breach demo.

Previously POST /orders performed two sequential "database lookups" per line
item (N+1 pattern) followed by a blocking payment validation, so multi-line
orders blew past the 500ms p99 SLO.

Fix:
- Look up all unique SKUs in ONE batched round trip (no per-item queries).
- Run payment validation concurrently with the batched lookup.
Total latency is now max(batch_lookup, payment) instead of
sum(2 * N lookups) + payment, independent of the number of line items.
"""

import time
import random
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="order-service", version="0.2.0")

# Shared pool so concurrent blocking calls don't spawn threads per request.
_executor = ThreadPoolExecutor(max_workers=16)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class OrderItem(BaseModel):
    sku: str
    quantity: int = 1


class OrderRequest(BaseModel):
    customer_id: str
    items: list[OrderItem]


class OrderResponse(BaseModel):
    order_id: str
    status: str
    total_ms: float
    items_validated: int
    timestamp: str


# ---------------------------------------------------------------------------
# Simulated dependencies
# ---------------------------------------------------------------------------
def _simulate_batch_db_lookup(skus: list[str]) -> dict[str, dict]:
    """Simulates ONE batched DB round-trip (e.g. WHERE sku IN (...)) for all SKUs."""
    time.sleep(random.uniform(0.04, 0.10))
    return {
        sku: {"sku": sku, "price": round(random.uniform(9.99, 99.99), 2), "in_stock": True}
        for sku in skus
    }


def _simulate_payment_validation(customer_id: str) -> bool:
    """Simulates a payment gateway call."""
    time.sleep(random.uniform(0.02, 0.06))
    return True


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/readyz")
def ready():
    return {"status": "ready"}


@app.post("/orders", response_model=OrderResponse)
def create_order(order: OrderRequest):
    """
    Create an order.
    - One batched lookup for all unique SKUs (no N+1)
    - Payment validation runs concurrently with the lookup
    """
    start = time.monotonic()

    unique_skus = list({item.sku for item in order.items})

    lookup_future = _executor.submit(_simulate_batch_db_lookup, unique_skus)
    payment_future = _executor.submit(_simulate_payment_validation, order.customer_id)

    lookup_future.result()
    payment_future.result()

    elapsed_ms = (time.monotonic() - start) * 1000

    return OrderResponse(
        order_id=str(uuid.uuid4()),
        status="created",
        total_ms=round(elapsed_ms, 1),
        items_validated=len(order.items),
        timestamp=datetime.now(timezone.utc).isoformat(),
    )


@app.get("/catalog")
@app.get("/products", include_in_schema=False)
def list_catalog():
    """Read-only SKU list — no DB simulation. `/products` kept as a legacy alias for the same handler."""
    return {
        "skus": [
            {"sku": "WIDGET-001", "name": "Widget", "price": 29.99},
            {"sku": "GADGET-002", "name": "Gadget", "price": 49.99},
            {"sku": "GIZMO-003", "name": "Gizmo", "price": 19.99},
        ]
    }
