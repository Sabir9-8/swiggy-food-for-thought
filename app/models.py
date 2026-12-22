"""Pydantic data models for Swiggy Food for Thought 2.0."""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.taxonomy import ProteinBucket, normalize_protein_bucket

StorageKind = Literal["bulk_shelf_stable", "perishable", "food_topup"]
MealSlot = Literal["breakfast", "lunch", "dinner"]
PGMealPreset = Literal["none", "breakfast_only", "dinner_only", "breakfast_and_dinner", "custom"]
DietType = Literal["veg", "egg", "non_veg", "vegan", "jain"]
GoalType = Literal["muscle_gain", "fat_loss", "maintenance", "recomp"]
ActivityLevel = Literal["sedentary", "light", "moderate", "active", "very_active"]
SexType = Literal["male", "female", "other"]
PlannerMode = Literal["monthly_first_4week_split", "weekly_only"]
ItemSource = Literal["instamart", "food"]
CartSyncStatus = Literal["added", "skipped_stock", "failed_schema"]
SKUStockStatus = Literal["in_stock", "substituted", "out_of_stock", "unmatched"]
IngredientRole = Literal["core_anchor", "functional_enabler", "optional_swappable"]
RecoveryStatus = Literal["available", "substituted", "food_fallback", "rerolled", "dropped"]

DEFAULT_APPLIANCES = ["kettle", "induction", "pan", "pot", "fridge"]


class StudentIntake(BaseModel):
    """Low-friction student intake with smart defaults and synced weekly/monthly budgets."""

    # Core 3-tap inputs
    weekly_budget_inr: Optional[float] = Field(default=None, gt=0)
    monthly_budget_inr: Optional[float] = Field(default=None, gt=0)
    diet: DietType = "non_veg"
    allergies: list[str] = Field(default_factory=list)
    pg_preset: PGMealPreset = "none"
    pg_covered_slots: Optional[list[MealSlot]] = None
    pg_included_in_rent: bool = True
    pg_weekly_fee_inr: float = Field(default=0.0, ge=0)

    # Expandable "Customize details" overrides
    pg_custom_description: Optional[str] = None
    pg_custom_daily_protein_g: Optional[float] = Field(default=None, ge=0)
    pg_custom_daily_calories_kcal: Optional[float] = Field(default=None, ge=0)
    pg_custom_daily_fiber_g: Optional[float] = Field(default=None, ge=0)
    height_cm: Optional[float] = Field(default=None, gt=100, lt=250)
    weight_kg: Optional[float] = Field(default=None, gt=25, lt=250)
    age: Optional[int] = Field(default=None, ge=14, le=90)
    sex: SexType = "male"
    activity_level: ActivityLevel = "moderate"
    goal: GoalType = "maintenance"
    max_cook_minutes_per_day: int = Field(default=20, ge=0, le=180)
    appliances: list[str] = Field(default_factory=lambda: list(DEFAULT_APPLIANCES))
    allow_food_topup: bool = False
    planner_mode: PlannerMode = "monthly_first_4week_split"
    include_ai_schedule: bool = False

    # Explicit overrides (optional)
    target_daily_protein_g: Optional[float] = Field(default=None, gt=0)
    target_daily_calories_kcal: Optional[float] = Field(default=None, gt=0)
    target_daily_fiber_g: Optional[float] = Field(default=None, gt=0)

    # Live Swiggy MCP address selection
    address_id: Optional[str] = None
    addressId: Optional[str] = None

    @model_validator(mode="after")
    def reconcile_weekly_monthly_budgets(self) -> "StudentIntake":
        """Sync weekly and monthly budgets (monthly = weekly * 4)."""
        if self.weekly_budget_inr is None and self.monthly_budget_inr is None:
            self.weekly_budget_inr = 1500.0
            self.monthly_budget_inr = 6000.0
        elif self.weekly_budget_inr is not None and self.monthly_budget_inr is None:
            self.monthly_budget_inr = round(float(self.weekly_budget_inr) * 4.0, 2)
        elif self.monthly_budget_inr is not None and self.weekly_budget_inr is None:
            self.weekly_budget_inr = round(float(self.monthly_budget_inr) / 4.0, 2)
        else:
            # Keep both positive and rounded; trust monthly if provided together and drifted significantly
            self.weekly_budget_inr = round(float(self.weekly_budget_inr), 2)
            self.monthly_budget_inr = round(float(self.monthly_budget_inr), 2)

        # Normalize address alias
        if not self.address_id and self.addressId:
            self.address_id = self.addressId
        elif self.address_id and not self.addressId:
            self.addressId = self.address_id

        # Normalize lowercase allergies and appliances
        self.allergies = sorted({a.strip().lower() for a in self.allergies if a.strip()})
        self.appliances = [a.strip().lower() for a in self.appliances if a.strip()]
        if self.goal == "fat_loss" and (self.height_cm is None or self.weight_kg is None):
            raise ValueError("Height and weight are required for fat_loss goal so BMI safety guardrails can run.")
        return self

    @property
    def effective_weekly_budget(self) -> float:
        base = float(self.weekly_budget_inr or 1500.0)
        if not self.pg_included_in_rent and self.pg_weekly_fee_inr > 0:
            return max(0.0, round(base - float(self.pg_weekly_fee_inr), 2))
        return round(base, 2)

    @property
    def effective_monthly_budget(self) -> float:
        base = float(self.monthly_budget_inr or (self.weekly_budget_inr or 1500.0) * 4.0)
        if not self.pg_included_in_rent and self.pg_weekly_fee_inr > 0:
            return max(0.0, round(base - float(self.pg_weekly_fee_inr) * 4.0, 2))
        return round(base, 2)


