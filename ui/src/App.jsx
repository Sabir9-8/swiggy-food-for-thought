import React, { useEffect, useMemo, useState } from 'react'
import { AnimatePresence } from 'framer-motion'
import {
  Calendar,
  ChevronDown,
  Home,
  LogIn,
  ShoppingCart,
  SlidersHorizontal,
  Sparkles,
  UserRound,
} from 'lucide-react'
import {
  deleteProfile,
  demoLogin,
  fetchAddresses,
  fetchAuthStatus,
  fetchCartPreview,
  fetchHealth,
  fetchLoginUrl,
  fetchProfile,
  generatePlan,
  generatePlanSchedule,
  generateRecipePlan,
  logoutSwiggy,
  mergeProfile,
  phoneLogin,
  rerollPlanItem,
  rerollRecipeSlot,
  saveProfile,
  syncCart,
} from './api.js'
import {
  INITIAL_PROFILE,
  clearGuestDraft,
  commitProfileDraft,
  createGuestId,
  extractProfileFields,
  loadGuestDraft,
} from './profileDraft.js'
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
  const initialDraft = useMemo(
    () => (typeof window !== 'undefined' ? loadGuestDraft() : null),
    [],
  )
  const initialProfile = initialDraft?.profile || INITIAL_PROFILE
  const [weeklyBudget, setWeeklyBudget] = useState(1500)
  const [monthlyBudget, setMonthlyBudget] = useState(6000)
  const [diet, setDiet] = useState(initialProfile.diet)
  const [allergies, setAllergies] = useState(initialProfile.allergies)
  const [pgPreset, setPgPreset] = useState(initialProfile.pg_preset)
  const [pgIncludedInRent, setPgIncludedInRent] = useState(initialProfile.pg_included_in_rent)
  const [pgWeeklyFee, setPgWeeklyFee] = useState(initialProfile.pg_weekly_fee_inr)
  const [heightCm, setHeightCm] = useState(initialProfile.height_cm)
  const [weightKg, setWeightKg] = useState(initialProfile.weight_kg)
  const [age, setAge] = useState(initialProfile.age)
  const [sex, setSex] = useState(initialProfile.sex)
  const [activityLevel, setActivityLevel] = useState(initialProfile.activity_level)
  const [goal, setGoal] = useState(initialProfile.goal)
  const [maxCookMinutes, setMaxCookMinutes] = useState(initialProfile.max_cook_minutes_per_day)
  const [appliances, setAppliances] = useState(initialProfile.appliances)
  const [allowFoodTopup, setAllowFoodTopup] = useState(initialProfile.allow_food_topup)
  const [pgCustomDesc, setPgCustomDesc] = useState(initialProfile.pg_custom_description)

  // Account & Supabase Profile Sync State
  const [authStatus, setAuthStatus] = useState(null)
  const [guestMeta, setGuestMeta] = useState(() =>
    initialDraft
      ? { guest_id: initialDraft.guest_id, updated_at: initialDraft.updated_at, dirty: initialDraft.dirty }
      : { guest_id: createGuestId(), updated_at: null, dirty: false },
  )
  const [profileMeta, setProfileMeta] = useState({
    source: 'guest',
    updated_at: null,
    syncError: '',
  })
  const [profileDirty, setProfileDirty] = useState(Boolean(initialDraft?.dirty))
  const [savingProfile, setSavingProfile] = useState(false)
  const [loggingInPhone, setLoggingInPhone] = useState(false)
  const hydratedAccountRef = React.useRef(null)
  const hydratingAccountRef = React.useRef(null)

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

  function applyProfileToState(rawProfile) {
    const p = extractProfileFields(rawProfile || INITIAL_PROFILE)
    setDiet(p.diet)
    setAllergies(p.allergies)
    setPgPreset(p.pg_preset)
    setPgIncludedInRent(p.pg_included_in_rent)
    setPgWeeklyFee(p.pg_weekly_fee_inr)
    setPgCustomDesc(p.pg_custom_description)
    setHeightCm(p.height_cm)
    setWeightKg(p.weight_kg)
    setAge(p.age)
    setSex(p.sex)
    setActivityLevel(p.activity_level)
    setGoal(p.goal)
    setMaxCookMinutes(p.max_cook_minutes_per_day)
    setAppliances(p.appliances)
    setAllowFoodTopup(p.allow_food_topup)
    setProfileDirty(false)
  }

  function currentProfilePayload() {
    return extractProfileFields({
      diet,
      allergies,
      pg_preset: pgPreset,
      pg_included_in_rent: pgIncludedInRent,
      pg_weekly_fee_inr: pgIncludedInRent ? 0 : Number(pgWeeklyFee) || 0,
      pg_custom_description: pgPreset === 'custom' ? pgCustomDesc : null,
      height_cm: heightCm,
      weight_kg: weightKg,
      age,
      sex,
      activity_level: activityLevel,
      goal,
      max_cook_minutes_per_day: maxCookMinutes,
      appliances,
      allow_food_topup: allowFoodTopup,
      planner_mode: 'monthly_first_4week_split',
    })
  }

  async function hydrateAccountProfile(accountKey, isAccountSwitch = false) {
    if (!accountKey) {
      hydratedAccountRef.current = null
      return
    }
    if (hydratingAccountRef.current === accountKey) return
    hydratingAccountRef.current = accountKey
    try {
      const localDraft = loadGuestDraft()
      let resolved = null
      let syncErr = ''

      if (localDraft?.dirty && !isAccountSwitch) {
        try {
          const merged = await mergeProfile({
            guest_id: localDraft.guest_id,
            guest_profile: localDraft.profile,
            guest_updated_at: localDraft.updated_at,
            guest_dirty: true,
          })
          clearGuestDraft()
          resolved = {
            profile: merged.profile,
            source: merged.storage_backend || 'supabase',
            updated_at: merged.updated_at || null,
          }
        } catch (err) {
          syncErr = err?.message || 'Could not sync guest profile to Supabase.'
        }
      }

      if (!resolved && !syncErr) {
        try {
          const data = await fetchProfile()
          clearGuestDraft()
          resolved = {
            profile: data.profile || INITIAL_PROFILE,
            source: data.source || 'supabase',
            updated_at: data.updated_at || null,
          }
        } catch (err) {
          syncErr = err?.message || 'Could not load profile from Supabase.'
        }
      }

      if (syncErr) {
        setProfileMeta({ source: 'error', updated_at: null, syncError: syncErr })
      } else {
        applyProfileToState(resolved?.profile || INITIAL_PROFILE)
        setProfileMeta({
          source: resolved?.source || 'supabase',
          updated_at: resolved?.updated_at || null,
          syncError: '',
        })
      }
      hydratedAccountRef.current = accountKey
    } finally {
      if (hydratingAccountRef.current === accountKey) {
        hydratingAccountRef.current = null
      }
    }
  }

  async function refreshAuthStatus() {
    try {
      let statusData = await fetchAuthStatus()
      if (statusData?.use_mock_mcp && !statusData?.profile_authenticated) {
        try {
          await demoLogin()
          statusData = await fetchAuthStatus()
        } catch {
          // Keep guest draft usable even if demo cookie issue fails
        }
      }
      setAuthStatus(statusData)
      setHealth((prev) => ({
        ...prev,
        use_mock_mcp: Boolean(statusData.use_mock_mcp),
        authenticated: Boolean(statusData.authenticated),
        ...(statusData.gemini_enabled !== undefined
          ? {
              gemini_enabled: Boolean(statusData.gemini_enabled),
              gemini_model: statusData.gemini_model || null,
            }
          : {}),
      }))
      const activeKey = statusData.account_key || null
      if (activeKey && hydratedAccountRef.current !== activeKey) {
        await hydrateAccountProfile(activeKey, hydratedAccountRef.current !== null)
      } else if (!activeKey) {
        hydratedAccountRef.current = null
      }
      return statusData
    } catch {
      return null
    }
  }

  useEffect(() => {
    let active = true
    async function boot() {
      const params = new URLSearchParams(window.location.search)
      if (params.get('auth') === 'success') {
        showToast('Connected to Swiggy! Syncing profile & loading delivery addresses…')
        window.history.replaceState({}, '', window.location.pathname)
      }

      // Run auth/status + health independently so extension blockers on /health cannot block boot
      const [h] = await Promise.all([
        fetchHealth().catch(() => null),
        refreshAuthStatus(),
      ])
      if (!active) return
      if (h) {
        setHealth((prev) => ({ ...prev, ...h }))
      }
      await loadAddresses().catch(() => {})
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
    if (health.use_mock_mcp) {
      try {
        await demoLogin()
        await refreshAuthStatus()
        showToast('Demo session ready — profile sync enabled.')
      } catch (err) {
        showToast(err.message || 'Could not initialize demo session.', 'error')
      }
      return
    }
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
      clearGuestDraft()
      hydratedAccountRef.current = null
      setAuthStatus({
        use_mock_mcp: health.use_mock_mcp,
        authenticated: false,
        profile_authenticated: false,
        auth_method: null,
        account_key: null,
      })
      setHealth((prev) => ({ ...prev, authenticated: false }))
      setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })
      setProfileMeta({ source: 'guest', updated_at: null, syncError: '' })
      applyProfileToState(INITIAL_PROFILE)
      setAddresses([])
      setSelectedAddressId('')
      setProfileSheetOpen(false)
      showToast('Signed out and reset guest profile.')
    } catch (err) {
      showToast(err.message || 'Could not disconnect.', 'error')
    }
  }

  async function handlePhoneLogin(phone) {
    setLoggingInPhone(true)
    setProfileMeta((prev) => ({ ...prev, syncError: '' }))
    try {
      await phoneLogin(phone)
      hydratedAccountRef.current = null
      await refreshAuthStatus()
      showToast('Signed in! Profile synced from account.')
      return true
    } catch (err) {
      setProfileMeta((prev) => ({
        ...prev,
        syncError: err.message || 'Phone sign-in failed.',
      }))
      showToast(err.message || 'Phone sign-in failed.', 'error')
      return false
    } finally {
      setLoggingInPhone(false)
    }
  }

  async function handleSaveProfile() {
    let isSignedIn = Boolean(authStatus?.profile_authenticated || authStatus?.authenticated)
    if (!isSignedIn && health.use_mock_mcp) {
      try {
        await demoLogin()
        const refreshed = await fetchAuthStatus()
        setAuthStatus(refreshed)
        isSignedIn = Boolean(refreshed?.profile_authenticated || refreshed?.authenticated)
      } catch {
        // Fall through cleanly to local guest draft if demo session fails
      }
    }
    setSavingProfile(true)
    setProfileMeta((prev) => ({ ...prev, syncError: '' }))
    try {
      const res = await commitProfileDraft({
        draft: currentProfilePayload(),
        isSignedIn,
        guestId: guestMeta.guest_id,
        saveRemoteFn: saveProfile,
      })
      if (!res.ok) {
        const msg = res.errors?.[0] || 'Could not save profile.'
        setProfileMeta((prev) => ({
          ...prev,
          source: isSignedIn ? 'error' : prev.source,
          syncError: msg,
        }))
        showToast(msg, 'error')
        return false
      }
      applyProfileToState(res.profile)
      if (res.mode === 'guest') {
        setGuestMeta({ guest_id: res.guest_id || guestMeta.guest_id, updated_at: res.updated_at, dirty: true })
        setProfileMeta({ source: 'guest', updated_at: res.updated_at, syncError: '' })
        showToast('Saved guest draft locally. Sign in anytime to sync to Supabase.')
      } else {
        setProfileMeta({ source: res.source || 'supabase', updated_at: res.updated_at, syncError: '' })
        setProfileSheetOpen(false)
        showToast('Profile saved to Supabase!')
      }
      return true
    } finally {
      setSavingProfile(false)
    }
  }

  async function handleResetProfile() {
    const isSignedIn = Boolean(authStatus?.profile_authenticated || authStatus?.authenticated)
    if (isSignedIn) {
      try {
        await deleteProfile()
      } catch (err) {
        const msg = err.message || 'Failed to reset saved profile.'
        setProfileMeta((prev) => ({ ...prev, source: 'error', syncError: msg }))
        showToast(msg, 'error')
        return
      }
    }
    clearGuestDraft()
    setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })
    applyProfileToState(INITIAL_PROFILE)
    setProfileMeta({
      source: isSignedIn ? 'supabase' : 'guest',
      updated_at: null,
      syncError: '',
    })
    showToast('Profile reset to defaults.')
  }

  function buildIntakePayload(overrides = {}) {
    return {
      weekly_budget_inr: Number(overrides.weeklyBudget ?? weeklyBudget) || 1500,
      monthly_budget_inr: Number(overrides.monthlyBudget ?? monthlyBudget) || 6000,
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
        if (data?.ai_curated && !(data?.meal_schedule?.length)) {
          generatePlanSchedule(data)
            .then((sched) => {
              if (sched?.meal_schedule?.length) {
                setPlan((prev) =>
                  prev && prev.plan_id === data.plan_id
                    ? { ...prev, meal_schedule: sched.meal_schedule }
                    : prev,
                )
              }
            })
            .catch(() => {})
        }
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
    // Profile fields (diet, body/kitchen, PG) stay strictly saved in Profile and are never overridden
    if (preset.plannerEngine) setPlannerEngine(preset.plannerEngine)
    if (preset.weeklyBudget) handleWeeklyBudgetChange(preset.weeklyBudget)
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

  const markProfileField = (setter) => (val) => {
    setter(val)
    setProfileDirty(true)
    setProfileMeta((prev) => (prev.syncError ? { ...prev, syncError: '' } : prev))
  }

  const isProfileSignedIn = Boolean(authStatus?.profile_authenticated || authStatus?.authenticated)

  const plannerHandlers = {
    onSubmit: handleGeneratePlan,
    onWeeklyBudgetChange: handleWeeklyBudgetChange,
    onMonthlyBudgetChange: handleMonthlyBudgetChange,
    setDiet: markProfileField(setDiet),
    setAllergies: markProfileField(setAllergies),
    onToggleAllergy: (id) => {
      toggleChip(id, allergies, setAllergies)
      setProfileDirty(true)
    },
    setPgPreset: markProfileField(setPgPreset),
    setPgIncludedInRent: markProfileField(setPgIncludedInRent),
    setPgWeeklyFee: markProfileField(setPgWeeklyFee),
    onOpenProfile: () => setProfileSheetOpen(true),
    setHeightCm: markProfileField(setHeightCm),
    setWeightKg: markProfileField(setWeightKg),
    setAge: markProfileField(setAge),
    setSex: markProfileField(setSex),
    setActivityLevel: markProfileField(setActivityLevel),
    setGoal: markProfileField(setGoal),
    setMaxCookMinutes: markProfileField(setMaxCookMinutes),
    onToggleAppliance: (a) => {
      toggleChip(a, appliances, setAppliances)
      setProfileDirty(true)
    },
    setAllowFoodTopup: markProfileField(setAllowFoodTopup),
    setPgCustomDesc: markProfileField(setPgCustomDesc),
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
              className="flex shrink-0 items-center gap-2 transition hover:opacity-90"
              aria-label="Go to Swiggy's MessMate home"
            >
              <SwiggyPinLogo className="h-9 w-9 sm:h-10 sm:w-10" />
              <div className="hidden text-left leading-none sm:block">
                <div className="text-[9px] font-bold uppercase tracking-[0.14em] text-swiggy-600">
                  Swiggy&apos;s
                </div>
                <div className="font-display text-[15px] font-extrabold tracking-tight text-ink">
                  MessMate
                </div>
              </div>
            </button>
            <span className="hidden h-6 w-px shrink-0 bg-line sm:block" aria-hidden="true" />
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
                      ? 'Demo data'
                      : health.authenticated
                        ? 'Swiggy Live MCP'
                        : 'Sign in required'}
                </span>
                {health.use_mock_mcp && (
                  <span className="shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 text-[9px] font-bold text-amber-900">
                    Demo data
                  </span>
                )}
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
              Budget & Mode
            </button>

            {(isProfileSignedIn || health.use_mock_mcp) ? (
              <button
                type="button"
                onClick={() => setProfileSheetOpen(true)}
                className={`inline-flex h-10 items-center gap-1.5 rounded-full px-3 text-xs font-bold ring-1 transition ${
                  profileMeta.syncError
                    ? 'bg-rose-50 text-rose-700 ring-rose-300 hover:bg-rose-100'
                    : 'bg-canvas text-ink ring-line hover:bg-stone-200'
                }`}
                aria-label="Open profile and kitchen settings"
              >
                <UserRound className="h-4 w-4" />
                <span className="hidden xl:inline">Profile</span>
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[9px] font-extrabold uppercase ${
                    profileMeta.syncError
                      ? 'bg-rose-200 text-rose-800'
                      : !profileDirty
                        ? 'bg-emerald-100 text-emerald-700'
                        : 'bg-amber-100 text-amber-800'
                  }`}
                >
                  {profileMeta.syncError
                    ? 'Sync Error'
                    : profileDirty
                      ? 'Unsaved'
                      : isProfileSignedIn
                        ? profileMeta.source === 'supabase'
                          ? 'Supabase'
                          : 'Saved'
                        : 'Demo'}
                </span>
              </button>
            ) : (
              <button
                type="button"
                onClick={handleSignIn}
                className="inline-flex h-10 items-center gap-1.5 rounded-full bg-swiggy-50 px-3.5 text-xs font-extrabold text-swiggy-700 ring-1 ring-swiggy-200 transition hover:bg-swiggy-100 active:scale-95"
                aria-label="Log in with Swiggy"
              >
                <LogIn className="h-4 w-4" />
                <span>Log in</span>
              </button>
            )}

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
        authStatus={authStatus}
        profileMeta={profileMeta}
        profileDirty={profileDirty}
        savingProfile={savingProfile}
        loggingInPhone={loggingInPhone}
        state={plannerState}
        handlers={plannerHandlers}
        onConnect={handleSignIn}
        onDisconnect={handleDisconnect}
        onPhoneLogin={handlePhoneLogin}
        onSaveProfile={handleSaveProfile}
        onResetProfile={handleResetProfile}
      />

      <Toast toast={toast} onDismiss={() => setToast(null)} />
    </div>
  )
}
