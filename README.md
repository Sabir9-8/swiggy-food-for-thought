# Swiggy's MessMate (Swiggy Food for Thought 2.0)

PG-aware dual-mode student meal planner and pack-accurate grocery cart builder powered by **FastAPI**, **React + Vite**, **Swiggy MCP** (OAuth 2.1 PKCE), **Gemini AI**, **Supabase**, and **IFCT/INDB** nutrition data.

Designed for Indian hostel and PG students to turn diet, allergies, hostel appliances, cook-time caps, PG meal coverage, and weekly budgets into realistic meal plans and verified Swiggy Instamart/Food carts — **without ever auto-placing orders**.

---

## Key Features

### Dual Planning Engines
1. **7×3 Recipes → Reverse-BOM → Live Cart** (`POST /plan/recipes`, `/plan/reroll-slot`, `/plan/cart-preview`)
   - Builds a 21-slot (`Mon–Sun × Breakfast/Lunch/Dinner`) meal matrix calibrated to Mifflin-St Jeor BMR/TDEE/protein/fiber targets and PG meal offsets.
   - Supports **Custom PG Partial-Staple Detection** (e.g., *"only rice at lunch and dinner"* keeps meal slots open while skipping duplicate rice purchases in the cart).
   - Aggregates recipe ingredients into a unified shopping Reverse-BOM with `±10%` retail pack budget balancing, optional pantry essentials (defaulting `qty=0` until toggled), and **5-tier stock recovery** (alias retry → same-role substitute → Swiggy Food fallback → computable recipe reroll → safe trim).
2. **Direct 4-Week Split Optimizer** (`POST /plan`, lazy `POST /plan/schedule`, `/plan/reroll`)
   - Optimizes a **28-Day Monthly-First Cart** split across **4 weekly orders** (bulk shelf-stable staples in Week 1, fresh perishables distributed across Weeks 1–4).
   - Defers AI 7-day meal schedule generation cleanly to background `POST /plan/schedule` (with deterministic cart-grounded fallback on transient Gemini 503 spikes).

### Safety, Nutrition & Persistence Guardrails
- **Strict Diet & Allergen Filtering:** Enforces word-boundary checks for `non_veg`, `egg`, `veg`, `vegan`, and `jain` diets plus `dairy`, `egg`, `soy`, `gluten` (`STRICT_GLUTEN_REGEX`), `peanut`, `tree_nuts`, `fish`, and `shellfish`.
- **BMI Guardrails:** Surfaces safety recommendations when `BMI < 18.5` with `fat_loss` (uses maintenance floor) or `BMI >= 30.0` with `muscle_gain`.
- **Safe Cart Verification (`/cart/sync`):** Performs a read-first `get_cart` merge, validates integer step quantities and in-stock status per SKU, redacts all tokens/secrets, and stops strictly before checkout (**zero auto-orders**).
- **Supabase Profile Persistence:** Stores user diet, allergies, PG settings, body metrics, and hostel appliances in `public.user_profiles` using HMAC-SHA256 keyed `account_key`s and explicit **Save Profile** commits (guest drafts stay isolated in `localStorage` until sign-in).
- **Local SQLite (`WAL` Mode):** Stores only ephemeral IFCT/INDB reference tables, MCP response caches, Gemini curator/recipe caches, carryover state, and telemetry (`NUTRITION_DB_PATH`).

---

## Architecture & Repository Layout

