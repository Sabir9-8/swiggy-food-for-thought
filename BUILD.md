# BUILD.md — Swiggy Food for Thought 2.0: AI Student Nutrition & Budget Planner

## 1. Objective
Build a working prototype for **Swiggy Food for Thought 2.0** that:
1. Captures **Step 1 student intake** first: body metrics (height, weight, age, sex, activity level, goal), dietary preference (`veg`, `eggetarian`, `non_veg`, `jain`), allergies (including `gluten`), available appliances/utensils (`kettle`, `induction`, `pan`, `pot`, `microwave`, `fridge`), daily cooking time limit (minutes), weekly budget (INR), and channel mode (`instamart_only`, `food_only`, `hybrid`).
2. Computes daily and 7-day macro targets (`protein_g`, `calories_kcal`) and sets the target spend band to **`±10%` of weekly budget** (`[0.90 * weekly_budget, 1.10 * weekly_budget]`).
3. Connects via **MCP Streamable HTTP** (with **OAuth 2.1 + PKCE** support and a mock/local catalog mode when offline or unauthenticated) to:
   - **Swiggy Instamart MCP**: `https://mcp.swiggy.com/im`
   - **Swiggy Food MCP**: `https://mcp.swiggy.com/food`
4. Extracts nutrition (`protein_g`, `calories_kcal`, `carbs_g`, `fat_g`) using a **3-tier pipeline**: local SQLite reference lookup (IFCT/INDB schema) with `rapidfuzz` -> structured JSON fallback -> SQLite cache.
5. Optimizes cart selection across the **3 modes** (`instamart_only`, `food_only`, `hybrid`) to stay within `±10%` of `weekly_budget`, syncs the Instamart cart, and verifies checkout totals.
6. Includes a **Future Scope (`recipes.py` + `/recipes/allocate`)** module that scores and ranks highest-resource-allocated recipes using items already in the Instamart cart (maximizing protein per rupee, cart ingredient overlap, cooking time fit, and appliance/utensil compatibility).

---

## 2. Tech Stack
- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2, RapidFuzz, httpx
- **MCP Client:** Official `mcp` Python SDK (`Streamable HTTP` client) + OAuth 2.1 PKCE token manager
- **Database & Cache:** SQLite (`data/nutrition_planner.db`) strictly for ephemeral nutrition lookup/cache, starter recipes, and mock catalog
- **User Profile Store:** Supabase (`public.user_profiles` via PostgREST REST API with `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and server-side HMAC-SHA256 `PROFILE_HASH_SECRET` — schema in `sql/supabase_user_profiles.sql`)
- **AI Fallback (Optional):** Structured JSON output adapter (supports Gemini API or offline mock/local fallback so tests run with zero external keys)
- **Frontend:** React + Vite + Tailwind CSS (in `ui/`)

---

## 3. Target Directory Structure
```text
swiggy-macro-budget-planner/
├── BUILD.md
├── .env.example
├── requirements.txt
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI endpoints: /health, /intake/targets, /plan, /cart/sync, /recipes/allocate
│   ├── models.py            # Pydantic schemas for StudentIntake, CandidateItem, CartPlan, RecipeAllocation
│   ├── nutrition.py         # Pack/portion parser + SQLite IFCT/INDB lookup + RapidFuzz + structured fallback
│   ├── optimizer.py         # Dietary/allergy/appliance/time filter + 3-mode ±10% budget optimizer
│   ├── mcp_client.py        # Separate Streamable HTTP MCP clients for /im and /food + OAuth/mock fallback
│   ├── profile_store.py     # Supabase REST user profile client + HMAC-SHA256 account keying + pytest stub
│   └── recipes.py           # Future-scope cart-to-recipe resource allocation & weekly burn-down scorer
├── sql/
│   └── supabase_user_profiles.sql # Supabase schema & RLS setup for public.user_profiles
├── data/
│   ├── seed_nutrition.py    # Seeds SQLite with sample IFCT/INDB items, mock MCP catalog, and starter recipes
│   └── nutrition_planner.db # Generated SQLite database
├── tests/
│   ├── test_filters_and_modes.py
│   ├── test_budget_tolerance.py
│   └── test_nutrition_cache.py
└── ui/
    ├── package.json
    └── src/
        └── App.jsx          # Step 1 Intake Form + 3-Mode Toggle + ±10% Budget & Macro Dashboard + Cart View

---

## 4. Supabase Profile Setup (Local & Deployed)
1. Create a Supabase project (or reuse one) and run `sql/supabase_user_profiles.sql` in the Supabase SQL Editor to create `public.user_profiles` with Row Level Security enabled.
2. Configure environment variables in local `.env` and your deployment host (e.g., Render / Railway / Fly):
   - `SUPABASE_URL=https://<your-project-ref>.supabase.co`
   - `SUPABASE_SERVICE_ROLE_KEY=<your-service-role-key>` (server-side only; never expose in frontend `VITE_*` variables)
   - `PROFILE_HASH_SECRET=<random-32+-char-secret>` (used for HMAC-SHA256 `account_key` hashing and signed session cookies)
3. Weekly budget (`weekly_budget_inr`), monthly essentials budget, active `channel_mode`, and delivery `address_id` remain session/per-run choices and are never overwritten by saved profile hydration.