class MacroTotals(BaseModel):
    protein_g: float = 0.0
    calories_kcal: float = 0.0
    carbs_g: float = 0.0
    fat_g: float = 0.0


class PGBaselineMacros(BaseModel):
    preset: PGMealPreset = "none"
    covered_slots: list[MealSlot] = Field(default_factory=list)
    provided_staples: list[str] = Field(default_factory=list)
    ai_parsed: bool = False
    included_in_rent: bool = True
    weekly_fee_deducted_inr: float = 0.0
    daily_protein_g: float = 0.0
    daily_calories_kcal: float = 0.0
    daily_fiber_g: float = 0.0
    weekly_protein_g: float = 0.0
    weekly_calories_kcal: float = 0.0
    weekly_fiber_g: float = 0.0
    monthly_protein_g: float = 0.0
    monthly_calories_kcal: float = 0.0
    monthly_fiber_g: float = 0.0
    target_daily_protein_g: float = 0.0
    target_daily_calories_kcal: float = 0.0
    target_daily_fiber_g: float = 0.0
    remaining_daily_protein_g: float = 0.0
    remaining_daily_calories_kcal: float = 0.0
    remaining_daily_fiber_g: float = 0.0
    remaining_weekly_protein_g: float = 0.0
    remaining_weekly_calories_kcal: float = 0.0
    remaining_weekly_fiber_g: float = 0.0
    remaining_monthly_protein_g: float = 0.0
    remaining_monthly_calories_kcal: float = 0.0
    remaining_monthly_fiber_g: float = 0.0
    notes: str = ""


class CatalogItem(BaseModel):
    item_id: str
    name: str
    brand: str = ""
    source: ItemSource = "instamart"
    price_inr: float = Field(gt=0)
    pack_size_text: str = ""
    pack_grams: float = 0.0
    unit_count: int = 1
    in_stock: bool = True
    storage_kind: StorageKind = "perishable"
    protein_bucket: ProteinBucket = "plant_legume"
    category_group: str = "staples"
    required_appliances: list[str] = Field(default_factory=list)
    active_cook_minutes: int = 0
    is_raw_sku: bool = True
    diet_tags: list[str] = Field(default_factory=list)
    allergens: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    restaurant_name: Optional[str] = None
    step_multiple: int = 1

    # Nutrition per pack (resolved by nutrition pipeline if None)
    protein_g: float = 0.0
    calories_kcal: float = 0.0
    carbs_g: float = 0.0
    fat_g: float = 0.0
    nutrition_source: str = "reference_db"

    # Real live Swiggy MCP metadata (optional)
    spin_id: Optional[str] = None
    sku_id: Optional[str] = None
    menu_item_id: Optional[str] = None
    restaurant_id: Optional[str] = None
    image_url: Optional[str] = None
    mrp_inr: Optional[float] = None
    rating: Optional[str] = None
    max_quantity: Optional[int] = None
    is_veg: Optional[bool] = None
    delivery_time: Optional[str] = None

    @field_validator("protein_bucket", mode="before")
    @classmethod
    def normalize_bucket(cls, value: Any) -> ProteinBucket:
        return normalize_protein_bucket(value)


