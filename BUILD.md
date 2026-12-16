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
- **Database & Cache:** SQLite (`data/nutrition_planner.db`)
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
│   └── recipes.py           # Future-scope cart-to-recipe resource allocation & weekly burn-down scorer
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