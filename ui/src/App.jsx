import React, { useEffect, useState } from 'react'
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  ChefHat,
  Flame,
  IndianRupee,
  LogIn,
  LogOut,
  MapPin,
  RefreshCw,
  ShoppingBag,
  Sparkles,
  User,
  Utensils,
  X,
} from 'lucide-react'
import {
  INITIAL_PROFILE,
  extractProfileFields,
  validateProfileDraft,
  createGuestId,
  loadGuestDraft,
  clearGuestDraft,
  commitProfileDraft,
} from './profileDraft'

const API_BASE = import.meta.env.VITE_API_URL || '/api'
const AUTH_BASE = import.meta.env.VITE_AUTH_BASE_URL || 'http://localhost:8000'

async function parseJsonSafe(res) {
  const text = await res.text()
  if (!text) return {}
  try {
    return JSON.parse(text)
  } catch {
    return { detail: text }
  }
}

function formatApiError(detail, fallback) {
  if (!detail) return fallback
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((err) => {
        if (typeof err === 'string') return err
        if (err && typeof err === 'object') {
          const field = Array.isArray(err.loc)
            ? err.loc.filter((part) => part !== 'body').join('.')
            : ''
          const msg = err.msg || err.message || JSON.stringify(err)
          return field ? `${field}: ${msg}` : msg
        }
        return String(err)
      })
      .filter(Boolean)
    return msgs.length > 0 ? msgs.join(' · ') : fallback
  }
  if (typeof detail === 'object') {
    return detail.message || detail.detail || detail.error || JSON.stringify(detail)
  }
  return String(detail)
}

const DIET_OPTIONS = [
  { id: 'veg', label: 'Veg' },
  { id: 'eggetarian', label: 'Eggetarian' },
  { id: 'non_veg', label: 'Non-Veg' },
  { id: 'jain', label: 'Jain (No Onion/Garlic)' },
]

const ALLERGY_CHIPS = ['gluten', 'dairy', 'peanut', 'soy', 'egg', 'fish']

const APPLIANCE_OPTIONS = [
  { id: 'kettle', label: 'Electric Kettle' },
  { id: 'induction', label: 'Induction' },
  { id: 'gas_stove', label: 'Gas Stove' },
  { id: 'pan', label: 'Pan / Tawa' },
  { id: 'pot', label: 'Boiling Pot' },
  { id: 'microwave', label: 'Microwave' },
  { id: 'fridge', label: 'Fridge' },
]

const CHANNEL_MODES = [
  { id: 'instamart_only', label: 'Instamart Only', desc: '100% Hostel Groceries' },
  { id: 'food_only', label: 'Swiggy Food Only', desc: '100% Ready Meals' },
  { id: 'hybrid', label: 'Hybrid Mix', desc: 'Groceries + Cooked Meals' },
]

const INITIAL_INTAKE = {
  ...INITIAL_PROFILE,
  weekly_budget_inr: 1800,
  monthly_essentials_budget_inr: 300,
  channel_mode: 'hybrid',
  city: 'Bengaluru',
  address_id: null,
  latitude: null,
  longitude: null,
  single_restaurant_food: false,
}

