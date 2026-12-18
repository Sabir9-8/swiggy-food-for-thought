from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator


Sex = Literal["male", "female", "other"]
ActivityLevel = Literal["sedentary", "light", "moderate", "active", "very_active"]
FitnessGoal = Literal["fat_loss", "maintenance", "muscle_gain"]
DietaryPreference = Literal["veg", "eggetarian", "non_veg", "jain"]
Appliance = Literal[
    "kettle",
    "induction",
    "gas_stove",
    "pan",
    "pot",
    "microwave",
    "fridge",
]
ChannelMode = Literal["instamart_only", "food_only", "hybrid"]
ItemChannel = Literal["instamart", "food"]
DietClassification = Literal["jain", "veg", "eggetarian", "non_veg"]
EssentialsScope = Literal["cooking_basics", "pantry_staples"]
SyncSourcePlan = Literal["weekly", "monthly"]
BudgetStatus = Literal["in_band", "below_band", "above_band"]


class StudentIntake(BaseModel):
    """Step 1 intake parameters collected before planning."""

    height_cm: float = Field(..., ge=100, le=240, description="Height in centimeters")
    weight_kg: float = Field(..., ge=30, le=220, description="Weight in kilograms")
    age: int = Field(..., ge=15, le=90, description="Age in years")
    sex: Sex = "male"
    activity_level: ActivityLevel = "moderate"
    goal: FitnessGoal = "muscle_gain"
    dietary_preference: DietaryPreference = "veg"
    allergies: list[str] = Field(
        default_factory=list,
        description="Allergens to exclude, e.g. ['gluten', 'peanut', 'dairy']",
    )
    appliances: list[Appliance] = Field(
        default_factory=lambda: ["kettle"],
        description="Available hostel/home appliances and utensils",
    )
    max_cook_time_min: int = Field(
        default=20,
        ge=0,
        le=180,
        description="Daily maximum cooking time in minutes",
    )
    weekly_budget_inr: float = Field(
        ...,
        gt=0,
        le=50000,
        description="Weekly food + grocery budget in INR",
    )
    monthly_essentials_budget_inr: float = Field(
        default=300.0,
        ge=0,
        le=5000,
        description="Separate monthly budget in INR for 1-month cooking essentials (salt, butter, oil, ghee).",
    )
    include_monthly_essentials: bool = Field(
        default=True,
        description="When False, /plan computes only the ±10% weekly macro plan and leaves monthly essentials empty.",
    )
    channel_mode: ChannelMode = "hybrid"
    city: str = "Bengaluru"
    address_id: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    single_restaurant_food: bool = False
    force_refresh: bool = False
    excluded_item_ids: list[str] = Field(
        default_factory=list,
        description="Item IDs disliked/excluded by the user during planning or reroll.",
    )

    @field_validator("allergies", mode="before")
    @classmethod
    def normalize_allergies(cls, value: list[str] | None) -> list[str]:
        if not value:
            return []
        return sorted({str(a).strip().lower() for a in value if str(a).strip()})


class MacroTargets(BaseModel):
    """Computed daily and 7-day macro + +/-10% budget targets."""

    bmr_kcal: float
    tdee_kcal: float
    daily_calories_kcal: float
    daily_protein_g: float
    daily_carbs_g: float
    daily_fat_g: float
    weekly_calories_kcal: float
    weekly_protein_g: float
    weekly_carbs_g: float
    weekly_fat_g: float
    weekly_budget_inr: float
    budget_min_inr: float
    budget_max_inr: float
    bmi: float | None = None
    underweight_fat_loss_warning: str | None = None


class ParsedPackInfo(BaseModel):
    """Extracted weight/volume/count metadata from a product or dish string."""

    raw_text: str
    total_grams: float | None = None
    unit_count: int | None = None
    unit_grams: float | None = None
    is_liquid: bool = False


class NutritionBreakdown(BaseModel):
    """Macro breakdown for a full pack or restaurant dish portion."""

    calories_kcal: float = Field(..., ge=0)
    protein_g: float = Field(..., ge=0)
    carbs_g: float = Field(..., ge=0)
    fat_g: float = Field(..., ge=0)
    fiber_g: float = Field(default=0.0, ge=0)
    source: Literal[
        "ifct_indb_exact",
        "ifct_indb_fuzzy",
        "structured_fallback",
        "cache",
    ]
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    matched_reference_name: str | None = None
    parsed_weight_g: float | None = None
    parsed_count: int | None = None


