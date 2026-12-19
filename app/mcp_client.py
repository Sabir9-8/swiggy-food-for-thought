from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, TypeVar

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.models import (
    AddressListResponse,
    AddressOption,
    CandidateItem,
    CartSyncItem,
    CartSyncResponse,
    ChannelMode,
    ItemChannel,
)
from app.nutrition import NutritionExtractor
from app.oauth import OAuth2PKCEClient, OAuthError
from data.seed_nutrition import DEFAULT_DB_PATH, get_connection, seed_database

# Backwards-compatible alias
PKCEOAuthManager = OAuth2PKCEClient

T = TypeVar("T")

LIVE_CATALOG_TTL_SECONDS = 120.0


def _get_live_catalog_ttl(override: float | None = None) -> float:
    if override is not None:
        return max(0.0, float(override))
    raw = os.getenv("LIVE_CATALOG_TTL_SECONDS", str(int(LIVE_CATALOG_TTL_SECONDS))).strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        return LIVE_CATALOG_TTL_SECONDS

CITY_COORDS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "bangalore": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "new delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "pune": (18.5204, 73.8567),
    "chennai": (13.0827, 80.2707),
    "kolkata": (22.5726, 88.3639),
}


class LiveMCPError(RuntimeError):
    """Raised when live Swiggy MCP fails or rate-limits while USE_MOCK_MCP=false."""


def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _merge_envelope(envelope: dict[str, Any]) -> Any:
    """Mirror Swiggy MCP envelope merging (`success`, `message`, `data`, siblings)."""
    siblings = {
        k: v
        for k, v in envelope.items()
        if k not in {"success", "message", "data"}
    }
    if "data" not in envelope:
        return siblings
    inner = envelope["data"]
    if isinstance(inner, dict):
        return {**siblings, **inner}
    if siblings:
        return {**siblings, "value": inner}
    return inner


def unwrap_mcp_result(result: Any) -> dict[str, Any]:
    """Normalize Swiggy MCP CallToolResult across structuredContent and JSON text envelopes."""
    content_blocks = getattr(result, "content", None) or []
    texts: list[str] = [
        str(getattr(block, "text", str(block))) for block in content_blocks
    ]
    first_text = texts[0] if texts else ""
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)

    envelope: dict[str, Any] | None = None
    if first_text:
        try:
            parsed = json.loads(first_text)
            if isinstance(parsed, dict):
                envelope = parsed
        except Exception:
            envelope = None

    is_err = bool(getattr(result, "is_error", getattr(result, "isError", False)))
    if isinstance(structured, dict):
        if structured.get("success") is False or structured.get("successful") is False:
            is_err = True
        status_code = structured.get("statusCode")
        if isinstance(status_code, int) and status_code != 0:
            is_err = True
        inner_data = structured.get("data")
        if isinstance(inner_data, dict) and inner_data.get("result") == "error":
            is_err = True
    if isinstance(envelope, dict) and envelope.get("success") is False:
        is_err = True

    if is_err:
        failed = (
            structured
            if isinstance(structured, dict)
            and (
                structured.get("success") is False
                or structured.get("successful") is False
                or (isinstance(structured.get("statusCode"), int) and structured.get("statusCode") != 0)
            )
            else envelope
        )
        err_obj = (failed or {}).get("error")
        msg = (
            err_obj
            if isinstance(err_obj, str)
            else (err_obj or {}).get("message")
            if isinstance(err_obj, dict)
            else (failed or {}).get("statusMessage")
        ) or first_text or "MCP tool call failed."
        return {"ok": False, "error": msg, "content": texts, "isError": True}

    data: Any = {}
    if isinstance(structured, dict) and structured:
        data = _merge_envelope(structured) if "success" in structured else structured
    elif isinstance(envelope, dict):
        data = _merge_envelope(envelope) if ("success" in envelope or "data" in envelope) else envelope

    return {
        "ok": True,
        "data": data,
        "content": texts,
        "isError": False,
    }


def _extract_numeric_price(raw_price: Any) -> float | None:
    """Extract numeric INR price from scalars, currency strings ('₹325'), or Swiggy price dicts."""
    if raw_price is None or isinstance(raw_price, bool):
        return None
    if isinstance(raw_price, (int, float)):
        return float(raw_price)
    if isinstance(raw_price, dict):
        for key in ("offerPrice", "discountedFinalPrice", "price", "mrp", "value", "amount"):
            if key in raw_price and raw_price[key] is not None:
                parsed = _extract_numeric_price(raw_price[key])
                if parsed is not None:
                    return parsed
        return None
    if isinstance(raw_price, str):
        match = re.search(r"(\d+(?:\.\d+)?)", raw_price.replace(",", ""))
        return float(match.group(1)) if match else None
    return None


def _extract_cart_total_and_id(cart_res: dict[str, Any]) -> tuple[float | None, str | None]:
    """Extract verified payable total and cart ID from /im `get_cart` or /food `get_food_cart`."""
    data = cart_res.get("data")
    if not isinstance(data, dict):
        return None, None

    inner = data.get("data") if isinstance(data.get("data"), dict) else data
    cart_id = inner.get("cart_id") or inner.get("cartId") or data.get("cart_id") or data.get("cartId")

    candidates = [
        (inner.get("billBreakdown") or {}).get("toPay")
        if isinstance(inner.get("billBreakdown"), dict)
        else None,
        (inner.get("pricing") or {}).get("to_pay")
        if isinstance(inner.get("pricing"), dict)
        else None,
        (inner.get("billDetails") or {}).get("grandTotal")
        if isinstance(inner.get("billDetails"), dict)
        else None,
        inner.get("cartTotal"),
        inner.get("cartTotalAmount"),
        inner.get("totalAmount"),
        data.get("cartTotal"),
    ]
    for cand in candidates:
        val = _extract_numeric_price(cand)
        if val is not None:
            return round(val, 2), str(cart_id) if cart_id else None
    return None, str(cart_id) if cart_id else None


def _unwrap_exception_message(exc: BaseException) -> str:
    """Recursively unwrap anyio/asyncio ExceptionGroup to surface the real root error."""
    if isinstance(exc, BaseExceptionGroup):
        parts = [_unwrap_exception_message(sub) for sub in exc.exceptions]
        return "; ".join(dict.fromkeys(parts))
    return str(exc) or type(exc).__name__


def _is_unauthorized_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 401:
        return True
    msg = _unwrap_exception_message(exc).lower()
    return "401" in msg or "unauthorized" in msg