class PlanItem(BaseModel):
    item_id: str
    name: str
    source: ItemSource
    quantity: int = Field(ge=1)
    unit_price_inr: float = Field(gt=0)
    total_price_inr: float = Field(ge=0)
    pack_size_text: str = ""
    pack_grams: float = 0.0
    storage_kind: StorageKind
    protein_bucket: ProteinBucket
    category_group: str
    active_cook_minutes: int = 0
    in_stock: bool = True
    step_multiple: int = 1
    restaurant_name: Optional[str] = None
    protein_g_per_unit: float = 0.0
    calories_kcal_per_unit: float = 0.0
    carbs_g_per_unit: float = 0.0
    fat_g_per_unit: float = 0.0
    total_protein_g: float = 0.0
    total_calories_kcal: float = 0.0
    nutrition_source: str = "reference_db"
    reason: str = ""
    estimate_variance_pct: Optional[float] = None
    portion_confidence: Optional[Literal["high", "medium", "low"]] = None
    effective_cost_inr: Optional[float] = None

    # Optional carryover & cash-vs-amortized cost metadata (backwards-compatible)
    cash_outflow_inr: Optional[float] = None
    amortized_cost_inr: Optional[float] = None
    carryover_from_week: Optional[int] = None
    carryover_qty_grams: float = 0.0
    carryover_qty_units: float = 0.0

    # Real live Swiggy MCP metadata (optional)
    spin_id: Optional[str] = None
    sku_id: Optional[str] = None
    menu_item_id: Optional[str] = None
    restaurant_id: Optional[str] = None
    image_url: Optional[str] = None
    mrp_inr: Optional[float] = None
    rating: Optional[str] = None
    delivery_time: Optional[str] = None

    @field_validator("protein_bucket", mode="before")
    @classmethod
    def normalize_bucket(cls, value: Any) -> ProteinBucket:
        return normalize_protein_bucket(value)


class WeeklyOrderSlice(BaseModel):
    week_number: int = Field(ge=1, le=4)
    label: str
    items: list[PlanItem] = Field(default_factory=list)
    bulk_items: list[PlanItem] = Field(default_factory=list)
    perishable_items: list[PlanItem] = Field(default_factory=list)
    instamart_items: list[PlanItem] = Field(default_factory=list)
    food_items: list[PlanItem] = Field(default_factory=list)
    total_cost_inr: float = 0.0
    bulk_cost_inr: float = 0.0
    perishable_cost_inr: float = 0.0
    total_protein_g: float = 0.0
    total_calories_kcal: float = 0.0
    consumed_protein_g: float = 0.0
    consumed_calories_kcal: float = 0.0
    weekly_protein_pct: float = 0.0
    cash_outflow_inr: Optional[float] = None
    amortized_cost_inr: Optional[float] = None
    carryover_from_weeks: list[int] = Field(default_factory=list)
    expired_carryover_count: int = 0
    expired_items: list[str] = Field(default_factory=list)


class BMIInfo(BaseModel):
    bmi: Optional[float] = None
    category: Optional[str] = None
    warning: Optional[str] = None


class CategoryDiversity(BaseModel):
    protein_buckets: dict[str, int] = Field(default_factory=dict)
    category_groups: dict[str, int] = Field(default_factory=dict)
    unique_protein_buckets: int = 0
    unique_category_groups: int = 0


