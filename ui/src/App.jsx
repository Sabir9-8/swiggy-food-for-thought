import React, { useEffect, useMemo, useState } from 'react'
import {
  Calendar,
  ChevronDown,
  Home,
  MapPin,
  ShieldCheck,
  ShoppingCart,
  Sparkles,
  UserRound,
  UtensilsCrossed,
} from 'lucide-react'
import {
  fetchAddresses,
  fetchCartPreview,
  fetchHealth,
  fetchLoginUrl,
  generatePlan,
  generateRecipePlan,
  logoutSwiggy,
  rerollPlanItem,
  rerollRecipeSlot,
  syncCart,
} from './api.js'
import AddressSheet from './components/AddressSheet.jsx'
import ProfileSheet from './components/ProfileSheet.jsx'
import PlannerPanel, { PG_PRESET_OPTIONS } from './components/PlannerPanel.jsx'
import PlanDashboard from './components/PlanDashboard.jsx'
import RecipeMatrixDashboard from './components/RecipeMatrixDashboard.jsx'
import { PlanSkeleton, SwiggyPinLogo, Toast } from './components/IconsAndBadges.jsx'

function WelcomePreview({
  weeklyBudget,
  monthlyBudget,
  diet,
  pgPreset,
  heightCm,
  weightKg,
  selectedAddress,
  onOpenAddress,
  onOpenProfile,
  onConnect,
  needsAuth,
}) {
  const pg = PG_PRESET_OPTIONS.find((p) => p.id === pgPreset) || PG_PRESET_OPTIONS[0]
  const dietLabel =
    {
      non_veg: 'Non-Veg',
      egg: 'Eggetarian',
      veg: 'Pure Veg',
      vegan: 'Vegan',
      jain: 'Jain',
    }[diet] || diet

  const addrTag =
    selectedAddress?.addressTag ||
    selectedAddress?.label ||
    selectedAddress?.addressCategory ||
    null

  return (
    <div className="space-y-4 animate-fade-up">
      {/* Hero Banner */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-ink via-[#262638] to-[#342318] p-6 text-white shadow-card sm:p-8">
        <div className="pointer-events-none absolute -right-12 -top-12 h-52 w-52 rounded-full bg-swiggy-500/25 blur-3xl" />
        <div className="relative">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-[11px] font-bold uppercase tracking-wider text-swiggy-200 ring-1 ring-white/15">
              <Sparkles className="h-3.5 w-3.5" /> Recipe-First → Reverse-BOM
            </span>
            {addrTag && (
              <button
                type="button"
                onClick={onOpenAddress}
                className="inline-flex items-center gap-1 rounded-full bg-white/10 px-3 py-1 text-[11px] font-semibold text-white/90 ring-1 ring-white/15 hover:bg-white/20"
              >
                <MapPin className="h-3 w-3 text-swiggy-400" />
                {addrTag}
              </button>
            )}
          </div>
          <h2 className="mt-3 font-display text-2xl font-extrabold leading-tight tracking-tight sm:text-3xl">
            Real student meals.
            <br />
            <span className="text-swiggy-400">Live Swiggy groceries.</span>
          </h2>
          <p className="mt-2.5 max-w-lg text-sm leading-relaxed text-white/75">
            Build a BMI-calibrated 7×3 weekly menu around your PG meals, fetch the exact live
            Instamart & Food SKUs for your address, preview mappings, and fill your cart safely.
          </p>

          <div className="mt-5 grid grid-cols-3 gap-2.5 sm:max-w-lg">
            <div className="rounded-2xl bg-white/10 p-3 ring-1 ring-white/10">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-white/60">
                Budget
              </div>
              <div className="mt-0.5 font-display text-sm font-extrabold tabular-nums sm:text-base">
                ₹{Number(weeklyBudget || 0).toLocaleString('en-IN')}/wk
              </div>
              <div className="text-[10px] text-white/60 tabular-nums">
                ₹{Number(monthlyBudget || 0).toLocaleString('en-IN')}/mo
              </div>
            </div>
            <div className="rounded-2xl bg-white/10 p-3 ring-1 ring-white/10">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-white/60">
                Diet
              </div>
              <div className="mt-0.5 font-display text-sm font-extrabold sm:text-base">
                {dietLabel}
              </div>
              <div className="text-[10px] text-white/60">Hard filtered</div>
            </div>
            <button
              type="button"
              onClick={onOpenProfile}
              className="rounded-2xl bg-white/10 p-3 text-left ring-1 ring-white/10 transition hover:bg-white/20"
            >
              <div className="text-[10px] font-semibold uppercase tracking-wide text-white/60">
                PG / Body
              </div>
              <div className="mt-0.5 font-display text-sm font-extrabold tabular-nums sm:text-base">
                -{pg.p}g P/d
              </div>
              <div className="text-[10px] text-white/60 tabular-nums">
                {heightCm && weightKg ? `${heightCm}cm · ${weightKg}kg` : 'Tap to tune BMI'}
              </div>
            </button>
          </div>

          {needsAuth && (
            <button
              type="button"
              onClick={onConnect}
              className="mt-5 inline-flex items-center gap-2 rounded-2xl bg-swiggy-500 px-5 py-3 text-sm font-bold text-white shadow-glow transition hover:bg-swiggy-600 active:scale-[0.99]"
            >
              Connect Swiggy to Load Real Addresses
            </button>
          )}
        </div>
      </div>

      {/* 3-Step Visual Explainer */}
      <div className="grid gap-3 sm:grid-cols-3">
        {[
          {
            icon: Calendar,
            title: 'PG-Aware 7×3 Matrix',
            body: 'Subtracts PG breakfast/dinner macros at ₹0 extra when rent-included and balances kcal + protein + fiber floor.',
            tint: 'bg-instamart-50 text-instamart-700',
          },
          {
            icon: UtensilsCrossed,
            title: 'Targeted Live BOM',
            body: 'Queries Swiggy MCP only for the exact ingredients your recipes actually need — cached & Gemini curated.',
            tint: 'bg-sky-50 text-sky-700',
          },
          {
            icon: ShieldCheck,
            title: 'Preview & Safe Fill',
            body: 'Inspect recipe → SKU stock & swap status before syncing. Stops at cart read-back — zero orders placed.',
            tint: 'bg-swiggy-50 text-swiggy-700',
          },
        ].map(({ icon: Icon, title, body, tint }) => (
          <div key={title} className="rounded-2xl bg-white p-4 shadow-card ring-1 ring-line/80">
            <div className={`inline-flex h-9 w-9 items-center justify-center rounded-xl ${tint}`}>
              <Icon className="h-4 w-4" />
            </div>
            <h3 className="mt-3 font-display text-sm font-bold text-ink">{title}</h3>
            <p className="mt-1 text-xs leading-relaxed text-muted">{body}</p>
          </div>
        ))}
      </div>
    </div>
  )
}

export default function App() {
  const [health, setHealth] = useState({
    use_mock_mcp: false,
    authenticated: false,
    gemini_enabled: false,
    gemini_model: null,
  })
  const [addresses, setAddresses] = useState([])
  const [selectedAddressId, setSelectedAddressId] = useState('')
  const [addressError, setAddressError] = useState('')
  const [loadingAddresses, setLoadingAddresses] = useState(false)

  // Modals / Sheets
  const [addressSheetOpen, setAddressSheetOpen] = useState(false)
  const [profileSheetOpen, setProfileSheetOpen] = useState(false)

  // Mobile Tab Navigation ('plan' | 'meals' | 'cart')
  const [mobileNav, setMobileNav] = useState('plan')
  const [recipeSubTab, setRecipeSubTab] = useState('matrix')

  // 3-Tap Quick Start State
  const [weeklyBudget, setWeeklyBudget] = useState(1500)
  const [monthlyBudget, setMonthlyBudget] = useState(6000)
  const [diet, setDiet] = useState('non_veg')
  const [allergies, setAllergies] = useState([])
  const [pgPreset, setPgPreset] = useState('breakfast_and_dinner')
  const [pgIncludedInRent, setPgIncludedInRent] = useState(true)
  const [pgWeeklyFee, setPgWeeklyFee] = useState(0)

  // Profile / Kitchen State
  const [heightCm, setHeightCm] = useState('')
  const [weightKg, setWeightKg] = useState('')
  const [age, setAge] = useState('')
  const [sex, setSex] = useState('male')
  const [activityLevel, setActivityLevel] = useState('moderate')
  const [goal, setGoal] = useState('maintenance')
  const [maxCookMinutes, setMaxCookMinutes] = useState(20)
  const [appliances, setAppliances] = useState(['kettle', 'induction', 'pan', 'pot', 'fridge'])
  const [allowFoodTopup, setAllowFoodTopup] = useState(true)
  const [pgCustomDesc, setPgCustomDesc] = useState('')

  // Results & UI State
  const [plannerEngine, setPlannerEngine] = useState('recipes') // 'recipes' | 'cart'
  const [recipePlan, setRecipePlan] = useState(null)
  const [cartPreview, setCartPreview] = useState(null)
  const [previewHorizon, setPreviewHorizon] = useState('weekly')
  const [loadingPreview, setLoadingPreview] = useState(false)
  const [loadingSlotKey, setLoadingSlotKey] = useState('')
  const [plan, setPlan] = useState(null)
  const [activeTab, setActiveTab] = useState('monthly')
  const [syncMap, setSyncMap] = useState({})
  const [syncSummary, setSyncSummary] = useState(null)
  const [loadingPlan, setLoadingPlan] = useState(false)
  const [loadingRerollId, setLoadingRerollId] = useState('')
  const [loadingSync, setLoadingSync] = useState(false)
  const [toast, setToast] = useState(null)

  function showToast(message, type = 'info') {
    setToast({ message, type, id: Date.now() })
  }

  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 4200)
    return () => clearTimeout(timer)
  }, [toast])

  async function loadAddresses() {
    setLoadingAddresses(true)
    setAddressError('')
    try {
      const addrRes = await fetchAddresses()
      const list = addrRes.addresses || []
      setAddresses(list)
      if (list.length > 0) {
        setSelectedAddressId((prev) => prev || list[0].id || list[0].addressId || '')
      } else {
        setAddressError('No saved Swiggy delivery addresses found on this account.')
      }
    } catch (err) {
      if (err.status === 401) {
        setAddressError('')
      } else {
        setAddressError(err.message || 'Could not load Swiggy delivery addresses.')
      }
    } finally {
      setLoadingAddresses(false)
    }
  }

  useEffect(() => {
    let active = true
    async function boot() {
      try {
        const h = await fetchHealth()
        if (!active) return
        setHealth(h)

        const params = new URLSearchParams(window.location.search)
        if (params.get('auth') === 'success') {
          showToast('Connected to Swiggy! Loading your delivery addresses…')
          window.history.replaceState({}, '', window.location.pathname)
        }
        await loadAddresses()
      } catch {
        // Backend unreachable during standalone preview
      }
    }
    boot()
    return () => {
      active = false
    }
  }, [])

  const selectedAddress = useMemo(
    () => addresses.find((a) => (a.id || a.addressId) === selectedAddressId) || null,
    [addresses, selectedAddressId],
  )

  const addressLabel =
    selectedAddress?.addressTag ||
    selectedAddress?.label ||
    selectedAddress?.addressCategory ||
    (addresses.length > 0 ? 'Select address' : needsAuthPlaceholder())

  function needsAuthPlaceholder() {
    if (!health.use_mock_mcp && !health.authenticated) return 'Connect Swiggy'
    if (loadingAddresses) return 'Loading…'
    if (addressError) return 'Retry address'
    return 'Delivery address'
  }

  function handleWeeklyBudgetChange(value) {
    const num = Number(value) || 0
    setWeeklyBudget(num)
    setMonthlyBudget(Math.round(num * 4))
  }

  function handleMonthlyBudgetChange(value) {
    const num = Number(value) || 0
    setMonthlyBudget(num)
    setWeeklyBudget(Math.round(num / 4))
  }

  function toggleChip(value, list, setter) {
    setter(list.includes(value) ? list.filter((item) => item !== value) : [...list, value])
  }

  async function handleSignIn() {
    try {
      const data = await fetchLoginUrl()
      if (data.authorization_url) {
        window.location.href = data.authorization_url
      }
    } catch (err) {
      showToast(err.message || 'Could not start Swiggy sign-in.', 'error')
    }
  }

  async function handleDisconnect() {
    try {
      await logoutSwiggy()
      setHealth((prev) => ({ ...prev, authenticated: false }))
      setAddresses([])
      setSelectedAddressId('')
      setProfileSheetOpen(false)
      showToast('Disconnected from Swiggy.')
    } catch (err) {
      showToast(err.message || 'Could not disconnect.', 'error')
    }
  }

  function buildIntakePayload() {
    return {
      weekly_budget_inr: Number(weeklyBudget) || 1500,
      monthly_budget_inr: Number(monthlyBudget) || 6000,
      diet,
      allergies,
      pg_preset: pgPreset,
      pg_included_in_rent: pgIncludedInRent,
      pg_weekly_fee_inr: pgIncludedInRent ? 0 : Number(pgWeeklyFee) || 0,
      pg_custom_description: pgPreset === 'custom' ? pgCustomDesc : null,
      height_cm: heightCm ? Number(heightCm) : null,
      weight_kg: weightKg ? Number(weightKg) : null,
      age: age ? Number(age) : null,
      sex,
      activity_level: activityLevel,
      goal,
      max_cook_minutes_per_day: Number(maxCookMinutes),
      appliances,
      allow_food_topup: allowFoodTopup,
      planner_mode: 'monthly_first_4week_split',
      addressId: selectedAddressId || null,
    }
  }

  const needsAuth = !health.use_mock_mcp && !health.authenticated

  async function handleGeneratePlan(e) {
    if (e?.preventDefault) e.preventDefault()
    if (needsAuth) {
      await handleSignIn()
      return
    }
    if (!health.use_mock_mcp && !selectedAddressId) {
      setAddressSheetOpen(true)
      showToast(addressError || 'Select a real Swiggy delivery address first.', 'error')
      await loadAddresses()
      return
    }
    setSyncMap({})
    setSyncSummary(null)
    setLoadingPlan(true)
    setMobileNav('meals')
    try {
      if (plannerEngine === 'recipes') {
        const rp = await generateRecipePlan(buildIntakePayload())
        setRecipePlan(rp)
        setRecipeSubTab('matrix')
        setCartPreview(null)
        showToast('Built 7×3 Recipe Matrix & fetched live BOM SKUs!')
      } else {
        const data = await generatePlan(buildIntakePayload())
        setPlan(data)
        setActiveTab('monthly')
        showToast('Built 28-day plan & 4-week split!')
      }
    } catch (err) {
      if (err.status === 401 && err.loginUrl) {
        showToast('Please connect your Swiggy account first.', 'error')
      } else {
        showToast(err.message || 'Could not generate plan.', 'error')
      }
    } finally {
      setLoadingPlan(false)
    }
  }

  async function handleRerollSlot(day, slot, recipeId) {
    if (!recipePlan) return
    const key = `${day}:${slot}`
    setLoadingSlotKey(key)
    try {
      const updated = await rerollRecipeSlot(recipePlan, day, slot, recipeId)
      setRecipePlan(updated)
      setCartPreview(null)
      setSyncMap({})
      setSyncSummary(null)
      showToast(`Rerolled ${day} ${slot} & updated BOM.`)
    } catch (err) {
      showToast(err.message || 'Slot reroll failed.', 'error')
    } finally {
      setLoadingSlotKey('')
    }
  }

  async function handlePreviewCart(horizon = previewHorizon) {
    if (!recipePlan) return
    setLoadingPreview(true)
    try {
      const preview = await fetchCartPreview(recipePlan, horizon, selectedAddressId || null)
      setCartPreview(preview)
    } catch (err) {
      showToast(err.message || 'Could not load cart preview.', 'error')
    } finally {
      setLoadingPreview(false)
    }
  }

  async function handleFillCartFromRecipes() {
    const items =
      cartPreview?.items ||
      (previewHorizon === 'monthly' ? recipePlan?.monthly_cart_items : recipePlan?.cart_items) ||
      []
    if (!items.length) {
      showToast('No matched cart items to sync yet.', 'error')
      return
    }
    if (needsAuth) {
      await handleSignIn()
      return
    }
    setLoadingSync(true)
    try {
      const resp = await syncCart(items, selectedAddressId || null)
      const nextMap = {}
      for (const r of resp.results || []) nextMap[r.item_id] = r
      setSyncMap(nextMap)
      setSyncSummary(resp)
      setRecipeSubTab('preview')
      setMobileNav('cart')
      showToast(`Filled cart with ${resp.added_count} items (no order placed).`)
    } catch (err) {
      showToast(err.message || 'Cart fill failed.', 'error')
    } finally {
      setLoadingSync(false)
    }
  }

  async function handleReroll(itemId) {
    if (!plan) return
    setLoadingRerollId(itemId)
    try {
      const updated = await rerollPlanItem(plan, itemId)
      setPlan(updated)
      setSyncMap({})
      setSyncSummary(null)
      showToast('Swapped item & synced both monthly and weekly plans.')
    } catch (err) {
      showToast(err.message || 'Swap failed.', 'error')
    } finally {
      setLoadingRerollId('')
    }
  }

  const activeItems = useMemo(() => {
    if (!plan) return []
    if (activeTab === 'monthly') return plan.monthly_items || []
    if (activeTab === 'weekly') return plan.items || []
    const weekNum = Number(activeTab.replace('w', ''))
    return (plan.weekly_splits || []).find((w) => w.week_number === weekNum)?.items || []
  }, [plan, activeTab])

  async function handleSyncCart() {
    if (!activeItems.length) return
    if (needsAuth) {
      await handleSignIn()
      return
    }
    setLoadingSync(true)
    try {
      const resp = await syncCart(activeItems, selectedAddressId || null)
      const nextMap = {}
      for (const r of resp.results || []) nextMap[r.item_id] = r
      setSyncMap(nextMap)
      setSyncSummary(resp)
      showToast(`Synced ${resp.added_count} items (no order placed).`)
    } catch (err) {
      showToast(err.message || 'Cart sync failed.', 'error')
    } finally {
      setLoadingSync(false)
    }
  }

  const plannerState = {
    weeklyBudget,
    monthlyBudget,
    diet,
    allergies,
    pgPreset,
    pgIncludedInRent,
    pgWeeklyFee,
    heightCm,
    weightKg,
    age,
    sex,
    activityLevel,
    goal,
    maxCookMinutes,
    appliances,
    allowFoodTopup,
    pgCustomDesc,
  }

  const plannerHandlers = {
    onSubmit: handleGeneratePlan,
    onWeeklyBudgetChange: handleWeeklyBudgetChange,
    onMonthlyBudgetChange: handleMonthlyBudgetChange,
    setDiet,
    setAllergies,
    onToggleAllergy: (id) => toggleChip(id, allergies, setAllergies),
    setPgPreset,
    setPgIncludedInRent,
    setPgWeeklyFee,
    onOpenProfile: () => setProfileSheetOpen(true),
    setHeightCm,
    setWeightKg,
    setAge,
    setSex,
    setActivityLevel,
    setGoal,
    setMaxCookMinutes,
    onToggleAppliance: (a) => toggleChip(a, appliances, setAppliances),
    setAllowFoodTopup,
    setPgCustomDesc,
  }

  const hasResults = plannerEngine === 'recipes' ? Boolean(recipePlan) : Boolean(plan)

  return (
    <div className="min-h-screen bg-canvas pb-24 lg:pb-12">
      {/* Unified Swiggy-Grade Top Bar */}
      <header className="sticky top-0 z-30 border-b border-line/80 bg-white/95 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-2.5 px-4 py-2.5 sm:px-6">
          {/* Left: Brand + Interactive Address Selector Pill */}
          <div className="flex min-w-0 items-center gap-3">
            <SwiggyPinLogo className="h-9 w-9 sm:h-10 sm:w-10" />
            <div className="min-w-0">
              <button
                type="button"
                onClick={() => setAddressSheetOpen(true)}
                className="group flex max-w-[190px] items-center gap-1 text-left sm:max-w-[260px]"
              >
                <span className="truncate font-display text-[14px] font-extrabold leading-tight text-ink group-hover:text-swiggy-600 sm:text-[15px]">
                  {addressLabel}
                </span>
                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-swiggy-500" />
              </button>
              <div className="flex items-center gap-1.5 text-[10px] font-semibold text-muted sm:text-[11px]">
                <span
                  className={`inline-block h-1.5 w-1.5 rounded-full ${
                    health.use_mock_mcp
                      ? 'bg-amber-500'
                      : health.authenticated
                        ? 'bg-instamart-500'
                        : 'bg-swiggy-500'
                  }`}
                />
                <span className="truncate">
                  {selectedAddress?.addressLine
                    ? selectedAddress.addressLine.slice(0, 34)
                    : health.use_mock_mcp
                      ? 'Food for Thought 2.0 · Mock'
                      : health.authenticated
                        ? 'Food for Thought 2.0 · Live MCP'
                        : 'Sign in to Swiggy MCP'}
                </span>
              </div>
            </div>
          </div>

          {/* Right: AI Badge + Profile Button */}
          <div className="flex shrink-0 items-center gap-2">
            {health.gemini_enabled && (
              <span className="hidden items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-1 text-[11px] font-bold text-indigo-700 ring-1 ring-indigo-200 md:inline-flex">
                <Sparkles className="h-3 w-3" />
                Gemini AI
              </span>
            )}
            <button
              type="button"
              onClick={() => setProfileSheetOpen(true)}
              className="inline-flex h-9 items-center gap-1.5 rounded-full bg-canvas px-3 text-xs font-bold text-ink ring-1 ring-line transition hover:bg-swiggy-50 hover:text-swiggy-700 hover:ring-swiggy-200"
              aria-label="Open profile and kitchen settings"
            >
              <UserRound className="h-4 w-4 text-swiggy-500" />
              <span className="hidden sm:inline">Profile</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Responsive Workspace */}
      <main className="mx-auto max-w-7xl px-4 pt-4 sm:px-6 lg:pt-6">
        {/* Address Rate-Limit / Load Retry Banner */}
        {!needsAuth && addressError && addresses.length === 0 && (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
            <span className="font-medium">{addressError}</span>
            <button
              type="button"
              onClick={loadAddresses}
              disabled={loadingAddresses}
              className="rounded-xl bg-amber-600 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-amber-700 disabled:opacity-60"
            >
              {loadingAddresses ? 'Retrying…' : 'Retry Addresses'}
            </button>
          </div>
        )}

        <div className="grid gap-6 lg:grid-cols-12 lg:items-start">
          {/* Left Sticky Planner Rail (shown on desktop always, on mobile when Plan tab active) */}
          <div
            className={`space-y-3 lg:sticky lg:top-20 lg:col-span-4 lg:block ${
              mobileNav === 'plan' ? 'block' : 'hidden'
            }`}
          >
            {/* Engine Switcher */}
            <div className="grid grid-cols-2 gap-1.5 rounded-2xl bg-white p-1.5 shadow-card ring-1 ring-line/80">
              <button
                type="button"
                onClick={() => setPlannerEngine('recipes')}
                className={`rounded-xl px-3 py-2 text-xs font-bold transition ${
                  plannerEngine === 'recipes'
                    ? 'bg-swiggy-500 text-white shadow-sm'
                    : 'text-muted hover:text-ink'
                }`}
              >
                7×3 Recipes → BOM
              </button>
              <button
                type="button"
                onClick={() => setPlannerEngine('cart')}
                className={`rounded-xl px-3 py-2 text-xs font-bold transition ${
                  plannerEngine === 'cart'
                    ? 'bg-ink text-white shadow-sm'
                    : 'text-muted hover:text-ink'
                }`}
              >
                Direct 4-Wk Cart
              </button>
            </div>
            <PlannerPanel
              state={plannerState}
              handlers={plannerHandlers}
              loadingPlan={loadingPlan}
              requireAuthHint={needsAuth}
            />
          </div>

          {/* Right Live Canvas (shown on desktop always, on mobile when Meals or Cart active) */}
          <div
            id="plan-results"
            className={`scroll-mt-20 lg:col-span-8 lg:block ${
              mobileNav !== 'plan' ? 'block' : 'hidden'
            }`}
          >
            {loadingPlan ? (
              <div className="space-y-3">
                <div className="rounded-2xl bg-white px-4 py-3 text-xs font-bold text-ink shadow-card ring-1 ring-line">
                  <Sparkles className="mr-1.5 inline h-3.5 w-3.5 animate-pulse text-swiggy-500" />
                  Solving 7×3 meals → Fetching exact live Swiggy BOM SKUs → Curating macros…
                </div>
                <PlanSkeleton />
              </div>
            ) : plannerEngine === 'recipes' && recipePlan ? (
              <RecipeMatrixDashboard
                plan={recipePlan}
                cartPreview={cartPreview}
                horizon={previewHorizon}
                setHorizon={setPreviewHorizon}
                subTab={recipeSubTab}
                setSubTab={setRecipeSubTab}
                loadingPreview={loadingPreview}
                loadingSlotKey={loadingSlotKey}
                loadingSync={loadingSync}
                syncMap={syncMap}
                syncSummary={syncSummary}
                onRerollSlot={handleRerollSlot}
                onPreviewCart={handlePreviewCart}
                onFillCartFromRecipes={handleFillCartFromRecipes}
              />
            ) : plannerEngine === 'cart' && plan ? (
              <PlanDashboard
                plan={plan}
                activeTab={activeTab}
                setActiveTab={setActiveTab}
                syncMap={syncMap}
                syncSummary={syncSummary}
                loadingRerollId={loadingRerollId}
                loadingSync={loadingSync}
                onReroll={handleReroll}
                onSyncCart={handleSyncCart}
              />
            ) : (
              <WelcomePreview
                weeklyBudget={weeklyBudget}
                monthlyBudget={monthlyBudget}
                diet={diet}
                pgPreset={pgPreset}
                heightCm={heightCm}
                weightKg={weightKg}
                selectedAddress={selectedAddress}
                onOpenAddress={() => setAddressSheetOpen(true)}
                onOpenProfile={() => setProfileSheetOpen(true)}
                needsAuth={needsAuth}
                onConnect={handleSignIn}
              />
            )}
          </div>
        </div>
      </main>

      {/* Native Mobile 4-Tab Bottom Navigation Bar */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-40 border-t border-line bg-white/95 shadow-bar backdrop-blur-md pb-safe lg:hidden"
      >
        <div className="grid grid-cols-4">
          {[
            { id: 'plan', label: 'Plan', icon: Home },
            { id: 'meals', label: 'Meals', icon: Calendar },
            { id: 'cart', label: 'Cart', icon: ShoppingCart },
            { id: 'profile', label: 'Profile', icon: UserRound },
          ].map(({ id, label, icon: Icon }) => {
            const isActive = id !== 'profile' && mobileNav === id
            return (
              <button
                key={id}
                type="button"
                onClick={() => {
                  if (id === 'profile') {
                    setProfileSheetOpen(true)
                    return
                  }
                  setMobileNav(id)
                  if (id === 'meals' && plannerEngine === 'recipes') {
                    setRecipeSubTab('matrix')
                  }
                  if (id === 'cart' && plannerEngine === 'recipes') {
                    setRecipeSubTab('preview')
                    if (recipePlan && !cartPreview) handlePreviewCart(previewHorizon)
                  }
                }}
                className={`relative flex flex-col items-center gap-0.5 py-2.5 text-[10px] font-bold transition ${
                  isActive ? 'text-swiggy-600' : 'text-muted hover:text-ink'
                }`}
              >
                {isActive && (
                  <span className="absolute top-0 h-[2.5px] w-8 rounded-full bg-swiggy-500" />
                )}
                <Icon className="h-5 w-5" />
                <span>{label}</span>
                {id === 'cart' && hasResults && (
                  <span className="absolute right-[24%] top-1.5 h-2 w-2 rounded-full bg-instamart-500" />
                )}
              </button>
            )
          })}
        </div>
      </nav>

      {/* Sheets / Modals */}
      <AddressSheet
        open={addressSheetOpen}
        onClose={() => setAddressSheetOpen(false)}
        addresses={addresses}
        selectedAddressId={selectedAddressId}
        onSelect={setSelectedAddressId}
        loading={loadingAddresses}
        error={addressError}
        onRefresh={loadAddresses}
        needsAuth={needsAuth}
        onConnect={handleSignIn}
      />

      <ProfileSheet
        open={profileSheetOpen}
        onClose={() => setProfileSheetOpen(false)}
        health={health}
        state={plannerState}
        handlers={plannerHandlers}
        onConnect={handleSignIn}
        onDisconnect={handleDisconnect}
      />

      <Toast toast={toast} onDismiss={() => setToast(null)} />
    </div>
  )
}
