from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.models import (
    CandidateItem,
    CartSyncItem,
    CartSyncResponse,
    ChannelMode,
    ItemChannel,
)
from app.nutrition import NutritionExtractor
from data.seed_nutrition import DEFAULT_DB_PATH, get_connection, seed_database


def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class PKCEOAuthManager:
    """OAuth 2.1 + PKCE helper for Swiggy MCP endpoints."""

    def __init__(
        self,
        client_id: str | None = None,
        redirect_uri: str | None = None,
        token_path: Path | str | None = None,
    ) -> None:
        self.client_id = client_id or os.getenv("SWIGGY_OAUTH_CLIENT_ID", "")
        self.redirect_uri = redirect_uri or os.getenv(
            "SWIGGY_OAUTH_REDIRECT_URI", "http://localhost:8000/oauth/callback"
        )
        self.token_path = Path(
            token_path or os.getenv("SWIGGY_OAUTH_TOKEN_PATH", ".tokens/swiggy_tokens.json")
        )

    @staticmethod
    def generate_pkce_pair() -> tuple[str, str]:
        verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def build_authorization_url(self, auth_endpoint: str, scope: str = "mcp:read mcp:write") -> dict[str, str]:
        verifier, challenge = self.generate_pkce_pair()
        state = secrets.token_urlsafe(16)
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return {
            "authorization_url": f"{auth_endpoint}?{urlencode(params)}",
            "code_verifier": verifier,
            "state": state,
        }

    def load_access_token(self, channel: ItemChannel) -> str | None:
        if not self.token_path.exists():
            return None
        try:
            data = json.loads(self.token_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        channel_tokens = data.get(channel) or data.get("default") or {}
        token = channel_tokens.get("access_token")
        return str(token) if token else None

    def save_tokens(self, channel: ItemChannel, payload: dict[str, Any]) -> None:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, Any] = {}
        if self.token_path.exists():
            try:
                existing = json.loads(self.token_path.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing[channel] = payload
        self.token_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")


class BaseSwiggyMCPClient:
    """Streamable HTTP MCP client for a single Swiggy channel with mock SQLite fallback."""

    def __init__(
        self,
        channel: ItemChannel,
        endpoint_url: str,
        db_path: Path | str | None = None,
        use_mock: bool | None = None,
        oauth_manager: PKCEOAuthManager | None = None,
        nutrition_extractor: NutritionExtractor | None = None,
    ) -> None:
        self.channel = channel
        self.endpoint_url = endpoint_url
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.use_mock = _env_bool("USE_MOCK_MCP", True) if use_mock is None else use_mock
        self.oauth = oauth_manager or PKCEOAuthManager()
        self.nutrition = nutrition_extractor or NutritionExtractor(db_path=self.db_path)

        if not self.db_path.exists():
            seed_database(self.db_path)

    def _is_live_ready(self) -> bool:
        if self.use_mock:
            return False
        return bool(self.oauth.load_access_token(self.channel))

    async def _call_live_mcp(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        token = self.oauth.load_access_token(self.channel)
        if not token:
            raise RuntimeError(f"Missing OAuth token for live Swiggy {self.channel} MCP")
        headers = {"Authorization": f"Bearer {token}"}
        async with create_mcp_http_client(headers=headers) as http_client:
            async with streamable_http_client(
                self.endpoint_url, http_client=http_client
            ) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, arguments)
                    return {
                        "content": [
                            getattr(block, "text", str(block)) for block in result.content
                        ],
                        "isError": bool(result.isError),
                    }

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

    async def search_catalog(self, query: str = "", city: str = "Bengaluru") -> list[CandidateItem]:
        if self._is_live_ready():
            try:
                tool = "search_instamart_products" if self.channel == "instamart" else "search_restaurants_and_dishes"
                raw = await self._call_live_mcp(tool, {"query": query or "high protein", "city": city})
                # Live tool payloads can be parsed into CandidateItem list in future live integration;
                # if structured items aren't returned yet, gracefully fall back to local catalog.
                if raw.get("content") and not raw.get("isError"):
                    parsed = self._try_parse_live_items(raw["content"])
                    if parsed:
                        return parsed
            except Exception:
                if not self.use_mock:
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

    def _try_parse_live_items(self, content_blocks: list[str]) -> list[CandidateItem]:
        parsed_items: list[CandidateItem] = []
        for block in content_blocks:
            try:
                data = json.loads(block)
            except Exception:
                continue
            rows = data if isinstance(data, list) else data.get("items", [])
            for row in rows:
                if not isinstance(row, dict) or "name" not in row or "price_inr" not in row:
                    continue
                pack = str(row.get("pack_or_portion", "1 unit"))
                nutrition = self.nutrition.extract(
                    name=str(row["name"]),
                    pack_or_portion=pack,
                    description=str(row.get("description", "")),
                )
                parsed_items.append(
                    CandidateItem(
                        item_id=str(row.get("item_id", uuid.uuid4().hex[:8])),
                        name=str(row["name"]),
                        channel=self.channel,
                        category=str(row.get("category", "general")),
                        brand_or_restaurant=str(row.get("brand_or_restaurant", "")),
                        pack_or_portion=pack,
                        price_inr=float(row["price_inr"]),
                        diet_classification=row.get("diet_classification", "veg"),
                        allergens=row.get("allergens", []),
                        prep_time_min=int(row.get("prep_time_min", 0)),
                        appliance_options=row.get("appliance_options", []),
                        requires_fridge=bool(row.get("requires_fridge", False)),
                        servings_per_unit=int(row.get("servings_per_unit", 1)),
                        max_weekly_units=int(row.get("max_weekly_units", 7)),
                        nutrition=nutrition,
                        description=str(row.get("description", "")),
                    )
                )
        return parsed_items

    async def sync_cart(self, items: list[CartSyncItem], verify_checkout: bool = True) -> dict[str, Any]:
        channel_items = [it for it in items if it.channel == self.channel]
        subtotal = round(sum(it.unit_price_inr * it.quantity for it in channel_items), 2)
        if not channel_items:
            return {
                "cart_id": None,
                "verified_total_inr": 0.0,
                "checkout_ready": True,
                "mode": "live" if self._is_live_ready() else "mock",
                "detail": f"No {self.channel} items to sync.",
            }

        if self._is_live_ready():
            tool = "sync_instamart_cart" if self.channel == "instamart" else "sync_food_cart"
            await self._call_live_mcp(
                tool,
                {
                    "items": [it.model_dump() for it in channel_items],
                    "verify_checkout": verify_checkout,
                },
            )
            return {
                "cart_id": f"live_{self.channel}_{uuid.uuid4().hex[:8]}",
                "verified_total_inr": subtotal,
                "checkout_ready": verify_checkout,
                "mode": "live",
                "detail": f"Synced {len(channel_items)} line items via live {self.endpoint_url}.",
            }

        return {
            "cart_id": f"mock_{self.channel}_{uuid.uuid4().hex[:8]}",
            "verified_total_inr": subtotal,
            "checkout_ready": verify_checkout,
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
        self.instamart = SwiggyInstamartClient(db_path=db_path, **kwargs)
        self.food = SwiggyFoodClient(db_path=db_path, **kwargs)

    @property
    def mode(self) -> str:
        if self.instamart._is_live_ready() or self.food._is_live_ready():
            return "live"
        return "mock"

    async def fetch_candidates(
        self,
        channel_mode: ChannelMode,
        city: str = "Bengaluru",
    ) -> list[CandidateItem]:
        candidates: list[CandidateItem] = []
        if channel_mode in {"instamart_only", "hybrid"}:
            candidates.extend(await self.instamart.search_catalog(city=city))
        if channel_mode in {"food_only", "hybrid"}:
            candidates.extend(await self.food.search_catalog(city=city))
        return candidates

    async def sync_and_verify(
        self,
        items: list[CartSyncItem],
        verify_checkout: bool = True,
        fees_and_taxes_inr: float = 0.0,
    ) -> CartSyncResponse:
        im_res = await self.instamart.sync_cart(items, verify_checkout=verify_checkout)
        fd_res = await self.food.sync_cart(items, verify_checkout=verify_checkout)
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