class BaseSwiggyMCPClient:
    """Streamable HTTP MCP client for a single Swiggy channel with OAuth 2.1 PKCE + mock SQLite fallback."""

    def __init__(
        self,
        channel: ItemChannel,
        endpoint_url: str,
        db_path: Path | str | None = None,
        use_mock: bool | None = None,
        oauth_manager: OAuth2PKCEClient | None = None,
        nutrition_extractor: NutritionExtractor | None = None,
        catalog_ttl_seconds: float | None = None,
    ) -> None:
        self.channel = channel
        self.endpoint_url = endpoint_url
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.use_mock = _env_bool("USE_MOCK_MCP", True) if use_mock is None else use_mock
        self.oauth = oauth_manager or OAuth2PKCEClient()
        self.nutrition = nutrition_extractor or NutritionExtractor(db_path=self.db_path)
        self.catalog_ttl_seconds = catalog_ttl_seconds
        self._catalog_cache: dict[tuple[str, str], tuple[float, list[CandidateItem]]] = {}
        self._cached_default_address: tuple[float, str | None] | None = None
        self._last_http_status: int | None = None

        if not self.db_path.exists():
            seed_database(self.db_path)

    def purge_expired_cache(self) -> int:
        """Automatically delete expired catalog and default-address entries from memory."""
        ttl = _get_live_catalog_ttl(self.catalog_ttl_seconds)
        now = time.time()
        expired_keys = [
            key
            for key, (ts, _) in self._catalog_cache.items()
            if (now - ts) >= ttl
        ]
        for key in expired_keys:
            del self._catalog_cache[key]
        if (
            self._cached_default_address is not None
            and (now - self._cached_default_address[0]) >= ttl
        ):
            self._cached_default_address = None
        return len(expired_keys)

    def _is_live_ready(self) -> bool:
        if self.use_mock:
            return False
        return self.oauth.has_tokens(self.channel)

    def _raise_mapped_live_error(self, exc: Exception) -> None:
        if isinstance(exc, (OAuthError, LiveMCPError)):
            raise exc
        detail = _unwrap_exception_message(exc)
        status_code = self._last_http_status
        if status_code == 429 or "429" in detail:
            raise LiveMCPError(
                f"Swiggy {self.channel} MCP rate-limited (HTTP 429). Wait 1–2 minutes and retry."
            ) from exc
        if "server returned an error response" in detail.lower():
            raise LiveMCPError(
                f"Swiggy {self.channel} MCP rejected the request (likely temporary HTTP 429 rate limit). Wait 1–2 minutes and retry."
            ) from exc
        raise LiveMCPError(f"Live Swiggy {self.channel} MCP error: {detail}") from exc

    async def _run_with_token(
        self,
        token: str,
        fn: Callable[[ClientSession], Awaitable[T]],
    ) -> T:
        self._last_http_status = None
        headers = {"Authorization": f"Bearer {token}"}
        async with create_mcp_http_client(headers=headers) as http_client:
            async def _on_response(resp: httpx.Response) -> None:
                self._last_http_status = resp.status_code

            http_client.event_hooks["response"].append(_on_response)
            async with streamable_http_client(
                self.endpoint_url, http_client=http_client, terminate_on_close=False
            ) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    return await fn(session)

    async def _with_live_session(
        self,
        fn: Callable[[ClientSession], Awaitable[T]],
    ) -> T:
        token = await self.oauth.get_valid_access_token(self.channel)
        if not token:
            raise OAuthError(f"Missing OAuth token for live Swiggy {self.channel} MCP")
        try:
            return await self._run_with_token(token, fn)
        except Exception as exc:
            if _is_unauthorized_error(exc) or self._last_http_status == 401:
                refreshed = await self.oauth.get_valid_access_token(
                    self.channel, force_refresh=True
                )
                if refreshed:
                    try:
                        return await self._run_with_token(refreshed, fn)
                    except Exception as retry_exc:
                        self._raise_mapped_live_error(retry_exc)
                raise OAuthError(
                    f"Swiggy {self.channel} MCP returned 401 Unauthorized and refresh failed. "
                    "Re-authenticate via /oauth/login (and close the Swiggy mobile app to prevent session conflicts)."
                ) from exc
            self._raise_mapped_live_error(exc)

    async def _call_live_mcp_once(
        self,
        token: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        async def _invoke(session: ClientSession) -> dict[str, Any]:
            result = await session.call_tool(tool_name, arguments)
            return unwrap_mcp_result(result)

        return await self._run_with_token(token, _invoke)

    async def _call_live_mcp(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        token = await self.oauth.get_valid_access_token(self.channel)
        if not token:
            raise OAuthError(f"Missing OAuth token for live Swiggy {self.channel} MCP")
        self._last_http_status = None
        try:
            return await self._call_live_mcp_once(token, tool_name, arguments)
        except Exception as exc:
            if _is_unauthorized_error(exc) or self._last_http_status == 401:
                refreshed = await self.oauth.get_valid_access_token(
                    self.channel, force_refresh=True
                )
                if refreshed:
                    try:
                        return await self._call_live_mcp_once(refreshed, tool_name, arguments)
                    except Exception as retry_exc:
                        self._raise_mapped_live_error(retry_exc)
                raise OAuthError(
                    f"Swiggy {self.channel} MCP returned 401 Unauthorized and refresh failed."
                ) from exc
            self._raise_mapped_live_error(exc)

    async def list_live_tools(self) -> list[dict[str, Any]]:
        async def _list(session: ClientSession) -> list[dict[str, Any]]:
            listed = await session.list_tools()
            return [
                {
                    "name": t.name,
                    "description": getattr(t, "description", "") or "",
                    "inputSchema": getattr(t, "input_schema", getattr(t, "inputSchema", None)),
                }
                for t in getattr(listed, "tools", [])
            ]

        return await self._with_live_session(_list)

    async def get_addresses_payload(
        self,
        page: int = 1,
        page_size: int = 10,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> dict[str, Any]:
        if not self._is_live_ready():
            default_id = (
                os.getenv("SWIGGY_DEFAULT_ADDRESS_ID", "").strip()
                or os.getenv("SWIGGY_ADDRESS_ID", "").strip()
                or "mock_addr_blr_01"
            )
            return {
                "addresses": [
                    {
                        "id": default_id,
                        "addressTag": "Hostel",
                        "addressCategory": "Home",
                        "addressLine": "Mock Student Hostel, Koramangala, Bengaluru",
                    }
                ],
                "resolution": {"defaultAddressId": default_id},
                "pagination": {"page": 1, "pageSize": page_size, "hasMore": False},
            }

        args: dict[str, Any] = {"page": page, "pageSize": page_size}
        if latitude is not None and longitude is not None:
            args["latitude"] = latitude
            args["longitude"] = longitude
        res = await self._call_live_mcp("get_addresses", args)
        data = res.get("data")
        return data if isinstance(data, dict) else {}

    async def get_addresses(
        self,
        page: int = 1,
        page_size: int = 10,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> list[dict[str, Any]]:
        payload = await self.get_addresses_payload(
            page=page,
            page_size=page_size,
            latitude=latitude,
            longitude=longitude,
        )
        addresses = payload.get("addresses")
        return addresses if isinstance(addresses, list) else []

    async def resolve_address_id(self, address_id: str | None = None) -> str | None:
        if address_id:
            return address_id
        env_addr = (
            os.getenv("SWIGGY_DEFAULT_ADDRESS_ID", "").strip()
            or os.getenv("SWIGGY_ADDRESS_ID", "").strip()
        )
        if env_addr:
            return env_addr
        self.purge_expired_cache()
        if (
            self._is_live_ready()
            and self._cached_default_address is not None
        ):
            return self._cached_default_address[1]
        payload = await self.get_addresses_payload()
        resolution = payload.get("resolution")
        if isinstance(resolution, dict) and resolution.get("defaultAddressId"):
            resolved = str(resolution["defaultAddressId"])
            if self._is_live_ready():
                self._cached_default_address = (time.time(), resolved)
            return resolved
        addresses = payload.get("addresses") or []
        for addr in addresses:
            if isinstance(addr, dict) and addr.get("id"):
                resolved = str(addr["id"])
                if self._is_live_ready():
                    self._cached_default_address = (time.time(), resolved)
                return resolved
        if self._is_live_ready():
            self._cached_default_address = (time.time(), None)
        return None

    async def _resolve_location_args(
        self,
        address_id: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        city: str = "Bengaluru",
    ) -> dict[str, Any]:
        if address_id:
            return {"addressId": address_id}
        if latitude is not None and longitude is not None:
            return {"latitude": latitude, "longitude": longitude}
        resolved = await self.resolve_address_id(None)
        if resolved:
            return {"addressId": resolved}
        lat, lng = CITY_COORDS.get(city.strip().lower(), (12.9716, 77.5946))
        return {"latitude": lat, "longitude": lng}

    async def get_live_cart(self, address_id: str | None = None) -> dict[str, Any]:
        if self.channel == "instamart":
            return await self._call_live_mcp("get_cart", {})
        addr_id = await self.resolve_address_id(address_id)
        if not addr_id:
            return {
                "ok": False,
                "error": "get_food_cart requires a saved addressId.",
                "content": [],
                "isError": True,
            }
        return await self._call_live_mcp("get_food_cart", {"addressId": addr_id})

    def _load_mock_items(self) -> list[CandidateItem]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM mock_catalog_items WHERE channel = ?",
                (self.channel,),
            ).fetchall()
            if not rows:
                seed_database(self.db_path)
                rows = conn.execute(
                    "SELECT * FROM mock_catalog_items WHERE channel = ?",
                    (self.channel,),
                ).fetchall()

        items: list[CandidateItem] = []
        for row in rows:
            nutrition = self.nutrition.extract(
                name=row["name"],
                pack_or_portion=row["pack_or_portion"],
                description=row["description"],
            )
            items.append(
                CandidateItem(
                    item_id=row["item_id"],
                    name=row["name"],
                    channel=row["channel"],
                    category=row["category"],
                    brand_or_restaurant=row["brand_or_restaurant"],
                    pack_or_portion=row["pack_or_portion"],
                    price_inr=float(row["price_inr"]),
                    diet_classification=row["diet_classification"],
                    allergens=json.loads(row["allergens"]),
                    prep_time_min=int(row["prep_time_min"]),
                    appliance_options=json.loads(row["appliance_options"]),
                    requires_fridge=bool(row["requires_fridge"]),
                    servings_per_unit=int(row["servings_per_unit"]),
                    max_weekly_units=int(row["max_weekly_units"]),
                    nutrition=nutrition,
                    description=row["description"],
                )
            )
        return items

    def _default_live_queries(
        self,
        dietary_preference: str,
        allergies: list[str] | None = None,
        appliances: list[str] | None = None,
        include_monthly_essentials: bool = True,
    ) -> list[str]:
        # Executed inside a single initialized MCP session; prune disallowed items by diet,
        # allergies, and fridge/appliances while injecting relevant hostel/home staples.
        allergies_set = {str(a).strip().lower() for a in (allergies or []) if str(a).strip()}
        appliances_set = (
            {str(a).strip().lower() for a in appliances if str(a).strip()}
            if appliances is not None
            else None
        )
        has_fridge = True if appliances_set is None else ("fridge" in appliances_set)
        has_cook_heat = True if appliances_set is None else bool(
            appliances_set & {"kettle", "induction", "gas_stove", "pan", "pot", "microwave"}
        )
        has_stove_pan = True if appliances_set is None else bool(
            (appliances_set & {"induction", "gas_stove"}) and (appliances_set & {"pan", "pot"})
        ) or ("microwave" in (appliances_set or set()))

        if self.channel == "instamart":
            queries: list[str] = []

            def _add(q: str) -> None:
                if q not in queries:
                    queries.append(q)

            # 1. Core protein anchors gated by diet, allergies, fridge, and appliances
            if dietary_preference == "non_veg" and has_fridge and has_stove_pan:
                _add("chicken")
            if (
                dietary_preference in {"non_veg", "eggetarian"}
                and "egg" not in allergies_set
                and has_cook_heat
            ):
                _add("eggs")
            if "dairy" not in allergies_set:
                if has_fridge and has_stove_pan:
                    _add("paneer")
                if has_fridge:
                    _add("curd")
            if "soy" not in allergies_set:
                if has_cook_heat:
                    _add("soya chunks")
                if has_fridge and has_stove_pan and "dairy" in allergies_set:
                    _add("tofu")

            # 2. Raw dry staples & carbs (oats / chana / dal / peanut butter / poha / quinoa)
            if "gluten" not in allergies_set:
                _add("oats")
            else:
                # Gluten-free users still get dry pulses/grains without wheat/bread bias
                _add("chana")
                _add("dal")
                if "peanut" not in allergies_set and (
                    "dairy" in allergies_set or "soy" in allergies_set
                ):
                    _add("peanut butter")
                if dietary_preference == "jain":
                    _add("poha")
                if len(queries) < 4:
                    _add("oats")

            if dietary_preference in {"veg", "jain"} or "dairy" in allergies_set or not has_fridge:
                _add("chana")
                if "soy" not in allergies_set and has_cook_heat:
                    _add("soya chunks")
                if has_stove_pan or appliances_set is None:
                    _add("dal")
                if "peanut" not in allergies_set:
                    _add("peanut butter")

            if not include_monthly_essentials:
                return queries[:5]

            # 3. Always reserve cooking essentials (oil/butter + salt) so Cooking Basics never drops salt
            essential_queries: list[str] = []
            if has_stove_pan:
                essential_queries.append("cooking oil")
            elif "dairy" not in allergies_set and has_fridge:
                essential_queries.append("butter")
            essential_queries.append("salt")

            combined: list[str] = []
            max_food_slots = max(1, 6 - len(essential_queries))
            for q in queries[:max_food_slots]:
                if q not in combined:
                    combined.append(q)
            for q in essential_queries:
                if q not in combined:
                    combined.append(q)

            # Keep batch compact to avoid HTTP 429 rate-limits
            return combined[:6]

        if self.channel == "food":
            if dietary_preference == "non_veg":
                if "dairy" in allergies_set:
                    return ["chicken", "protein bowl"]
                return ["protein", "chicken"]
            if dietary_preference == "eggetarian":
                if "egg" not in allergies_set:
                    return ["egg", "protein"] if "dairy" not in allergies_set else ["egg", "bowl"]
                if "dairy" in allergies_set:
                    return ["tofu", "dal bowl"] if "soy" not in allergies_set else ["dal khichdi", "chana bowl"]
                return ["protein", "paneer"]
            if dietary_preference == "jain":
                if "dairy" in allergies_set:
                    return ["jain khichdi", "dal"]
                return ["khichdi", "paneer"]
            # veg
            if "dairy" in allergies_set:
                return ["tofu", "dal bowl"] if "soy" not in allergies_set else ["dal khichdi", "chana bowl"]
            return ["protein", "paneer"]
        return ["protein"]

    async def _invoke_calls_batch(
        self, calls: list[tuple[str, dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        """Execute a batch of live tool calls over a single initialized MCP session."""
        if "_call_live_mcp" in self.__dict__:
            results: list[dict[str, Any]] = []
            for tool, args in calls:
                results.append(await self._call_live_mcp(tool, args))
            return results

        async def _batch(session: ClientSession) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for idx, (tool, args) in enumerate(calls):
                if idx > 0:
                    await asyncio.sleep(0.6)
                res = await session.call_tool(tool, args)
                parsed = unwrap_mcp_result(res)
                out.append(parsed)
                err_msg = str(parsed.get("error") or "").lower()
                if "429" in err_msg or "rate limit" in err_msg:
                    break
            return out

        return await self._with_live_session(_batch)

    async def search_catalog(
        self,
        query: str = "",
        city: str = "Bengaluru",
        address_id: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        dietary_preference: str = "veg",
        allergies: list[str] | None = None,
        appliances: list[str] | None = None,
        force_refresh: bool = False,
        include_monthly_essentials: bool = True,
    ) -> list[CandidateItem]:
        if self._is_live_ready():
            try:
                self.purge_expired_cache()
                loc_args = await self._resolve_location_args(
                    address_id=address_id,
                    latitude=latitude,
                    longitude=longitude,
                    city=city,
                )
                tool = "search_products" if self.channel == "instamart" else "search_menu"
                if query:
                    args: dict[str, Any] = {"query": query, **loc_args}
                    if self.channel == "food" and dietary_preference in {"veg", "jain"}:
                        args["vegFilter"] = 1
                    raw = await self._call_live_mcp(tool, args)
                    if raw.get("ok") and not raw.get("isError"):
                        return self._parse_live_payload(raw)
                    raise LiveMCPError(str(raw.get("error") or f"Live {self.channel} search failed."))

                loc_key = json.dumps(loc_args, sort_keys=True)
                allergy_sig = ",".join(sorted({str(a).strip().lower() for a in (allergies or []) if str(a).strip()}))
                app_sig = (
                    ",".join(sorted({str(a).strip().lower() for a in appliances if str(a).strip()}))
                    if appliances is not None
                    else "*"
                )
                constraint_key = f"{dietary_preference}|{allergy_sig}|{app_sig}|ess={int(include_monthly_essentials)}"
                cache_key = (loc_key, constraint_key)
                if force_refresh:
                    self._catalog_cache.pop(cache_key, None)
                else:
                    cached = self._catalog_cache.get(cache_key)
                    if cached is not None:
                        return cached[1]

                calls: list[tuple[str, dict[str, Any]]] = []
                for q in self._default_live_queries(
                    dietary_preference,
                    allergies=allergies,
                    appliances=appliances,
                    include_monthly_essentials=include_monthly_essentials,
                ):
                    args = {"query": q, **loc_args}
                    if self.channel == "food" and dietary_preference in {"veg", "jain"}:
                        args["vegFilter"] = 1
                    calls.append((tool, args))

                if self.channel == "instamart" and "addressId" in loc_args:
                    calls.append(("your_go_to_items", {"addressId": loc_args["addressId"]}))

                batch_results = await self._invoke_calls_batch(calls)
                deduped: dict[str, CandidateItem] = {}
                seen_semantic: set[tuple[str, str, str, float]] = set()
                last_error: str | None = None
                for raw in batch_results:
                    if raw.get("ok") and not raw.get("isError"):
                        for item in self._parse_live_payload(raw):
                            sem_key = (
                                item.channel,
                                re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", item.name.lower())).strip(),
                                re.sub(r"\s+", " ", item.pack_or_portion.lower()).strip(),
                                round(item.price_inr, 2),
                            )
                            if item.item_id not in deduped and sem_key not in seen_semantic:
                                deduped[item.item_id] = item
                                seen_semantic.add(sem_key)
                    elif raw.get("error"):
                        last_error = str(raw["error"])

                if deduped:
                    items_list = list(deduped.values())
                    self._catalog_cache[cache_key] = (time.time(), items_list)
                    return items_list

                raise LiveMCPError(
                    last_error
                    or f"Live Swiggy {self.channel} returned 0 matching items for {loc_args}."
                )
            except OAuthError:
                raise
            except Exception as exc:
                detail = _unwrap_exception_message(exc)
                if "429" in detail:
                    raise LiveMCPError(
                        f"Swiggy {self.channel} MCP rate-limited (HTTP 429). Please wait 1–2 minutes and retry."
                    ) from exc
                if "server returned an error response" in detail.lower():
                    raise LiveMCPError(
                        f"Swiggy {self.channel} MCP rejected the request (likely temporary HTTP 429 rate limit). Wait 1–2 minutes and retry."
                    ) from exc
                if not isinstance(exc, LiveMCPError):
                    raise LiveMCPError(f"Live Swiggy {self.channel} MCP error: {detail}") from exc
                raise

        items = self._load_mock_items()
        if query:
            q = query.strip().lower()
            filtered = [
                it for it in items
                if q in it.name.lower() or q in it.category.lower() or q in it.description.lower()
            ]
            return filtered or items
        return items

    @staticmethod
    def _diet_from_row(row: dict[str, Any]) -> str:
        if row.get("diet_classification"):
            return str(row["diet_classification"])

        raw_text = " ".join(
            str(row.get(k) or "")
            for k in ("displayName", "name", "description", "category", "restaurantName", "restaurant_name")
        )
        text = re.sub(r"[_-]+", " ", raw_text.lower())
        meat_kw = (
            "chicken", "chiken", "mutton", "lamb", "fish", "prawn", "shrimp", "tuna",
            "salmon", "bacon", "ham", "keema", "pepperoni", "turkey", "seafood", "meat",
        )
        egg_kw = ("egg", "eggs", "omelette", "omelet", "bhurji", "anda", "frittata")
        has_meat = any(re.search(rf"\b{k}s?\b", text) for k in meat_kw)
        has_egg = (
            "eggless" not in text
            and any(re.search(rf"\b{k}\b", text) for k in egg_kw)
        )

        veg_cls = str(row.get("vegClassifier") or "").upper()
        is_veg = row.get("isVeg")

        if veg_cls == "EGG":
            return "eggetarian"
        if veg_cls == "NON_VEG" or is_veg in (False, 0, "0", "false", "False"):
            if has_egg and not has_meat:
                return "eggetarian"
            return "non_veg"

        if has_meat:
            return "non_veg"
        if has_egg:
            return "eggetarian"

        # Explicit Jain or clean Jain-compatible Instamart staples (no onion/garlic/root veg)
        if "jain" in text or "no onion" in text or "without onion" in text:
            return "jain"

        non_jain_kw = (
            "onion", "garlic", "pyaz", "lehsun", "potato", "aloo", "ginger",
            "carrot", "beetroot", "radish", "mooli", "mushroom", "biryani", "tikka",
            "gravy", "masala", "curry", "sandwich", "burger", "pizza", "wrap", "bread",
        )
        is_explicit_veg = veg_cls == "VEG" or is_veg in (True, 1, "1", "true", "True")
        channel = str(row.get("channel") or "").lower()
        jain_staple_kw = (
            "paneer", "whey", "oats", "quinoa", "poha", "tofu", "soya",
            "chana", "sattu", "besan", "dal", "moong", "toor", "masoor",
            "rajma", "peanut", "almond", "walnut", "cashew", "makhana",
            "chia", "flax",
        )
        if is_explicit_veg and channel != "food":
            if any(k in text for k in jain_staple_kw) and not any(k in text for k in non_jain_kw):
                return "jain"
        return "veg"

    @staticmethod
    def _infer_live_metadata(
        name: str,
        description: str,
        category: str,
        channel: ItemChannel,
        price_inr: float,
        weight_g: float | None,
        diet_cls: str,
        brand_or_restaurant: str = "",
    ) -> dict[str, Any]:
        """Infer missing allergens, appliances, fridge, prep_time, and cap for live MCP items."""
        text = re.sub(r"[_-]+", " ", f"{name} {description} {category} {brand_or_restaurant}".lower())

        allergens: list[str] = []
        dairy_free = "dairy free" in text or "dairy-free" in text or "vegan" in text
        non_dairy_butter = any(
            k in text for k in ("peanut butter", "almond butter", "cashew butter", "nut butter", "cocoa butter")
        )
        has_butter = re.search(r"\bbutter\b", text) is not None and not non_dairy_butter
        dairy_kw = (
            "milk", "curd", "dahi", "yogurt", "yoghurt", "paneer", "cheese",
            "ghee", "whey", "lassi", "buttermilk", "chaas", "cream", "khoya",
            "malai", "makhani", "casein", "kheer",
        )
        if not dairy_free and (has_butter or any(re.search(rf"\b{k}\b", text) for k in dairy_kw)):
            allergens.append("dairy")

        gluten_free = "gluten free" in text or "gluten-free" in text
        gluten_kw = (
            "wheat", "atta", "maida", "bread", "roti", "chapati", "paratha",
            "naan", "kulcha", "pasta", "noodles", "vermicelli", "suji",
            "semolina", "rava", "biscuit", "cookie", "bun", "wrap",
            "sandwich", "burger", "roll", "rolls", "kati", "kathi",
            "frankie", "shawarma", "momo", "momos", "puri", "bhature",
            "pizza", "cheese burst", "thin crust", "crust", "calzone",
            "garlic bread", "subwich", "croissant", "muffin", "brownie",
            "cake", "waffle", "puff", "samosa", "kachori", "domino's",
            "dominos", "pizza hut",
        )
        if not gluten_free and any(re.search(rf"\b{k}\b", text) for k in gluten_kw):
            allergens.append("gluten")

        if any(re.search(rf"\b{k}\b", text) for k in ("soy", "soya", "tofu", "edamame", "tempeh")):
            allergens.append("soy")

        if any(re.search(rf"\b{k}s?\b", text) for k in ("peanut", "groundnut", "moongfali", "singdana")):
            allergens.append("peanut")

        egg_kw = ("egg", "eggs", "omelette", "omelet", "bhurji", "anda", "frittata", "mayo", "mayonnaise")
        if diet_cls == "eggetarian" or (
            "eggless" not in text and any(re.search(rf"\b{k}\b", text) for k in egg_kw)
        ):
            allergens.append("egg")

        fish_kw = ("fish", "rohu", "basa", "salmon", "tuna", "prawn", "shrimp", "seafood")
        if any(re.search(rf"\b{k}s?\b", text) for k in fish_kw):
            allergens.append("fish")

        if channel == "food":
            return {
                "allergens": allergens,
                "prep_time_min": 0,
                "appliance_options": [],
                "requires_fridge": False,
                "max_weekly_units": 4 if price_inr >= 150 else 6,
            }

        # Instamart cooking/fridge requirements
        prep_time = 0
        appliances: list[list[str]] = []
        requires_fridge = False
        is_essential = False

        non_dairy_butter_kw = ("peanut butter", "almond butter", "cashew butter", "nut butter", "cocoa butter")
        is_cooking_salt = (
            re.search(
                r"\b(salt|sendha\s+namak|kala\s+namak|black\s+salt|rock\s+salt|pink\s+salt|sea\s+salt|iodized\s+salt|namak)\b",
                text,
            )
            is not None
            and not any(
                k in text
                for k in ("salted", "chana", "peanut", "almond", "cashew", "chips", "popcorn", "butter", "namkeen", "lassi", "buttermilk")
            )
        )
        is_cooking_fat = (
            re.search(
                r"\b(butter|fat spread|margarine|table spread|cheese spread|chocolate spread|hazelnut spread|mayonnaise|cooking oil|sunflower oil|mustard oil|olive oil|groundnut oil|rice bran oil|soyabean oil|soybean oil|canola oil|coconut oil|sesame oil|gingelly oil|til oil|corn oil|vegetable oil|refined oil|edible oil|palmolein|vanaspati|ghee)\b",
                text,
            )
            is not None
            and not any(k in text for k in (*non_dairy_butter_kw, "buttermilk", "butter chicken", "butter paneer", "butter masala", "butterscotch"))
        )

        if is_cooking_salt:
            is_essential = True
            prep_time = 0
            appliances = []
            requires_fridge = False
        elif is_cooking_fat:
            is_essential = True
            prep_time = 0
            if "oil" in text:
                appliances = [["induction", "pan"], ["gas_stove", "pan"], ["induction", "pot"], ["gas_stove", "pot"]]
                requires_fridge = False
            else:
                appliances = []
                requires_fridge = ("butter" in text) or ("fat spread" in text) or ("margarine" in text)
        elif any(k in text for k in ("chicken", "mutton", "fish", "prawn", "meat", "fillet", "keema")):
            prep_time = 15
            appliances = [["induction", "pan"], ["gas_stove", "pan"], ["microwave"]]
            requires_fridge = True
        elif "egg" in allergens and "mayo" not in text:
            prep_time = 10
            appliances = [
                ["kettle"], ["induction", "pot"], ["gas_stove", "pot"],
                ["induction", "pan"], ["gas_stove", "pan"],
            ]
            requires_fridge = (weight_g or 0) >= 500
        elif "paneer" in text and "tofu" not in text:
            prep_time = 10
            appliances = [["induction", "pan"], ["gas_stove", "pan"], ["microwave"]]
            requires_fridge = True
        elif any(k in text for k in ("curd", "dahi", "yogurt", "yoghurt")) or (
            "milk" in text and not any(k in text for k in ("uht", "tetra", "powder", "shake", "oat"))
        ):
            prep_time = 0
            appliances = []
            requires_fridge = True
        elif "soya chunk" in text or "soya mini" in text or "soya granules" in text:
            prep_time = 12
            appliances = [["kettle"], ["induction", "pot"], ["gas_stove", "pot"]]
        elif any(k in text for k in ("oats", "poha", "muesli")):
            if "muesli" in text:
                prep_time = 0
            else:
                prep_time = 6
                appliances = [
                    ["kettle"], ["microwave"], ["induction", "pot"],
                    ["gas_stove", "pot"], ["induction", "pan"], ["gas_stove", "pan"],
                ]
        elif any(k in text for k in ("dal", "rajma", "chole", "quinoa", "besan")):
            prep_time = 15
            appliances = [["induction", "pot"], ["gas_stove", "pot"], ["kettle"]]

        if is_essential or any(k in text for k in ("soya sauce", "soy sauce", "vinegar", "ketchup")):
            max_units = 1
        elif (weight_g or 0) >= 900 or price_inr >= 500:
            max_units = 2
        elif (weight_g or 0) >= 400 or price_inr >= 250:
            max_units = 3
        else:
            max_units = 5

        return {
            "allergens": allergens,
            "prep_time_min": prep_time,
            "appliance_options": appliances,
            "requires_fridge": requires_fridge,
            "max_weekly_units": max_units,
            "is_essential": is_essential,
        }

    @staticmethod
    def _default_variant_price(row: dict[str, Any]) -> float | None:
        variants_v2 = row.get("variantsV2")
        if isinstance(variants_v2, dict):
            variants_v2 = variants_v2.get("variantGroups")
        if not isinstance(variants_v2, list):
            return None
        for group in variants_v2:
            if not isinstance(group, dict):
                continue
            vars_list = group.get("variations") or []
            for v in vars_list:
                if isinstance(v, dict) and v.get("default") == 1 and v.get("inStock", 1) != 0:
                    return _extract_numeric_price(v.get("price"))
            for v in vars_list:
                if isinstance(v, dict) and v.get("inStock", 1) != 0:
                    return _extract_numeric_price(v.get("price"))
        return None

    @staticmethod
    def _extract_default_food_variants(
        row: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Extract default Swiggy Food `variations` (legacy) or `variantsV2` selections."""
        legacy_vars: list[dict[str, Any]] = []
        v2_vars: list[dict[str, Any]] = []

        raw_v2 = row.get("variantsV2")
        if isinstance(raw_v2, dict):
            raw_v2 = raw_v2.get("variantGroups")
        if isinstance(raw_v2, list) and raw_v2:
            for group in raw_v2:
                if not isinstance(group, dict):
                    continue
                gid = group.get("groupId") or group.get("group_id")
                choices = [
                    v for v in (group.get("variations") or [])
                    if isinstance(v, dict) and v.get("inStock", 1) != 0
                ]
                if not choices or gid is None:
                    continue
                picked = next((v for v in choices if v.get("default") == 1), choices[0])
                vid = picked.get("id") or picked.get("variation_id") or picked.get("variationId")
                if vid is not None:
                    v2_vars.append({"group_id": gid, "variation_id": vid})
            return legacy_vars, v2_vars

        raw_legacy = row.get("variations")
        if isinstance(raw_legacy, list) and raw_legacy:
            # Food legacy format: list of variant groups or flat variant objects
            for entry in raw_legacy:
                if not isinstance(entry, dict):
                    continue
                if "variations" in entry and isinstance(entry["variations"], list):
                    gid = entry.get("group_id") or entry.get("groupId")
                    choices = [
                        v for v in entry["variations"]
                        if isinstance(v, dict) and v.get("inStock", 1) != 0
                    ]
                    if not choices or gid is None:
                        continue
                    picked = next((v for v in choices if v.get("default") == 1), choices[0])
                    vid = picked.get("id") or picked.get("variation_id") or picked.get("variationId")
                    if vid is not None:
                        legacy_vars.append({"group_id": gid, "variation_id": vid})
                else:
                    gid = entry.get("group_id") or entry.get("groupId")
                    vid = entry.get("variation_id") or entry.get("variationId") or entry.get("id")
                    if gid is not None and vid is not None and entry.get("inStock", 1) != 0:
                        legacy_vars.append({"group_id": gid, "variation_id": vid})
                        break
        return legacy_vars, v2_vars

    def _build_candidate_from_row(
        self,
        row: dict[str, Any],
        parent: dict[str, Any] | None = None,
    ) -> CandidateItem | None:
        base = parent or {}
        if row.get("inStock") == 0 or row.get("inStock") is False:
            return None
        if base.get("inStock") is False or base.get("isAvail") is False:
            return None

        name = row.get("displayName") or row.get("name") or base.get("displayName") or base.get("name")
        raw_price = (
            row.get("offerPrice")
            if row.get("offerPrice") is not None
            else row.get("price")
            if row.get("price") is not None
            else row.get("price_inr")
            if row.get("price_inr") is not None
            else row.get("mrp")
        )
        price_val = _extract_numeric_price(raw_price)
        if price_val is None:
            price_val = self._default_variant_price(row)
        if not name or price_val is None:
            return None

        if price_val > 2000 and row.get("priceInPaise"):
            price_val = round(price_val / 100.0, 2)

        pack = str(
            row.get("quantityDescription")
            or row.get("quantity")
            or row.get("pack_or_portion")
            or row.get("servingSize")
            or ("1 portion" if self.channel == "food" else "1 unit")
        )
        desc = str(row.get("description") or base.get("description") or "")
        nutrition = self.nutrition.extract(
            name=str(name),
            pack_or_portion=pack,
            description=desc,
        )
        merged_meta = {**base, **row, "channel": self.channel}
        diet_cls = self._diet_from_row(merged_meta)
        rest_id = row.get("restaurant_id") or row.get("restaurantId") or base.get("restaurant_id")
        spin_id = row.get("spinId")
        food_variants: list[dict[str, Any]] = []
        food_variants_v2: list[dict[str, Any]] = []
        if self.channel == "food":
            food_variants, food_variants_v2 = self._extract_default_food_variants(row)

        category_val = str(row.get("category") or base.get("category") or "general")
        brand_or_rest_val = str(
            row.get("brandName")
            or row.get("brand")
            or base.get("brand")
            or row.get("restaurantName")
            or row.get("restaurant_name")
            or row.get("brand_or_restaurant")
            or ""
        )
        inferred = self._infer_live_metadata(
            name=str(name),
            description=desc,
            category=category_val,
            channel=self.channel,
            price_inr=max(1.0, price_val),
            weight_g=nutrition.parsed_weight_g,
            diet_cls=diet_cls,
            brand_or_restaurant=brand_or_rest_val,
        )
        if inferred.get("is_essential") and category_val == "general":
            category_val = "cooking_essential"
        explicit_allergens = row.get("allergens") if "allergens" in row else base.get("allergens")
        explicit_appliances = (
            row.get("appliance_options")
            if "appliance_options" in row
            else base.get("appliance_options")
        )
        explicit_prep = row.get("prep_time_min") if "prep_time_min" in row else base.get("prep_time_min")
        explicit_fridge = (
            row.get("requires_fridge")
            if "requires_fridge" in row
            else base.get("requires_fridge")
        )
        explicit_max_units = row.get("max_weekly_units")

        return CandidateItem(
            item_id=str(
                row.get("skuId")
                or row.get("menu_item_id")
                or row.get("id")
                or row.get("item_id")
                or base.get("productId")
                or uuid.uuid4().hex[:8]
            ),
            name=str(name),
            channel=self.channel,
            category=category_val,
            brand_or_restaurant=str(
                row.get("brandName")
                or row.get("brand")
                or base.get("brand")
                or row.get("restaurantName")
                or row.get("restaurant_name")
                or row.get("brand_or_restaurant")
                or ""
            ),
            pack_or_portion=pack,
            price_inr=max(1.0, price_val),
            diet_classification=diet_cls,  # type: ignore[arg-type]
            allergens=explicit_allergens if explicit_allergens is not None else inferred["allergens"],
            prep_time_min=int(explicit_prep) if explicit_prep is not None else inferred["prep_time_min"],
            appliance_options=(
                explicit_appliances
                if explicit_appliances is not None
                else inferred["appliance_options"]
            ),
            requires_fridge=(
                bool(explicit_fridge)
                if explicit_fridge is not None
                else inferred["requires_fridge"]
            ),
            servings_per_unit=int(row.get("servings_per_unit", 1)),
            max_weekly_units=(
                int(explicit_max_units)
                if explicit_max_units is not None
                else inferred["max_weekly_units"]
            ),
            nutrition=nutrition,
            description=desc,
            restaurant_id=str(rest_id) if rest_id else None,
            spin_id=str(spin_id) if spin_id else None,
            food_variants=food_variants,
            food_variants_v2=food_variants_v2,
        )

    def _parse_live_payload(self, raw: dict[str, Any]) -> list[CandidateItem]:
        """Parse Swiggy /im `search_products` (with variations) and /food `search_menu` envelopes."""
        data = raw.get("data")
        rows: list[dict[str, Any]] = []
        if isinstance(data, dict):
            if isinstance(data.get("products"), list):
                rows = data["products"]
            elif isinstance(data.get("items"), list):
                rows = data["items"]
            elif isinstance(data.get("menuSearch"), dict) and isinstance(
                data["menuSearch"].get("items"), list
            ):
                rows = data["menuSearch"]["items"]
        elif isinstance(data, list):
            rows = data

        if not rows and raw.get("content"):
            return self._try_parse_live_items(raw["content"])

        parsed_items: list[CandidateItem] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            variations = row.get("variations")
            looks_like_instamart_skus = (
                self.channel == "instamart"
                or (
                    isinstance(variations, list)
                    and any(
                        isinstance(v, dict) and ("skuId" in v or "spinId" in v)
                        for v in variations
                    )
                )
            )
            if isinstance(variations, list) and variations and looks_like_instamart_skus:
                for var in variations:
                    if isinstance(var, dict):
                        if var.get("isInStockAndAvailable") is False:
                            continue
                        item = self._build_candidate_from_row(var, parent=row)
                        if item is not None:
                            parsed_items.append(item)
                continue

            item = self._build_candidate_from_row(row)
            if item is not None:
                parsed_items.append(item)
        return parsed_items

    def _try_parse_live_items(self, content_blocks: list[str]) -> list[CandidateItem]:
        parsed_items: list[CandidateItem] = []
        for block in content_blocks:
            try:
                data = json.loads(block)
            except Exception:
                continue
            if isinstance(data, dict):
                unwrapped = {"ok": True, "data": _merge_envelope(data), "content": []}
                parsed_items.extend(self._parse_live_payload(unwrapped))
            elif isinstance(data, list):
                parsed_items.extend(
                    self._parse_live_payload({"ok": True, "data": data, "content": []})
                )
        return parsed_items

    async def sync_cart(
        self,
        items: list[CartSyncItem],
        verify_checkout: bool = True,
        address_id: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> dict[str, Any]:
        channel_items = [it for it in items if it.channel == self.channel]
        subtotal = round(sum(it.unit_price_inr * it.quantity for it in channel_items), 2)
        if not channel_items:
            return {
                "cart_id": None,
                "verified_total_inr": 0.0,
                "checkout_ready": True,
                "live_mutation_executed": False,
                "mode": "live" if self._is_live_ready() else "mock",
                "detail": f"No {self.channel} items to sync.",
            }

        if self._is_live_ready():
            addr_id = await self.resolve_address_id(address_id)
            enable_mutation = _env_bool("ENABLE_LIVE_CART_MUTATION", False)
            verified_total = subtotal
            cart_id = f"live_{self.channel}_{uuid.uuid4().hex[:8]}"

            if enable_mutation:
                skipped_other_restaurants = 0
                synced_rest_name: str | None = None
                if self.channel == "instamart":
                    tool = "update_cart"
                    payload: dict[str, Any] = {
                        "items": [
                            {
                                "spinId": it.spin_id or it.item_id,
                                **({"skuId": it.item_id} if it.item_id else {}),
                                "quantity": it.quantity,
                            }
                            for it in channel_items
                        ]
                    }
                    if addr_id:
                        payload["selectedAddressId"] = addr_id
                    elif latitude is not None and longitude is not None:
                        payload["latitude"] = latitude
                        payload["longitude"] = longitude
                    else:
                        lat, lng = CITY_COORDS["bengaluru"]
                        payload["latitude"] = lat
                        payload["longitude"] = lng
                else:
                    tool = "update_food_cart"
                    rest_id = next((it.restaurant_id for it in channel_items if it.restaurant_id), None)
                    rest_name = next((it.restaurant_name for it in channel_items if it.restaurant_name), None)
                    synced_rest_name = rest_name or rest_id
                    scoped = [
                        it for it in channel_items if not rest_id or it.restaurant_id == rest_id
                    ]
                    skipped_other_restaurants = len(channel_items) - len(scoped)
                    if not rest_id:
                        raise LiveMCPError(
                            "Swiggy Food update_food_cart requires a restaurantId on planned Food items."
                        )
                    cart_items_payload: list[dict[str, Any]] = []
                    for it in scoped:
                        entry: dict[str, Any] = {
                            "menu_item_id": it.item_id,
                            "quantity": it.quantity,
                        }
                        if it.food_variants:
                            entry["variants"] = it.food_variants
                        elif it.food_variants_v2:
                            entry["variantsV2"] = it.food_variants_v2
                        cart_items_payload.append(entry)

                    payload = {
                        "restaurantId": rest_id,
                        "cartItems": cart_items_payload,
                        **({"restaurantName": rest_name} if rest_name else {}),
                    }
                    if addr_id:
                        payload["addressId"] = addr_id
                    elif latitude is not None and longitude is not None:
                        payload["latitude"] = latitude
                        payload["longitude"] = longitude
                    else:
                        lat, lng = CITY_COORDS["bengaluru"]
                        payload["latitude"] = lat
                        payload["longitude"] = lng

                calls: list[tuple[str, dict[str, Any]]] = [(tool, payload)]
                # Instamart verifies via get_cart; Swiggy Food update_food_cart already returns cart pricing
                # and explicitly instructs not to follow up with get_food_cart unless needed.
                if verify_checkout and self.channel == "instamart":
                    calls.append(("get_cart", {}))

                try:
                    batch = await self._invoke_calls_batch(calls)
                except OAuthError:
                    raise
                except Exception as exc:
                    detail = _unwrap_exception_message(exc)
                    raise LiveMCPError(f"Swiggy {self.channel} cart sync error: {detail}") from exc

                upd_res = batch[0]
                if not upd_res.get("ok") or upd_res.get("isError"):
                    raise LiveMCPError(
                        str(upd_res.get("error") or f"Swiggy {self.channel} {tool} failed.")
                    )

                extracted_total, extracted_id = _extract_cart_total_and_id(upd_res)
                if len(batch) > 1 and batch[1].get("ok"):
                    t2, id2 = _extract_cart_total_and_id(batch[1])
                    if t2 is not None:
                        extracted_total = t2
                    if id2:
                        extracted_id = id2
                elif self.channel == "food" and verify_checkout and extracted_total is None and addr_id:
                    cart_res = await self.get_live_cart(address_id=addr_id)
                    if cart_res.get("ok"):
                        t2, id2 = _extract_cart_total_and_id(cart_res)
                        if t2 is not None:
                            extracted_total = t2
                        if id2:
                            extracted_id = id2

                if extracted_total is not None:
                    verified_total = extracted_total
                if extracted_id:
                    cart_id = extracted_id

                synced_count = len(channel_items) - skipped_other_restaurants
                extra = (
                    f" ({skipped_other_restaurants} item(s) from other restaurants skipped; Swiggy Food cart supports 1 restaurant at a time)"
                    if skipped_other_restaurants > 0
                    else ""
                )
                rest_label = f" ({synced_rest_name})" if synced_rest_name else ""
                return {
                    "cart_id": cart_id,
                    "verified_total_inr": verified_total,
                    "checkout_ready": verify_checkout,
                    "live_mutation_executed": True,
                    "mode": "live",
                    "detail": f"Filled live Swiggy {self.channel} cart{rest_label} with {synced_count} item(s) via {self.endpoint_url} (INR {verified_total:.2f}).{extra}",
                }

            # Read-only safe verification mode (matches swiggy-mcp-explorer safety guard)
            live_cart_note = ""
            if verify_checkout:
                cart_res = await self.get_live_cart(address_id=addr_id)
                if cart_res.get("ok"):
                    extracted_total, extracted_id = _extract_cart_total_and_id(cart_res)
                    if extracted_id:
                        cart_id = extracted_id
                    if extracted_total is not None:
                        live_cart_note = f" Existing Swiggy {self.channel} cart total: INR {extracted_total:.2f}."
            return {
                "cart_id": cart_id,
                "verified_total_inr": subtotal,
                "checkout_ready": True,
                "live_mutation_executed": False,
                "mode": "live",
                "detail": (
                    f"Read-only checkout verification (ENABLE_LIVE_CART_MUTATION=false): "
                    f"{len(channel_items)} planned {self.channel} line items (INR {subtotal:.2f}); "
                    f"live Swiggy cart not mutated.{live_cart_note}"
                ),
            }

        return {
            "cart_id": f"mock_{self.channel}_{uuid.uuid4().hex[:8]}",
            "verified_total_inr": subtotal,
            "checkout_ready": verify_checkout,
            "live_mutation_executed": False,
            "mode": "mock",
            "detail": f"Mock synced {len(channel_items)} {self.channel} line items (INR {subtotal:.2f}).",
        }


class SwiggyInstamartClient(BaseSwiggyMCPClient):
    def __init__(self, db_path: Path | str | None = None, **kwargs: Any) -> None:
        super().__init__(
            channel="instamart",
            endpoint_url=os.getenv("SWIGGY_IM_MCP_URL", "https://mcp.swiggy.com/im"),
            db_path=db_path,
            **kwargs,
        )


class SwiggyFoodClient(BaseSwiggyMCPClient):
    def __init__(self, db_path: Path | str | None = None, **kwargs: Any) -> None:
        super().__init__(
            channel="food",
            endpoint_url=os.getenv("SWIGGY_FOOD_MCP_URL", "https://mcp.swiggy.com/food"),
            db_path=db_path,
            **kwargs,
        )


class SwiggyMCPGateway:
    """Unified gateway orchestrating separate /im and /food MCP clients."""

    def __init__(self, db_path: Path | str | None = None, **kwargs: Any) -> None:
        shared_oauth = kwargs.pop("oauth_manager", None) or OAuth2PKCEClient()
        self.oauth = shared_oauth
        self.instamart = SwiggyInstamartClient(
            db_path=db_path, oauth_manager=shared_oauth, **kwargs
        )
        self.food = SwiggyFoodClient(
            db_path=db_path, oauth_manager=shared_oauth, **kwargs
        )

    @property
    def mode(self) -> str:
        if self.instamart._is_live_ready() or self.food._is_live_ready():
            return "live"
        return "mock"

    async def list_addresses(
        self,
        page: int = 1,
        page_size: int = 10,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> AddressListResponse:
        client = self.instamart if self.instamart._is_live_ready() or not self.food._is_live_ready() else self.food
        payload = await client.get_addresses_payload(
            page=page,
            page_size=page_size,
            latitude=latitude,
            longitude=longitude,
        )
        raw_list = payload.get("addresses") or []
        options: list[AddressOption] = []
        for a in raw_list:
            if not isinstance(a, dict) or not a.get("id"):
                continue
            options.append(
                AddressOption(
                    id=str(a["id"]),
                    label=str(a.get("addressTag") or a.get("addressCategory") or a.get("label") or "Saved"),
                    address_line=str(a.get("addressLine") or ""),
                    category=str(a.get("addressCategory") or ""),
                )
            )
        resolution = payload.get("resolution") or {}
        default_id = resolution.get("defaultAddressId") if isinstance(resolution, dict) else None
        pagination = payload.get("pagination") or {}
        has_more = bool(pagination.get("hasMore")) if isinstance(pagination, dict) else False
        return AddressListResponse(
            mcp_mode=self.mode,  # type: ignore[arg-type]
            addresses=options,
            default_address_id=str(default_id) if default_id else (options[0].id if options else None),
            has_more=has_more,
            page=page,
        )

    def purge_expired_caches(self) -> int:
        return self.instamart.purge_expired_cache() + self.food.purge_expired_cache()

    async def fetch_candidates(
        self,
        channel_mode: ChannelMode,
        city: str = "Bengaluru",
        address_id: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        dietary_preference: str = "veg",
        allergies: list[str] | None = None,
        appliances: list[str] | None = None,
        force_refresh: bool = False,
        include_monthly_essentials: bool = True,
    ) -> list[CandidateItem]:
        resolved_addr = address_id
        resolved_lat = latitude
        resolved_lng = longitude
        if self.mode == "live" and resolved_addr is None and (resolved_lat is None or resolved_lng is None):
            if channel_mode == "food_only":
                resolver = self.food
            else:
                resolver = self.instamart if self.instamart._is_live_ready() else self.food
            resolved_addr = await resolver.resolve_address_id(None)
            if not resolved_addr:
                resolved_lat, resolved_lng = CITY_COORDS.get(city.strip().lower(), (12.9716, 77.5946))

        tasks: list[Awaitable[list[CandidateItem]]] = []
        if channel_mode in {"instamart_only", "hybrid"}:
            tasks.append(
                self.instamart.search_catalog(
                    city=city,
                    address_id=resolved_addr,
                    latitude=resolved_lat,
                    longitude=resolved_lng,
                    dietary_preference=dietary_preference,
                    allergies=allergies,
                    appliances=appliances,
                    force_refresh=force_refresh,
                    include_monthly_essentials=include_monthly_essentials,
                )
            )
        if channel_mode in {"food_only", "hybrid"}:
            tasks.append(
                self.food.search_catalog(
                    city=city,
                    address_id=resolved_addr,
                    latitude=resolved_lat,
                    longitude=resolved_lng,
                    dietary_preference=dietary_preference,
                    allergies=allergies,
                    appliances=appliances,
                    force_refresh=force_refresh,
                )
            )
        candidates: list[CandidateItem] = []
        if self.mode == "live":
            for idx, coro in enumerate(tasks):
                if idx > 0:
                    await asyncio.sleep(0.5)
                candidates.extend(await coro)
            return candidates
        batches = await asyncio.gather(*tasks)
        for batch in batches:
            candidates.extend(batch)
        return candidates

    async def sync_and_verify(
        self,
        items: list[CartSyncItem],
        verify_checkout: bool = True,
        fees_and_taxes_inr: float = 0.0,
        address_id: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> CartSyncResponse:
        im_res = await self.instamart.sync_cart(
            items,
            verify_checkout=verify_checkout,
            address_id=address_id,
            latitude=latitude,
            longitude=longitude,
        )
        fd_res = await self.food.sync_cart(
            items,
            verify_checkout=verify_checkout,
            address_id=address_id,
            latitude=latitude,
            longitude=longitude,
        )
        fees = round(max(0.0, fees_and_taxes_inr), 2)
        grand_total = round(
            im_res["verified_total_inr"] + fd_res["verified_total_inr"] + fees, 2
        )
        mode = "live" if (im_res["mode"] == "live" or fd_res["mode"] == "live") else "mock"
        details = [im_res["detail"], fd_res["detail"]]
        if fees > 0:
            details.append(f"Included checkout fees & taxes: INR {fees:.2f}.")
        return CartSyncResponse(
            synced=True,
            mcp_mode=mode,  # type: ignore[arg-type]
            instamart_cart_id=im_res["cart_id"],
            food_cart_id=fd_res["cart_id"],
            instamart_verified_total_inr=im_res["verified_total_inr"],
            food_verified_total_inr=fd_res["verified_total_inr"],
            grand_verified_total_inr=grand_total,
            checkout_ready=bool(im_res["checkout_ready"] and fd_res["checkout_ready"]),
            live_mutation_executed=bool(
                im_res.get("live_mutation_executed") or fd_res.get("live_mutation_executed")
            ),
            details=details,
        )

    def resolve_item_protein(self, sync_item: CartSyncItem) -> float:
        """Resolve per-unit protein_g for a CartSyncItem from payload, mock DB, or extractor."""
        if sync_item.protein_g is not None:
            return sync_item.protein_g
        with get_connection(self.instamart.db_path) as conn:
            row = conn.execute(
                "SELECT name, pack_or_portion, description FROM mock_catalog_items WHERE item_id = ?",
                (sync_item.item_id,),
            ).fetchone()
        if row is not None:
            breakdown = self.instamart.nutrition.extract(
                name=row["name"],
                pack_or_portion=row["pack_or_portion"],
                description=row["description"],
            )
            return breakdown.protein_g
        breakdown = self.instamart.nutrition.extract(
            name=sync_item.name,
            pack_or_portion="1 unit",
        )
        return breakdown.protein_g
