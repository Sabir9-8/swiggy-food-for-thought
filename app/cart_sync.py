"""Strict per-item Swiggy Instamart / Food MCP cart sync.

Rules:
- Never auto-place orders. Stop at update_cart + get_cart / update_food_cart + get_food_cart.
- Validate item_id, integer quantity multiple, in_stock == True, and addressId per item.
- Return per-item statuses: "added" | "skipped_stock" | "failed_schema" so one bad SKU
  never aborts the rest of the basket.
- Log exact MCP error payloads with secrets/bearer tokens redacted.
"""

from __future__ import annotations

import logging
from typing import Any

from app.auth import redact_secrets
from app.mcp_client import MCPAuthRequiredError, MCPToolError, SwiggyMCPClient
from app.models import (
    CartSyncItemResult,
    CartSyncRequest,
    CartSyncResponse,
    PlanItem,
    RecoveryEvent,
    RecoveryStatus,
)

logger = logging.getLogger(__name__)


def _validate_cart_item(item: PlanItem, address_id: str | None) -> tuple[str | None, str]:
    """Return (failure_status, reason) if invalid, else (None, '')."""
    if not item.item_id or not str(item.item_id).strip():
        return "failed_schema", "Missing item_id."
    if not address_id or not str(address_id).strip():
        return "failed_schema", "Missing valid addressId."
    if not item.in_stock:
        return "skipped_stock", "Item is out of stock."
    qty = item.quantity
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        return "failed_schema", f"Quantity must be a positive integer, got {qty!r}."
    step = item.step_multiple if isinstance(item.step_multiple, int) and item.step_multiple > 0 else 1
    if qty % step != 0:
        return "failed_schema", f"Quantity {qty} is not an integer multiple of pack step {step}."
    return None, ""


