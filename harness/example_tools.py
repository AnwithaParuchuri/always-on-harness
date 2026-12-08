import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, model_validator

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

DEFAULT_STORE = "market"
StoreId = Annotated[str, Field(description="Use market for Practice Market or pantry for Neighborhood Pantry. Omit to use the cart's store or the default market.")]
RETAILERS = {
    DEFAULT_STORE: ("Practice Market", ("mission", "sunset"), CATALOG),
    "pantry": ("Neighborhood Pantry", ("mission",), {
        "tortillas": ("Corn tortillas, 12 pack", 299, 6, "taco shells gluten free"),
        "beans": ("Black beans, 15 oz", 179, 8, "protein tacos"),
        "tofu": ("Firm tofu, 14 oz", 249, 4, "protein vegan tacos"),
        "salsa-roja": ("Roasted tomato salsa, 16 oz", 399, 3, "red salsa taco sauce"),
        "lime": ("Lime", 59, 0, "citrus tacos"),
    }),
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
    store_id: StoreId | None = None


class DeliveryAreaInput(ToolInput):
    area: str = Field(min_length=1, max_length=80)


class CartLine(ToolInput):
    sku: str = Field(min_length=1, max_length=80, description="Catalog SKU or an offer evidence ID from this conversation for the same store.")
    quantity: int = Field(ge=1, le=100)


class CartInput(ToolInput):
    items: list[CartLine] = Field(max_length=30)
    store_id: StoreId | None = None
    budget_cents: Annotated[int, Field(ge=0, le=1_000_000)] | None = None


class CartWriteInput(CartInput):
    items: list[CartLine] | None = Field(default=None, max_length=30)
    quote_id: str | None = Field(default=None, description="ID of the shopper's selected option from get_cart.")

    @model_validator(mode="after")
    def single_source(self):
        if (self.items is None) == (self.quote_id is None):
            raise ValueError("Supply either a quote_id or the complete items.")
        return self


class BasketOption(ToolInput):
    label: str = Field(min_length=1, max_length=100)
    items: list[CartLine] = Field(min_length=1, max_length=30, description="Option-specific lines or the entire option. A listed SKU sets the quantity for this option.")


class BasketComparison(ToolInput):
    store_id: StoreId | None = None
    common_items: list[CartLine] = Field(default_factory=list, max_length=30, description="Optional baseline lines shared across options.")
    alternatives: list[BasketOption] = Field(min_length=2, max_length=4)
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


def find_nearby_retailers(_state, request):
    area = request.area.strip().lower()
    return {"area": area, "retailers": [
        {"store_id": store_id, "name": name}
        for store_id, (name, areas, _) in RETAILERS.items() if area in areas
    ]}


def catalog_for(state, requested_store):
    store = requested_store if requested_store is not None else state.get("cart", {}).get("store_id", DEFAULT_STORE)
    if store not in RETAILERS:
        raise ToolError("Unknown store ID. Use 'market' for Practice Market or 'pantry' for Neighborhood Pantry.")
    return store, RETAILERS[store][2]


def search_catalog(state, request):
    store, catalog = catalog_for(state, request.store_id)
    terms = set(request.query.lower().split())
    matches = []
    for sku, (name, price, stock, keywords) in catalog.items():
        searchable = f"{sku} {name} {keywords}".lower()
        score = sum(term in searchable for term in terms)
        if score:
            matches.append((score, {
                "sku": sku, "name": name, "price_cents": price, "available_units": stock,
            }))
    matches.sort(key=lambda match: -match[0])
    return {"store_id": store, "currency": "USD", "items": [item for _, item in matches[:12]]}


def get_order_history(_state, _request):
    return {"repeat_purchases": [{"sku": "salsa-verde", "purchase_count": 5}]}


def get_cart(state, _request):
    cart = state.get("cart", {"items": [], "subtotal_cents": 0, "budget_cents": None})
    if options := state.get("grocery_proposals"):
        return {**cart, "quoted_options": list(options.values())[-12:]}
    return cart


def resolve_sku(state, store, sku):
    if "/" in sku:
        for research in state.get("grocery_research", {}).values():
            offer = research["evidence"].get(sku)
            if offer and offer["store_id"] == store:
                return offer["sku"]
    return sku


def quote_cart(state, request):
    store, catalog = catalog_for(state, request.store_id)
    items = []
    seen = set()
    for item in request.items:
        sku = resolve_sku(state, store, item.sku)
        if sku in seen:
            raise ToolError(f"Duplicate SKU: {sku}. Combine quantities into one line.")
        seen.add(sku)
        if sku not in catalog:
            matches = search_catalog(state, CatalogInput(store_id=store, query=sku))["items"][:3]
            choices = ", ".join(f"{i['sku']} ({i['name']})" for i in matches)
            hint = f"Matching catalog IDs: {choices}." if choices else "Search that store for an exact catalog ID."
            raise ToolError(f"Unknown SKU at {store}: {sku}. {hint} Retry the quote with the intended SKU.")
        name, price, stock, _ = catalog[sku]
        if item.quantity > stock:
            raise ToolError(f"Only {stock} units of {sku} are available.")
        items.append({
            "sku": sku, "name": name, "quantity": item.quantity,
            "unit_price_cents": price, "line_total_cents": price * item.quantity,
        })
    subtotal = sum(item["line_total_cents"] for item in items)
    budget = request.budget_cents
    if "budget_cents" not in request.model_fields_set:
        budget = get_cart(state, None)["budget_cents"]
    if budget is not None and subtotal > budget:
        raise ToolError(f"Subtotal of {subtotal} cents (${subtotal / 100:.2f}) exceeds the budget of "
                        f"{budget} cents (${budget / 100:.2f}).")
    return {
        "store_id": store, "items": items, "subtotal_cents": subtotal, "budget_cents": budget, "currency": "USD",
        "display_subtotal": f"${subtotal / 100:.2f}",
    }


def replace_cart(state, request):
    selected = None
    if getattr(request, "quote_id", None) is not None:
        selected = state.get("grocery_proposals", {}).get(request.quote_id)
        if selected is None:
            raise ToolError("Unknown proposal. Read get_cart for the current quoted options.")
        if request.store_id is not None and request.store_id != selected["store_id"]:
            raise ToolError("The selected proposal belongs to another store. Request a new quote.")
        args = request.model_dump(exclude_unset=True, exclude={"quote_id"})
        args.update(store_id=selected["store_id"], items=selected["items"])
        request = CartInput.model_validate(args)
    cart = quote_cart(state, request)
    if selected is None and "cart" not in state:
        # A first draft can arrive from the chat as item lines or from a widget by ID.
        # Preserve the same verified spending cap through either entry point.
        lines = {line["sku"]: line["quantity"] for line in cart["items"]}
        for option in reversed(state.get("grocery_proposals", {}).values()):
            if option["store_id"] == cart["store_id"] and lines == {i["sku"]: i["quantity"] for i in option["items"]}:
                selected = option
                break
    if selected and selected["budget_cents"] is not None:
        cap = selected["budget_cents"]
        if cart["budget_cents"] is None or cart["budget_cents"] > cap:
            cart = quote_cart(state, request.model_copy(update={"budget_cents": cap}))
    state["cart"] = cart
    return cart


def compare_baskets(state, request):
    store, _ = catalog_for(state, request.store_id)
    budget = request.budget_cents if "budget_cents" in request.model_fields_set else get_cart(state, None)["budget_cents"]
    options = []
    common = {resolve_sku(state, store, line.sku): line for line in request.common_items}
    if len(common) != len(request.common_items):
        raise ToolError("Provide a single baseline quantity per common SKU.")
    for alt in request.alternatives:
        selected = {resolve_sku(state, store, line.sku): line for line in alt.items}
        lines = list((common | selected).values())
        option = {"label": alt.label}
        if len(selected) != len(alt.items):
            option["error"] = "Provide a single quantity per SKU within this option."
        elif len(lines) > 30:
            option["error"] = "Too many lines in this option."
        else:
            try:
                # Price every complete alternative, including those that exceed the cap.
                quote = quote_cart(state, CartInput(store_id=request.store_id, items=lines, budget_cents=None))
            except ToolError as error:
                option["error"] = str(error)
            else:
                excess = max(0, quote["subtotal_cents"] - budget) if budget is not None else 0
                option.update(quote, budget_cents=budget, within_budget=excess == 0, over_budget_cents=excess)
        options.append(option)
    if all("error" in option for option in options):
        raise ToolError("No option could be priced. " + " ".join(f"{o['label']}: {o['error']}" for o in options))
    proposals = {}
    for option in options:
        if not option.get("within_budget"):
            continue
        proposal = {key: option[key] for key in ("label", "store_id", "budget_cents", "subtotal_cents")}
        proposal["items"] = [{"sku": line["sku"], "quantity": line["quantity"]} for line in option["items"]]
        key = hashlib.sha256(json.dumps(proposal, sort_keys=True).encode()).hexdigest()[:16]
        option["quote_id"] = key
        proposals[key] = {**proposal, "quote_id": key}
    if proposals:
        state.setdefault("grocery_proposals", {}).update(proposals)
    return {"options": options}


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
    "find_nearby_retailers": Tool("Find fixture retailers serving a named practice area (Mission or Sunset).", DeliveryAreaInput, find_nearby_retailers),
    "search_catalog": Tool("Search one store for products by name or category. Omitting store_id uses the current cart store or the default market.", CatalogInput, search_catalog),
    "get_order_history": Tool("Read frequently purchased grocery SKUs.", Empty, get_order_history),
    "get_cart": Tool("Read the grocery draft cart, its budget, and recently quoted selectable options.", Empty, get_cart),
    "compare_baskets": Tool(
        "Quote 2–4 alternatives at one store. Supply complete options or shared common_items plus "
        "option-specific lines. Each option's quantity overrides the baseline for the same SKU.",
        BasketComparison, compare_baskets,
    ),
    "quote_cart": Tool(
        "Check stock and budget for a complete candidate cart without saving it. Return priced "
        "lines and merchandise subtotal in cents. Omit budget_cents to retain the cart budget.",
        CartInput, quote_cart,
    ),
    "replace_cart": Tool(
        "Save the selected quote_id from get_cart, or supply complete items to replace the draft. "
        "A selected quote or its equivalent first draft retains the quoted spending cap. A lower cap is allowed. "
        "To raise the cap, re-quote or explicitly revise the saved draft. Stock and prices are checked again.",
        CartWriteInput, replace_cart,
    ),
    "lookup_order": Tool("Get the status and estimated arrival of a demo order.", OrderInput, lookup_order),
    "get_support_policy": Tool("Read the support policy for a delivery issue.", PolicyInput, get_support_policy),
    "get_merchant_metrics": Tool("Get order and prep metrics for a merchant and an ISO week.", MetricsInput, get_merchant_metrics),
}