export default function App() {
  const initialDraft = typeof window !== 'undefined' ? loadGuestDraft() : null
  const [intake, setIntake] = useState(() =>
    initialDraft ? { ...INITIAL_INTAKE, ...initialDraft.profile } : INITIAL_INTAKE
  )
  const [guestMeta, setGuestMeta] = useState(() =>
    initialDraft
      ? { guest_id: initialDraft.guest_id, updated_at: initialDraft.updated_at, dirty: initialDraft.dirty }
      : { guest_id: createGuestId(), updated_at: null, dirty: false }
  )
  const [showProfileModal, setShowProfileModal] = useState(false)
  const [draftProfile, setDraftProfile] = useState(() =>
    initialDraft ? initialDraft.profile : { ...INITIAL_PROFILE }
  )
  const [profileFeedback, setProfileFeedback] = useState(null)
  const [savingProfile, setSavingProfile] = useState(false)
  const [customAllergy, setCustomAllergy] = useState('')
  const [phoneInput, setPhoneInput] = useState('')
  const [loggingInPhone, setLoggingInPhone] = useState(false)
  const [oauthStatus, setOauthStatus] = useState(null)
  const [profileMeta, setProfileMeta] = useState({
    source: 'guest',
    updated_at: null,
    syncError: '',
  })
  const [addresses, setAddresses] = useState([])
  const [addressPage, setAddressPage] = useState(1)
  const [hasMoreAddresses, setHasMoreAddresses] = useState(false)
  const [loadingAddresses, setLoadingAddresses] = useState(false)
  const [targets, setTargets] = useState(null)
  const [plan, setPlan] = useState(null)
  const [syncResult, setSyncResult] = useState(null)
  const [recipeResult, setRecipeResult] = useState(null)
  const [showRecipes, setShowRecipes] = useState(false)
  const [loading, setLoading] = useState(false)
  const [rerollingId, setRerollingId] = useState(null)
  const [excludedItems, setExcludedItems] = useState([])
  const [syncing, setSyncing] = useState(false)
  const [includeEssentialsInSync, setIncludeEssentialsInSync] = useState(true)
  const [error, setError] = useState('')
  const [needsAuth, setNeedsAuth] = useState(false)
  const hydratedAccountRef = React.useRef(null)

  const isProfileSignedIn = Boolean(oauthStatus?.profile_authenticated || oauthStatus?.authenticated)
  const draftValidation = validateProfileDraft(draftProfile)

  const openProfileModal = () => {
    setDraftProfile(extractProfileFields(intake))
    setCustomAllergy('')
    setProfileFeedback(
      profileMeta.syncError ? { kind: 'error', text: profileMeta.syncError } : null
    )
    setShowProfileModal(true)
  }

  const hydrateAccountProfile = async (accountKey, resetSessionState = true) => {
    if (resetSessionState) {
      setPlan(null)
      setTargets(null)
      setSyncResult(null)
      setRecipeResult(null)
      setShowRecipes(false)
      setExcludedItems([])
      setAddresses([])
      setIntake((prev) => ({ ...prev, address_id: null }))
    }

    const draft = loadGuestDraft()
    // Clear guest draft immediately so subsequent evaluators never inherit stale local state
    clearGuestDraft()
    setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })

    try {
      let resolved = null
      let syncErr = ''
      if (draft && draft.dirty) {
        const mergeRes = await fetch(`${API_BASE}/profile/merge`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            guest_id: draft.guest_id,
            guest_profile: draft.profile,
            guest_updated_at: draft.updated_at,
            guest_dirty: true,
          }),
        })
        const mergeData = await parseJsonSafe(mergeRes)
        if (mergeRes.ok) {
          resolved = {
            profile: mergeData.profile,
            source: mergeData.storage_backend || mergeData.source || 'supabase',
            updated_at: mergeData.updated_at,
          }
        } else {
          syncErr = formatApiError(mergeData.detail, 'Could not sync profile with Supabase.')
        }
      }

      if (!resolved && !syncErr) {
        const res = await fetch(`${API_BASE}/profile`, { credentials: 'include' })
        const data = await parseJsonSafe(res)
        if (res.ok) {
          resolved = {
            profile: data.profile,
            source: data.source || 'supabase',
            updated_at: data.updated_at || null,
          }
        } else {
          syncErr = formatApiError(data.detail, 'Could not load profile from Supabase.')
        }
      }

      if (syncErr) {
        setProfileMeta({
          source: 'error',
          updated_at: null,
          syncError: syncErr,
        })
      } else if (resolved && resolved.profile) {
        const hydrated = extractProfileFields(resolved.profile)
        setIntake((prev) => ({
          ...prev,
          ...hydrated,
        }))
        setDraftProfile(hydrated)
        setProfileMeta({
          source: resolved.source,
          updated_at: resolved.updated_at,
          syncError: '',
        })
      } else {
        setIntake((prev) => ({
          ...prev,
          ...INITIAL_PROFILE,
        }))
        setDraftProfile({ ...INITIAL_PROFILE })
        setProfileMeta({
          source: resolved?.source || 'supabase',
          updated_at: null,
          syncError: '',
        })
      }
      hydratedAccountRef.current = accountKey
    } catch (err) {
      setProfileMeta({
        source: 'error',
        updated_at: null,
        syncError: err?.message || 'Unable to reach Supabase profile store.',
      })
    }
  }

  const refreshOAuthStatus = async () => {
    try {
      const res = await fetch(`${API_BASE}/oauth/status`, { credentials: 'include' })
      if (res.ok) {
        const data = await res.json()
        setOauthStatus(data)
        if (data.authenticated) setNeedsAuth(false)
        const activeKey = data.account_key || null
        if (activeKey && hydratedAccountRef.current !== activeKey) {
          await hydrateAccountProfile(activeKey, hydratedAccountRef.current !== null)
        } else if (!activeKey) {
          hydratedAccountRef.current = null
        }
      }
    } catch {
      // ignore initial status error if backend is starting
    }
  }

  useEffect(() => {
    refreshOAuthStatus()
    const params = new URLSearchParams(window.location.search)
    if (params.get('auth') === 'error') {
      setError(params.get('reason') || 'Swiggy sign-in failed.')
    }
    if (params.has('auth') || params.has('reason')) {
      window.history.replaceState({}, '', window.location.pathname)
    }
  }, [])

  const handleLoadAddresses = async (page = 1, append = false) => {
    setLoadingAddresses(true)
    setError('')
    try {
      const qs = new URLSearchParams({ page: String(page), page_size: '10' })
      if (intake.latitude != null && intake.longitude != null) {
        qs.set('latitude', String(intake.latitude))
        qs.set('longitude', String(intake.longitude))
      }
      const res = await fetch(`${API_BASE}/locations/addresses?${qs.toString()}`)
      const data = await parseJsonSafe(res)
      if (res.status === 401 || data.needs_auth) {
        setNeedsAuth(true)
        throw new Error(
          'Sign in with Swiggy first to load your saved delivery addresses (and close the Swiggy mobile app to avoid session conflicts).'
        )
      }
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Could not load saved addresses.'))
      }
      const list = data.addresses || []
      setAddresses((prev) => (append ? [...prev, ...list] : list))
      setAddressPage(page)
      setHasMoreAddresses(Boolean(data.has_more))
      if (!append && data.default_address_id && !intake.address_id) {
        setIntake((prev) => ({ ...prev, address_id: data.default_address_id }))
      }
    } catch (err) {
      setError(err.message || 'Failed to fetch addresses.')
    } finally {
      setLoadingAddresses(false)
    }
  }

  const handleUseGps = () => {
    if (!navigator.geolocation) {
      setError('Browser geolocation is unavailable.')
      return
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setIntake((prev) => ({
          ...prev,
          address_id: null,
          latitude: Number(pos.coords.latitude.toFixed(5)),
          longitude: Number(pos.coords.longitude.toFixed(5)),
        }))
        setError('')
      },
      (err) => setError(`Could not read location: ${err.message}`),
      { timeout: 10000 }
    )
  }

  const handlePhoneLogin = async (e) => {
    e.preventDefault()
    const trimmed = phoneInput.trim()
    if (!trimmed) return
    setLoggingInPhone(true)
    setError('')
    try {
      const res = await fetch(`${API_BASE}/auth/phone`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phone: trimmed }),
      })
      const data = await parseJsonSafe(res)
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Phone sign-in failed.'))
      }
      setPhoneInput('')
      hydratedAccountRef.current = null
      await refreshOAuthStatus()
    } catch (err) {
      setError(err.message || 'Phone sign-in failed.')
    } finally {
      setLoggingInPhone(false)
    }
  }

  const handleLogout = async () => {
    await fetch(`${API_BASE}/oauth/logout`, { method: 'POST', credentials: 'include' })
    clearGuestDraft()
    hydratedAccountRef.current = null
    setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })
    setProfileMeta({ source: 'guest', updated_at: null, syncError: '' })
    setIntake((prev) => ({ ...prev, ...INITIAL_PROFILE, address_id: null }))
    setDraftProfile({ ...INITIAL_PROFILE })
    setProfileFeedback(null)
    setShowProfileModal(false)
    setAddresses([])
    setPlan(null)
    setTargets(null)
    setSyncResult(null)
    setRecipeResult(null)
    setShowRecipes(false)
    setExcludedItems([])
    await refreshOAuthStatus()
  }

  const handleResetDemoProfile = () => {
    setError('')
    clearGuestDraft()
    setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })
    setDraftProfile({ ...INITIAL_PROFILE })
    setIntake((prev) => ({ ...prev, ...INITIAL_PROFILE }))
    setPlan(null)
    setTargets(null)
    setSyncResult(null)
    setRecipeResult(null)
    setShowRecipes(false)
    setExcludedItems([])
    if (isProfileSignedIn) {
      setProfileFeedback({
        kind: 'info',
        text: 'Demo defaults loaded — click "Update Profile" to save to your account.',
      })
    } else {
      setProfileMeta({ source: 'guest', updated_at: null, syncError: '' })
      setProfileFeedback({ kind: 'info', text: 'Demo defaults restored.' })
    }
  }

  const toggleDraftListValue = (field, value) => {
    setDraftProfile((prev) => {
      const list = Array.isArray(prev[field]) ? prev[field] : []
      const exists = list.includes(value)
      return {
        ...prev,
        [field]: exists ? list.filter((item) => item !== value) : [...list, value],
      }
    })
  }

  const addDraftCustomAllergy = (e) => {
    e.preventDefault()
    const normalized = customAllergy.trim().toLowerCase()
    if (!normalized) return
    if (!draftProfile.allergies.includes(normalized)) {
      setDraftProfile((prev) => ({
        ...prev,
        allergies: [...prev.allergies, normalized],
      }))
    }
    setCustomAllergy('')
  }

  const handleUpdateProfile = async (e) => {
    e.preventDefault()
    setProfileFeedback(null)
    if (!draftValidation.valid) {
      setProfileFeedback({
        kind: 'error',
        text: draftValidation.errors[0] || 'Please fix profile validation errors.',
      })
      return
    }

    setSavingProfile(true)
    try {
      const result = await commitProfileDraft({
        draft: draftProfile,
        isSignedIn: isProfileSignedIn,
        guestId: guestMeta.guest_id,
        apiBase: API_BASE,
        parseJsonFn: parseJsonSafe,
      })
      if (!result.ok) {
        if (result.needsAuth) setNeedsAuth(true)
        const errMsg = formatApiError(result.errors?.[0], 'Failed to update profile.')
        setProfileFeedback({ kind: 'error', text: errMsg })
        setProfileMeta((prev) => ({
          ...prev,
          source: 'error',
          syncError: errMsg,
        }))
        return
      }
      setIntake((prev) => ({ ...prev, ...result.profile }))
      setDraftProfile(result.profile)
      if (result.mode === 'guest') {
        setGuestMeta({
          guest_id: result.guestId,
          updated_at: result.updated_at,
          dirty: true,
        })
      }
      setProfileMeta({
        source: result.source,
        updated_at: result.updated_at,
        syncError: '',
      })
      setShowProfileModal(false)
    } catch (err) {
      const errMsg = err.message || 'Unable to save profile.'
      setProfileFeedback({ kind: 'error', text: errMsg })
      setProfileMeta((prev) => ({
        ...prev,
        source: 'error',
        syncError: errMsg,
      }))
    } finally {
      setSavingProfile(false)
    }
  }

  const fetchRecipeAllocation = async (planData, intakeData) => {
    if (!planData || !planData.items?.length) {
      setShowRecipes(false)
      setRecipeResult(null)
      return
    }
    try {
      const combinedCart = [
        ...planData.items,
        ...(planData.monthly_essentials || []),
      ]
      const res = await fetch(`${API_BASE}/recipes/allocate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          cart_items: combinedCart,
          appliances: intakeData.appliances,
          max_cook_time_min: intakeData.max_cook_time_min,
          dietary_preference: intakeData.dietary_preference,
          allergies: intakeData.allergies,
          top_k: 4,
        }),
      })
      const data = await parseJsonSafe(res)
      if (res.ok) {
        setRecipeResult(data)
        setShowRecipes(true)
      } else {
        setShowRecipes(true)
        setRecipeResult({
          recipes: [],
          weekly_burn_down_coverage_pct: 0,
          notes: [formatApiError(data.detail, 'Could not load recipes for this cart.')],
        })
      }
    } catch {
      // Keep plan visible even if recipe preview fails
    }
  }

  const runPlanner = async (overrideIntake = intake, customExcluded = excludedItems) => {
    setError('')
    const h = Number(overrideIntake.height_cm)
    const w = Number(overrideIntake.weight_kg)
    const a = Number(overrideIntake.age)
    const b = Number(overrideIntake.weekly_budget_inr)
    if (!Number.isFinite(h) || h < 100 || h > 240) {
      setError('Height must be between 100 cm and 240 cm.')
      return
    }
    if (!Number.isFinite(w) || w < 30 || w > 220) {
      setError('Weight must be between 30 kg and 220 kg.')
      return
    }
    if (!Number.isFinite(a) || a < 15 || a > 90) {
      setError('Age must be between 15 and 90 years.')
      return
    }
    if (!Number.isFinite(b) || b <= 0 || b > 50000) {
      setError('Weekly budget must be between ₹1 and ₹50,000.')
      return
    }
    const eb =
      overrideIntake.monthly_essentials_budget_inr === ''
        ? 0
        : Number(overrideIntake.monthly_essentials_budget_inr ?? 300)
    if (!Number.isFinite(eb) || eb < 0 || eb > 5000) {
      setError('Monthly essentials budget must be between ₹0 and ₹5,000.')
      return
    }

    setLoading(true)
    setSyncResult(null)
    setRecipeResult(null)
    const payload = {
      ...overrideIntake,
      height_cm: h,
      weight_kg: w,
      age: Math.round(a),
      weekly_budget_inr: b,
      monthly_essentials_budget_inr: eb,
      excluded_item_ids: customExcluded.map((x) => x.item_id),
    }
    try {
      const [targetsRes, planRes] = await Promise.all([
        fetch(`${API_BASE}/intake/targets`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }),
        fetch(`${API_BASE}/plan`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }),
      ])
      const [targetsJson, planJson] = await Promise.all([
        parseJsonSafe(targetsRes),
        parseJsonSafe(planRes),
      ])
      if (planRes.status === 401 || planJson.needs_auth) {
        setNeedsAuth(true)
        throw new Error(
          formatApiError(
            planJson.detail,
            'Swiggy sign-in required for live MCP mode. Click "Sign in with Swiggy" in the header.'
          )
        )
      }
      if (!targetsRes.ok || !planRes.ok) {
        throw new Error(
          formatApiError(
            planJson.detail ?? targetsJson.detail,
            'Failed to compute nutrition plan from backend API.'
          )
        )
      }
      setNeedsAuth(false)
      setTargets(targetsJson)
      setPlan(planJson)
      await fetchRecipeAllocation(planJson, payload)
    } catch (err) {
      setError(err.message || 'Unable to reach planner API.')
    } finally {
      setLoading(false)
    }
  }

  const handleSubmit = (e) => {
    e.preventDefault()
    runPlanner(intake)
  }

  const handleModeSwitch = (mode) => {
    const updated = { ...intake, channel_mode: mode }
    setIntake(updated)
    if (plan) {
      runPlanner(updated)
    }
  }

  const handleRerollItem = async (row) => {
    if (!plan || rerollingId) return
    const targetId = row.item.item_id
    const nextExcluded = excludedItems.some((x) => x.item_id === targetId)
      ? excludedItems
      : [...excludedItems, { item_id: targetId, name: row.item.name }]
    setRerollingId(targetId)
    setError('')
    setSyncResult(null)
    setRecipeResult(null)
    try {
      const res = await fetch(`${API_BASE}/plan/reroll`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          plan,
          target_item_id: targetId,
          excluded_item_ids: nextExcluded.map((x) => x.item_id),
        }),
      })
      const data = await parseJsonSafe(res)
      if (res.status === 401 || data.needs_auth) {
        setNeedsAuth(true)
        throw new Error(formatApiError(data.detail, 'Swiggy sign-in required to reroll items.'))
      }
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Failed to reroll item.'))
      }
      setExcludedItems(nextExcluded)
      setPlan(data)
      await fetchRecipeAllocation(data, data.intake || intake)
    } catch (err) {
      setError(err.message || 'Reroll error.')
    } finally {
      setRerollingId(null)
    }
  }

  const handleRestoreExcluded = (itemId) => {
    const next = excludedItems.filter((x) => x.item_id !== itemId)
    setExcludedItems(next)
    if (plan) {
      runPlanner(intake, next)
    }
  }

  const handleSyncCart = async () => {
    if (!plan) return
    setSyncing(true)
    setError('')
    try {
      const essentialsToSync =
        includeEssentialsInSync && plan.monthly_essentials?.length
          ? plan.monthly_essentials
          : []
      const syncRows = [...plan.items, ...essentialsToSync]
      const res = await fetch(`${API_BASE}/cart/sync`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          plan_id: plan.plan_id,
          items: syncRows.map((p) => ({
            item_id: p.item.item_id,
            name: p.item.name,
            channel: p.item.channel,
            quantity: p.quantity,
            unit_price_inr: p.item.price_inr,
            protein_g: p.item.nutrition?.protein_g ?? null,
            spin_id: p.item.spin_id ?? null,
            restaurant_id: p.item.restaurant_id ?? null,
            restaurant_name: p.item.brand_or_restaurant || null,
            food_variants: p.item.food_variants ?? [],
            food_variants_v2: p.item.food_variants_v2 ?? [],
          })),
          verify_checkout: true,
          weekly_budget_inr: plan.targets?.weekly_budget_inr ?? null,
          monthly_essentials_budget_inr:
            essentialsToSync.length > 0
              ? (plan.monthly_essentials_budget_inr ?? intake.monthly_essentials_budget_inr ?? 0)
              : 0,
          address_id: intake.address_id,
          latitude: intake.latitude,
          longitude: intake.longitude,
        }),
      })
      const syncData = await parseJsonSafe(res)
      if (res.status === 401 || syncData.needs_auth) {
        setNeedsAuth(true)
        throw new Error(formatApiError(syncData.detail, 'Swiggy sign-in required to verify cart.'))
      }
      if (!res.ok) throw new Error(formatApiError(syncData.detail, 'Cart sync failed.'))
      setSyncResult(syncData)
    } catch (err) {
      setError(err.message || 'Cart sync error.')
    } finally {
      setSyncing(false)
    }
  }

  const handleAllocateRecipes = async () => {
    if (!plan) return
    setShowRecipes(true)
    setError('')
    try {
      const res = await fetch(`${API_BASE}/recipes/allocate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          cart_items: [...plan.items, ...(plan.monthly_essentials || [])],
          appliances: intake.appliances,
          max_cook_time_min: intake.max_cook_time_min,
          dietary_preference: intake.dietary_preference,
          allergies: intake.allergies,
          top_k: 4,
        }),
      })
      const data = await parseJsonSafe(res)
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Recipe allocation request failed.'))
      }
      setRecipeResult(data)
    } catch (err) {
      setError(err.message || 'Failed to load recipe allocation.')
    }
  }

  return (
    <div className="min-h-screen bg-stone-50 text-stone-900">
      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-orange-500 text-white shadow-sm">
              <Utensils className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-stone-900">
                Swiggy Food for Thought 2.0
              </h1>
              <p className="text-xs text-stone-500">
                AI Student Nutrition & ±10% Weekly Budget Planner · MCP (/im + /food)
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={openProfileModal}
              aria-label="Open profile settings"
              title={profileMeta.syncError || 'Edit student profile and dietary constraints'}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition ${profileMeta.syncError || profileMeta.source === 'error'
                ? 'border-red-300 bg-red-50 text-red-800 hover:bg-red-100'
                : 'border-stone-200 bg-stone-50 text-stone-700 hover:border-orange-300 hover:bg-orange-50'
                }`}
            >
              <User
                className={`h-3.5 w-3.5 ${profileMeta.syncError || profileMeta.source === 'error' ? 'text-red-600' : 'text-orange-500'
                  }`}
              />
              <span>
                {intake.height_cm}cm · {intake.weight_kg}kg ·{' '}
                {DIET_OPTIONS.find((d) => d.id === intake.dietary_preference)?.label.split(' ')[0] || intake.dietary_preference}
                {' · '}
                {intake.max_cook_time_min}m
              </span>
              <span
                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${profileMeta.syncError || profileMeta.source === 'error'
                  ? 'bg-red-100 text-red-700'
                  : isProfileSignedIn
                    ? 'bg-emerald-100 text-emerald-700'
                    : 'bg-stone-200 text-stone-600'
                  }`}
              >
                {profileMeta.syncError || profileMeta.source === 'error'
                  ? 'Save Failed'
                  : isProfileSignedIn
                    ? profileMeta.source === 'supabase'
                      ? 'Supabase'
                      : 'Saved'
                    : 'Guest'}
              </span>
            </button>
            <span
              className={`rounded-full px-3 py-1 text-xs font-medium ${oauthStatus?.mcp_mode === 'live' || plan?.mcp_mode === 'live'
                ? oauthStatus?.authenticated
                  ? 'bg-emerald-50 text-emerald-700'
                  : 'bg-amber-50 text-amber-700'
                : 'bg-stone-100 text-stone-700'
                }`}
            >
              MCP Mode:{' '}
              <strong className="uppercase">
                {plan?.mcp_mode || oauthStatus?.mcp_mode || 'mock'}
              </strong>
              {oauthStatus?.authenticated
                ? ' · Swiggy Signed In'
                : oauthStatus?.profile_authenticated
                  ? ` · ${oauthStatus.auth_method === 'phone' ? 'Phone Profile' : 'Signed In'}`
                  : ''}
            </span>
            <form onSubmit={handlePhoneLogin} className="flex items-center gap-1.5">
              <input
                type="tel"
                aria-label="Phone number for evaluator profile sign-in"
                placeholder="Phone (+91...)"
                value={phoneInput}
                onChange={(e) => setPhoneInput(e.target.value)}
                className="w-32 rounded-lg border border-stone-300 px-2 py-1 text-xs focus:border-orange-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={loggingInPhone || !phoneInput.trim()}
                className="rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50"
              >
                {loggingInPhone ? 'Switching...' : isProfileSignedIn ? 'Switch Phone' : 'Phone Sign-In'}
              </button>
            </form>
            {oauthStatus && !oauthStatus.authenticated && (
              <a
                href={`${AUTH_BASE}/oauth/login?redirect=true`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-orange-500 bg-orange-50 px-3 py-1.5 text-xs font-semibold text-orange-700 transition hover:bg-orange-100"
              >
                <LogIn className="h-3.5 w-3.5" />
                Sign in with Swiggy
              </a>
            )}
            {isProfileSignedIn && (
              <button
                type="button"
                onClick={handleLogout}
                className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 transition hover:bg-stone-100"
              >
                <LogOut className="h-3.5 w-3.5" />
                Sign out
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-6xl gap-6 px-4 py-6 lg:grid-cols-12">
        {/* Weekly Plan, Budgets & Location Panel */}
        <section className="lg:col-span-5">
          <form
            onSubmit={handleSubmit}
            className="space-y-5 rounded-2xl border border-stone-200 bg-white p-5 shadow-sm"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-stone-900">
                Weekly Plan & Budgets
              </h2>
              <span className="rounded-md bg-orange-50 px-2 py-0.5 text-xs font-medium text-orange-700">
                7-Day Plan
              </span>
            </div>

            {/* Compact Profile Summary Card (edits live inside dedicated Profile modal) */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 p-3">
              <div className="space-y-0.5 text-xs text-stone-600">
                <div className="flex items-center gap-2 font-semibold text-stone-800">
                  <span>
                    {DIET_OPTIONS.find((d) => d.id === intake.dietary_preference)?.label} ·{' '}
                    {intake.goal.replace('_', ' ')}
                  </span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium ring-1 ${profileMeta.syncError || profileMeta.source === 'error'
                      ? 'bg-red-50 text-red-700 ring-red-200'
                      : 'bg-white text-stone-600 ring-stone-200'
                      }`}
                  >
                    {profileMeta.syncError || profileMeta.source === 'error'
                      ? 'Sync Failed'
                      : isProfileSignedIn
                        ? profileMeta.source === 'supabase'
                          ? 'Supabase'
                          : 'Account'
                        : 'Guest Draft'}
                  </span>
                </div>
                <div className="text-[11px] text-stone-500">
                  {intake.height_cm} cm, {intake.weight_kg} kg, {intake.age}y ·{' '}
                  {intake.appliances.length} utensil(s) · {intake.max_cook_time_min}m max
                  {intake.allergies.length > 0 ? ` · No ${intake.allergies.join(', ')}` : ''}
                </div>
                {profileMeta.syncError && (
                  <div className="text-[11px] font-medium text-red-600">
                    {profileMeta.syncError}
                  </div>
                )}
              </div>
              <button
                type="button"
                onClick={openProfileModal}
                className="rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-xs font-medium text-stone-700 hover:border-orange-400 hover:bg-orange-50 hover:text-orange-700"
              >
                Edit Profile
              </button>
            </div>

            {/* Weekly & Monthly Budgets (session-scoped, never overwritten by saved profile) */}
            <div className="grid gap-3 sm:grid-cols-2">
              <label htmlFor="weekly_budget_inr" className="text-xs font-medium text-stone-600">
                Weekly Food Budget (₹)
                <input
                  id="weekly_budget_inr"
                  name="weekly_budget_inr"
                  type="number"
                  min={200}
                  max={50000}
                  step="any"
                  value={intake.weekly_budget_inr}
                  onChange={(e) =>
                    setIntake({
                      ...intake,
                      weekly_budget_inr: e.target.value === '' ? '' : Number(e.target.value),
                    })
                  }
                  className="mt-1 w-full rounded-lg border border-stone-300 px-2.5 py-1.5 text-sm font-semibold"
                />
              </label>
              <label
                htmlFor="monthly_essentials_budget_inr"
                className="text-xs font-medium text-stone-600"
                title="Separate 1-month budget for salt, butter, oil, or ghee (never eats your weekly protein budget)"
              >
                Monthly Essentials (₹ / mo)
                <input
                  id="monthly_essentials_budget_inr"
                  name="monthly_essentials_budget_inr"
                  type="number"
                  min={0}
                  max={5000}
                  step="any"
                  value={intake.monthly_essentials_budget_inr}
                  onChange={(e) =>
                    setIntake({
                      ...intake,
                      monthly_essentials_budget_inr:
                        e.target.value === '' ? '' : Number(e.target.value),
                    })
                  }
                  className="mt-1 w-full rounded-lg border border-emerald-300 bg-emerald-50/40 px-2.5 py-1.5 text-sm font-semibold"
                />
              </label>
            </div>

            {/* Delivery Location Picker */}
            <div className="rounded-xl border border-stone-200 bg-stone-50 p-3">
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-stone-700">
                  <MapPin className="h-3.5 w-3.5 text-orange-500" />
                  Delivery Location (Swiggy Store / Restaurants)
                </span>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => handleLoadAddresses(1, false)}
                    disabled={loadingAddresses}
                    className="rounded-md border border-stone-300 bg-white px-2 py-1 text-[11px] font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-60"
                  >
                    {loadingAddresses ? 'Loading...' : 'Load Saved Addresses'}
                  </button>
                  <button
                    type="button"
                    onClick={handleUseGps}
                    className="rounded-md border border-stone-300 bg-white px-2 py-1 text-[11px] font-medium text-stone-700 hover:bg-stone-100"
                  >
                    Use GPS
                  </button>
                </div>
              </div>
              {addresses.length > 0 && (
                <div className="space-y-1.5">
                  <select
                    id="address_id"
                    name="address_id"
                    aria-label="Select saved delivery address"
                    value={intake.address_id || ''}
                    onChange={(e) =>
                      setIntake({
                        ...intake,
                        address_id: e.target.value || null,
                      })
                    }
                    className="w-full rounded-lg border border-stone-300 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="">Auto-select default address</option>
                    {addresses.map((addr) => (
                      <option key={addr.id} value={addr.id}>
                        {addr.label} — {addr.address_line || addr.id}
                      </option>
                    ))}
                  </select>
                  {hasMoreAddresses && (
                    <button
                      type="button"
                      onClick={() => handleLoadAddresses(addressPage + 1, true)}
                      className="text-[11px] font-medium text-orange-600 hover:underline"
                    >
                      Load more addresses
                    </button>
                  )}
                </div>
              )}
              <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-stone-500">
                <span>
                  {intake.address_id
                    ? `addressId: ${intake.address_id}`
                    : intake.latitude != null
                      ? `GPS: ${intake.latitude}, ${intake.longitude}`
                      : oauthStatus?.mcp_mode === 'live'
                        ? `Using city default (${intake.city})`
                        : 'Using default / mock location'}
                </span>
                <label htmlFor="single_restaurant_food" className="inline-flex items-center gap-1.5 text-stone-600">
                  <input
                    id="single_restaurant_food"
                    name="single_restaurant_food"
                    type="checkbox"
                    checked={intake.single_restaurant_food}
                    onChange={(e) =>
                      setIntake({
                        ...intake,
                        single_restaurant_food: e.target.checked,
                      })
                    }
                    className="rounded border-stone-300 accent-orange-500"
                  />
                  Single-restaurant Food cart (recommended for Swiggy Food checkout)
                </label>
              </div>
            </div>

            {/* Channel Mode */}
            <div>
              <p className="mb-1.5 text-xs font-medium text-stone-600">
                Channel Mode
              </p>
              <div className="grid grid-cols-3 gap-2">
                {CHANNEL_MODES.map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    aria-pressed={intake.channel_mode === m.id}
                    onClick={() => setIntake({ ...intake, channel_mode: m.id })}
                    className={`rounded-xl border p-2 text-left transition ${intake.channel_mode === m.id
                      ? 'border-orange-500 bg-orange-50 text-orange-800'
                      : 'border-stone-200 bg-white text-stone-700 hover:bg-stone-50'
                      }`}
                  >
                    <div className="text-xs font-semibold">{m.label}</div>
                    <div className="text-[10px] text-stone-500">{m.desc}</div>
                  </button>
                ))}
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full rounded-xl bg-orange-500 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-orange-600 disabled:opacity-60"
            >
              {loading ? 'Optimizing 7-Day Cart...' : 'Generate ±10% Budget & Macro Plan'}
            </button>
          </form>
        </section>

        {/* Right Column: Dashboard + Cart */}
        <section className="space-y-5 lg:col-span-7">
          {error && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
              {needsAuth && (
                <a
                  href={`${AUTH_BASE}/oauth/login?redirect=true`}
                  className="rounded-lg bg-orange-500 px-3 py-1 text-xs font-semibold text-white hover:bg-orange-600"
                >
                  Sign in with Swiggy
                </a>
              )}
            </div>
          )}

          {!plan ? (
            <div className="flex h-full min-h-[360px] flex-col items-center justify-center rounded-2xl border border-dashed border-stone-300 bg-white p-8 text-center">
              <Activity className="mb-3 h-10 w-10 text-orange-400" />
              <h3 className="text-base font-semibold text-stone-800">
                Complete Step 1 Intake to Build Your Weekly Cart
              </h3>
              <p className="mt-1 max-w-md text-xs text-stone-500">
                We compute your 7-day protein & calorie targets, filter Swiggy Instamart & Food items by diet, allergies, appliances, and prep time, and optimize within ±10% of your weekly budget.
              </p>
            </div>
          ) : (
            <>
              {/* Live 3-Mode Switcher */}
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-stone-200 bg-white p-3 shadow-sm">
                <span className="px-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
                  Switch Mode
                </span>
                <div className="flex flex-wrap gap-2">
                  {CHANNEL_MODES.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      aria-pressed={plan.intake.channel_mode === m.id}
                      onClick={() => handleModeSwitch(m.id)}
                      className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${plan.intake.channel_mode === m.id
                        ? 'bg-stone-900 text-white'
                        : 'bg-stone-100 text-stone-700 hover:bg-stone-200'
                        }`}
                    >
                      {m.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* ±10% Budget & Macro Summary Cards */}
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                  <div className="flex items-center justify-between text-xs text-stone-500">
                    <span>Weekly Spend</span>
                    <IndianRupee className="h-4 w-4 text-orange-500" />
                  </div>
                  <div className="mt-1 text-2xl font-bold">
                    ₹{plan.total_cost_inr.toFixed(0)}
                  </div>
                  <div className="mt-1 flex items-center gap-1.5 text-xs">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-medium ${plan.within_budget_tolerance
                        ? 'bg-emerald-50 text-emerald-700'
                        : 'bg-amber-50 text-amber-700'
                        }`}
                    >
                      <CheckCircle2 className="h-3 w-3" />
                      {plan.budget_delta_pct >= 0 ? '+' : ''}
                      {plan.budget_delta_pct}%
                    </span>
                    <span className="text-stone-400">
                      [₹{plan.budget_min_inr.toFixed(0)}–₹{plan.budget_max_inr.toFixed(0)}]
                    </span>
                  </div>
                </div>

                <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                  <div className="flex items-center justify-between text-xs text-stone-500">
                    <span>7-Day Protein</span>
                    <Sparkles className="h-4 w-4 text-emerald-600" />
                  </div>
                  <div className="mt-1 text-2xl font-bold">
                    {plan.total_protein_g.toFixed(0)}g
                  </div>
                  <div className="mt-1 text-xs text-stone-500">
                    Target {(plan.targets?.weekly_protein_g ?? targets?.weekly_protein_g ?? 0).toFixed(0)}g ({plan.protein_attainment_pct}%)
                  </div>
                </div>

                <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                  <div className="flex items-center justify-between text-xs text-stone-500">
                    <span>7-Day Calories</span>
                    <Flame className="h-4 w-4 text-orange-500" />
                  </div>
                  <div className="mt-1 text-2xl font-bold">
                    {plan.total_calories_kcal.toFixed(0)}
                  </div>
                  <div className="mt-1 text-xs text-stone-500">
                    Target {(plan.targets?.weekly_calories_kcal ?? targets?.weekly_calories_kcal ?? 0).toFixed(0)} kcal ({plan.calorie_attainment_pct}%)
                  </div>
                </div>
              </div>

              {plan.reroll_message && (
                <div className="rounded-xl border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs text-sky-900">
                  {plan.reroll_message}
                </div>
              )}

              {excludedItems.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 rounded-xl border border-stone-200 bg-white px-3.5 py-2 text-xs">
                  <span className="font-medium text-stone-500">Disliked / Excluded:</span>
                  {excludedItems.map((ex) => (
                    <button
                      key={ex.item_id}
                      type="button"
                      onClick={() => handleRestoreExcluded(ex.item_id)}
                      className="rounded-full border border-stone-200 bg-stone-100 px-2.5 py-0.5 text-[11px] text-stone-700 hover:bg-stone-200"
                      title="Click to restore this item and re-plan"
                    >
                      {ex.name} ×
                    </button>
                  ))}
                </div>
              )}

              {plan.warnings.length > 0 && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
                  {plan.warnings.map((w, i) => (
                    <div key={i}>• {w}</div>
                  ))}
                </div>
              )}

              {/* Weekly Meal Recipes (Auto-shown & matched to utensils + cook time) */}
              {showRecipes && recipeResult && (
                <div className="rounded-2xl border border-purple-200 bg-white p-5 shadow-sm">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <ChefHat className="h-4 w-4 text-purple-600" />
                      <h3 className="text-sm font-semibold text-stone-900">
                        Cookable Recipes ({recipeResult.recipes.length} matched to your utensils & {plan.intake.max_cook_time_min}m cap)
                      </h3>
                    </div>
                    <span className="rounded-full bg-purple-50 px-2.5 py-0.5 text-xs font-medium text-purple-700">
                      Burn-down Coverage: {recipeResult.weekly_burn_down_coverage_pct}%
                    </span>
                  </div>
                  {recipeResult.recipes.length === 0 ? (
                    <div className="rounded-xl border border-stone-200 bg-stone-50 p-3 text-xs text-stone-600">
                      {(recipeResult.notes && recipeResult.notes.length > 0)
                        ? recipeResult.notes.join(' ')
                        : 'No starter recipes matched your selected appliances and cook time.'}
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      {recipeResult.recipes.map((rec) => (
                        <div
                          key={rec.recipe_id}
                          className="rounded-xl border border-stone-100 bg-stone-50 p-3"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-sm font-semibold text-stone-800">
                              {rec.name}
                            </span>
                            <span className="text-xs font-semibold text-emerald-700">
                              Score {rec.resource_allocation_score}
                            </span>
                          </div>
                          <div className="mt-1 flex flex-wrap gap-3 text-xs text-stone-500">
                            <span>{rec.prep_time_min} min</span>
                            <span>{rec.estimated_protein_g}g protein</span>
                            <span>{rec.cart_overlap_pct}% cart overlap</span>
                            <span>{rec.protein_per_rupee}g/₹</span>
                          </div>
                          {(rec.matched_cart_ingredients?.length > 0 || rec.missing_ingredients?.length > 0) && (
                            <div className="mt-1.5 flex flex-wrap gap-1.5 text-[10px]">
                              {rec.matched_cart_ingredients?.map((ing) => (
                                <span
                                  key={`m-${ing}`}
                                  className="rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700"
                                >
                                  ✓ {ing}
                                </span>
                              ))}
                              {rec.missing_ingredients?.map((ing) => (
                                <span
                                  key={`miss-${ing}`}
                                  className="rounded bg-amber-50 px-1.5 py-0.5 text-amber-700"
                                >
                                  + {ing}
                                </span>
                              ))}
                            </div>
                          )}
                          <p className="mt-1.5 text-xs text-stone-600">
                            {rec.instructions_summary}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Separate 1-Month Cooking Essentials Section */}
              {plan.monthly_essentials?.length > 0 && (
                <div className="rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-semibold text-stone-900">
                        1-Month Cooking Essentials ({plan.monthly_essentials.length} items)
                      </h3>
                      <p className="text-[11px] text-stone-500">
                        Priced on its own monthly budget so it lasts ~1 month without reducing weekly protein.
                      </p>
                    </div>
                    <span className="rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-700">
                      ₹{Number(plan.monthly_essentials_cost_inr || 0).toFixed(0)} / ₹
                      {Number(plan.monthly_essentials_budget_inr || 0).toFixed(0)} monthly budget
                    </span>
                  </div>
                  <div className="divide-y divide-stone-100">
                    {plan.monthly_essentials.map((row) => (
                      <div
                        key={`ess:${row.item.item_id}`}
                        className="flex flex-wrap items-center justify-between gap-3 py-2.5"
                      >
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-emerald-700">
                              1-mo pantry
                            </span>
                            <span className="text-sm font-medium text-stone-900">
                              {row.item.name}
                            </span>
                            <span className="text-xs text-stone-400">× {row.quantity}</span>
                          </div>
                          <div className="mt-0.5 flex flex-wrap gap-3 text-[11px] text-stone-500">
                            {row.item.brand_or_restaurant && (
                              <span className="font-medium text-stone-600">
                                {row.item.brand_or_restaurant}
                              </span>
                            )}
                            <span>{row.item.pack_or_portion}</span>
                          </div>
                        </div>
                        <div className="flex items-center gap-3 text-right">
                          <div className="text-sm font-semibold">
                            ₹{row.line_total_inr.toFixed(0)}
                          </div>
                          <button
                            type="button"
                            onClick={() => handleRerollItem(row)}
                            disabled={rerollingId !== null || loading}
                            title="Swap this 1-month cooking essential"
                            className="inline-flex items-center gap-1 rounded-lg border border-stone-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-stone-700 hover:border-emerald-400 hover:bg-emerald-50 hover:text-emerald-700 disabled:opacity-50"
                          >
                            <RefreshCw
                              className={`h-3 w-3 ${
                                rerollingId === row.item.item_id ? 'animate-spin' : ''
                              }`}
                            />
                            {rerollingId === row.item.item_id ? 'Rerolling...' : 'Reroll'}
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Cart Items */}
              <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
                <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ShoppingBag className="h-4 w-4 text-orange-500" />
                    <h3 className="text-sm font-semibold">
                      Optimized Weekly Cart ({plan.items.length} items)
                    </h3>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {plan.monthly_essentials?.length > 0 && (
                      <label className="inline-flex items-center gap-1.5 rounded-lg border border-stone-200 bg-stone-50 px-2.5 py-1 text-[11px] text-stone-700">
                        <input
                          type="checkbox"
                          checked={includeEssentialsInSync}
                          onChange={(e) => setIncludeEssentialsInSync(e.target.checked)}
                          className="rounded border-stone-300 accent-emerald-600"
                        />
                        Include 1-mo essentials
                      </label>
                    )}
                    <button
                      type="button"
                      onClick={() => runPlanner({ ...intake, force_refresh: true })}
                      disabled={loading}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-60"
                      title="Bypass cached Swiggy MCP catalog and fetch fresh live data"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
                      Refresh Catalog
                    </button>
                    <button
                      type="button"
                      onClick={handleAllocateRecipes}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50"
                    >
                      <ChefHat className="h-3.5 w-3.5" />
                      Recipe Allocation (Preview)
                    </button>
                    <button
                      type="button"
                      onClick={handleSyncCart}
                      disabled={syncing}
                      className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                    >
                      {syncing
                        ? 'Syncing...'
                        : plan.mcp_mode === 'live'
                          ? 'Fill Swiggy Cart'
                          : 'Sync & Verify Cart'}
                    </button>
                  </div>
                </div>

                {plan.food_items?.length > 1 &&
                  new Set(
                    plan.food_items
                      .map((r) => r.item.restaurant_id || r.item.brand_or_restaurant)
                      .filter(Boolean)
                  ).size > 1 && (
                    <div className="mb-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                      Swiggy Food cart supports 1 restaurant at a time. Enable{' '}
                      <strong>Single-restaurant Food cart</strong> to match the whole Food cart, or{' '}
                      Fill Swiggy Cart will sync the primary restaurant and list skipped items.
                    </div>
                  )}

                {syncResult && (() => {
                  const hasWarning =
                    !syncResult.synced ||
                    (syncResult.trimmed_items?.length ?? 0) > 0 ||
                    syncResult.details.some(
                      (d) => d.toLowerCase().includes('skipped') || d.toLowerCase().includes('read-only')
                    )
                  return (
                    <div
                      className={`mb-4 rounded-xl border p-3 text-xs ${hasWarning
                        ? 'border-amber-200 bg-amber-50 text-amber-900'
                        : 'border-emerald-200 bg-emerald-50 text-emerald-800'
                        }`}
                    >
                      <div className="font-semibold">
                        Cart Synced ({syncResult.mcp_mode.toUpperCase()}) · Verified Total: ₹
                        {syncResult.grand_verified_total_inr.toFixed(2)}
                      </div>
                      {syncResult.details.map((d, i) => (
                        <div
                          key={i}
                          className={`mt-0.5 ${hasWarning ? 'text-amber-800' : 'text-emerald-700'}`}
                        >
                          {d}
                        </div>
                      ))}
                    </div>
                  )
                })()}

                <div className="divide-y divide-stone-100">
                  {plan.items.map((row) => (
                    <div
                      key={`${row.item.channel}:${row.item.item_id}`}
                      className="flex flex-wrap items-center justify-between gap-3 py-3"
                    >
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${row.item.channel === 'instamart'
                              ? 'bg-blue-50 text-blue-700'
                              : 'bg-orange-50 text-orange-700'
                              }`}
                          >
                            {row.item.channel}
                          </span>
                          <span className="text-sm font-medium text-stone-900">
                            {row.item.name}
                          </span>
                          <span className="text-xs text-stone-400">
                            × {row.quantity}
                          </span>
                        </div>
                        <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-stone-500">
                          {row.item.brand_or_restaurant && (
                            <span className="font-medium text-stone-600">
                              {row.item.brand_or_restaurant}
                            </span>
                          )}
                          <span>{row.item.pack_or_portion}</span>
                          <span>{row.total_protein_g.toFixed(1)}g protein</span>
                          <span>{row.total_calories_kcal.toFixed(0)} kcal</span>
                          <span>{row.protein_per_rupee.toFixed(2)}g/₹</span>
                          {row.item.nutrition?.source && (
                            <span className="rounded bg-stone-100 px-1.5 text-[10px]">
                              {row.item.nutrition.source}
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="flex items-center gap-3 text-right">
                        <div>
                          <div className="text-sm font-semibold">
                            ₹{row.line_total_inr.toFixed(0)}
                          </div>
                          <div className="text-[11px] text-stone-400">
                            ₹{row.item.price_inr.toFixed(0)} / unit
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleRerollItem(row)}
                          disabled={rerollingId !== null || loading}
                          title="Dislike & reroll this item within its same protein/food line"
                          className="inline-flex items-center gap-1 rounded-lg border border-stone-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-stone-700 hover:border-orange-300 hover:bg-orange-50 hover:text-orange-700 disabled:opacity-50"
                        >
                          <RefreshCw
                            className={`h-3 w-3 ${
                              rerollingId === row.item.item_id ? 'animate-spin' : ''
                            }`}
                          />
                          {rerollingId === row.item.item_id ? 'Rerolling...' : 'Reroll'}
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </section>
      </main>

      {/* Dedicated Profile Modal (explicit Update Profile saves to Supabase or local Guest Draft) */}
      {showProfileModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/40 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="profile-modal-title"
        >
          <div className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-2xl border border-stone-200 bg-white p-5 shadow-xl">
            <div className="mb-4 flex items-center justify-between gap-3 border-b border-stone-100 pb-3">
              <div>
                <h2 id="profile-modal-title" className="text-base font-semibold text-stone-900">
                  Student Profile & Dietary Constraints
                </h2>
                <p className="text-xs text-stone-500">
                  {isProfileSignedIn
                    ? 'Edits stay in a local draft until you click "Update Profile" to save to Supabase.'
                    : 'Edits save locally to your browser guest draft when you click "Update Profile".'}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowProfileModal(false)}
                aria-label="Close profile dialog"
                className="rounded-lg p-1.5 text-stone-500 hover:bg-stone-100 hover:text-stone-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {profileFeedback && profileFeedback.text && (
              <div
                role={profileFeedback.kind === 'error' ? 'alert' : 'status'}
                className={`mb-3 rounded-xl border px-3 py-2 text-xs ${profileFeedback.kind === 'error'
                  ? 'border-red-200 bg-red-50 text-red-700'
                  : 'border-amber-200 bg-amber-50 text-amber-800'
                  }`}
              >
                {profileFeedback.text}
              </div>
            )}

            <form onSubmit={handleUpdateProfile} className="space-y-4">
              {/* Body Metrics */}
              <div className="grid grid-cols-3 gap-3">
                <label htmlFor="profile_height_cm" className="text-xs font-medium text-stone-600">
                  Height (cm)
                  <input
                    id="profile_height_cm"
                    name="height_cm"
                    type="number"
                    min={100}
                    max={240}
                    step="any"
                    value={draftProfile.height_cm}
                    onChange={(e) =>
                      setDraftProfile({
                        ...draftProfile,
                        height_cm: e.target.value === '' ? '' : Number(e.target.value),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-stone-300 px-2.5 py-1.5 text-sm"
                  />
                  {draftValidation.fieldErrors.height_cm && (
                    <span className="mt-0.5 block text-[11px] text-red-600">
                      {draftValidation.fieldErrors.height_cm}
                    </span>
                  )}
                </label>
                <label htmlFor="profile_weight_kg" className="text-xs font-medium text-stone-600">
                  Weight (kg)
                  <input
                    id="profile_weight_kg"
                    name="weight_kg"
                    type="number"
                    min={30}
                    max={220}
                    step="any"
                    value={draftProfile.weight_kg}
                    onChange={(e) =>
                      setDraftProfile({
                        ...draftProfile,
                        weight_kg: e.target.value === '' ? '' : Number(e.target.value),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-stone-300 px-2.5 py-1.5 text-sm"
                  />
                  {draftValidation.fieldErrors.weight_kg && (
                    <span className="mt-0.5 block text-[11px] text-red-600">
                      {draftValidation.fieldErrors.weight_kg}
                    </span>
                  )}
                </label>
                <label htmlFor="profile_age" className="text-xs font-medium text-stone-600">
                  Age
                  <input
                    id="profile_age"
                    name="age"
                    type="number"
                    min={15}
                    max={90}
                    value={draftProfile.age}
                    onChange={(e) =>
                      setDraftProfile({
                        ...draftProfile,
                        age: e.target.value === '' ? '' : Number(e.target.value),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-stone-300 px-2.5 py-1.5 text-sm"
                  />
                  {draftValidation.fieldErrors.age && (
                    <span className="mt-0.5 block text-[11px] text-red-600">
                      {draftValidation.fieldErrors.age}
                    </span>
                  )}
                </label>
              </div>

              <div className="grid grid-cols-3 gap-3">
                <label htmlFor="profile_sex" className="text-xs font-medium text-stone-600">
                  Sex
                  <select
                    id="profile_sex"
                    name="sex"
                    value={draftProfile.sex}
                    onChange={(e) => setDraftProfile({ ...draftProfile, sex: e.target.value })}
                    className="mt-1 w-full rounded-lg border border-stone-300 px-2 py-1.5 text-sm"
                  >
                    <option value="male">Male</option>
                    <option value="female">Female</option>
                    <option value="other">Other</option>
                  </select>
                </label>
                <label htmlFor="profile_activity_level" className="text-xs font-medium text-stone-600">
                  Activity
                  <select
                    id="profile_activity_level"
                    name="activity_level"
                    value={draftProfile.activity_level}
                    onChange={(e) =>
                      setDraftProfile({ ...draftProfile, activity_level: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-stone-300 px-2 py-1.5 text-sm"
                  >
                    <option value="sedentary">Sedentary</option>
                    <option value="light">Light</option>
                    <option value="moderate">Moderate</option>
                    <option value="active">Active</option>
                    <option value="very_active">Very Active</option>
                  </select>
                </label>
                <label htmlFor="profile_goal" className="text-xs font-medium text-stone-600">
                  Goal
                  <select
                    id="profile_goal"
                    name="goal"
                    value={draftProfile.goal}
                    onChange={(e) => setDraftProfile({ ...draftProfile, goal: e.target.value })}
                    className="mt-1 w-full rounded-lg border border-stone-300 px-2 py-1.5 text-sm"
                  >
                    <option value="fat_loss">Fat Loss</option>
                    <option value="maintenance">Maintenance</option>
                    <option value="muscle_gain">Muscle Gain</option>
                  </select>
                </label>
              </div>

              {/* Diet */}
              <div>
                <p className="mb-1.5 text-xs font-medium text-stone-600">
                  Dietary Preference
                </p>
                <div className="grid grid-cols-2 gap-2">
                  {DIET_OPTIONS.map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      aria-pressed={draftProfile.dietary_preference === opt.id}
                      onClick={() =>
                        setDraftProfile({ ...draftProfile, dietary_preference: opt.id })
                      }
                      className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${draftProfile.dietary_preference === opt.id
                        ? 'border-orange-500 bg-orange-50 text-orange-700'
                        : 'border-stone-200 bg-white text-stone-700 hover:bg-stone-50'
                        }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Allergies */}
              <div>
                <p className="mb-1.5 text-xs font-medium text-stone-600">
                  Allergies & Exclusions
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {Array.from(new Set([...ALLERGY_CHIPS, ...draftProfile.allergies])).map((allergy) => {
                    const active = draftProfile.allergies.includes(allergy)
                    return (
                      <button
                        key={allergy}
                        type="button"
                        aria-pressed={active}
                        onClick={() => toggleDraftListValue('allergies', allergy)}
                        className={`rounded-full border px-3 py-1 text-xs capitalize transition ${active
                          ? 'border-red-500 bg-red-50 font-medium text-red-700'
                          : 'border-stone-200 bg-stone-50 text-stone-600'
                          }`}
                      >
                        {allergy}
                      </button>
                    )
                  })}
                </div>
                <div className="mt-2 flex gap-2">
                  <input
                    id="custom_allergy"
                    name="custom_allergy"
                    type="text"
                    placeholder="Add custom allergy..."
                    value={customAllergy}
                    onChange={(e) => setCustomAllergy(e.target.value)}
                    className="flex-1 rounded-lg border border-stone-300 px-2.5 py-1 text-xs"
                  />
                  <button
                    type="button"
                    onClick={addDraftCustomAllergy}
                    className="rounded-lg border border-stone-300 px-2.5 py-1 text-xs font-medium hover:bg-stone-100"
                  >
                    Add
                  </button>
                </div>
              </div>

              {/* Appliances */}
              <div>
                <p className="mb-1.5 text-xs font-medium text-stone-600">
                  Available Appliances & Utensils
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {APPLIANCE_OPTIONS.map((appOpt) => {
                    const active = draftProfile.appliances.includes(appOpt.id)
                    return (
                      <button
                        key={appOpt.id}
                        type="button"
                        aria-pressed={active}
                        onClick={() => toggleDraftListValue('appliances', appOpt.id)}
                        className={`rounded-lg border px-2.5 py-1 text-xs transition ${active
                          ? 'border-emerald-600 bg-emerald-50 font-medium text-emerald-700'
                          : 'border-stone-200 bg-white text-stone-600'
                          }`}
                      >
                        {appOpt.label}
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Max Cook Time */}
              <div>
                <label htmlFor="profile_max_cook_time_min" className="block text-xs font-medium text-stone-600">
                  Max Cook Time ({draftProfile.max_cook_time_min === '' ? 0 : draftProfile.max_cook_time_min} min/day)
                  <input
                    id="profile_max_cook_time_min"
                    name="max_cook_time_min"
                    type="range"
                    min={0}
                    max={60}
                    step={5}
                    value={draftProfile.max_cook_time_min === '' ? 0 : draftProfile.max_cook_time_min}
                    onChange={(e) =>
                      setDraftProfile({
                        ...draftProfile,
                        max_cook_time_min: Number(e.target.value),
                      })
                    }
                    className="mt-2 w-full accent-orange-500"
                  />
                </label>
                {draftValidation.fieldErrors.max_cook_time_min && (
                  <span className="mt-0.5 block text-[11px] text-red-600">
                    {draftValidation.fieldErrors.max_cook_time_min}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-stone-100 pt-3">
                <button
                  type="button"
                  onClick={handleResetDemoProfile}
                  className="rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-100"
                >
                  Reset Demo Profile
                </button>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setShowProfileModal(false)}
                    className="rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-100"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={!draftValidation.valid || savingProfile}
                    className="rounded-lg bg-orange-500 px-4 py-1.5 text-xs font-semibold text-white hover:bg-orange-600 disabled:opacity-50"
                  >
                    {savingProfile ? 'Updating...' : 'Update Profile'}
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
