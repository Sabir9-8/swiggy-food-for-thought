"""Swiggy Instamart (/im) and Food (/food) MCP client with 6-query priority tiers."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx

from app.auth import SwiggyOAuthManager, redact_secrets
from app.config import Settings, get_settings
from app.models import CatalogItem, StudentIntake
from app.nutrition import NutritionResolver
from app.sqlite_utils import connect_sqlite
from app.taxonomy import count_egg_units, extract_weight_grams, normalize_protein_bucket
from app.telemetry import parse_retry_after_ms, record_mcp_response
from data.seed_nutrition import MOCK_CATALOG

logger = logging.getLogger(__name__)


class MCPAuthRequiredError(PermissionError):
    """Raised when live MCP requires OAuth sign-in."""

    def __init__(self, message: str, login_url: str) -> None:
        super().__init__(message)
        self.login_url = login_url


class MCPToolError(RuntimeError):
    """Raised on JSON-RPC / MCP tool errors with secrets redacted."""

    def __init__(self, tool: str, message: str, payload: Any = None) -> None:
        super().__init__(redact_secrets(f"MCP tool '{tool}' failed: {message}"))
        self.tool = tool
        self.payload = payload


def _has_cooking_capability(appliances: list[str], max_cook_minutes: int) -> bool:
    if max_cook_minutes <= 0:
        return False
    app_set = {a.strip().lower() for a in appliances}
    return bool(app_set & {"induction", "stove", "gas", "pan", "pot", "kettle", "microwave"})


def _default_live_queries(intake: StudentIntake, max_queries: int = 6) -> list[str]:
    """Locked 3-tier priority query generator capped at max_queries (default 6).

    Prevents broadly reordering soya chunks/tofu ahead of core Tier 1/2 anchors:
    - Tier 1: Diet protein anchors (curd if fridge + no dairy allergy; eggs/chicken for allowed diets).
    - Tier 2: Seasoning & cooking fat (`salt`, `butter`/`cooking oil`) when cooking enabled.
    - Tier 3: Plant protein staples (`soya chunks` / `tofu` / `dal`).
    """
    app_set = {a.strip().lower() for a in intake.appliances}
    has_fridge = "fridge" in app_set
    can_cook = _has_cooking_capability(intake.appliances, intake.max_cook_minutes_per_day)

    allergies = {a.strip().lower() for a in intake.allergies}
    no_dairy = not (allergies & {"dairy", "lactose", "milk"})
    no_egg = not (allergies & {"egg", "eggs"})
    no_soy = not (allergies & {"soy", "soya"})

    tier1: list[str] = []
    tier2: list[str] = []
    tier3: list[str] = []

    # Tier 1: Diet protein anchors
    if intake.diet == "non_veg":
        if no_egg:
            tier1.append("eggs")
        if has_fridge and can_cook:
            tier1.append("chicken")
        if has_fridge and no_dairy:
            tier1.append("curd")
    elif intake.diet == "egg":
        if no_egg:
            tier1.append("eggs")
        if has_fridge and no_dairy:
            tier1.append("curd")
    elif intake.diet in {"veg", "jain"}:
        if has_fridge and no_dairy:
            tier1.append("curd")
            tier1.append("paneer")
    elif intake.diet == "vegan":
        if has_fridge and no_soy:
            tier1.append("tofu")
        tier1.append("roasted chana")

    # Tier 2: Salt + butter / cooking oil when cooking enabled
    if can_cook:
        tier2.append("salt")
        if has_fridge and no_dairy and intake.diet != "vegan":
            tier2.append("cooking oil")
            tier2.append("butter")
        else:
            tier2.append("cooking oil")

    # Tier 3: Soya chunks / tofu / dal (never evicts Tier 1 or core Tier 2!)
    if no_soy:
        if can_cook:
            tier3.append("soya chunks")
        if has_fridge:
            tier3.append("tofu")
    if can_cook:
        tier3.append("moong dal")
    else:
        tier3.append("roasted chana")

    ordered: list[str] = []
    seen: set[str] = set()
    # Keep Tier 1 first, then at least `salt` + 1 cooking fat from Tier 2, then Tier 3
    for q in (*tier1, *tier2[:2], *tier3, *tier2[2:]):
        norm = q.strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            ordered.append(norm)
        if len(ordered) >= max_queries:
            break
    return ordered


class SwiggyMCPClient:
    """Unified client supporting Mock mode (tests/dev) and Live Swiggy MCP mode."""

    def __init__(
        self,
        settings: Settings | None = None,
        oauth: SwiggyOAuthManager | None = None,
        nutrition: NutritionResolver | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.oauth = oauth or SwiggyOAuthManager(self.settings)
        self.nutrition = nutrition or NutritionResolver(self.settings)
        self._shared_http_client: httpx.AsyncClient | None = http_client
        self._owns_http_client: bool = http_client is None
        self._rpc_id = 0
        self._sessions: dict[str, str] = {}
        self._rate_limit_until: float = 0.0
        self._rate_limit_until_by_url: dict[str, float] = {}
        self._in_flight: dict[str, asyncio.Task[Any]] = {}
        self._ensure_mcp_cache()

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._shared_http_client is None or self._shared_http_client.is_closed:
            self._shared_http_client = httpx.AsyncClient(
                timeout=20.0,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
            self._owns_http_client = True
        return self._shared_http_client

    async def aclose(self) -> None:
        """Close the client-owned persistent HTTP pool cleanly."""
        if self._owns_http_client and self._shared_http_client is not None and not self._shared_http_client.is_closed:
            await self._shared_http_client.aclose()

    def _in_rate_limit_cooldown(self, endpoint_url: str | None = None) -> bool:
        now = time.monotonic()
        if endpoint_url:
            return now < max(self._rate_limit_until, self._rate_limit_until_by_url.get(endpoint_url, 0.0))
        max_url_until = max(self._rate_limit_until_by_url.values(), default=0.0)
        return now < max(self._rate_limit_until, max_url_until)

    def _note_rate_limited(self, cooldown_seconds: float = 60.0, endpoint_url: str | None = None) -> None:
        until = time.monotonic() + cooldown_seconds
        if endpoint_url:
            self._rate_limit_until_by_url[endpoint_url] = max(
                self._rate_limit_until_by_url.get(endpoint_url, 0.0),
                until,
            )
        else:
            self._rate_limit_until = max(self._rate_limit_until, until)

    def _ensure_mcp_cache(self) -> None:
        with connect_sqlite(self.settings.nutrition_db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mcp_response_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def _cache_get(self, key: str, *, allow_stale: bool = False) -> Any | None:
        now = time.time()
        with connect_sqlite(self.settings.nutrition_db_path) as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM mcp_response_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        raw_json, expires_at = row
        if not allow_stale and now > float(expires_at):
            return None
        try:
            parsed = json.loads(raw_json)
        except Exception:
            return None
        # Never serve poisoned MCP error envelopes from cache
        if isinstance(parsed, dict) and parsed.get("success") is False:
            return None
        return parsed

    def _cache_set(self, key: str, payload: Any, ttl_seconds: int) -> None:
        # Never cache MCP error envelopes (e.g. HTTP 200 with {"success": false, "error": ...})
        if isinstance(payload, dict) and payload.get("success") is False:
            logger.debug("Skipping mcp_response_cache write for error payload on %s", key)
            return
        now = time.time()
        with connect_sqlite(self.settings.nutrition_db_path) as conn:
            conn.execute(
                """
                INSERT INTO mcp_response_cache (cache_key, payload_json, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (key, json.dumps(payload), now, now + ttl_seconds),
            )
            conn.commit()

    def clear_address_cache(self) -> int:
        """Invalidate cached Swiggy addresses and MCP session IDs when accounts change."""
        self._sessions.clear()
        with connect_sqlite(self.settings.nutrition_db_path) as conn:
            cur = conn.execute(
                "DELETE FROM mcp_response_cache WHERE cache_key = 'real_addresses_v1' OR cache_key LIKE 'real_addresses_v2::%'"
            )
            conn.commit()
            return cur.rowcount

    @staticmethod
    def _parse_mcp_response(resp: httpx.Response) -> dict[str, Any]:
        ctype = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in ctype:
            # Parse SSE lines and return the last JSON-RPC data payload
            import json as _json

            last_obj: dict[str, Any] | None = None
            for line in resp.text.splitlines():
                stripped = line.strip()
                if stripped.startswith("data:"):
                    raw_json = stripped[5:].strip()
                    if raw_json and raw_json != "[DONE]":
                        try:
                            parsed = _json.loads(raw_json)
                            if isinstance(parsed, dict):
                                last_obj = parsed
                        except Exception:
                            continue
            if last_obj is not None:
                return last_obj
            raise ValueError(f"Empty SSE response from MCP server: {redact_secrets(resp.text[:300])}")
        return resp.json()

    def _require_auth_header(self) -> dict[str, str]:
        tok = self.oauth.load_token()
        if not tok or not tok.access_token:
            login = self.oauth.build_authorization_url()["authorization_url"]
            raise MCPAuthRequiredError("Swiggy MCP authentication required.", login_url=login)
        return {"Authorization": f"Bearer {tok.access_token}"}

    async def call_tool(
        self,
        endpoint_url: str,
        tool_name: str,
        arguments: dict[str, Any],
        http_client: httpx.AsyncClient | None = None,
    ) -> Any:
        """Invoke an MCP JSON-RPC 2.0 tool with automatic single token refresh on 401 / -32001."""
        self._rpc_id += 1
        rpc_body = {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        client = http_client or self._get_http_client()
        for attempt in range(2):
            headers = {
                **self._require_auth_header(),
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
            if endpoint_url in self._sessions:
                headers["Mcp-Session-Id"] = self._sessions[endpoint_url]
            t0 = time.perf_counter()
            resp = await client.post(endpoint_url, json=rpc_body, headers=headers)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            retry_after_ms = parse_retry_after_ms(
                resp.headers.get("retry-after") or resp.headers.get("Retry-After")
            )
            record_mcp_response(
                self.settings.nutrition_db_path,
                endpoint_url=endpoint_url,
                tool_name=tool_name,
                status_code=resp.status_code,
                latency_ms=latency_ms,
                retry_after_ms=retry_after_ms,
                reason=(f"HTTP {resp.status_code}" if resp.status_code >= 400 else None),
                jsonl_path=self.settings.telemetry_jsonl_path,
            )
            session_id = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
            if session_id:
                self._sessions[endpoint_url] = session_id
            if resp.status_code == 401 and attempt == 0:
                await self.oauth.refresh_access_token(client)
                continue
            if resp.status_code == 401:
                login = self.oauth.build_authorization_url()["authorization_url"]
                raise MCPAuthRequiredError("Swiggy MCP session expired.", login_url=login)
            if resp.status_code == 429 and attempt == 0:
                await asyncio.sleep(1.5)
                continue
            if resp.status_code >= 400:
                safe_text = redact_secrets(resp.text)
                logger.warning("MCP HTTP error on %s (%s): %s", tool_name, resp.status_code, safe_text)
                raise MCPToolError(tool_name, f"HTTP {resp.status_code}: {safe_text}", payload=safe_text)

            data = self._parse_mcp_response(resp)
            if "error" in data and data["error"]:
                err = data["error"]
                code = err.get("code")
                if code == -32001 and attempt == 0:
                    await self.oauth.refresh_access_token(client)
                    continue
                safe_err = redact_secrets(str(err))
                logger.warning("MCP JSON-RPC error on %s: %s", tool_name, safe_err)
                if code == -32001:
                    login = self.oauth.build_authorization_url()["authorization_url"]
                    raise MCPAuthRequiredError("Swiggy MCP authentication expired.", login_url=login)
                raise MCPToolError(tool_name, safe_err, payload=err)
            return data.get("result")
        raise MCPToolError(tool_name, "Exhausted authentication retry.")

    @staticmethod
    def _unwrap_tool_result(result: Any) -> Any:
        """Unwrap MCP tools/call `content: [{type: 'text', text: '<json>'}]` envelopes."""
        import json as _json

        if isinstance(result, dict):
            if "structuredContent" in result and result["structuredContent"] is not None:
                return result["structuredContent"]
            content = result.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        txt = str(block.get("text") or "").strip()
                        if txt.startswith("{") or txt.startswith("["):
                            try:
                                return _json.loads(txt)
                            except Exception:
                                continue
        return result

    async def get_addresses(self) -> list[dict[str, Any]]:
        """Return real Swiggy addresses in live mode. Never falls back to mock addresses when USE_MOCK_MCP=false."""
        if self.settings.use_mock_mcp:
            return [
                {
                    "addressId": "mock_addr_pg_koramangala",
                    "label": "Mock PG - Koramangala 4th Block",
                    "addressLine": "Hostel Demo Address (Mock MCP Mode)",
                    "city": "Bengaluru",
                    "is_mock": True,
                }
            ]

        tok = self.oauth.load_token()
        account_scope = (tok.account_key if tok and tok.account_key else "anon")
        cache_key = f"real_addresses_v2::{account_scope}"
        cached = self._cache_get(cache_key)
        if isinstance(cached, list) and cached:
            return cached

        try:
            raw_result = await self.call_tool(self.settings.swiggy_im_mcp_url, "get_addresses", {})
        except MCPToolError as exc:
            if "429" in str(exc):
                stale = self._cache_get(cache_key, allow_stale=True)
                if isinstance(stale, list) and stale:
                    logger.info("Serving cached real Swiggy addresses during temporary 429.")
                    return stale
            raise

        result = self._unwrap_tool_result(raw_result)
        addresses: list[dict[str, Any]] = []
        if isinstance(result, dict):
            found = (
                result.get("addresses")
                or result.get("data")
                or (result.get("result", {}).get("addresses") if isinstance(result.get("result"), dict) else None)
                or []
            )
            if isinstance(found, list):
                addresses = found
        elif isinstance(result, list):
            addresses = result
        if addresses:
            self._cache_set(cache_key, addresses, ttl_seconds=1800)
        return addresses

    def _mock_catalog_items(self) -> list[CatalogItem]:
        return [CatalogItem(**entry) for entry in MOCK_CATALOG]

    def _infer_live_metadata(self, name: str, source: str, veg_hint: bool | None = None, veg_classifier: str = "") -> dict[str, Any]:
        """Infer storage kind, category, protein bucket, diet tags, allergens, and appliances for live SKUs."""
        from app.taxonomy import (
            DAIRY_REGEX,
            EGG_REGEX,
            FISH_REGEX,
            FRUIT_REGEX,
            GRAIN_REGEX,
            JAIN_FORBIDDEN_REGEX,
            MEAT_REGEX,
            PANTRY_SEASONING_REGEX,
            PEANUT_REGEX,
            SHELLFISH_REGEX,
            SOYA_ITEM_REGEX,
            SOY_REGEX,
            SPREAD_NUT_REGEX,
            STRICT_GLUTEN_REGEX,
            TREE_NUT_REGEX,
            VEGGIE_REGEX,
        )

        low = (name or "").lower()
        allergens: list[str] = []
        if DAIRY_REGEX.search(name):
            allergens.append("dairy")
        if EGG_REGEX.search(name):
            allergens.append("egg")
        if SOY_REGEX.search(name):
            allergens.append("soy")
        if STRICT_GLUTEN_REGEX.search(name):
            allergens.append("gluten")
        if PEANUT_REGEX.search(name):
            allergens.append("peanut")
        if TREE_NUT_REGEX.search(name):
            allergens.append("tree_nuts")
        if FISH_REGEX.search(name):
            allergens.append("fish")
        if SHELLFISH_REGEX.search(name):
            allergens.append("shellfish")

        is_egg = bool(EGG_REGEX.search(name))
        is_meat = bool(MEAT_REGEX.search(name))
        is_fish = bool(FISH_REGEX.search(name))
        is_dairy = bool(DAIRY_REGEX.search(name))
        is_non_veg_flag = (veg_hint is False) or ("NON_VEG" in veg_classifier.upper())

        if is_meat or is_fish or (is_non_veg_flag and not is_egg):
            diet_tags = ["non_veg"]
        elif is_egg:
            diet_tags = ["egg", "non_veg"]
        elif is_dairy:
            diet_tags = ["veg", "egg", "non_veg"]
            if not JAIN_FORBIDDEN_REGEX.search(name):
                diet_tags.append("jain")
        else:
            diet_tags = ["veg", "egg", "non_veg", "vegan"]
            if not JAIN_FORBIDDEN_REGEX.search(name):
                diet_tags.append("jain")

        if source == "food":
            return {
                "storage_kind": "food_topup",
                "protein_bucket": "eggs" if is_egg and not is_meat else "food_meal",
                "category_group": "food_meals",
                "required_appliances": [],
                "active_cook_minutes": 0,
                "is_raw_sku": False,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }

        # Instamart classification
        if is_egg:
            return {
                "storage_kind": "perishable",
                "protein_bucket": "eggs",
                "category_group": "eggs",
                "required_appliances": ["fridge"],
                "active_cook_minutes": 8,
                "is_raw_sku": True,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if is_meat:
            return {
                "storage_kind": "perishable",
                "protein_bucket": "meat",
                "category_group": "poultry",
                "required_appliances": ["fridge", "pan"],
                "active_cook_minutes": 15,
                "is_raw_sku": True,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if is_fish:
            return {
                "storage_kind": "perishable",
                "protein_bucket": "fish",
                "category_group": "seafood",
                "required_appliances": ["fridge", "pan"],
                "active_cook_minutes": 15,
                "is_raw_sku": True,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if PANTRY_SEASONING_REGEX.search(name) or "salt" in low or "oil" in low:
            is_butter = "butter" in low
            return {
                "storage_kind": "perishable" if is_butter else "bulk_shelf_stable",
                "protein_bucket": "dairy" if is_butter else "plant_legume",
                "category_group": "pantry_seasoning",
                "required_appliances": ["fridge"] if is_butter else [],
                "active_cook_minutes": 0,
                "is_raw_sku": False,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if is_dairy:
            is_uht = any(k in low for k in ("tetra", "uht", "taaza", "slim"))
            is_paneer = "paneer" in low
            return {
                "storage_kind": "bulk_shelf_stable" if is_uht else "perishable",
                "protein_bucket": "dairy",
                "category_group": "dairy",
                "required_appliances": [] if is_uht else ["fridge"],
                "active_cook_minutes": 8 if is_paneer else 0,
                "is_raw_sku": is_paneer,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if SOYA_ITEM_REGEX.search(name):
            return {
                "storage_kind": "bulk_shelf_stable",
                "protein_bucket": "plant_legume",
                "category_group": "legumes",
                "required_appliances": ["kettle"],
                "active_cook_minutes": 10,
                "is_raw_sku": True,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if "tofu" in low:
            return {
                "storage_kind": "perishable",
                "protein_bucket": "plant_legume",
                "category_group": "legumes",
                "required_appliances": ["fridge"],
                "active_cook_minutes": 6,
                "is_raw_sku": True,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if "dal" in low or "chana" in low or "rajma" in low or "lentil" in low:
            is_ready = "roasted" in low or "bhuna" in low
            return {
                "storage_kind": "bulk_shelf_stable",
                "protein_bucket": "plant_legume",
                "category_group": "snacks" if is_ready else "legumes",
                "required_appliances": [] if is_ready else ["pot"],
                "active_cook_minutes": 0 if is_ready else 18,
                "is_raw_sku": not is_ready,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if SPREAD_NUT_REGEX.search(name):
            return {
                "storage_kind": "bulk_shelf_stable",
                "protein_bucket": "plant_legume",
                "category_group": "spreads",
                "required_appliances": [],
                "active_cook_minutes": 0,
                "is_raw_sku": False,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if VEGGIE_REGEX.search(name):
            return {
                "storage_kind": "perishable",
                "protein_bucket": "plant_legume",
                "category_group": "vegetables",
                "required_appliances": ["fridge"],
                "active_cook_minutes": 8,
                "is_raw_sku": True,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if FRUIT_REGEX.search(name):
            return {
                "storage_kind": "perishable",
                "protein_bucket": "plant_legume",
                "category_group": "fruits",
                "required_appliances": [],
                "active_cook_minutes": 0,
                "is_raw_sku": False,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        if GRAIN_REGEX.search(name):
            is_bread = "bread" in low or "roti" in low or "wrap" in low
            return {
                "storage_kind": "perishable" if is_bread else "bulk_shelf_stable",
                "protein_bucket": "plant_legume",
                "category_group": "grains",
                "required_appliances": [] if is_bread else ["pot"],
                "active_cook_minutes": 0 if is_bread else 12,
                "is_raw_sku": not is_bread,
                "diet_tags": diet_tags,
                "allergens": allergens,
            }
        return {
            "storage_kind": "bulk_shelf_stable",
            "protein_bucket": "plant_legume",
            "category_group": "staples",
            "required_appliances": [],
            "active_cook_minutes": 0,
            "is_raw_sku": False,
            "diet_tags": diet_tags,
            "allergens": allergens,
        }

    def _normalize_live_im_product(self, raw_product: dict[str, Any]) -> list[CatalogItem]:
        """Parse Swiggy Instamart `search_products` product envelope (with nested variations)."""
        variations = raw_product.get("variations")
        if not isinstance(variations, list) or not variations:
            return [self._normalize_live_item(raw_product, source="instamart")]

        out: list[CatalogItem] = []
        prod_in_stock = bool(raw_product.get("inStock", True) and raw_product.get("isAvail", True))
        # Take up to 2 best variations per product to keep optimizer diverse
        for var in variations[:2]:
            if not isinstance(var, dict):
                continue
            spin_id = str(var.get("spinId") or raw_product.get("productId") or "")
            sku_id = str(var.get("skuId") or "")
            name = str(var.get("displayName") or raw_product.get("displayName") or "Instamart Item")
            brand = str(var.get("brandName") or raw_product.get("brand") or "")
            pack_text = str(var.get("quantityDescription") or "")
            price_obj = var.get("price") if isinstance(var.get("price"), dict) else {}
            offer_price = price_obj.get("offerPrice") or price_obj.get("mrp") or 0
            mrp_price = price_obj.get("mrp") or offer_price or None
            price = float(offer_price) if float(offer_price or 0) > 0 else 1.0
            in_stock = prod_in_stock and bool(
                var.get("isInStockAndAvailable", var.get("variantInStock", True))
            )
            rating_obj = var.get("rating") if isinstance(var.get("rating"), dict) else {}
            rating_val = str(rating_obj.get("value")) if rating_obj.get("value") else None
            max_qty_raw = var.get("maxQuantity")
            max_qty = int(max_qty_raw) if isinstance(max_qty_raw, (int, float)) and max_qty_raw > 0 else None
            veg_classifier = str(var.get("vegClassifier") or "")

            est = self.nutrition.resolve(name, pack_text)
            egg_units = count_egg_units(name, pack_text)
            pack_g = extract_weight_grams(pack_text) or extract_weight_grams(name) or est.pack_grams
            meta = self._infer_live_metadata(name, source="instamart", veg_classifier=veg_classifier)

            out.append(
                CatalogItem(
                    item_id=spin_id or sku_id or name,
                    name=name,
                    brand=brand,
                    source="instamart",
                    price_inr=price,
                    mrp_inr=float(mrp_price) if mrp_price else None,
                    pack_size_text=pack_text,
                    pack_grams=pack_g,
                    unit_count=egg_units if egg_units > 0 else 1,
                    in_stock=in_stock,
                    storage_kind=meta["storage_kind"],
                    protein_bucket=normalize_protein_bucket(meta["protein_bucket"]),
                    category_group=meta["category_group"],
                    required_appliances=meta["required_appliances"],
                    active_cook_minutes=meta["active_cook_minutes"],
                    is_raw_sku=meta["is_raw_sku"],
                    diet_tags=meta["diet_tags"],
                    allergens=meta["allergens"],
                    step_multiple=1,
                    protein_g=est.protein_g,
                    calories_kcal=est.calories_kcal,
                    carbs_g=est.carbs_g,
                    fat_g=est.fat_g,
                    nutrition_source=est.source,
                    spin_id=spin_id or None,
                    sku_id=sku_id or None,
                    image_url=var.get("imageUrl"),
                    rating=rating_val,
                    max_quantity=max_qty,
                )
            )
        return out

    def _normalize_live_food_item(self, raw: dict[str, Any]) -> CatalogItem:
        """Parse Swiggy Food `search_menu` dish envelope."""
        menu_id = str(raw.get("menu_item_id") or raw.get("item_id") or raw.get("id") or "")
        rest_id = str(raw.get("restaurant_id") or raw.get("restaurantId") or "")
        rest_name = str(raw.get("restaurant_name") or raw.get("restaurantName") or "") or None
        name = str(raw.get("name") or raw.get("title") or "Food Dish")
        price_raw = raw.get("price") or raw.get("price_inr") or 0
        price = float(price_raw) if float(price_raw or 0) > 0 else 1.0
        in_stock_raw = raw.get("inStock", True)
        in_stock = bool(in_stock_raw) and in_stock_raw != 0
        is_veg_raw = raw.get("isVeg")
        is_veg = bool(is_veg_raw) if isinstance(is_veg_raw, bool) else None
        est = self.nutrition.resolve(name, "1 bowl")
        meta = self._infer_live_metadata(name, source="food", veg_hint=is_veg)
        rating_val = str(raw.get("rating")) if raw.get("rating") else None

        return CatalogItem(
            item_id=menu_id or name,
            name=name,
            brand=rest_name or "",
            restaurant_name=rest_name,
            source="food",
            price_inr=price,
            pack_size_text="1 serving",
            pack_grams=est.pack_grams or 320.0,
            unit_count=1,
            in_stock=in_stock,
            storage_kind="food_topup",
            protein_bucket=normalize_protein_bucket(meta["protein_bucket"]),
            category_group="food_meals",
            required_appliances=[],
            active_cook_minutes=0,
            is_raw_sku=False,
            diet_tags=meta["diet_tags"],
            allergens=meta["allergens"],
            step_multiple=1,
            protein_g=est.protein_g,
            calories_kcal=est.calories_kcal,
            carbs_g=est.carbs_g,
            fat_g=est.fat_g,
            nutrition_source=est.source,
            menu_item_id=menu_id or None,
            restaurant_id=rest_id or None,
            image_url=raw.get("imageUrl"),
            rating=rating_val,
            is_veg=is_veg,
            delivery_time=raw.get("deliveryTimeRange"),
        )

    def _normalize_live_item(self, raw: dict[str, Any], source: str) -> CatalogItem:
        name = str(raw.get("name") or raw.get("title") or "Unknown Item")
        pack_text = str(raw.get("pack_size") or raw.get("quantity_text") or raw.get("weight") or "")
        price = float(raw.get("price_inr") or raw.get("price") or 0.0)
        if price <= 0:
            price = 1.0
        est = self.nutrition.resolve(name, pack_text)
        egg_units = count_egg_units(name, pack_text)
        pack_g = extract_weight_grams(pack_text) or extract_weight_grams(name) or est.pack_grams
        meta = self._infer_live_metadata(name, source=source)
        bucket = raw.get("protein_bucket") or meta["protein_bucket"]
        if egg_units > 0 and source == "instamart":
            bucket = "eggs"
        return CatalogItem(
            item_id=str(raw.get("item_id") or raw.get("id") or raw.get("variation_id") or name),
            name=name,
            brand=str(raw.get("brand") or ""),
            source="food" if source == "food" else "instamart",
            price_inr=price,
            pack_size_text=pack_text,
            pack_grams=pack_g,
            unit_count=egg_units if egg_units > 0 else int(raw.get("unit_count") or 1),
            in_stock=bool(raw.get("in_stock", True)),
            storage_kind="food_topup" if source == "food" else raw.get("storage_kind", meta["storage_kind"]),
            protein_bucket=normalize_protein_bucket(bucket),
            category_group=str(raw.get("category_group") or meta["category_group"]),
            required_appliances=list(raw.get("required_appliances") or meta["required_appliances"]),
            active_cook_minutes=int(raw.get("active_cook_minutes") or meta["active_cook_minutes"]),
            is_raw_sku=(source != "food"),
            diet_tags=list(raw.get("diet_tags") or meta["diet_tags"]),
            allergens=list(raw.get("allergens") or meta["allergens"]),
            restaurant_name=raw.get("restaurant_name"),
            step_multiple=int(raw.get("step_multiple") or 1),
            protein_g=float(raw.get("protein_g") if raw.get("protein_g") is not None else est.protein_g),
            calories_kcal=float(
                raw.get("calories_kcal") if raw.get("calories_kcal") is not None else est.calories_kcal
            ),
            carbs_g=float(raw.get("carbs_g") if raw.get("carbs_g") is not None else est.carbs_g),
            fat_g=float(raw.get("fat_g") if raw.get("fat_g") is not None else est.fat_g),
            nutrition_source=str(raw.get("nutrition_source") or est.source),
        )

    async def _fetch_cached_or_single_flight(
        self,
        ckey: str,
        *,
        endpoint_url: str,
        tool_name: str,
        arguments: dict[str, Any],
        sem: asyncio.Semaphore,
        lane_pacing_s: float,
        lane_state: dict[str, int],
    ) -> Any | None:
        """Return fresh cached MCP payload or coalesce concurrent uncached requests via `_in_flight`."""
        cached = self._cache_get(ckey)
        if cached is not None:
            return cached

        existing = self._in_flight.get(ckey)
        if existing is not None:
            return await asyncio.shield(existing)

        async def _leader() -> Any | None:
            try:
                if lane_state.get("consecutive_429", 0) >= 2 or self._in_rate_limit_cooldown(endpoint_url):
                    return self._cache_get(ckey, allow_stale=True)

                async with sem:
                    cached_inner = self._cache_get(ckey)
                    if cached_inner is not None:
                        return cached_inner
                    if lane_state.get("consecutive_429", 0) >= 2 or self._in_rate_limit_cooldown(endpoint_url):
                        return self._cache_get(ckey, allow_stale=True)

                    if lane_state.get("live_calls", 0) > 0 and lane_pacing_s > 0:
                        await asyncio.sleep(lane_pacing_s)
                    lane_state["live_calls"] = lane_state.get("live_calls", 0) + 1

                    try:
                        raw_res = await self.call_tool(endpoint_url, tool_name, arguments)
                        lane_state["consecutive_429"] = 0
                        parsed = self._unwrap_tool_result(raw_res)
                        if isinstance(parsed, (dict, list)):
                            self._cache_set(ckey, parsed, ttl_seconds=3600)
                        return parsed
                    except MCPAuthRequiredError:
                        raise
                    except MCPToolError as exc:
                        if "429" in str(exc):
                            lane_state["consecutive_429"] = lane_state.get("consecutive_429", 0) + 1
                            self._note_rate_limited(60.0, endpoint_url=endpoint_url)
                            stale = self._cache_get(ckey, allow_stale=True)
                            if stale is not None:
                                return stale
                        logger.warning("%s lookup failed (%s): %s", tool_name, ckey, redact_secrets(str(exc)))
                        return None
            finally:
                if self._in_flight.get(ckey) is asyncio.current_task():
                    self._in_flight.pop(ckey, None)

        task = asyncio.create_task(_leader())
        self._in_flight[ckey] = task
        return await asyncio.shield(task)

    @staticmethod
    def _merge_catalog_payloads(
        normalize_im: Any,
        normalize_food: Any,
        im_results: list[Any],
        food_results: list[Any],
        *,
        min_im_before_similar: int = 5,
        im_limit: int | None = None,
        food_limit: int | None = None,
    ) -> list[CatalogItem]:
        items_by_id: dict[str, CatalogItem] = {}
        for res in im_results:
            if res is None:
                continue
            raw_list = []
            if isinstance(res, dict):
                raw_list = list(res.get("products") or [])
                if len(raw_list) < min_im_before_similar:
                    raw_list.extend(res.get("similarProducts") or [])
            elif isinstance(res, list):
                raw_list = res
            for raw in (raw_list[:im_limit] if im_limit is not None else raw_list):
                if isinstance(raw, dict):
                    for item in normalize_im(raw):
                        items_by_id[item.item_id] = item

        for fres in food_results:
            if fres is None:
                continue
            raw_food = (
                fres.get("items", [])
                if isinstance(fres, dict)
                else (fres if isinstance(fres, list) else [])
            )
            for raw in (raw_food[:food_limit] if food_limit is not None else raw_food):
                if isinstance(raw, dict):
                    item = normalize_food(raw)
                    items_by_id[item.item_id] = item

        return list(items_by_id.values())

    async def fetch_catalog(self, intake: StudentIntake) -> tuple[list[CatalogItem], list[str]]:
        """Fetch catalog items and return (items, queries_used)."""
        queries = _default_live_queries(intake, max_queries=self.settings.max_live_queries)
        if self.settings.use_mock_mcp:
            return self._mock_catalog_items(), queries

        address_id = intake.address_id or intake.addressId
        if not address_id:
            raise ValueError("A real Swiggy addressId is required when USE_MOCK_MCP=false.")

        im_sem = asyncio.Semaphore(2)
        im_state: dict[str, int] = {"live_calls": 0, "consecutive_429": 0}
        im_coros = [
            self._fetch_cached_or_single_flight(
                f"im::{address_id}::{q.lower()}",
                endpoint_url=self.settings.swiggy_im_mcp_url,
                tool_name="search_products",
                arguments={"query": q, "addressId": address_id},
                sem=im_sem,
                lane_pacing_s=0.25,
                lane_state=im_state,
            )
            for q in queries
        ]

        food_coros: list[Any] = []
        if intake.allow_food_topup:
            food_queries = (
                ["jain dal khichdi"]
                if intake.diet == "jain"
                else (["paneer bowl", "high protein veg"] if intake.diet in {"veg", "vegan"} else ["high protein bowl", "egg omelette"])
            )
            veg_filter = 1 if intake.diet in {"veg", "vegan", "jain"} else 0
            food_sem = asyncio.Semaphore(2)
            food_state: dict[str, int] = {"live_calls": 0, "consecutive_429": 0}
            food_coros = [
                self._fetch_cached_or_single_flight(
                    f"food::{address_id}::{veg_filter}::{fq.lower()}",
                    endpoint_url=self.settings.swiggy_food_mcp_url,
                    tool_name="search_menu",
                    arguments={"query": fq, "addressId": address_id, "vegFilter": veg_filter},
                    sem=food_sem,
                    lane_pacing_s=0.25,
                    lane_state=food_state,
                )
                for fq in food_queries
            ]

        gathered = await asyncio.gather(*im_coros, *food_coros)
        im_results = list(gathered[: len(im_coros)])
        food_results = list(gathered[len(im_coros) :])

        return (
            self._merge_catalog_payloads(
                self._normalize_live_im_product,
                self._normalize_live_food_item,
                im_results,
                food_results,
                min_im_before_similar=5,
            ),
            queries,
        )

    def get_cached_catalog_for_address(self, address_id: str) -> list[CatalogItem]:
        """Return previously cached real Swiggy Instamart SKUs for `address_id` (0 live MCP calls).

        Used to ground Gemini AI recipe generation in real in-stock staples at this address
        and prevent uncached query storms during temporary HTTP 429 rate limits.
        """
        if self.settings.use_mock_mcp or not address_id:
            return []
        items_by_id: dict[str, CatalogItem] = {}
        try:
            with connect_sqlite(self.settings.nutrition_db_path) as conn:
                rows = conn.execute(
                    "SELECT payload_json FROM mcp_response_cache WHERE cache_key LIKE ?",
                    (f"im::{address_id}::%",),
                ).fetchall()
        except Exception:
            return []
        for (payload_json,) in rows:
            try:
                res = json.loads(payload_json)
            except Exception:
                continue
            raw_list = []
            if isinstance(res, dict):
                raw_list = list(res.get("products") or [])
                if len(raw_list) < 3:
                    raw_list.extend(res.get("similarProducts") or [])
            elif isinstance(res, list):
                raw_list = res
            for raw in raw_list[:6]:
                if isinstance(raw, dict):
                    for item in self._normalize_live_im_product(raw):
                        items_by_id[item.item_id] = item
        return list(items_by_id.values())

    async def fetch_catalog_for_queries(
        self,
        address_id: str,
        im_queries: list[str],
        food_queries: list[str] | None = None,
        *,
        diet: str = "non_veg",
        allow_food_topup: bool = True,
    ) -> tuple[list[CatalogItem], list[str]]:
        """Targeted live MCP ingredient lookup for exact Reverse-BOM queries (no static 6-query cap).

        - Uses SQLite `mcp_response_cache` (15 min TTL) so repeat plans & slot rerolls hit 0 MCP calls.
        - Spaces uncached live calls gently to avoid Swiggy HTTP 429 rate limits.
        - Never falls back to mock items when `USE_MOCK_MCP=false`.
        """
        _QUERY_SYNONYMS: dict[str, str] = {
            "dahi": "curd",
            "yogurt": "curd",
            "yoghurt": "curd",
            "fresh curd": "curd",
            "iodised salt": "salt",
            "iodized salt": "salt",
            "namak": "salt",
            "refined oil": "cooking oil",
            "sunflower oil": "cooking oil",
            "mustard oil": "cooking oil",
            "oil": "cooking oil",
            "rice": "basmati rice",
            "white rice": "basmati rice",
            "panner": "paneer",
            "tamatar": "tomato",
            "palak": "spinach",
            "egg": "eggs",
            "anda": "eggs",
            "whole eggs": "eggs",
            "chicken": "chicken breast",
            "chicken breast boneless": "chicken breast",
            "soya": "soya chunks",
            "haldi": "turmeric masala",
            "turmeric": "turmeric masala",
            "spices": "turmeric masala",
            "dal": "moong dal",
            "yellow moong dal": "moong dal",
            "sabut moong": "moong dal",
            "mixed veggies": "mixed vegetables",
            "veggies": "mixed vegetables",
            "ragi": "ragi flour",
            "ragi millet flour": "ragi flour",
            "finger millet": "ragi flour",
            "whole wheat flour": "atta",
            "wheat flour": "atta",
            "gram flour": "besan",
            "chickpea flour": "besan",
            "chana": "roasted chana",
            "moong": "moong dal",
            "toor": "toor dal",
            "arhar dal": "toor dal",
            "rolled oats": "oats",
            "flattened rice": "poha",
            "thick poha": "poha",
            "cottage cheese": "paneer",
            "milk": "toned milk",
            "tomatoes": "tomato",
            "bananas": "banana",
            "apples": "apple",
            "peanut butter unsweetened": "peanut butter",
            "natural peanut butter": "peanut butter",
        }

        dedup_im: list[str] = []
        seen_im: set[str] = set()
        for q in im_queries:
            raw_norm = (q or "").strip().lower()
            norm = _QUERY_SYNONYMS.get(raw_norm, raw_norm)
            if norm and norm not in seen_im:
                seen_im.add(norm)
                dedup_im.append(norm)

        dedup_food: list[str] = []
        seen_food: set[str] = set()
        for fq in (food_queries or []):
            norm = (fq or "").strip().lower()
            if norm and norm not in seen_food:
                seen_food.add(norm)
                dedup_food.append(norm)

        queries_used = [*dedup_im, *[f"food:{fq}" for fq in dedup_food]]
        if self.settings.use_mock_mcp:
            return self._mock_catalog_items(), queries_used

        if not address_id:
            raise ValueError("A real Swiggy addressId is required when USE_MOCK_MCP=false.")

        im_sem = asyncio.Semaphore(2)
        im_state: dict[str, int] = {"live_calls": 0, "consecutive_429": 0}
        im_coros = [
            self._fetch_cached_or_single_flight(
                f"im::{address_id}::{q}",
                endpoint_url=self.settings.swiggy_im_mcp_url,
                tool_name="search_products",
                arguments={"query": q, "addressId": address_id},
                sem=im_sem,
                lane_pacing_s=0.25,
                lane_state=im_state,
            )
            for q in dedup_im
        ]

        food_coros: list[Any] = []
        if allow_food_topup and dedup_food:
            veg_filter = 1 if diet in {"veg", "vegan", "jain"} else 0
            food_sem = asyncio.Semaphore(2)
            food_state: dict[str, int] = {"live_calls": 0, "consecutive_429": 0}
            food_coros = [
                self._fetch_cached_or_single_flight(
                    f"food::{address_id}::{veg_filter}::{fq}",
                    endpoint_url=self.settings.swiggy_food_mcp_url,
                    tool_name="search_menu",
                    arguments={"query": fq, "addressId": address_id, "vegFilter": veg_filter},
                    sem=food_sem,
                    lane_pacing_s=0.25,
                    lane_state=food_state,
                )
                for fq in dedup_food
            ]

        gathered = await asyncio.gather(*im_coros, *food_coros)
        im_results = list(gathered[: len(im_coros)])
        food_results = list(gathered[len(im_coros) :])

        return (
            self._merge_catalog_payloads(
                self._normalize_live_im_product,
                self._normalize_live_food_item,
                im_results,
                food_results,
                min_im_before_similar=3,
                im_limit=6,
                food_limit=5,
            ),
            queries_used,
        )