class CandidateItem(BaseModel):
    """Normalized catalog item from Swiggy Instamart or Swiggy Food MCP."""

    item_id: str
    name: str
    channel: ItemChannel
    category: str
    brand_or_restaurant: str = ""
    pack_or_portion: str
    price_inr: float = Field(..., gt=0)
    diet_classification: DietClassification
    allergens: list[str] = Field(default_factory=list)
    prep_time_min: int = Field(default=0, ge=0)
    appliance_options: list[list[Appliance]] = Field(
        default_factory=list,
        description="List of acceptable appliance/utensil combos; empty means ready-to-eat",
    )
    requires_fridge: bool = False
    servings_per_unit: int = Field(default=1, ge=1)
    max_weekly_units: int = Field(default=7, ge=1)
    nutrition: NutritionBreakdown | None = None
    description: str = ""
    restaurant_id: str | None = None
    spin_id: str | None = None
    food_variants: list[dict[str, Any]] = Field(default_factory=list)
    food_variants_v2: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("allergens", mode="before")
    @classmethod
    def normalize_item_allergens(cls, value: list[str] | None) -> list[str]:
        if not value:
            return []
        return sorted({str(a).strip().lower() for a in value if str(a).strip()})


class PlannedCartItem(BaseModel):
    """Selected item and quantity in the weekly nutrition plan."""

    item: CandidateItem
    quantity: int = Field(..., ge=1)
    line_total_inr: float
    total_protein_g: float
    total_calories_kcal: float
    total_carbs_g: float
    total_fat_g: float
    protein_per_rupee: float


class CartPlan(BaseModel):
    """Optimized 7-day plan across Instamart and/or Swiggy Food."""

    plan_id: str
    intake: StudentIntake
    targets: MacroTargets
    items: list[PlannedCartItem]
    instamart_items: list[PlannedCartItem]
    food_items: list[PlannedCartItem]
    total_cost_inr: float
    instamart_cost_inr: float
    food_cost_inr: float
    budget_min_inr: float
    budget_max_inr: float
    within_budget_tolerance: bool
    budget_status: BudgetStatus = "in_band"
    below_band_after_rebalance: bool = False
    budget_delta_pct: float
    total_protein_g: float
    total_calories_kcal: float
    total_carbs_g: float
    total_fat_g: float
    protein_attainment_pct: float
    calorie_attainment_pct: float
    macro_status: dict[str, Any] = Field(default_factory=dict)
    monthly_essentials: list[PlannedCartItem] = Field(
        default_factory=list,
        description="Separate 1-month cooking essentials (salt, butter/oil/ghee) budgeted apart from the weekly protein & meal cart.",
    )
    monthly_essentials_cost_inr: float = 0.0
    monthly_essentials_budget_inr: float = 0.0
    warnings: list[str] = Field(default_factory=list)
    reroll_message: str | None = None
    mcp_mode: Literal["mock", "live"] = "mock"


class RerollItemRequest(BaseModel):
    """Request to reroll a single disliked item within the same nutritional/culinary line."""

    plan: CartPlan
    target_item_id: str
    excluded_item_ids: list[str] = Field(default_factory=list)


class MonthlyEssentialsRequest(BaseModel):
    """Independent intake parameters for 1-month cooking & pantry essentials planning."""

    dietary_preference: DietaryPreference = "veg"
    allergies: list[str] = Field(default_factory=list)
    appliances: list[Appliance] = Field(default_factory=lambda: ["kettle"])
    max_cook_time_min: int = Field(default=20, ge=0, le=180)
    monthly_budget_inr: float = Field(default=300.0, gt=0, le=5000)
    scope: EssentialsScope = "cooking_basics"
    city: str = "Bengaluru"
    address_id: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    force_refresh: bool = False
    excluded_item_ids: list[str] = Field(default_factory=list)

    @field_validator("allergies", mode="before")
    @classmethod
    def normalize_essentials_allergies(cls, value: list[str] | None) -> list[str]:
        if not value:
            return []
        return sorted({str(a).strip().lower() for a in value if str(a).strip()})


class MonthlyEssentialsPlan(BaseModel):
    """Independent 1-month essentials plan separate from the 7-day ±10% weekly plan."""

    plan_id: str
    request: MonthlyEssentialsRequest
    items: list[PlannedCartItem] = Field(default_factory=list)
    total_cost_inr: float = 0.0
    monthly_budget_inr: float = 300.0
    remaining_budget_inr: float = 300.0
    within_budget: bool = True
    scope: EssentialsScope = "cooking_basics"
    warnings: list[str] = Field(default_factory=list)
    reroll_message: str | None = None
    mcp_mode: Literal["mock", "live"] = "mock"


class RerollEssentialsRequest(BaseModel):
    """Request to swap a disliked monthly essential within the independent monthly budget."""

    plan: MonthlyEssentialsPlan
    target_item_id: str
    excluded_item_ids: list[str] = Field(default_factory=list)


class CartSyncItem(BaseModel):
    item_id: str
    name: str
    channel: ItemChannel
    quantity: int = Field(..., ge=1)
    unit_price_inr: float = Field(..., gt=0)
    protein_g: float | None = Field(default=None, ge=0)
    source_plan: SyncSourcePlan = "weekly"
    spin_id: str | None = None
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    food_variants: list[dict[str, Any]] = Field(default_factory=list)
    food_variants_v2: list[dict[str, Any]] = Field(default_factory=list)