```text
swiggy-food-for-thought/
├── app/
│   ├── main.py                  # FastAPI app factory, lifespan HTTP pools, REST routes & static UI serving
│   ├── config.py                # Environment variable loading & Settings dataclass
│   ├── auth.py                  # Swiggy OAuth 2.1 PKCE + dynamic client registration + secret redaction
│   ├── mcp_client.py            # Live/Mock Swiggy IM & Food MCP client (parallel lanes, single-flight, WAL cache)
│   ├── models.py                # Pydantic schemas (StudentIntake, CartPlan, RecipePlan, UserProfileData, etc.)
│   ├── nutrition.py             # 3-tier nutrition resolver (SQLite cache → rapidfuzz IFCT/INDB → LLM/heuristic)
│   ├── pg_offsets.py            # BMI math, TDEE/protein/fiber targets, PG presets & custom PG Gemini/regex parser
│   ├── optimizer.py             # 28-day & 7-day cart optimizer, category caps & 4-week carryover split
│   ├── recipe_planner.py        # 7×3 meal matrix solver, Reverse-BOM aggregator, SKU matcher & cart preview
│   ├── recipes.py               # Built-in curated student recipe matrix library
│   ├── bom_recovery.py          # 5-tier OAuth/OOS recovery helpers & food fallback scoring
│   ├── ai_recipe_generator.py   # Gemini grounded recipe generation, cohort cache & hard safety validator
│   ├── gemini_curator.py        # Concurrent micro-batch Gemini catalog curator & 7-day meal scheduler
│   ├── profile_store.py         # Supabase PostgREST client, HMAC account keying & test-only in-memory stub
│   ├── cart_sync.py             # Read-first per-item Swiggy Instamart/Food cart sync
│   ├── taxonomy.py              # Word-boundary diet/allergen regexes, alias groups & consumption caps
│   ├── sqlite_utils.py          # Shared SQLite WAL + busy_timeout=5000ms connection helper
│   ├── telemetry.py & carryover.py & recipe_pool.py
├── data/
│   └── seed_nutrition.py        # IFCT/INDB seed data & deterministic mock catalog
├── sql/
│   └── supabase_user_profiles.sql # Supabase public.user_profiles table + RLS & service_role grants
├── ui/
│   ├── src/
│   │   ├── App.jsx              # Main MessMate shell, auth/profile hydration, planner state & drawers
│   │   ├── api.js               # Credentialed fetch wrapper (VITE_API_BASE_URL / /api proxy)
│   │   ├── profileDraft.js      # Guest localStorage draft lifecycle & field validation
│   │   └── components/          # DiscoverLayer, ConfigureSheet, ProfileSheet, PlanDashboard, RecipeMatrixDashboard, CartDrawer, AddressSheet
│   ├── vite.config.js           # Dev proxy (/api → http://127.0.0.1:8000)
│   └── package.json
├── tests/                       # Pytest unit & integration suite (98 tests)
├── .env.example
└── requirements.txt
```

---

## Local Setup & Quick Start

### Prerequisites
- **Python 3.11+** (tested on Python 3.14)
- **Node.js 18+ & npm**
- Optional for live mode: **Swiggy account** (via OAuth 2.1 PKCE), **Gemini API key**, and a **Supabase project**

### 1. Backend Setup
```bash
# Clone and enter the repo
git clone https://github.com/Sabir9-8/swiggy-food-for-thought.git
cd swiggy-food-for-thought

# Create virtual environment & install Python dependencies
python3 -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\activate         # Windows

pip install -r requirements.txt

# Configure environment variables
cp .env.example .env
# Edit .env with your keys (see Environment Variables below)

# Seed local SQLite IFCT/INDB reference nutrition database
python -m data.seed_nutrition
```

### 2. Supabase Database Setup (Optional Locally, Recommended for Profile Sync)
1. Open your Supabase project → **SQL Editor**.
2. Run the contents of [`sql/supabase_user_profiles.sql`](sql/supabase_user_profiles.sql) to create `public.user_profiles`, enable Row Level Security, and grant access to `service_role`.
3. Set `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` (use the secret/`service_role` key, **never** the public `anon` key or a `VITE_*` variable), and `PROFILE_HASH_SECRET` in `.env`.

### 3. Frontend Setup
```bash
npm --prefix ui install
```

### 4. Running Locally

**Development mode (FastAPI + Vite HMR proxy):**
```bash
# Terminal 1 — Backend (http://127.0.0.1:8000)
.venv/bin/uvicorn app.main:app --reload --port 8000 --env-file .env

# Terminal 2 — Frontend (http://localhost:5173)
npm --prefix ui run dev -- --port 5173
```
Open `http://localhost:5173`. In Vite dev mode, `/api/*` proxies cleanly to `http://127.0.0.1:8000`.

**Single-server local production preview (FastAPI serving built UI):**
```bash
npm --prefix ui run build
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --env-file .env
```
Open `http://localhost:8000`.