class CartPlan(BaseModel):
    plan_id: str
    horizon_days: int = 28
    planner_mode: PlannerMode = "monthly_first_4week_split"

    # Legacy 7-day fields (backward compatible with existing tests and /cart/sync)
    items: list[PlanItem] = Field(default_factory=list)
    total_cost_inr: float = 0.0
    weekly_budget_inr: float = 0.0
    within_budget_tolerance: bool = True
    below_band_after_rebalance: bool = False
    total_protein_g: float = 0.0
    total_calories_kcal: float = 0.0
    protein_target_g: float = 0.0
    calories_target_kcal: float = 0.0
    protein_pct: float = 0.0
    calories_pct: float = 0.0
    macro_status: str = "on_target"

    # Monthly-first 28-day fields
    monthly_items: list[PlanItem] = Field(default_factory=list)
    monthly_budget_inr: float = 0.0
    monthly_total_cost_inr: float = 0.0
    monthly_within_budget_tolerance: bool = True
    monthly_below_band_after_rebalance: bool = False
    monthly_total_protein_g: float = 0.0
    monthly_total_calories_kcal: float = 0.0
    monthly_protein_target_g: float = 0.0
    monthly_calories_target_kcal: float = 0.0
    monthly_protein_pct: float = 0.0
    monthly_calories_pct: float = 0.0
    monthly_macro_status: str = "on_target"

    weekly_splits: list[WeeklyOrderSlice] = Field(default_factory=list)
    pg_baseline_macros: PGBaselineMacros = Field(default_factory=PGBaselineMacros)
    category_diversity: CategoryDiversity = Field(default_factory=CategoryDiversity)
    bmi_info: BMIInfo = Field(default_factory=BMIInfo)
    excluded_item_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    queries_used: list[str] = Field(default_factory=list)
    ai_curated: bool = False
    ai_provider: Optional[str] = None
    meal_schedule: list[dict[str, Any]] = Field(default_factory=list)
    intake: StudentIntake = Field(default_factory=StudentIntake)


class RerollRequest(BaseModel):
    plan: CartPlan
    exclude_item_id: str
    horizon: Literal["monthly", "weekly", "both"] = "both"


class CartSyncItemResult(BaseModel):
    item_id: str
    name: str = ""
    source: ItemSource = "instamart"
    quantity: int = 0
    status: CartSyncStatus
    recovery_status: Optional[RecoveryStatus] = None
    original_ingredient: Optional[str] = None
    reason: str = ""


class CartSyncRequest(BaseModel):
    items: list[PlanItem]
    address_id: Optional[str] = None
    addressId: Optional[str] = None
    clear_existing: bool = False
    recovery_events: list["RecoveryEvent"] = Field(default_factory=list)

    @model_validator(mode="after")
    def sync_address_field(self) -> "CartSyncRequest":
        if not self.address_id and self.addressId:
            self.address_id = self.addressId
        elif self.address_id and not self.addressId:
            self.addressId = self.address_id
        return self


class CartSyncResponse(BaseModel):
    address_id: Optional[str] = None
    results: list[CartSyncItemResult] = Field(default_factory=list)
    added_count: int = 0
    skipped_stock_count: int = 0
    failed_schema_count: int = 0
    recovery_summary: dict[str, int] = Field(default_factory=dict)
    recovery_events: list["RecoveryEvent"] = Field(default_factory=list)
    instamart_cart: Optional[dict[str, Any]] = None
    food_cart: Optional[dict[str, Any]] = None
    order_placed: bool = False


class RecoveryEvent(BaseModel):
    ingredient_name: str
    role: IngredientRole
    status: RecoveryStatus
    tier: str
    affected_slots: list[str] = Field(default_factory=list)
    original_sku_or_recipe: Optional[str] = None
    replacement: Optional[str] = None
    reason: str = ""


# --- Recipe-First -> Reverse-BOM -> Cart Models ---