class CartSyncRequest(BaseModel):
    plan_id: str | None = None
    items: list[CartSyncItem] = Field(default_factory=list)
    weekly_items: list[CartSyncItem] | None = None
    monthly_items: list[CartSyncItem] | None = None
    include_weekly: bool = True
    include_monthly: bool = False
    verify_checkout: bool = True
    weekly_budget_inr: float | None = Field(default=None, gt=0)
    monthly_essentials_budget_inr: float = Field(default=0.0, ge=0, le=5000)
    fees_and_taxes_inr: float = Field(default=0.0, ge=0.0)
    address_id: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class CartSyncResponse(BaseModel):
    synced: bool
    mcp_mode: Literal["mock", "live"]
    included_weekly: bool = True
    included_monthly: bool = False
    weekly_planned_total_inr: float = 0.0
    monthly_planned_total_inr: float = 0.0
    instamart_cart_id: str | None = None
    food_cart_id: str | None = None
    instamart_verified_total_inr: float
    food_verified_total_inr: float
    grand_verified_total_inr: float
    checkout_ready: bool
    live_mutation_executed: bool = False
    resynced: bool = False
    trimmed_items: list[str] = Field(default_factory=list)
    weekly_trimmed_items: list[str] = Field(default_factory=list)
    monthly_trimmed_items: list[str] = Field(default_factory=list)
    within_budget_tolerance: bool = True
    details: list[str] = Field(default_factory=list)


class AddressOption(BaseModel):
    id: str
    label: str = ""
    address_line: str = ""
    category: str = ""


class AddressListResponse(BaseModel):
    mcp_mode: Literal["mock", "live"]
    addresses: list[AddressOption] = Field(default_factory=list)
    default_address_id: str | None = None
    has_more: bool = False
    page: int = 1


class RecipeAllocationRequest(BaseModel):
    """Future-scope request to rank recipes using current cart items."""

    cart_items: list[PlannedCartItem]
    appliances: list[Appliance] = Field(default_factory=lambda: ["kettle"])
    max_cook_time_min: int = Field(default=20, ge=0, le=180)
    dietary_preference: DietaryPreference = "veg"
    allergies: list[str] = Field(default_factory=list)
    top_k: int = Field(default=5, ge=1, le=20)

    @field_validator("allergies", mode="before")
    @classmethod
    def normalize_req_allergies(cls, value: list[str] | None) -> list[str]:
        if not value:
            return []
        return sorted({str(a).strip().lower() for a in value if str(a).strip()})


class ScoredRecipe(BaseModel):
    recipe_id: str
    name: str
    diet_classification: DietClassification
    prep_time_min: int
    appliance_options: list[list[Appliance]]
    ingredients_used: list[str]
    matched_cart_ingredients: list[str]
    missing_ingredients: list[str]
    cart_overlap_pct: float
    estimated_protein_g: float
    estimated_calories_kcal: float
    estimated_cost_inr: float
    protein_per_rupee: float
    resource_allocation_score: float
    burn_down_servings: int
    instructions_summary: str


class RecipeAllocationResponse(BaseModel):
    recipes: list[ScoredRecipe]
    weekly_burn_down_coverage_pct: float
    notes: list[str] = Field(default_factory=list)


class UserProfileData(BaseModel):
    """Persistent user profile fields stored in Supabase (excludes session-only budget/mode/address)."""

    height_cm: float = Field(default=175, ge=100, le=240)
    weight_kg: float = Field(default=70, ge=30, le=220)
    age: int = Field(default=21, ge=15, le=90)
    sex: Sex = "male"
    activity_level: ActivityLevel = "moderate"
    goal: FitnessGoal = "muscle_gain"
    dietary_preference: DietaryPreference = "veg"
    allergies: list[str] = Field(default_factory=list)
    appliances: list[Appliance] = Field(default_factory=lambda: ["kettle", "fridge"])
    max_cook_time_min: int = Field(default=15, ge=0, le=180)

    @field_validator("allergies", mode="before")
    @classmethod
    def normalize_profile_allergies(cls, value: list[str] | None) -> list[str]:
        if not value:
            return []
        return sorted({str(a).strip().lower() for a in value if str(a).strip()})


class ProfileResponse(BaseModel):
    authenticated: bool
    source: Literal["supabase", "stub", "guest"]
    account_key: str | None = None
    profile: UserProfileData | None = None
    updated_at: str | None = None


class ProfileMergeRequest(BaseModel):
    guest_id: str | None = None
    guest_profile: UserProfileData
    guest_updated_at: str | None = None
    guest_dirty: bool = True


class ProfileMergeResponse(BaseModel):
    authenticated: bool = True
    merged: bool
    source: Literal["account", "guest_promoted"]
    storage_backend: Literal["supabase", "stub"]
    account_key: str
    profile: UserProfileData
    updated_at: str


class PhoneLoginRequest(BaseModel):
    phone: str = Field(..., min_length=6, max_length=32)


class PhoneLoginResponse(BaseModel):
    authenticated: bool = True
    auth_method: Literal["phone"] = "phone"
    account_key: str
    has_saved_profile: bool = False