### 5. Running Tests & Builds
```bash
# Backend unit & integration tests (98 tests)
.venv/bin/pytest -v

# Frontend profile draft tests
node --test ui/src/profileDraft.test.mjs

# Frontend production bundle
npm --prefix ui run build
```

---

## Environment Variables Reference

All runtime settings are loaded in [`app/config.py`](app/config.py) and [`ui/src/api.js`](ui/src/api.js). Notice that **`USE_MOCK_MCP` defaults to `true` when unset**, so explicitly set `USE_MOCK_MCP=false` in live/production environments if you want Live Swiggy MCP.

### Core Mode & Swiggy MCP / OAuth

| Variable | Required? | Default | Purpose |
|---|---|---|---|
| `USE_MOCK_MCP` | **Yes in Prod** | `true` (code fallback) / `false` (`.env.example`) | `false` uses live `mcp.swiggy.com` + OAuth + saved Swiggy addresses; `true` uses seeded `MOCK_CATALOG` for offline demos/tests. |
| `SWIGGY_IM_MCP_URL` | No | `https://mcp.swiggy.com/im` | Swiggy Instamart MCP endpoint. |
| `SWIGGY_FOOD_MCP_URL` | No | `https://mcp.swiggy.com/food` | Swiggy Food MCP endpoint. |
| `SWIGGY_OAUTH_AUTH_URL` | No | `https://mcp.swiggy.com/auth/authorize` | OAuth 2.1 authorization URL. |
| `SWIGGY_OAUTH_TOKEN_URL` | No | `https://mcp.swiggy.com/auth/token` | OAuth 2.1 token exchange/refresh URL. |
| `SWIGGY_OAUTH_CLIENT_ID` | No | `swiggy-food-for-thought` | Default OAuth client ID (RFC 7591 dynamic registration overrides automatically when supported). |
| `SWIGGY_OAUTH_REDIRECT_URI` | **Yes if deployed** | `http://127.0.0.1:8000/auth/callback` | Public callback URL registered during Swiggy OAuth (must match your deployed backend `/auth/callback` URL). |
| `SWIGGY_OAUTH_SCOPE` | No | `mcp:tools` | Requested Swiggy MCP OAuth scope. |

### AI (Gemini / Fallback LLM)

| Variable | Required? | Default | Purpose |
|---|---|---|---|
| `GEMINI_API_KEY` *(or `GOOGLE_API_KEY`)* | Recommended | `""` | Enables AI catalog curation, custom PG NLP menu parsing, dynamic recipe generation, and 7-day meal scheduling. Falls back gracefully if unset or rate-limited. |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Gemini model ID passed to the Generative Language API. |
| `GEMINI_CURATOR_MIN_UNCACHED` | No | `4` | Minimum number of uncached SKUs before `/plan/recipes` triggers a remote Gemini curation call. |
| `LLM_API_KEY`, `LLM_API_URL`, `LLM_MODEL` | No | `""` | Optional OpenAI-compatible Tier 2 nutrition macro fallback when IFCT/INDB fails. |

### Supabase User Profiles, Sessions & Storage

| Variable | Required? | Default | Purpose |
|---|---|---|---|
| `SUPABASE_URL` | Recommended | `""` | Supabase project REST base URL (e.g. `https://<ref>.supabase.co`). Backend falls back to in-memory store (tests only) if unset. |
| `SUPABASE_SERVICE_ROLE_KEY` | Recommended | `""` | Backend-only Supabase `service_role` or `sb_secret_*` key. Never place in `VITE_*` or commit to git. |
| `PROFILE_HASH_SECRET` | **Yes in Prod** | Dev fallback secret | Long random secret used for HMAC-SHA256 `account_key` hashing and signing `HttpOnly` session cookies (`python -c "import secrets; print(secrets.token_urlsafe(32))"`). |
| `NUTRITION_DB_PATH` | No | `data/nutrition.db` | Path to local SQLite cache & IFCT/INDB reference database (`WAL` mode). |
| `TOKEN_STORE_PATH` | No | `.tokens/swiggy_oauth.json` | Path (`0o600` on POSIX) for persisting the active Swiggy OAuth token record. |
| `TELEMETRY_JSONL_PATH` | No | unset | Optional path to also append redacted planner/MCP JSONL telemetry events. |