class RecipeIngredient(BaseModel):
    canonical_name: str
    qty_grams: float = Field(ge=0)
    unit_count: float = Field(default=0.0, ge=0)
    storage_kind: StorageKind = "perishable"
    category_group: str = "staples"
    protein_bucket: ProteinBucket = "plant_legume"
    is_essential: bool = False
    search_query: str = ""
    pack_grams: float = Field(default=500.0, gt=0)
    unit_price_est_inr: float = Field(default=60.0, gt=0)

    @field_validator("protein_bucket", mode="before")
    @classmethod
    def normalize_bucket(cls, value: Any) -> ProteinBucket:
        return normalize_protein_bucket(value)


class MealSlotEntry(BaseModel):
    day: str
    day_index: int = Field(ge=0, le=6)
    slot: MealSlot
    is_pg_covered: bool = False
    pg_extra_cost_inr: float = 0.0
    recovery_status: Optional[RecoveryStatus] = None
    recovery_note: Optional[str] = None
    recipe_id: str
    title: str
    description: str = ""
    calories_kcal: float = 0.0
    protein_g: float = 0.0
    fiber_g: float = 0.0
    carbs_g: float = 0.0
    fat_g: float = 0.0
    est_cost_inr: float = 0.0
    active_cook_minutes: int = 0
    required_appliances: list[str] = Field(default_factory=list)
    diet_tags: list[str] = Field(default_factory=list)
    allergens: list[str] = Field(default_factory=list)
    ingredients: list[RecipeIngredient] = Field(default_factory=list)


class BOMItem(BaseModel):
    bom_id: str
    canonical_name: str
    storage_kind: StorageKind
    category_group: str
    protein_bucket: ProteinBucket
    is_essential: bool = False
    role: IngredientRole = "optional_swappable"
    recovery_status: RecoveryStatus = "available"
    recovery_note: Optional[str] = None
    original_ingredient: Optional[str] = None
    required_grams: float = 0.0
    required_units: float = 0.0
    monthly_packs: int = 1
    weekly_packs: int = 1
    pack_grams: float = 500.0
    recipe_refs: list[str] = Field(default_factory=list)
    slot_count: int = 0
    matched_sku: Optional[PlanItem] = None
    nutrition_source: str = "reference_db"
    estimate_variance_pct: Optional[float] = None
    portion_confidence: Optional[Literal["high", "medium", "low"]] = None
    stock_status: SKUStockStatus = "in_stock"
    swap_suggestion: Optional[str] = None
    est_weekly_cost_inr: float = 0.0
    est_monthly_cost_inr: float = 0.0
    carryover_qty_grams: float = 0.0
    carryover_qty_units: float = 0.0
    carryover_from_week: Optional[int] = None
    carryover_expired: bool = False
    net_needed_grams: Optional[float] = None
    net_needed_units: Optional[float] = None
    cash_outflow_inr: Optional[float] = None
    amortized_cost_inr: Optional[float] = None

    @field_validator("protein_bucket", mode="before")
    @classmethod
    def normalize_bucket(cls, value: Any) -> ProteinBucket:
        return normalize_protein_bucket(value)


class RecipeSKUMapping(BaseModel):
    bom_id: str
    ingredient_name: str
    recipe_refs: list[str] = Field(default_factory=list)
    storage_kind: StorageKind
    is_essential: bool = False
    role: IngredientRole = "optional_swappable"
    recovery_status: RecoveryStatus = "available"
    original_ingredient: Optional[str] = None
    stock_status: SKUStockStatus = "in_stock"
    sku: Optional[PlanItem] = None
    swap_suggestion: Optional[str] = None
    reason: str = ""


class CartPreviewResponse(BaseModel):
    plan_id: str
    address_id: Optional[str] = None
    horizon: Literal["weekly", "monthly"] = "weekly"
    mappings: list[RecipeSKUMapping] = Field(default_factory=list)
    items: list[PlanItem] = Field(default_factory=list)
    total_cost_inr: float = 0.0
    budget_inr: float = 0.0
    within_budget_tolerance: bool = True
    instamart_count: int = 0
    food_count: int = 0
    in_stock_count: int = 0
    substituted_count: int = 0
    out_of_stock_count: int = 0
    unmatched_count: int = 0
    recovery_summary: dict[str, int] = Field(default_factory=dict)
    recovery_events: list[RecoveryEvent] = Field(default_factory=list)
    order_placed: bool = False


