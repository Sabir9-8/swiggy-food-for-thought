import React, { useEffect, useMemo, useState } from 'react'
import { AnimatePresence } from 'framer-motion'
import {
  Calendar,
  ChevronDown,
  Home,
  ShoppingCart,
  SlidersHorizontal,
  Sparkles,
  UserRound,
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
import CartDrawer from './components/CartDrawer.jsx'
import ConfigureSheet from './components/ConfigureSheet.jsx'
import DiscoverLayer from './components/DiscoverLayer.jsx'
import PlanDashboard from './components/PlanDashboard.jsx'
import ProfileSheet from './components/ProfileSheet.jsx'
import RecipeMatrixDashboard from './components/RecipeMatrixDashboard.jsx'
import { PlanSkeleton, SwiggyPinLogo, Toast } from './components/IconsAndBadges.jsx'
import { LayerTransition, SlidingTabs } from './components/MotionPrimitives.jsx'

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

  // Layered UX Navigation ('discover' | 'meals')
  const [activeLayer, setActiveLayer] = useState('discover')
  const [configureOpen, setConfigureOpen] = useState(false)
  const [cartOpen, setCartOpen] = useState(false)
  const [addressSheetOpen, setAddressSheetOpen] = useState(false)
  const [profileSheetOpen, setProfileSheetOpen] = useState(false)
  const [recipeSubTab, setRecipeSubTab] = useState('matrix')

  // Quick Start & Profile State
  const [weeklyBudget, setWeeklyBudget] = useState(1500)
  const [monthlyBudget, setMonthlyBudget] = useState(6000)
  const [diet, setDiet] = useState('non_veg')
  const [allergies, setAllergies] = useState([])
  const [pgPreset, setPgPreset] = useState('breakfast_and_dinner')
  const [pgIncludedInRent, setPgIncludedInRent] = useState(true)
  const [pgWeeklyFee, setPgWeeklyFee] = useState(0)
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

  // Results State
  const [plannerEngine, setPlannerEngine] = useState('recipes') // 'recipes' | 'cart'
  const [recipePlan, setRecipePlan] = useState(null)
  const [cartPreview, setCartPreview] = useState(null)
  const [previewHorizon, setPreviewHorizon] = useState('weekly')
  const [essentialQtyMap, setEssentialQtyMap] = useState({})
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
        // Standalone preview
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

  const needsAuth = !health.use_mock_mcp && !health.authenticated

  const addressLabel =
    selectedAddress?.addressTag ||
    selectedAddress?.label ||
    selectedAddress?.addressCategory ||
    (needsAuth
      ? 'Connect Swiggy'
      : loadingAddresses
        ? 'Loading…'
        : addressError
          ? 'Retry address'
          : 'Select address')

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

  function buildIntakePayload(overrides = {}) {
    return {
      weekly_budget_inr: Number(overrides.weeklyBudget ?? weeklyBudget) || 1500,
      monthly_budget_inr: Number(overrides.monthlyBudget ?? monthlyBudget) || 6000,
      diet: overrides.diet ?? diet,
      allergies,
      pg_preset: overrides.pgPreset ?? pgPreset,
      pg_included_in_rent: pgIncludedInRent,
      pg_weekly_fee_inr: pgIncludedInRent ? 0 : Number(pgWeeklyFee) || 0,
      pg_custom_description: (overrides.pgPreset ?? pgPreset) === 'custom' ? pgCustomDesc : null,
      height_cm: heightCm ? Number(heightCm) : null,
      weight_kg: weightKg ? Number(weightKg) : null,
      age: age ? Number(age) : null,
      sex,
      activity_level: activityLevel,
      goal,
      max_cook_minutes_per_day: Number(overrides.maxCookMinutes ?? maxCookMinutes),
      appliances: overrides.appliances ?? appliances,
      allow_food_topup: allowFoodTopup,
      planner_mode: 'monthly_first_4week_split',
      addressId: selectedAddressId || null,
    }
  }

  async function handleGeneratePlan(e, presetOverrides = {}) {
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
    const targetEngine = presetOverrides.plannerEngine ?? plannerEngine
    setSyncMap({})
    setSyncSummary(null)
    setLoadingPlan(true)
    setActiveLayer('meals')
    try {
      if (targetEngine === 'recipes') {
        const rp = await generateRecipePlan(buildIntakePayload(presetOverrides))
        setRecipePlan(rp)
        setRecipeSubTab('matrix')
        setCartPreview(null)
        setEssentialQtyMap({})
        showToast('Built your 7×3 Recipe Matrix & fetched live BOM SKUs!')
      } else {
        const data = await generatePlan(buildIntakePayload(presetOverrides))
        setPlan(data)
        setActiveTab('monthly')
        showToast('Built your 28-day plan & 4-week split!')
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

  function handleQuickLaunch(preset) {
    if (preset.plannerEngine) setPlannerEngine(preset.plannerEngine)
    if (preset.pgPreset) setPgPreset(preset.pgPreset)
    if (preset.diet) setDiet(preset.diet)
    if (preset.weeklyBudget) handleWeeklyBudgetChange(preset.weeklyBudget)
    if (preset.appliances) setAppliances(preset.appliances)
    if (preset.maxCookMinutes !== undefined) setMaxCookMinutes(preset.maxCookMinutes)
    setConfigureOpen(true)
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
      showToast(`Rerolled ${day} ${slot} & updated Reverse-BOM.`)
    } catch (err) {
      showToast(err.message || 'Slot reroll failed.', 'error')
    } finally {
      setLoadingSlotKey('')
    }
  }

  function handleUpdateEssentialQty(bomId, delta) {
    setEssentialQtyMap((prev) => {
      const nextVal = Math.max(0, Math.min(5, (prev[bomId] || 0) + delta))
      const next = { ...prev }
      if (nextVal === 0) delete next[bomId]
      else next[bomId] = nextVal
      return next
    })
  }

  function handleAddAllEssentials() {
    const next = {}
    for (const bom of recipePlan?.bom_items || []) {
      if (bom.is_essential && bom.matched_sku?.in_stock) {
        next[bom.bom_id] = Math.max(1, essentialQtyMap[bom.bom_id] || 1)
      }
    }
    setEssentialQtyMap(next)
  }

  function handleClearAllEssentials() {
    setEssentialQtyMap({})
  }

  async function handlePreviewCart(horizon = previewHorizon, openDrawer = false) {
    if (!recipePlan) {
      if (openDrawer) setCartOpen(true)
      return
    }
    if (openDrawer) setCartOpen(true)
    setLoadingPreview(true)
    try {
      const preview = await fetchCartPreview(recipePlan, horizon, selectedAddressId || null, essentialQtyMap)
      setCartPreview(preview)
    } catch (err) {
      showToast(err.message || 'Could not load cart preview.', 'error')
    } finally {
      setLoadingPreview(false)
    }
  }

  // Compute live recipe cart items + total including ONLY user-toggled pantry essentials (qty > 0)
  const effectiveRecipeCartItems = useMemo(() => {
    if (!recipePlan) return []
    const baseList =
      previewHorizon === 'monthly'
        ? recipePlan.monthly_cart_items || []
        : recipePlan.cart_items || []
    const essentialSkuIds = new Set(
      (recipePlan.bom_items || [])
        .filter((b) => b.is_essential && b.matched_sku)
        .map((b) => b.matched_sku.item_id),
    )
    const items = baseList.filter((i) => !essentialSkuIds.has(i.item_id))
    for (const bom of recipePlan.bom_items || []) {
      if (!bom.is_essential || !bom.matched_sku?.in_stock) continue
      const q = essentialQtyMap[bom.bom_id] || 0
      if (q <= 0) continue
      const s = bom.matched_sku
      items.push({
        ...s,
        quantity: q,
        total_price_inr: Number((s.unit_price_inr * q).toFixed(2)),
        total_protein_g: Number((s.protein_g_per_unit * q).toFixed(1)),
        total_calories_kcal: Number((s.calories_kcal_per_unit * q).toFixed(1)),
      })
    }
    return items
  }, [recipePlan, previewHorizon, essentialQtyMap])

  const effectiveRecipeCartTotal = useMemo(
    () => effectiveRecipeCartItems.reduce((sum, i) => sum + (i.total_price_inr || 0), 0),
    [effectiveRecipeCartItems],
  )

  async function handleFillCartFromRecipes() {
    const items = effectiveRecipeCartItems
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
      const resp = await syncCart(
        items,
        selectedAddressId || null,
        recipePlan?.recovery_events || cartPreview?.recovery_events || [],
      )
      const nextMap = {}
      for (const r of resp.results || []) nextMap[r.item_id] = r
      setSyncMap(nextMap)
      setSyncSummary(resp)
      setCartOpen(true)
      showToast(`Filled Swiggy cart with ${resp.added_count} items (no order placed).`)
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

  const activeDirectItems = useMemo(() => {
    if (!plan) return []
    if (activeTab === 'monthly') return plan.monthly_items || []
    if (activeTab === 'weekly') return plan.items || []
    const weekNum = Number(activeTab.replace('w', ''))
    return (plan.weekly_splits || []).find((w) => w.week_number === weekNum)?.items || []
  }, [plan, activeTab])

  const activeDirectTotal = useMemo(
    () => activeDirectItems.reduce((sum, i) => sum + (i.total_price_inr || 0), 0),
    [activeDirectItems],
  )

  async function handleSyncCart() {
    if (!activeDirectItems.length) return
    if (needsAuth) {
      await handleSignIn()
      return
    }
    setLoadingSync(true)
    try {
      const resp = await syncCart(activeDirectItems, selectedAddressId || null)
      const nextMap = {}
      for (const r of resp.results || []) nextMap[r.item_id] = r
      setSyncMap(nextMap)
      setSyncSummary(resp)
      setCartOpen(true)
      showToast(`Synced ${resp.added_count} items (no order placed).`)
    } catch (err) {
      showToast(err.message || 'Cart sync failed.', 'error')
    } finally {
      setLoadingSync(false)
    }
  }

  const cartBadgeCount =
    plannerEngine === 'recipes'
      ? effectiveRecipeCartItems.length
      : activeDirectItems.length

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

  const desktopNavTabs = [
    { id: 'discover', label: 'Discover', icon: Home },
    {
      id: 'meals',
      label: plannerEngine === 'recipes' ? '7×3 Studio' : '4-Wk Plan',
      icon: Calendar,
      badge: (plannerEngine === 'recipes' ? recipePlan : plan) ? 'Live' : null,
    },
  ]

  return (
    <div className="min-h-screen w-full bg-canvas pb-24 lg:pb-10">
      {/* FULL-BLEED SWIGGY SUPER-APP TOP BAR */}
      <header className="sticky top-0 z-30 w-full border-b border-line/90 bg-white/95 backdrop-blur-md">
        <div className="flex w-full items-center justify-between gap-3 px-4 py-2.5 sm:px-6 lg:px-10">
          {/* Left: Brand + Interactive Address Pill */}
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => setActiveLayer('discover')}
              className="shrink-0 transition hover:scale-105"
              aria-label="Go to Discover home"
            >
              <SwiggyPinLogo className="h-9 w-9 sm:h-10 sm:w-10" />
            </button>
            <div className="min-w-0">
              <button
                type="button"
                onClick={() => setAddressSheetOpen(true)}
                className="group flex max-w-[180px] items-center gap-1 text-left sm:max-w-[260px]"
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
                    ? selectedAddress.addressLine.slice(0, 36)
                    : health.use_mock_mcp
                      ? 'Mock Sandbox'
                      : health.authenticated
                        ? 'Swiggy Live MCP'
                        : 'Sign in required'}
                </span>
              </div>
            </div>
          </div>

          {/* Center: Animated Layer Switcher (Desktop) */}
          <div className="hidden lg:flex">
            <SlidingTabs
              tabs={desktopNavTabs}
              activeId={activeLayer}
              onChange={(id) => setActiveLayer(id)}
              layoutId="desktop-layer-pill"
              variant="dark"
            />
          </div>

          {/* Right: Setup + AI + Profile + Live Cart Drawer Trigger */}
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setConfigureOpen(true)}
              className="hidden h-10 items-center gap-1.5 rounded-full bg-canvas px-4 text-xs font-bold text-ink ring-1 ring-line transition hover:bg-swiggy-50 hover:text-swiggy-700 hover:ring-swiggy-200 sm:inline-flex"
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-swiggy-500" />
              Setup
            </button>

            <button
              type="button"
              onClick={() => setProfileSheetOpen(true)}
              className="inline-flex h-10 items-center gap-1.5 rounded-full bg-canvas px-3 text-xs font-bold text-ink ring-1 ring-line transition hover:bg-stone-200"
              aria-label="Open profile and kitchen settings"
            >
              <UserRound className="h-4 w-4 text-ink" />
              <span className="hidden xl:inline">Profile</span>
            </button>

            <button
              type="button"
              onClick={() => {
                if (plannerEngine === 'recipes' && recipePlan && !cartPreview) {
                  handlePreviewCart(previewHorizon, true)
                } else {
                  setCartOpen(true)
                }
              }}
              className="btn-sheen relative inline-flex h-10 items-center gap-2 rounded-full bg-swiggy-500 px-4 text-xs font-extrabold text-white shadow-glow transition hover:bg-swiggy-600 active:scale-95"
              aria-label="Open cart drawer"
            >
              <ShoppingCart className="h-4 w-4" />
              <span className="hidden sm:inline">Cart</span>
              {cartBadgeCount > 0 && (
                <span className="inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-white px-1.5 text-[10px] font-extrabold text-swiggy-600 tabular-nums">
                  {cartBadgeCount}
                </span>
              )}
            </button>
          </div>
        </div>
      </header>

      {/* FULL-BLEED LAYERED WORKSPACE */}
      <main className="w-full px-4 pt-5 sm:px-6 lg:px-10 lg:pt-6">
        {/* Address Rate-Limit Banner */}
        {!needsAuth && addressError && addresses.length === 0 && (
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-200 bg-amber-50 px-5 py-3.5 text-xs text-amber-900">
            <span className="font-semibold">{addressError}</span>
            <button
              type="button"
              onClick={loadAddresses}
              disabled={loadingAddresses}
              className="rounded-xl bg-amber-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-amber-700 disabled:opacity-60"
            >
              {loadingAddresses ? 'Retrying…' : 'Retry Addresses'}
            </button>
          </div>
        )}

        <AnimatePresence mode="wait">
          {activeLayer === 'discover' ? (
            <LayerTransition layerKey="layer-discover">
              <DiscoverLayer
                weeklyBudget={weeklyBudget}
                monthlyBudget={monthlyBudget}
                diet={diet}
                pgPreset={pgPreset}
                heightCm={heightCm}
                weightKg={weightKg}
                selectedAddress={selectedAddress}
                health={health}
                needsAuth={needsAuth}
                onConnect={handleSignIn}
                onOpenConfigure={() => setConfigureOpen(true)}
                onOpenAddress={() => setAddressSheetOpen(true)}
                onOpenProfile={() => setProfileSheetOpen(true)}
                onQuickLaunch={handleQuickLaunch}
                onStartGenerate={handleGeneratePlan}
              />
            </LayerTransition>
          ) : (
            <LayerTransition layerKey="layer-meals" className="space-y-5">
              {/* Studio Action Header Bar */}
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-3xl bg-white px-5 py-3.5 shadow-card ring-1 ring-line">
                <div className="flex flex-wrap items-center gap-2 text-xs font-bold text-ink">
                  <span className="rounded-full bg-swiggy-50 px-2.5 py-1 text-[10px] font-extrabold uppercase tracking-wider text-swiggy-700">
                    Layer 03 · Studio
                  </span>
                  <span className="tabular-nums">₹{Number(weeklyBudget).toLocaleString('en-IN')}/wk</span>
                  <span className="text-muted">•</span>
                  <span className="capitalize">{diet.replace('_', ' ')}</span>
                  <span className="text-muted">•</span>
                  <span className="capitalize">{pgPreset.replace(/_/g, ' ')}</span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setConfigureOpen(true)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-canvas px-3.5 py-2 text-xs font-bold text-ink ring-1 ring-line hover:bg-stone-200"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5 text-swiggy-500" />
                    Edit Setup
                  </button>
                  <button
                    type="button"
                    onClick={handleGeneratePlan}
                    disabled={loadingPlan}
                    className="btn-sheen inline-flex items-center gap-1.5 rounded-xl bg-swiggy-500 px-4 py-2 text-xs font-extrabold text-white shadow-sm hover:bg-swiggy-600 disabled:opacity-60"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    {loadingPlan ? 'Rebuilding…' : 'Rebuild Plan'}
                  </button>
                </div>
              </div>

              {loadingPlan ? (
                <div className="space-y-4">
                  <div className="rounded-2xl bg-white px-5 py-3.5 text-xs font-bold text-ink shadow-card ring-1 ring-line">
                    <Sparkles className="mr-1.5 inline h-4 w-4 animate-pulse text-swiggy-500" />
                    Solving 7×3 meals → Fetching exact live Swiggy BOM SKUs → Curating with Gemini AI…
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
                  essentialQtyMap={essentialQtyMap}
                  liveCartTotal={effectiveRecipeCartTotal}
                  liveCartCount={effectiveRecipeCartItems.length}
                  onUpdateEssentialQty={handleUpdateEssentialQty}
                  onAddAllEssentials={handleAddAllEssentials}
                  onClearAllEssentials={handleClearAllEssentials}
                  onRerollSlot={handleRerollSlot}
                  onPreviewCart={(h) => handlePreviewCart(h, false)}
                  onOpenCartDrawer={() => setCartOpen(true)}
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
                <div className="rounded-3xl bg-white p-12 text-center shadow-card ring-1 ring-line">
                  <Sparkles className="mx-auto h-8 w-8 text-swiggy-500" />
                  <h3 className="mt-3 font-display text-lg font-extrabold text-ink">
                    No meal plan generated yet
                  </h3>
                  <p className="mt-1 text-xs text-muted">
                    Open Setup to confirm your budget, diet & PG meals, then build your live Swiggy plan.
                  </p>
                  <button
                    type="button"
                    onClick={() => setConfigureOpen(true)}
                    className="btn-sheen mt-5 inline-flex items-center gap-2 rounded-2xl bg-swiggy-500 px-6 py-3 text-sm font-extrabold text-white shadow-glow"
                  >
                    Open Setup Studio
                  </button>
                </div>
              )}
            </LayerTransition>
          )}
        </AnimatePresence>
      </main>

      {/* NATIVE MOBILE 4-TAB BOTTOM NAVIGATION */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-40 border-t border-line bg-white/95 shadow-bar backdrop-blur-md pb-safe lg:hidden"
      >
        <div className="grid grid-cols-4">
          {[
            { id: 'discover', label: 'Discover', icon: Home, active: activeLayer === 'discover' },
            { id: 'setup', label: 'Setup', icon: SlidersHorizontal, active: configureOpen },
            { id: 'meals', label: 'Meals', icon: Calendar, active: activeLayer === 'meals' },
            { id: 'cart', label: 'Cart', icon: ShoppingCart, active: cartOpen, badge: cartBadgeCount },
          ].map(({ id, label, icon: Icon, active, badge }) => (
            <button
              key={id}
              type="button"
              onClick={() => {
                if (id === 'discover') setActiveLayer('discover')
                else if (id === 'setup') setConfigureOpen(true)
                else if (id === 'meals') setActiveLayer('meals')
                else if (id === 'cart') {
                  if (plannerEngine === 'recipes' && recipePlan && !cartPreview) {
                    handlePreviewCart(previewHorizon, true)
                  } else {
                    setCartOpen(true)
                  }
                }
              }}
              className={`relative flex flex-col items-center gap-0.5 py-2.5 text-[10px] font-bold transition ${
                active ? 'text-swiggy-600' : 'text-muted'
              }`}
            >
              {active && (
                <span className="absolute top-0 h-[2.5px] w-9 rounded-full bg-swiggy-500" />
              )}
              <Icon className="h-5 w-5" />
              <span>{label}</span>
              {badge > 0 && (
                <span className="absolute right-[22%] top-1 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-swiggy-500 px-1 text-[9px] font-extrabold text-white">
                  {badge}
                </span>
              )}
            </button>
          ))}
        </div>
      </nav>

      {/* LAYER 2: 3-STEP CONFIGURE SLIDE-OVER */}
      <ConfigureSheet
        open={configureOpen}
        onClose={() => setConfigureOpen(false)}
        plannerEngine={plannerEngine}
        setPlannerEngine={setPlannerEngine}
        state={plannerState}
        handlers={plannerHandlers}
        loadingPlan={loadingPlan}
        needsAuth={needsAuth}
        onSubmit={handleGeneratePlan}
      />

      {/* LAYER 4: SLIDE-OVER SWIGGY CART DRAWER */}
      <CartDrawer
        open={cartOpen}
        onClose={() => setCartOpen(false)}
        plannerEngine={plannerEngine}
        cartPreview={cartPreview}
        horizon={previewHorizon}
        onChangeHorizon={(h) => {
          setPreviewHorizon(h)
          handlePreviewCart(h, false)
        }}
        directItems={activeDirectItems}
        directTotal={activeDirectTotal}
        essentialQtyMap={essentialQtyMap}
        liveRecipeTotal={effectiveRecipeCartTotal}
        liveRecipeCount={effectiveRecipeCartItems.length}
        onUpdateEssentialQty={handleUpdateEssentialQty}
        onAddAllEssentials={handleAddAllEssentials}
        onClearAllEssentials={handleClearAllEssentials}
        syncMap={syncMap}
        syncSummary={syncSummary}
        loadingPreview={loadingPreview}
        loadingSync={loadingSync}
        onFillCart={plannerEngine === 'recipes' ? handleFillCartFromRecipes : handleSyncCart}
      />

      {/* ADDRESS PICKER SHEET */}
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

      {/* PROFILE & KITCHEN SHEET */}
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
