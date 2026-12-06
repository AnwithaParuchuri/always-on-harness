from typing import Annotated, Literal

from pydantic import Field

from .tooling import Empty, Tool, ToolError, ToolInput


CATALOG = {
    "tortillas": ("Corn tortillas, 12 pack", 349, 12, "taco shells gluten free"),
    "beans": ("Black beans, 15 oz", 149, 20, "refried beans protein tacos"),
    "tofu": ("Firm tofu, 14 oz", 299, 8, "protein vegan tacos"),
    "salsa-verde": ("Mild salsa verde, 16 oz", 449, 4, "usual salsa taco sauce"),
    "salsa-roja": ("Roasted tomato salsa, 16 oz", 399, 8, "red salsa taco sauce"),
    "avocado": ("Avocado", 179, 10, "guacamole tacos"),
    "lime": ("Lime", 69, 12, "citrus tacos"),
    "cabbage": ("Green cabbage", 249, 5, "slaw vegetables tacos"),
    "cheese": ("Vegetarian cheddar, 8 oz", 459, 5, "dairy cheese tacos"),
    "yogurt": ("Plain Greek yogurt, 16 oz", 479, 0, "dairy sour cream tacos"),
    "rice": ("Brown rice, 16 oz", 329, 8, "grains tacos"),
}

ORDERS = {
    "DD-1001": {"status": "delayed", "eta_minutes": 18, "merchant": "Taco Corner"},
    "DD-1002": {"status": "delivered", "eta_minutes": None, "merchant": "Fresh Market"},
}

POLICIES = {
    "delay": "Show the current ETA if available. If the order is more than 30 minutes past the promised arrival, direct the customer to in-app support for a review.",
    "missing": "If a delivered order is missing, ask the customer to check the delivery photo and location, then report it through Help on the order.",
    "damaged": "Ask the customer to report the item in Help on the order and provide a photo if available.",
}

METRICS = {
    ("M-101", "2026-W46"): {"orders": 120, "cancellations": 3, "median_prep_minutes": 14},
    ("M-101", "2026-W47"): {"orders": 150, "cancellations": 9, "median_prep_minutes": 19},
}


class NoteInput(ToolInput):
    note: str = Field(min_length=1, max_length=2_000)


class CatalogInput(ToolInput):
    query: str = Field(min_length=1, max_length=200)


class CartLine(ToolInput):
    sku: str = Field(min_length=1, max_length=80)
    quantity: int = Field(ge=1, le=100)


class CartInput(ToolInput):
    items: list[CartLine] = Field(max_length=30)
    budget_cents: Annotated[int, Field(ge=0, le=1_000_000)] | None = None


class OrderInput(ToolInput):
    order_id: str = Field(min_length=1, max_length=64)


class PolicyInput(ToolInput):
    topic: Literal["delay", "missing", "damaged"]


class MetricsInput(ToolInput):
    merchant_id: str = Field(min_length=1, max_length=64)
    week: str = Field(pattern=r"^\d{4}-W\d{2}$")


def read_note(state, _request):
    return {"note": state.get("note")}


def save_note(state, request):
    state["note"] = request.note
    return {"note": request.note}


def search_catalog(_state, request):
    terms = set(request.query.lower().split())
    matches = []
    for sku, (name, price, stock, keywords) in CATALOG.items():
        searchable = f"{sku} {name} {keywords}".lower()
        score = sum(term in searchable for term in terms)
        if score:
            matches.append((score, {
                "sku": sku, "name": name, "price_cents": price, "available_units": stock,
            }))
    matches.sort(key=lambda match: -match[0])
    return {"currency": "USD", "items": [item for _, item in matches[:12]]}


def get_order_history(_state, _request):
    return {"repeat_purchases": [{"sku": "salsa-verde", "purchase_count": 5}]}


def get_cart(state, _request):
    return state.get("cart", {"items": [], "subtotal_cents": 0, "budget_cents": None})


def replace_cart(state, request):
    items = []
    seen = set()
    for item in request.items:
        if item.sku in seen:
            raise ToolError(f"Duplicate SKU: {item.sku}. Combine quantities into one line.")
        seen.add(item.sku)
        if item.sku not in CATALOG:
            raise ToolError(f"Unknown SKU: {item.sku}. Search the catalog first.")
        name, price, stock, _ = CATALOG[item.sku]
        if item.quantity > stock:
            raise ToolError(f"Only {stock} units of {item.sku} are available.")
        items.append({
            "sku": item.sku, "name": name, "quantity": item.quantity,
            "unit_price_cents": price, "line_total_cents": price * item.quantity,
        })
    subtotal = sum(item["line_total_cents"] for item in items)
    budget = request.budget_cents
    if "budget_cents" not in request.model_fields_set:
        budget = get_cart(state, None)["budget_cents"]
    if budget is not None and subtotal > budget:
        raise ToolError(f"Subtotal of {subtotal} cents exceeds the budget of {budget} cents.")
    cart = {
        "items": items, "subtotal_cents": subtotal, "budget_cents": budget, "currency": "USD",
    }
    state["cart"] = cart
    return cart


def lookup_order(_state, request):
    order_id = request.order_id.upper()
    if order_id not in ORDERS:
        raise ToolError("Order ID was not found in the demo data.")
    return {"order_id": order_id, **ORDERS[order_id]}


def get_support_policy(_state, request):
    return {"topic": request.topic, "policy": POLICIES[request.topic]}


def get_merchant_metrics(_state, request):
    key = request.merchant_id.upper(), request.week
    if key not in METRICS:
        raise ToolError("No data for that merchant and week. Demo data covers M-101 in 2026-W46 and 2026-W47.")
    metrics = METRICS[key]
    return {
        "merchant_id": key[0], "week": key[1], **metrics,
        "cancellation_rate": metrics["cancellations"] / metrics["orders"],
    }


TOOLS = {
    "read_note": Tool("Read the note saved in the current workflow session.", Empty, read_note),
    "save_note": Tool("Replace the note for the current workflow session.", NoteInput, save_note),
    "search_catalog": Tool("Find matching grocery SKUs, prices, and available stock.", CatalogInput, search_catalog),
    "get_order_history": Tool("Read frequently purchased grocery SKUs.", Empty, get_order_history),
    "get_cart": Tool("Read the grocery draft cart and its saved budget.", Empty, get_cart),
    "replace_cart": Tool(
        "Replace the draft cart. Pass a budget in cents to change it, omit it to retain the "
        "prior budget, or pass null when the user explicitly removes the budget.",
        CartInput, replace_cart,
    ),
    "lookup_order": Tool("Get the status and estimated arrival of a demo order.", OrderInput, lookup_order),
    "get_support_policy": Tool("Read the support policy for a delivery issue.", PolicyInput, get_support_policy),
    "get_merchant_metrics": Tool("Get order and prep metrics for a merchant and an ISO week.", MetricsInput, get_merchant_metrics),
}