class RecipePlan(BaseModel):
    plan_id: str
    planner_mode: Literal["recipe_first_reverse_bom"] = "recipe_first_reverse_bom"
    intake: StudentIntake = Field(default_factory=StudentIntake)
    bmi_info: BMIInfo = Field(default_factory=BMIInfo)
    pg_baseline_macros: PGBaselineMacros = Field(default_factory=PGBaselineMacros)

    # 7x3 Meal Matrix (21 entries: Mon..Sun x Breakfast/Lunch/Dinner)
    meal_matrix: list[MealSlotEntry] = Field(default_factory=list)

    # Unified Reverse-BOM & Split
    bom_items: list[BOMItem] = Field(default_factory=list)
    bulk_bom_items: list[BOMItem] = Field(default_factory=list)
    perishable_bom_items: list[BOMItem] = Field(default_factory=list)
    cart_items: list[PlanItem] = Field(default_factory=list)
    monthly_cart_items: list[PlanItem] = Field(default_factory=list)

    # Weekly Totals (PG + Recipes combined vs Remaining Gap)
    weekly_budget_inr: float = 0.0
    monthly_budget_inr: float = 0.0
    weekly_recipe_cost_inr: float = 0.0
    weekly_bom_cost_inr: float = 0.0
    monthly_bom_cost_inr: float = 0.0
    within_budget_tolerance: bool = True
    rebalance_status: str = "balanced"
    swaps_performed: int = 0

    # Macro tracking (Recipes only = gap covered; Total = PG + Recipes)
    recipe_weekly_calories_kcal: float = 0.0
    recipe_weekly_protein_g: float = 0.0
    recipe_weekly_fiber_g: float = 0.0
    total_weekly_calories_kcal: float = 0.0
    total_weekly_protein_g: float = 0.0
    total_weekly_fiber_g: float = 0.0
    target_weekly_calories_kcal: float = 0.0
    target_weekly_protein_g: float = 0.0
    target_weekly_fiber_g: float = 0.0
    calories_pct: float = 0.0
    protein_pct: float = 0.0
    fiber_pct: float = 0.0
    protein_in_band: bool = True
    fiber_floor_met: bool = True

    excluded_recipe_ids_by_slot: dict[str, list[str]] = Field(default_factory=dict)
    recovery_events: list[RecoveryEvent] = Field(default_factory=list)
    recovery_summary: dict[str, int] = Field(default_factory=dict)
    queries_used: list[str] = Field(default_factory=list)
    ai_curated: bool = False
    pool_metadata: Optional[dict[str, Any]] = None
    expired_carryover_count: int = 0
    expired_items: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SlotRerollRequest(BaseModel):
    plan: RecipePlan
    day: str
    slot: MealSlot
    exclude_recipe_id: Optional[str] = None


class CartPreviewRequest(BaseModel):
    plan: RecipePlan
    horizon: Literal["weekly", "monthly"] = "weekly"
    essential_quantities: dict[str, int] = Field(default_factory=dict)
    address_id: Optional[str] = None
    addressId: Optional[str] = None

    @model_validator(mode="after")
    def sync_address(self) -> "CartPreviewRequest":
        if not self.address_id and self.addressId:
            self.address_id = self.addressId
        elif self.address_id and not self.addressId:
            self.addressId = self.address_id
        return self