### Cross-Origin, Cookies & Frontend Build

| Variable | Required? | Default | Purpose |
|---|---|---|---|
| `CORS_ORIGINS` | **Yes if split deploy** | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed browser origins (`allow_credentials=True`; do not use `*`). |
| `UI_REDIRECT_URL` | **Yes if split deploy** | `""` | Frontend URL redirected to after `/auth/callback` completes (e.g. `https://your-app.vercel.app`). Origin is also added cleanly to CORS & HTTPS cookie detection. |
| `COOKIE_SECURE` | No | Auto-detected | Optional explicit cookie `Secure` override (`true`/`false`). Auto-enables on HTTPS (`x-forwarded-proto` / `UI_REDIRECT_URL`). |
| `COOKIE_SAMESITE` | No | Auto-detected | Optional explicit cookie `SameSite` override (`lax`/`none`/`strict`). Auto-uses `none` when `Secure=true`, else `lax`. |
| `VITE_API_BASE_URL` | **Yes if UI & API on separate hosts** | `/api` on port `5173`, else `""` (same origin) | Build-time Vite env var pointing the React UI to your deployed FastAPI base URL (e.g. `https://api.example.com`). |

---

## Deployment Guide & Readiness Checklist

### Option A — Single-Host Deployment (FastAPI serving `ui/dist`, e.g. Render / Railway / VPS)
FastAPI automatically mounts `ui/dist/assets`, `/manifest.json`, and `/` when `ui/dist` is built (`app/main.py:735-755`).
1. **Build command:**
   ```bash
   pip install -r requirements.txt && python -m data.seed_nutrition && npm --prefix ui ci && npm --prefix ui run build
   ```
2. **Start command:**
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
   ```
3. Set `USE_MOCK_MCP=false` (or `true` for sandbox demo), `PROFILE_HASH_SECRET`, `GEMINI_API_KEY`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `SWIGGY_OAUTH_REDIRECT_URI=https://<your-domain>/auth/callback` (leave `UI_REDIRECT_URL` & `VITE_API_BASE_URL` empty since frontend and API share the same origin).

### Option B — Split Deployment (Vercel Frontend + Render/Railway Backend)
1. Deploy **FastAPI** first with `USE_MOCK_MCP=false`, `PROFILE_HASH_SECRET`, `GEMINI_API_KEY`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SWIGGY_OAUTH_REDIRECT_URI=https://<backend-domain>/auth/callback`, `UI_REDIRECT_URL=https://<frontend-domain>`, and `CORS_ORIGINS=https://<frontend-domain>`.
2. Deploy **`ui/`** on Vercel (`Root Directory: ui`, `Build Command: npm run build`, `Output Directory: dist`) with **`VITE_API_BASE_URL=https://<backend-domain>`**.

### Production Operational Caveats to Note
- **Single-token OAuth store (`TOKEN_STORE_PATH`):** Swiggy OAuth tokens currently persist in one local JSON file (`.tokens/swiggy_oauth.json`), isolated per browser by a signed cookie so unauthenticated browsers cannot read another user's session, though a new Swiggy login on the same backend overwrites the shared file. Suitable for single-user or guided demo deployments; multi-tenant concurrent Swiggy logins would require per-user encrypted token storage in Supabase.
- **Ephemeral container storage:** On platforms without persistent disks, `.tokens/swiggy_oauth.json` and `data/nutrition.db` reset on container restarts (re-seeded cleanly on boot, while Supabase `public.user_profiles` persists permanently).
- **Phone login endpoint:** `POST /auth/phone` intentionally returns HTTP `403` pending OTP verification; user identity attaches via Swiggy OAuth (`/auth/login` → `/auth/callback`).

---

## Verification Status
- **Backend tests:** `.venv/bin/pytest -v` (`98` tests covering diet/allergen filters, nutrition math, 4-week split conservation, Supabase REST & HMAC isolation, 5-tier recovery, partial-PG staples, and latency/concurrency paths)
- **Frontend tests & build:** `node --test ui/src/profileDraft.test.mjs` + `npm --prefix ui run build`
- **Health endpoint:** `GET /health` reports live MCP mode, auth status, Gemini availability, and Supabase key validation (`sb_secret` vs accidental `anon` key warnings).