async def sync_cart_per_item(
    request: CartSyncRequest,
    mcp_client: SwiggyMCPClient,
) -> CartSyncResponse:
    """Sync items individually to Swiggy Instamart and Food carts. Never places an order."""
    address_id = request.address_id or request.addressId
    if not mcp_client.settings.use_mock_mcp and not address_id:
        raise ValueError("A real Swiggy addressId is required before calling /cart/sync in live mode.")

    if mcp_client.settings.use_mock_mcp and not address_id:
        address_id = "mock_addr_pg_koramangala"

    results: list[CartSyncItemResult] = []
    has_im = False
    has_food = False
    accepted_im_entries: list[dict[str, Any]] = []
    last_food_restaurant_name: str | None = None
    mock_im_cart: list[dict[str, Any]] = []
    mock_food_cart: list[dict[str, Any]] = []

    # Map replacement SKU names / ingredients from prior recovery events for honest per-item sync reporting
    events: list[RecoveryEvent] = list(request.recovery_events or [])
    event_by_replacement: dict[str, RecoveryEvent] = {}
    for ev in events:
        if ev.replacement:
            event_by_replacement[ev.replacement.strip().lower()] = ev

    def _recovery_meta(item: PlanItem, sync_status: str) -> tuple[RecoveryStatus, str | None]:
        low_name = (item.name or "").strip().lower()
        ev = event_by_replacement.get(low_name)
        if ev is not None:
            return ev.status, ev.original_sku_or_recipe or ev.ingredient_name
        if sync_status == "skipped_stock":
            return "dropped", item.name
        if (item.reason or "").lower().startswith("substituted for '"):
            orig = item.reason.split("'", 2)[1] if item.reason.count("'") >= 2 else None
            return "substituted", orig
        if item.source == "food" and "fallback" in (item.reason or "").lower():
            return "food_fallback", None
        return "available", None

    for item in request.items:
        status, reason = _validate_cart_item(item, address_id)
        if status is not None:
            rec_st, orig_ing = _recovery_meta(item, status)
            results.append(
                CartSyncItemResult(
                    item_id=item.item_id,
                    name=item.name,
                    source=item.source,
                    quantity=item.quantity,
                    status=status,  # type: ignore[arg-type]
                    recovery_status=rec_st,
                    original_ingredient=orig_ing,
                    reason=reason,
                )
            )
            continue

        if mcp_client.settings.use_mock_mcp:
            entry = {
                "item_id": item.item_id,
                "name": item.name,
                "quantity": item.quantity,
                "price_inr": item.total_price_inr,
            }
            if item.source == "food":
                mock_food_cart.append(entry)
                has_food = True
            else:
                mock_im_cart.append(entry)
                has_im = True
            rec_st, orig_ing = _recovery_meta(item, "added")
            results.append(
                CartSyncItemResult(
                    item_id=item.item_id,
                    name=item.name,
                    source=item.source,
                    quantity=item.quantity,
                    status="added",
                    recovery_status=rec_st,
                    original_ingredient=orig_ing,
                    reason="Synced to mock Swiggy cart (no order placed).",
                )
            )
            continue

        # Live MCP per-item call using real Swiggy MCP schemas
        if item.source == "food":
            endpoint = mcp_client.settings.swiggy_food_mcp_url
            tool = "update_food_cart"
            rest_id = item.restaurant_id or ""
            menu_id = item.menu_item_id or item.item_id
            if not rest_id:
                results.append(
                    CartSyncItemResult(
                        item_id=item.item_id,
                        name=item.name,
                        source=item.source,
                        quantity=item.quantity,
                        status="failed_schema",
                        reason="Missing restaurantId required by Swiggy Food update_food_cart.",
                    )
                )
                continue
            payload: dict[str, Any] = {
                "addressId": address_id,
                "restaurantId": rest_id,
                "cartItems": [{"menu_item_id": menu_id, "quantity": int(item.quantity)}],
            }
            if item.restaurant_name:
                payload["restaurantName"] = item.restaurant_name
                last_food_restaurant_name = item.restaurant_name
            candidate_im_entry = None
        else:
            endpoint = mcp_client.settings.swiggy_im_mcp_url
            tool = "update_cart"
            candidate_im_entry = {
                "spinId": item.spin_id or item.item_id,
                "quantity": int(item.quantity),
            }
            if item.sku_id:
                candidate_im_entry["skuId"] = item.sku_id
            # Swiggy IM update_cart replaces the entire cart list, so accumulate accepted items
            payload = {
                "selectedAddressId": address_id,
                "items": [*accepted_im_entries, candidate_im_entry],
            }

        try:
            await mcp_client.call_tool(endpoint, tool, payload)
            if item.source == "food":
                has_food = True
            else:
                has_im = True
                if candidate_im_entry is not None:
                    accepted_im_entries.append(candidate_im_entry)
            rec_st, orig_ing = _recovery_meta(item, "added")
            results.append(
                CartSyncItemResult(
                    item_id=item.item_id,
                    name=item.name,
                    source=item.source,
                    quantity=item.quantity,
                    status="added",
                    recovery_status=rec_st,
                    original_ingredient=orig_ing,
                    reason="Added to live Swiggy cart.",
                )
            )
        except MCPAuthRequiredError:
            raise
        except MCPToolError as exc:
            err_text = redact_secrets(str(exc))
            err_lower = err_text.lower()
            if any(k in err_lower for k in ("out of stock", "oos", "unavailable", "sold out")):
                item_status = "skipped_stock"
            else:
                item_status = "failed_schema"
            logger.warning("Cart sync item %s failed (%s): %s", item.item_id, item_status, err_text)
            rec_st, orig_ing = _recovery_meta(item, item_status)
            results.append(
                CartSyncItemResult(
                    item_id=item.item_id,
                    name=item.name,
                    source=item.source,
                    quantity=item.quantity,
                    status=item_status,  # type: ignore[arg-type]
                    recovery_status=rec_st,
                    original_ingredient=orig_ing,
                    reason=err_text,
                )
            )
        except Exception as exc:
            err_text = redact_secrets(str(exc))
            logger.warning("Unexpected cart sync error for %s: %s", item.item_id, err_text)
            rec_st, orig_ing = _recovery_meta(item, "failed_schema")
            results.append(
                CartSyncItemResult(
                    item_id=item.item_id,
                    name=item.name,
                    source=item.source,
                    quantity=item.quantity,
                    status="failed_schema",
                    recovery_status=rec_st,
                    original_ingredient=orig_ing,
                    reason=err_text,
                )
            )

    # Fetch authoritative cart read-back (never place orders!)
    im_cart: dict[str, Any] | None = None
    food_cart: dict[str, Any] | None = None

    if mcp_client.settings.use_mock_mcp:
        im_cart = {"items": mock_im_cart, "total_cost_inr": round(sum(x["price_inr"] for x in mock_im_cart), 2)}
        food_cart = {
            "items": mock_food_cart,
            "total_cost_inr": round(sum(x["price_inr"] for x in mock_food_cart), 2),
        }
    else:
        if has_im:
            try:
                res = await mcp_client.call_tool(
                    mcp_client.settings.swiggy_im_mcp_url,
                    "get_cart",
                    {},
                )
                unwrapped = mcp_client._unwrap_tool_result(res)
                im_cart = unwrapped if isinstance(unwrapped, dict) else {"raw": unwrapped}
            except MCPToolError as exc:
                logger.warning("get_cart read-back failed: %s", redact_secrets(str(exc)))
        if has_food:
            try:
                food_args: dict[str, Any] = {"addressId": address_id}
                if last_food_restaurant_name:
                    food_args["restaurantName"] = last_food_restaurant_name
                res = await mcp_client.call_tool(
                    mcp_client.settings.swiggy_food_mcp_url,
                    "get_food_cart",
                    food_args,
                )
                unwrapped = mcp_client._unwrap_tool_result(res)
                food_cart = unwrapped if isinstance(unwrapped, dict) else {"raw": unwrapped}
            except MCPToolError as exc:
                logger.warning("get_food_cart read-back failed: %s", redact_secrets(str(exc)))

    added = sum(1 for r in results if r.status == "added")
    skipped = sum(1 for r in results if r.status == "skipped_stock")
    failed = sum(1 for r in results if r.status == "failed_schema")

    recovery_summary: dict[str, int] = {
        "available": 0,
        "substituted": 0,
        "food_fallback": 0,
        "rerolled": 0,
        "dropped": 0,
    }
    for r in results:
        st = r.recovery_status or ("dropped" if r.status == "skipped_stock" else "available")
        recovery_summary[st] = recovery_summary.get(st, 0) + 1
    for ev in events:
        if ev.status in {"rerolled", "dropped", "food_fallback"}:
            ev_count = sum(1 for e in events if e.status == ev.status)
            if ev_count > recovery_summary.get(ev.status, 0):
                recovery_summary[ev.status] = ev_count

    return CartSyncResponse(
        address_id=address_id,
        results=results,
        added_count=added,
        skipped_stock_count=skipped,
        failed_schema_count=failed,
        recovery_summary=recovery_summary,
        recovery_events=events,
        instamart_cart=im_cart,
        food_cart=food_cart,
        order_placed=False,
    )
