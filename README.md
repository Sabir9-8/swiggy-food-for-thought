# Swiggy Food for Thought 2.0

Dual-horizon student meal planner (**28-Day Monthly-First → 4-Week Shelf-Life Split**) powered by Swiggy MCP (OAuth 2.1 PKCE), IFCT/INDB nutrition data, PG meal baseline offsets, and a low-friction React UI.

## Quick Start

### 1. Backend
```bash
python -m venv .venv
.venv\Scripts\activate  # Windows
pip install -r requirements.txt
copy .env.example .env
python -m data.seed_nutrition
uvicorn app.main:app --reload
```

### 2. Frontend
```bash
npm --prefix ui install
npm --prefix ui run dev
```

### 3. Tests & Build
```bash
pytest -v
npm --prefix ui run build
```

## Key Architecture & Guardrails
- **Required keyword-only `horizon_days`**: `_marginal_score()` and `_solve_horizon()` never default to 28 days.
- **Word-boundary regexes**: `"Mixed Vegetables Pack"` (with `"mixed veggies"` only in aliases) prevents phantom egg matches.
- **6-query MCP priority cap**: Tier 1 (`eggs`/`chicken`/`curd`), Tier 2 (`salt` + `cooking oil`/`butter`), Tier 3 (`soya chunks`/`tofu`/`dal`).
- **Floor-repair protein ceiling**: stops cleanly with `below_band_after_rebalance=True` when no low-protein fillers remain at `>= 105%` protein.
- **Canonical `ProteinBucket` enum**: normalizes legacy `"egg"` → `"eggs"`.
- **Resilient per-item cart sync**: returns `added` | `skipped_stock` | `failed_schema` per SKU, redacts bearer tokens, and never auto-places orders.
- **Real addresses only**: `USE_MOCK_MCP=false` never falls back to mock addresses and requires OAuth 2.1 PKCE (`401` + `login_url`).