class UserProfileData(BaseModel):
    """Canonical student profile persisted in Supabase (`public.user_profiles.profile_json`).

    Deliberately excludes per-run budgets (`weekly_budget_inr`, `monthly_budget_inr`) and
    session-scoped Swiggy delivery `address_id` / `addressId`.
    """

    model_config = ConfigDict(extra="ignore")

    diet: DietType = "non_veg"
    allergies: list[str] = Field(default_factory=list)
    pg_preset: PGMealPreset = "breakfast_and_dinner"
    pg_covered_slots: Optional[list[MealSlot]] = None
    pg_included_in_rent: bool = True
    pg_weekly_fee_inr: float = Field(default=0.0, ge=0)
    pg_custom_description: Optional[str] = None
    pg_custom_daily_protein_g: Optional[float] = Field(default=None, ge=0)
    pg_custom_daily_calories_kcal: Optional[float] = Field(default=None, ge=0)
    pg_custom_daily_fiber_g: Optional[float] = Field(default=None, ge=0)
    height_cm: Optional[float] = Field(default=None, gt=100, lt=250)
    weight_kg: Optional[float] = Field(default=None, gt=25, lt=250)
    age: Optional[int] = Field(default=None, ge=14, le=90)
    sex: SexType = "male"
    activity_level: ActivityLevel = "moderate"
    goal: GoalType = "maintenance"
    max_cook_minutes_per_day: int = Field(default=20, ge=0, le=180)
    appliances: list[str] = Field(default_factory=lambda: list(DEFAULT_APPLIANCES))
    allow_food_topup: bool = False
    planner_mode: PlannerMode = "monthly_first_4week_split"
    include_ai_schedule: bool = False
    target_daily_protein_g: Optional[float] = Field(default=None, gt=0)
    target_daily_calories_kcal: Optional[float] = Field(default=None, gt=0)
    target_daily_fiber_g: Optional[float] = Field(default=None, gt=0)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_profile_fields(cls, raw: Any) -> Any:
        """Accept legacy sabir v1 profile payloads saved earlier in Supabase without failing."""
        if not isinstance(raw, dict):
            return raw
        data = dict(raw)
        if "diet" not in data and "dietary_preference" in data:
            legacy_diet = str(data.get("dietary_preference") or "").strip().lower()
            data["diet"] = "egg" if legacy_diet == "eggetarian" else (
                legacy_diet if legacy_diet in {"veg", "egg", "non_veg", "vegan", "jain"} else "non_veg"
            )
        if "max_cook_minutes_per_day" not in data and "max_cook_time_min" in data:
            try:
                cook_val = int(round(float(data["max_cook_time_min"])))
                data["max_cook_minutes_per_day"] = max(0, min(180, cook_val))
            except (TypeError, ValueError):
                pass
        for blank_key in (
            "height_cm",
            "weight_kg",
            "age",
            "pg_custom_daily_protein_g",
            "pg_custom_daily_calories_kcal",
            "pg_custom_daily_fiber_g",
            "target_daily_protein_g",
            "target_daily_calories_kcal",
            "target_daily_fiber_g",
        ):
            if data.get(blank_key) == "":
                data[blank_key] = None
        return data

    @model_validator(mode="after")
    def normalize_profile_lists(self) -> "UserProfileData":
        self.allergies = sorted({str(a).strip().lower() for a in self.allergies if str(a).strip()})
        self.appliances = sorted({str(a).strip().lower() for a in self.appliances if str(a).strip()})
        if self.pg_included_in_rent:
            self.pg_weekly_fee_inr = 0.0
        if self.pg_preset != "custom":
            self.pg_custom_description = self.pg_custom_description or None
        return self


class PhoneLoginRequest(BaseModel):
    phone: str = Field(..., min_length=6, max_length=24)


class PhoneLoginResponse(BaseModel):
    authenticated: bool = True
    auth_method: Literal["phone"] = "phone"
    account_key: str
    has_saved_profile: bool = False


class ProfileResponse(BaseModel):
    authenticated: bool
    source: Literal["supabase", "stub", "guest"]
    storage_backend: Literal["supabase", "stub"]
    account_key: Optional[str] = None
    profile: Optional[UserProfileData] = None
    updated_at: Optional[str] = None


class ProfileMergeRequest(BaseModel):
    guest_id: str = Field(..., min_length=1, max_length=128)
    guest_profile: UserProfileData
    guest_updated_at: Optional[str] = None
    guest_dirty: bool = True


class ProfileMergeResponse(BaseModel):
    authenticated: bool = True
    merged: bool
    source: Literal["account", "guest_promoted"]
    storage_backend: Literal["supabase", "stub"]
    account_key: str
    profile: UserProfileData
    updated_at: str
