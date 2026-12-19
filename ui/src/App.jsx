import React, { useEffect, useState } from 'react'
import {
  Activity,
  AlertCircle,
  Calendar,
  CheckCircle2,
  ChefHat,
  Flame,
  IndianRupee,
  LogIn,
  LogOut,
  MapPin,
  Package,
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

const API_BASE = (import.meta.env.VITE_API_URL || '/api').replace(/\/+$/, '')
const AUTH_BASE = (
  import.meta.env.VITE_AUTH_BASE_URL ||
  import.meta.env.VITE_API_URL ||
  'http://localhost:8000'
).replace(/\/+$/, '')

function apiFetch(path, options = {}) {
  return fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    ...options,
  })
}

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

const ESSENTIALS_SCOPES = [
  {
    id: 'cooking_basics',
    label: 'Cooking Basics',
    desc: '1-mo Salt, Cooking Oil / Butter / Ghee',
  },
  {
    id: 'pantry_staples',
    label: 'Pantry & Cooking Staples',
    desc: 'Basics + dry pantry staples & spread',
  },
]

const INITIAL_LOCATION = {
  city: 'Bengaluru',
  address_id: null,
  latitude: null,
  longitude: null,
}

const INITIAL_WEEKLY_STATE = {
  weeklyBudget: 1800,
  mode: 'hybrid',
  singleRestaurant: false,
  targets: null,
  plan: null,
  loading: false,
  error: '',
  needsAuth: false,
  rerollingId: null,
  excludedItems: [],
  recipeResult: null,
  showRecipes: false,
}

const INITIAL_MONTHLY_STATE = {
  monthlyBudget: 300,
  scope: 'cooking_basics',
  plan: null,
  loading: false,
  error: '',
  needsAuth: false,
  rerollingId: null,
  excludedItems: [],
}

const INITIAL_SYNC_STATE = {
  syncing: false,
  includeMonthlyWithWeekly: false,
  includeWeeklyWithMonthly: false,
  result: null,
  error: '',
  needsAuth: false,
}

export default function App() {
  const initialDraft = typeof window !== 'undefined' ? loadGuestDraft() : null
  const [activeView, setActiveView] = useState('weekly')
  const [userProfile, setUserProfile] = useState(() =>
    initialDraft ? extractProfileFields(initialDraft.profile) : { ...INITIAL_PROFILE }
  )
  const [location, setLocation] = useState(INITIAL_LOCATION)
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
  const [locationError, setLocationError] = useState('')
  const [weeklyPlan, setWeeklyPlan] = useState(INITIAL_WEEKLY_STATE)
  const [monthlyEssentials, setMonthlyEssentials] = useState(INITIAL_MONTHLY_STATE)
  const [cartSync, setCartSync] = useState(INITIAL_SYNC_STATE)
  const hydratedAccountRef = React.useRef(null)
  const hydratingAccountRef = React.useRef(null)

  const isProfileSignedIn = Boolean(oauthStatus?.profile_authenticated || oauthStatus?.authenticated)
  const draftValidation = validateProfileDraft(draftProfile)
  const selectedAddressObj = addresses.find((a) => a.id === location.address_id) || null

  const computeBmi = (h, w) => {
    const hn = Number(h)
    const wn = Number(w)
    if (!Number.isFinite(hn) || !Number.isFinite(wn) || hn < 100 || wn < 30) return null
    const hm = hn / 100
    return Number((wn / (hm * hm)).toFixed(1))
  }
  const activeBmi = computeBmi(userProfile.height_cm, userProfile.weight_kg)
  const draftBmi = computeBmi(draftProfile.height_cm, draftProfile.weight_kg)
  const activeUnderweightFatLoss =
    weeklyPlan.plan?.targets?.underweight_fat_loss_warning ||
    weeklyPlan.targets?.underweight_fat_loss_warning ||
    (activeBmi !== null && activeBmi < 18.5 && userProfile.goal === 'fat_loss'
      ? `Your BMI is ${activeBmi.toFixed(1)} (underweight < 18.5). Selecting Fat Loss is not recommended — consider Maintenance or Muscle Gain.`
      : null)
  const draftUnderweightFatLoss =
    draftBmi !== null && draftBmi < 18.5 && draftProfile.goal === 'fat_loss'
      ? `BMI is ${draftBmi.toFixed(1)} (underweight < 18.5). Fat Loss is not recommended — consider switching to Maintenance or Muscle Gain.`
      : null

  const openProfileModal = () => {
    setDraftProfile(extractProfileFields(userProfile))
    setCustomAllergy('')
    setProfileFeedback(
      profileMeta.syncError ? { kind: 'error', text: profileMeta.syncError } : null
    )
    setShowProfileModal(true)
  }

  const hydrateAccountProfile = async (accountKey, resetSessionState = true) => {
    if (hydratingAccountRef.current === accountKey) return
    hydratingAccountRef.current = accountKey
    if (resetSessionState) {
      setWeeklyPlan((prev) => ({
        ...INITIAL_WEEKLY_STATE,
        weeklyBudget: prev.weeklyBudget,
        mode: prev.mode,
        singleRestaurant: prev.singleRestaurant,
      }))
      setMonthlyEssentials((prev) => ({
        ...INITIAL_MONTHLY_STATE,
        monthlyBudget: prev.monthlyBudget,
        scope: prev.scope,
      }))
      setCartSync(INITIAL_SYNC_STATE)
      setAddresses([])
      setLocation((prev) => ({ ...prev, address_id: null }))
    }

    const draft = loadGuestDraft()
    // Clear guest draft immediately so subsequent evaluators never inherit stale local state
    clearGuestDraft()
    setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })

    try {
      let resolved = null
      let syncErr = ''
      if (draft && draft.dirty) {
        const mergeRes = await apiFetch('/profile/merge', {
          method: 'POST',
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
        const res = await apiFetch('/profile', { cache: 'no-store' })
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
        setUserProfile(hydrated)
        setDraftProfile(hydrated)
        setProfileMeta({
          source: resolved.source,
          updated_at: resolved.updated_at,
          syncError: '',
        })
      } else {
        setUserProfile({ ...INITIAL_PROFILE })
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
    } finally {
      if (hydratingAccountRef.current === accountKey) {
        hydratingAccountRef.current = null
      }
    }
  }

  const refreshOAuthStatus = async () => {
    try {
      const res = await apiFetch('/oauth/status', { cache: 'no-store' })
      if (res.ok) {
        const data = await res.json()
        setOauthStatus(data)
        if (data.authenticated) {
          setWeeklyPlan((p) => ({ ...p, needsAuth: false }))
          setMonthlyEssentials((p) => ({ ...p, needsAuth: false }))
        }
        const activeKey = data.account_key || null
        if (activeKey && hydratedAccountRef.current !== activeKey) {
          await hydrateAccountProfile(activeKey, hydratedAccountRef.current !== null)
        } else if (!activeKey) {
          hydratedAccountRef.current = null
        }
        return true
      }
      return false
    } catch {
      return false
    }
  }

  useEffect(() => {
    let cancelled = false
    let retryTimer = null

    const initSession = async (attempt = 0) => {
      const ok = await refreshOAuthStatus()
      if (!ok && !cancelled && attempt < 2) {
        retryTimer = setTimeout(() => {
          initSession(attempt + 1)
        }, 1200)
      }
    }

    initSession(0)
    const params = new URLSearchParams(window.location.search)
    if (params.get('auth') === 'error') {
      const msg = params.get('reason') || 'Swiggy sign-in failed.'
      setWeeklyPlan((p) => ({ ...p, error: msg }))
    }
    if (params.has('auth') || params.has('reason')) {
      window.history.replaceState({}, '', window.location.pathname)
    }

    return () => {
      cancelled = true
      if (retryTimer) clearTimeout(retryTimer)
    }
  }, [])

  const handleLoadAddresses = async (page = 1, append = false) => {
    setLoadingAddresses(true)
    setLocationError('')
    try {
      const qs = new URLSearchParams({ page: String(page), page_size: '10' })
      if (location.latitude != null && location.longitude != null) {
        qs.set('latitude', String(location.latitude))
        qs.set('longitude', String(location.longitude))
      }
      const res = await apiFetch(`/locations/addresses?${qs.toString()}`)
      const data = await parseJsonSafe(res)
      if (res.status === 401 || data.needs_auth) {
        setWeeklyPlan((p) => ({ ...p, needsAuth: true }))
        setMonthlyEssentials((p) => ({ ...p, needsAuth: true }))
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
      if (!append && data.default_address_id && !location.address_id) {
        setLocation((prev) => ({ ...prev, address_id: data.default_address_id }))
      }
    } catch (err) {
      setLocationError(err.message || 'Failed to fetch addresses.')
    } finally {
      setLoadingAddresses(false)
    }
  }

  const handleUseGps = () => {
    if (!navigator.geolocation) {
      setLocationError('Browser geolocation is unavailable.')
      return
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocation((prev) => ({
          ...prev,
          address_id: null,
          latitude: Number(pos.coords.latitude.toFixed(5)),
          longitude: Number(pos.coords.longitude.toFixed(5)),
        }))
        setLocationError('')
      },
      (err) => setLocationError(`Could not read location: ${err.message}`),
      { timeout: 10000 }
    )
  }

  const handlePhoneLogin = async (e) => {
    e.preventDefault()
    const trimmed = phoneInput.trim()
    if (!trimmed) return
    setLoggingInPhone(true)
    setLocationError('')
    try {
      const res = await apiFetch('/auth/phone', {
        method: 'POST',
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
      setLocationError(err.message || 'Phone sign-in failed.')
    } finally {
      setLoggingInPhone(false)
    }
  }

  const handleLogout = async () => {
    await apiFetch('/oauth/logout', { method: 'POST' })
    clearGuestDraft()
    hydratedAccountRef.current = null
    setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })
    setProfileMeta({ source: 'guest', updated_at: null, syncError: '' })
    setUserProfile({ ...INITIAL_PROFILE })
    setDraftProfile({ ...INITIAL_PROFILE })
    setProfileFeedback(null)
    setShowProfileModal(false)
    setAddresses([])
    setLocation(INITIAL_LOCATION)
    setLocationError('')
    setWeeklyPlan(INITIAL_WEEKLY_STATE)
    setMonthlyEssentials(INITIAL_MONTHLY_STATE)
    setCartSync(INITIAL_SYNC_STATE)
    await refreshOAuthStatus()
  }

  const handleResetDemoProfile = () => {
    clearGuestDraft()
    setGuestMeta({ guest_id: createGuestId(), updated_at: null, dirty: false })
    setDraftProfile({ ...INITIAL_PROFILE })
    setUserProfile({ ...INITIAL_PROFILE })
    setWeeklyPlan((prev) => ({
      ...INITIAL_WEEKLY_STATE,
      weeklyBudget: prev.weeklyBudget,
      mode: prev.mode,
      singleRestaurant: prev.singleRestaurant,
    }))
    setMonthlyEssentials((prev) => ({
      ...INITIAL_MONTHLY_STATE,
      monthlyBudget: prev.monthlyBudget,
      scope: prev.scope,
    }))
    setCartSync(INITIAL_SYNC_STATE)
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
        if (result.needsAuth) {
          setWeeklyPlan((p) => ({ ...p, needsAuth: true }))
          setMonthlyEssentials((p) => ({ ...p, needsAuth: true }))
        }
        const errMsg = formatApiError(result.errors?.[0], 'Failed to update profile.')
        setProfileFeedback({ kind: 'error', text: errMsg })
        setProfileMeta((prev) => ({
          ...prev,
          source: 'error',
          syncError: errMsg,
        }))
        return
      }
      setUserProfile(result.profile)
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
      setWeeklyPlan((p) => ({ ...p, excludedItems: [] }))
      setMonthlyEssentials((p) => ({ ...p, excludedItems: [] }))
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

  const fetchRecipeAllocation = async (planData, profileData) => {
    if (!planData || !planData.items?.length) {
      setWeeklyPlan((p) => ({ ...p, showRecipes: false, recipeResult: null }))
      return
    }
    try {
      const res = await apiFetch('/recipes/allocate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          cart_items: planData.items,
          appliances: profileData.appliances,
          max_cook_time_min: profileData.max_cook_time_min,
          dietary_preference: profileData.dietary_preference,
          allergies: profileData.allergies,
          top_k: 4,
        }),
      })
      const data = await parseJsonSafe(res)
      if (res.ok) {
        setWeeklyPlan((p) => ({ ...p, recipeResult: data, showRecipes: true }))
      } else {
        setWeeklyPlan((p) => ({
          ...p,
          showRecipes: true,
          recipeResult: {
            recipes: [],
            weekly_burn_down_coverage_pct: 0,
            notes: [formatApiError(data.detail, 'Could not load recipes for this cart.')],
          },
        }))
      }
    } catch {
      // Keep weekly plan visible even if recipe preview fails
    }
  }

  // --- Independent Flow 1: Weekly ±10% Macro Plan ---
  const runWeeklyPlanner = async ({
    budget = weeklyPlan.weeklyBudget,
    mode = weeklyPlan.mode,
    singleRestaurant = weeklyPlan.singleRestaurant,
    excluded = weeklyPlan.excludedItems,
    forceRefresh = false,
  } = {}) => {
    const h = Number(userProfile.height_cm)
    const w = Number(userProfile.weight_kg)
    const a = Number(userProfile.age)
    const b = Number(budget)

    if (!Number.isFinite(b) || b < 200 || b > 50000) {
      setWeeklyPlan((p) => ({
        ...p,
        error: 'Weekly budget must be between ₹200 and ₹50,000.',
      }))
      return
    }

    setWeeklyPlan((p) => ({
      ...p,
      loading: true,
      error: '',
      needsAuth: false,
      recipeResult: null,
    }))
    setCartSync((s) => ({ ...s, result: null, error: '' }))

    const payload = {
      ...extractProfileFields(userProfile),
      height_cm: h,
      weight_kg: w,
      age: Math.round(a),
      weekly_budget_inr: b,
      monthly_essentials_budget_inr: 0,
      include_monthly_essentials: false,
      channel_mode: mode,
      single_restaurant_food: Boolean(singleRestaurant),
      city: location.city,
      address_id: location.address_id,
      latitude: location.latitude,
      longitude: location.longitude,
      force_refresh: Boolean(forceRefresh),
      excluded_item_ids: excluded.map((x) => x.item_id),
    }

    try {
      const [targetsRes, planRes] = await Promise.all([
        apiFetch('/intake/targets', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }),
        apiFetch('/plan', {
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
        const msg = formatApiError(
          planJson.detail,
          'Swiggy sign-in required for live MCP mode. Click "Sign in with Swiggy" in the header.'
        )
        setWeeklyPlan((p) => ({ ...p, loading: false, needsAuth: true, error: msg }))
        return
      }
      if (!targetsRes.ok || !planRes.ok) {
        throw new Error(
          formatApiError(
            planJson.detail ?? targetsJson.detail,
            'Failed to compute weekly nutrition plan from backend API.'
          )
        )
      }
      setWeeklyPlan((p) => ({
        ...p,
        loading: false,
        needsAuth: false,
        error: '',
        targets: targetsJson,
        plan: planJson,
      }))
      await fetchRecipeAllocation(planJson, userProfile)
    } catch (err) {
      setWeeklyPlan((p) => ({
        ...p,
        loading: false,
        error: err.message || 'Unable to reach weekly planner API.',
      }))
    }
  }

  const handleWeeklySubmit = (e) => {
    e.preventDefault()
    runWeeklyPlanner()
  }

  const handleWeeklyModeSwitch = (mode) => {
    setWeeklyPlan((p) => ({ ...p, mode }))
    if (weeklyPlan.plan) {
      runWeeklyPlanner({ mode })
    }
  }

  const handleWeeklyRerollItem = async (row) => {
    if (!weeklyPlan.plan || weeklyPlan.rerollingId) return
    const targetId = row.item.item_id
    const nextExcluded = weeklyPlan.excludedItems.some((x) => x.item_id === targetId)
      ? weeklyPlan.excludedItems
      : [...weeklyPlan.excludedItems, { item_id: targetId, name: row.item.name }]

    setWeeklyPlan((p) => ({ ...p, rerollingId: targetId, error: '', recipeResult: null }))
    setCartSync((s) => ({ ...s, result: null, error: '' }))
    try {
      const res = await apiFetch('/plan/reroll', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          plan: weeklyPlan.plan,
          target_item_id: targetId,
          excluded_item_ids: nextExcluded.map((x) => x.item_id),
        }),
      })
      const data = await parseJsonSafe(res)
      if (res.status === 401 || data.needs_auth) {
        const msg = formatApiError(data.detail, 'Swiggy sign-in required to reroll items.')
        setWeeklyPlan((p) => ({ ...p, rerollingId: null, needsAuth: true, error: msg }))
        return
      }
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Failed to reroll weekly item.'))
      }
      setWeeklyPlan((p) => ({
        ...p,
        rerollingId: null,
        excludedItems: nextExcluded,
        plan: data,
      }))
      await fetchRecipeAllocation(data, userProfile)
    } catch (err) {
      setWeeklyPlan((p) => ({
        ...p,
        rerollingId: null,
        error: err.message || 'Weekly reroll error.',
      }))
    }
  }

  const handleRestoreWeeklyExcluded = (itemId) => {
    const next = weeklyPlan.excludedItems.filter((x) => x.item_id !== itemId)
    setWeeklyPlan((p) => ({ ...p, excludedItems: next }))
    if (weeklyPlan.plan) {
      runWeeklyPlanner({ excluded: next })
    }
  }

  const handleAllocateRecipes = async () => {
    if (!weeklyPlan.plan) return
    setWeeklyPlan((p) => ({ ...p, showRecipes: true, error: '' }))
    try {
      const res = await apiFetch('/recipes/allocate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          cart_items: weeklyPlan.plan.items,
          appliances: userProfile.appliances,
          max_cook_time_min: userProfile.max_cook_time_min,
          dietary_preference: userProfile.dietary_preference,
          allergies: userProfile.allergies,
          top_k: 4,
        }),
      })
      const data = await parseJsonSafe(res)
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Recipe allocation request failed.'))
      }
      setWeeklyPlan((p) => ({ ...p, recipeResult: data }))
    } catch (err) {
      setWeeklyPlan((p) => ({
        ...p,
        error: err.message || 'Failed to load recipe allocation.',
      }))
    }
  }

  // --- Independent Flow 2: Monthly Essentials Plan ---
  const runMonthlyPlanner = async ({
    budget = monthlyEssentials.monthlyBudget,
    scope = monthlyEssentials.scope,
    excluded = monthlyEssentials.excludedItems,
    forceRefresh = false,
  } = {}) => {
    const b = Number(budget)
    if (!Number.isFinite(b) || b <= 0 || b > 5000) {
      setMonthlyEssentials((p) => ({
        ...p,
        error: 'Monthly essentials budget must be between ₹1 and ₹5,000.',
      }))
      return
    }

    setMonthlyEssentials((p) => ({
      ...p,
      loading: true,
      error: '',
      needsAuth: false,
    }))
    setCartSync((s) => ({ ...s, result: null, error: '' }))

    const profile = extractProfileFields(userProfile)
    const payload = {
      dietary_preference: profile.dietary_preference,
      allergies: profile.allergies,
      appliances: profile.appliances,
      max_cook_time_min: profile.max_cook_time_min,
      monthly_budget_inr: b,
      scope,
      city: location.city,
      address_id: location.address_id,
      latitude: location.latitude,
      longitude: location.longitude,
      force_refresh: Boolean(forceRefresh),
      excluded_item_ids: excluded.map((x) => x.item_id),
    }

    try {
      const res = await apiFetch('/essentials/plan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const data = await parseJsonSafe(res)
      if (res.status === 401 || data.needs_auth) {
        const msg = formatApiError(
          data.detail,
          'Swiggy sign-in required for live Instamart essentials.'
        )
        setMonthlyEssentials((p) => ({ ...p, loading: false, needsAuth: true, error: msg }))
        return
      }
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Failed to build monthly essentials plan.'))
      }
      setMonthlyEssentials((p) => ({
        ...p,
        loading: false,
        needsAuth: false,
        error: '',
        plan: data,
      }))
    } catch (err) {
      setMonthlyEssentials((p) => ({
        ...p,
        loading: false,
        error: err.message || 'Unable to reach monthly essentials API.',
      }))
    }
  }

  const handleMonthlySubmit = (e) => {
    e.preventDefault()
    runMonthlyPlanner()
  }

  const handleMonthlyScopeSwitch = (scope) => {
    setMonthlyEssentials((p) => ({ ...p, scope }))
    if (monthlyEssentials.plan) {
      runMonthlyPlanner({ scope })
    }
  }

  const handleMonthlyRerollItem = async (row) => {
    if (!monthlyEssentials.plan || monthlyEssentials.rerollingId) return
    const targetId = row.item.item_id
    const nextExcluded = monthlyEssentials.excludedItems.some((x) => x.item_id === targetId)
      ? monthlyEssentials.excludedItems
      : [...monthlyEssentials.excludedItems, { item_id: targetId, name: row.item.name }]

    setMonthlyEssentials((p) => ({ ...p, rerollingId: targetId, error: '' }))
    setCartSync((s) => ({ ...s, result: null, error: '' }))
    try {
      const res = await apiFetch('/essentials/reroll', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          plan: monthlyEssentials.plan,
          target_item_id: targetId,
          excluded_item_ids: nextExcluded.map((x) => x.item_id),
        }),
      })
      const data = await parseJsonSafe(res)
      if (res.status === 401 || data.needs_auth) {
        const msg = formatApiError(data.detail, 'Swiggy sign-in required to swap essential.')
        setMonthlyEssentials((p) => ({ ...p, rerollingId: null, needsAuth: true, error: msg }))
        return
      }
      if (!res.ok) {
        throw new Error(formatApiError(data.detail, 'Failed to swap monthly essential.'))
      }
      setMonthlyEssentials((p) => ({
        ...p,
        rerollingId: null,
        excludedItems: nextExcluded,
        plan: data,
      }))
    } catch (err) {
      setMonthlyEssentials((p) => ({
        ...p,
        rerollingId: null,
        error: err.message || 'Monthly reroll error.',
      }))
    }
  }

  const handleRestoreMonthlyExcluded = (itemId) => {
    const next = monthlyEssentials.excludedItems.filter((x) => x.item_id !== itemId)
    setMonthlyEssentials((p) => ({ ...p, excludedItems: next }))
    if (monthlyEssentials.plan) {
      runMonthlyPlanner({ excluded: next })
    }
  }

  const toSyncItems = (rows = [], sourcePlan) =>
    rows.map((p) => ({
      item_id: p.item.item_id,
      name: p.item.name,
      channel: p.item.channel,
      quantity: p.quantity,
      unit_price_inr: p.item.price_inr,
      protein_g: p.item.nutrition?.protein_g ?? null,
      source_plan: sourcePlan,
      spin_id: p.item.spin_id ?? null,
      restaurant_id: p.item.restaurant_id ?? null,
      restaurant_name: p.item.brand_or_restaurant || null,
      food_variants: p.item.food_variants ?? [],
      food_variants_v2: p.item.food_variants_v2 ?? [],
    }))

  const handleSyncCart = async ({ includeWeekly, includeMonthly }) => {
    const wItems = includeWeekly && weeklyPlan.plan?.items?.length ? toSyncItems(weeklyPlan.plan.items, 'weekly') : []
    const mItems = includeMonthly && monthlyEssentials.plan?.items?.length ? toSyncItems(monthlyEssentials.plan.items, 'monthly') : []
    if (!wItems.length && !mItems.length) return

    setCartSync((s) => ({ ...s, syncing: true, error: '', needsAuth: false }))
    try {
      const res = await apiFetch('/cart/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          plan_id: weeklyPlan.plan?.plan_id || monthlyEssentials.plan?.plan_id || null,
          include_weekly: Boolean(wItems.length),
          include_monthly: Boolean(mItems.length),
          weekly_items: wItems,
          monthly_items: mItems,
          verify_checkout: true,
          weekly_budget_inr: wItems.length ? (weeklyPlan.plan?.targets?.weekly_budget_inr ?? null) : null,
          monthly_essentials_budget_inr: mItems.length ? (monthlyEssentials.plan?.monthly_budget_inr ?? 0) : 0,
          address_id: location.address_id,
          latitude: location.latitude,
          longitude: location.longitude,
        }),
      })
      const syncData = await parseJsonSafe(res)
      if (res.status === 401 || syncData.needs_auth) {
        setCartSync((s) => ({
          ...s,
          syncing: false,
          needsAuth: true,
          error: formatApiError(syncData.detail, 'Swiggy sign-in required to verify cart.'),
        }))
        return
      }
      if (!res.ok) throw new Error(formatApiError(syncData.detail, 'Cart sync failed.'))
      setCartSync((s) => ({
        ...s,
        syncing: false,
        needsAuth: false,
        error: '',
        result: syncData,
      }))
    } catch (err) {
      setCartSync((s) => ({
        ...s,
        syncing: false,
        error: err.message || 'Unable to sync Swiggy cart.',
      }))
    }
  }

  const currentMcpMode =
    weeklyPlan.plan?.mcp_mode || monthlyEssentials.plan?.mcp_mode || oauthStatus?.mcp_mode || 'mock'

  const renderProfileSummaryCard = () => (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 p-3">
      <div className="space-y-0.5 text-xs text-stone-600">
        <div className="flex items-center gap-2 font-semibold text-stone-800">
          <span>
            {DIET_OPTIONS.find((d) => d.id === userProfile.dietary_preference)?.label} ·{' '}
            {userProfile.goal.replace('_', ' ')}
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
          {userProfile.height_cm} cm, {userProfile.weight_kg} kg, {userProfile.age}y ·{' '}
          {userProfile.appliances.length} utensil(s) · {userProfile.max_cook_time_min}m max
          {userProfile.allergies.length > 0 ? ` · No ${userProfile.allergies.join(', ')}` : ''}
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
  )

  const renderLocationPicker = (showSingleRestaurantOption = false) => {
    const locationStatusText = selectedAddressObj
      ? `Selected: ${selectedAddressObj.label || 'Saved Address'}${selectedAddressObj.address_line ? ` (${selectedAddressObj.address_line})` : ''}`
      : location.address_id
        ? 'Using saved delivery address'
        : location.latitude != null
          ? `GPS: ${location.latitude}, ${location.longitude}`
          : oauthStatus?.mcp_mode === 'live'
            ? `Using city default (${location.city})`
            : 'Using default / mock location'

    return (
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
              value={location.address_id || ''}
              onChange={(e) =>
                setLocation((prev) => ({
                  ...prev,
                  address_id: e.target.value || null,
                }))
              }
              className="w-full rounded-lg border border-stone-300 bg-white px-2 py-1.5 text-xs"
            >
              <option value="">Auto-select default address</option>
              {addresses.map((addr, idx) => (
                <option key={addr.id} value={addr.id}>
                  {addr.label || `Saved Address ${idx + 1}`}
                  {addr.address_line ? ` — ${addr.address_line}` : ''}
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
        {locationError && (
          <div className="mt-1.5 text-[11px] font-medium text-red-600">{locationError}</div>
        )}
        <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-stone-500">
          <span title={location.address_id ? `Address ID: ${location.address_id}` : undefined}>
            {locationStatusText}
          </span>
          {showSingleRestaurantOption && (
            <label htmlFor="single_restaurant_food" className="inline-flex items-center gap-1.5 text-stone-600">
              <input
                id="single_restaurant_food"
                name="single_restaurant_food"
                type="checkbox"
                checked={weeklyPlan.singleRestaurant}
                onChange={(e) =>
                  setWeeklyPlan((prev) => ({
                    ...prev,
                    singleRestaurant: e.target.checked,
                  }))
                }
                className="rounded border-stone-300 accent-orange-500"
              />
              Single-restaurant Food cart (recommended for Swiggy Food checkout)
            </label>
          )}
        </div>
      </div>
    )
  }

  const renderSyncBanner = () => {
    if (cartSync.error) {
      return (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-3 py-2.5 text-xs text-red-700">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{cartSync.error}</span>
          </div>
          {cartSync.needsAuth && (
            <a
              href={`${AUTH_BASE}/oauth/login?redirect=true`}
              className="rounded-lg bg-orange-500 px-3 py-1 text-xs font-semibold text-white hover:bg-orange-600"
            >
              Sign in with Swiggy
            </a>
          )}
        </div>
      )
    }

    const syncResult = cartSync.result
    if (!syncResult) return null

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
        <div className="flex flex-wrap items-center justify-between gap-2 font-semibold">
          <span>
            Cart Synced ({syncResult.mcp_mode.toUpperCase()}) · Verified Total: ₹
            {Number(syncResult.grand_verified_total_inr || 0).toFixed(2)}
          </span>
          <div className="flex flex-wrap gap-1.5 text-[11px] font-medium">
            {syncResult.included_weekly && (
              <span className="rounded bg-white/80 px-2 py-0.5 text-stone-700 ring-1 ring-stone-200">
                Weekly: ₹{Number(syncResult.weekly_planned_total_inr || 0).toFixed(2)}
              </span>
            )}
            {syncResult.included_monthly && (
              <span className="rounded bg-white/80 px-2 py-0.5 text-emerald-800 ring-1 ring-emerald-200">
                Monthly Essentials: ₹{Number(syncResult.monthly_planned_total_inr || 0).toFixed(2)}
              </span>
            )}
          </div>
        </div>
        {(syncResult.weekly_trimmed_items?.length > 0 || syncResult.monthly_trimmed_items?.length > 0) && (
          <div className="mt-1 flex flex-wrap gap-3 text-[11px] font-medium text-amber-900">
            {syncResult.weekly_trimmed_items?.length > 0 && (
              <span>Weekly trimmed: {syncResult.weekly_trimmed_items.join(', ')}</span>
            )}
            {syncResult.monthly_trimmed_items?.length > 0 && (
              <span>Monthly trimmed: {syncResult.monthly_trimmed_items.join(', ')}</span>
            )}
          </div>
        )}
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
                {userProfile.height_cm}cm · {userProfile.weight_kg}kg ·{' '}
                {DIET_OPTIONS.find((d) => d.id === userProfile.dietary_preference)?.label.split(' ')[0] || userProfile.dietary_preference}
                {' · '}
                {userProfile.max_cook_time_min}m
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
              className={`rounded-full px-3 py-1 text-xs font-medium ${currentMcpMode === 'live'
                ? oauthStatus?.authenticated
                  ? 'bg-emerald-50 text-emerald-700'
                  : 'bg-amber-50 text-amber-700'
                : 'bg-stone-100 text-stone-700'
                }`}
            >
              MCP Mode:{' '}
              <strong className="uppercase">{currentMcpMode}</strong>
              {oauthStatus?.authenticated
                ? ' · Swiggy Signed In'
                : oauthStatus?.profile_authenticated
                  ? ` · ${oauthStatus.auth_method === 'phone' ? 'Phone Profile' : 'Signed In'}`
                  : ''}
            </span>
            <form onSubmit={handlePhoneLogin} className="flex items-center gap-1.5">
              <input
                id="phone_login_input"
                name="phone"
                type="tel"
                autoComplete="tel"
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

        {/* Top-Level Flow Switcher: Weekly Plan vs Monthly Essentials */}
        <div className="border-t border-stone-100 bg-stone-50/70">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-2.5">
            <nav aria-label="Planner workspace switcher" className="inline-flex rounded-xl border border-stone-200 bg-white p-1 shadow-xs">
              <button
                type="button"
                aria-pressed={activeView === 'weekly'}
                onClick={() => setActiveView('weekly')}
                className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${activeView === 'weekly'
                  ? 'bg-orange-500 text-white shadow-xs'
                  : 'text-stone-600 hover:bg-stone-100 hover:text-stone-900'
                  }`}
              >
                <Calendar className="h-3.5 w-3.5" />
                <span>Weekly Plan</span>
                {weeklyPlan.plan && (
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[10px] ${activeView === 'weekly'
                      ? 'bg-white/20 text-white'
                      : 'bg-orange-50 text-orange-700'
                      }`}
                  >
                    ₹{Number(weeklyPlan.plan.total_cost_inr || 0).toFixed(0)}
                  </span>
                )}
              </button>
              <button
                type="button"
                aria-pressed={activeView === 'monthly'}
                onClick={() => setActiveView('monthly')}
                className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${activeView === 'monthly'
                  ? 'bg-emerald-600 text-white shadow-xs'
                  : 'text-stone-600 hover:bg-stone-100 hover:text-stone-900'
                  }`}
              >
                <Package className="h-3.5 w-3.5" />
                <span>Monthly Essentials</span>
                {monthlyEssentials.plan && (
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[10px] ${activeView === 'monthly'
                      ? 'bg-white/20 text-white'
                      : 'bg-emerald-50 text-emerald-700'
                      }`}
                  >
                    ₹{Number(monthlyEssentials.plan.total_cost_inr || 0).toFixed(0)}
                  </span>
                )}
              </button>
            </nav>
            <span className="text-[11px] text-stone-500">
              {activeView === 'weekly'
                ? '7-day macro optimization strictly within ±10% of your weekly food budget.'
                : 'Independent 1-month cooking basics & pantry cart apart from your weekly macro targets.'}
            </span>
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-6xl gap-6 px-4 py-6 lg:grid-cols-12">
        {activeView === 'weekly' ? (
          <>
            {/* Weekly Plan Input Panel */}
            <section className="lg:col-span-5">
              <form
                onSubmit={handleWeeklySubmit}
                className="space-y-5 rounded-2xl border border-stone-200 bg-white p-5 shadow-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base font-semibold text-stone-900">
                    Weekly Plan & Budget
                  </h2>
                  <span className="rounded-md bg-orange-50 px-2 py-0.5 text-xs font-medium text-orange-700">
                    ±10% 7-Day Macro Plan
                  </span>
                </div>

                {renderProfileSummaryCard()}

                <div>
                  <label htmlFor="weekly_budget_inr" className="text-xs font-medium text-stone-600">
                    Weekly Food Budget (₹)
                    <input
                      id="weekly_budget_inr"
                      name="weekly_budget_inr"
                      type="number"
                      min={200}
                      max={50000}
                      step="any"
                      value={weeklyPlan.weeklyBudget}
                      onChange={(e) =>
                        setWeeklyPlan((prev) => ({
                          ...prev,
                          weeklyBudget: e.target.value === '' ? '' : Number(e.target.value),
                        }))
                      }
                      className="mt-1 w-full rounded-lg border border-stone-300 px-2.5 py-1.5 text-sm font-semibold"
                    />
                  </label>
                  <p className="mt-1 text-[11px] text-stone-400">
                    Monthly cooking basics live in the separate{' '}
                    <button
                      type="button"
                      onClick={() => setActiveView('monthly')}
                      className="font-medium text-emerald-700 hover:underline"
                    >
                      Monthly Essentials
                    </button>{' '}
                    tab so they don&apos;t distort your weekly budget band.
                  </p>
                </div>

                {renderLocationPicker(true)}

                <div>
                  <p className="mb-1.5 text-xs font-medium text-stone-600">
                    Channel Mode
                  </p>
                  <div className="grid grid-cols-3 gap-2">
                    {CHANNEL_MODES.map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        aria-pressed={weeklyPlan.mode === m.id}
                        onClick={() => setWeeklyPlan((prev) => ({ ...prev, mode: m.id }))}
                        className={`rounded-xl border p-2 text-left transition ${weeklyPlan.mode === m.id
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
                  disabled={weeklyPlan.loading}
                  className="w-full rounded-xl bg-orange-500 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-orange-600 disabled:opacity-60"
                >
                  {weeklyPlan.loading ? 'Optimizing 7-Day Cart...' : 'Generate Weekly Plan'}
                </button>
              </form>
            </section>

            {/* Weekly Plan Dashboard + Cart */}
            <section className="space-y-5 lg:col-span-7">
              {activeUnderweightFatLoss && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-900">
                  <div className="flex items-center gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0 text-amber-600" />
                    <span>{activeUnderweightFatLoss}</span>
                  </div>
                  <button
                    type="button"
                    onClick={openProfileModal}
                    className="rounded-lg border border-amber-400 bg-white px-2.5 py-1 text-[11px] font-semibold text-amber-800 hover:bg-amber-100"
                  >
                    Switch Goal in Profile
                  </button>
                </div>
              )}

              {weeklyPlan.error && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                  <div className="flex items-center gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0" />
                    <span>{weeklyPlan.error}</span>
                  </div>
                  {weeklyPlan.needsAuth && (
                    <a
                      href={`${AUTH_BASE}/oauth/login?redirect=true`}
                      className="rounded-lg bg-orange-500 px-3 py-1 text-xs font-semibold text-white hover:bg-orange-600"
                    >
                      Sign in with Swiggy
                    </a>
                  )}
                </div>
              )}

              {!weeklyPlan.plan ? (
                <div className="flex h-full min-h-[360px] flex-col items-center justify-center rounded-2xl border border-dashed border-stone-300 bg-white p-8 text-center">
                  <Activity className="mb-3 h-10 w-10 text-orange-400" />
                  <h3 className="text-base font-semibold text-stone-800">
                    Generate Your Weekly ±10% Nutrition Cart
                  </h3>
                  <p className="mt-1 max-w-md text-xs text-stone-500">
                    Uses your saved profile and delivery location to hit 7-day protein & calorie targets strictly within ±10% of your weekly budget.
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
                          aria-pressed={weeklyPlan.plan.intake.channel_mode === m.id}
                          onClick={() => handleWeeklyModeSwitch(m.id)}
                          className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${weeklyPlan.plan.intake.channel_mode === m.id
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
                        ₹{Number(weeklyPlan.plan.total_cost_inr || 0).toFixed(0)}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-medium ${weeklyPlan.plan.budget_status === 'in_band' || weeklyPlan.plan.within_budget_tolerance
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-amber-50 text-amber-700'
                            }`}
                        >
                          <CheckCircle2 className="h-3 w-3" />
                          {weeklyPlan.plan.budget_status === 'below_band'
                            ? weeklyPlan.plan.below_band_after_rebalance
                              ? 'Below Band (Rebalanced)'
                              : 'Below -10%'
                            : weeklyPlan.plan.budget_status === 'above_band'
                              ? 'Above +10%'
                              : 'In ±10% Band'}{' '}
                          ({weeklyPlan.plan.budget_delta_pct >= 0 ? '+' : ''}
                          {weeklyPlan.plan.budget_delta_pct}%)
                        </span>
                        <span className="text-stone-400">
                          [₹{Number(weeklyPlan.plan.budget_min_inr || 0).toFixed(0)}–₹
                          {Number(weeklyPlan.plan.budget_max_inr || 0).toFixed(0)}]
                        </span>
                      </div>
                    </div>

                    <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                      <div className="flex items-center justify-between text-xs text-stone-500">
                        <span>7-Day Protein</span>
                        <Sparkles className="h-4 w-4 text-emerald-600" />
                      </div>
                      <div className="mt-1 text-2xl font-bold">
                        {Number(weeklyPlan.plan.total_protein_g || 0).toFixed(0)}g
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-stone-500">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${weeklyPlan.plan.items.length === 0
                            ? 'bg-stone-100 text-stone-600'
                            : (weeklyPlan.plan.macro_status?.protein_met ?? weeklyPlan.plan.protein_attainment_pct >= 90)
                              ? 'bg-emerald-50 text-emerald-700'
                              : 'bg-amber-50 text-amber-700'
                            }`}
                        >
                          {weeklyPlan.plan.items.length === 0
                            ? 'No Items'
                            : (weeklyPlan.plan.macro_status?.protein_met ?? weeklyPlan.plan.protein_attainment_pct >= 90)
                              ? 'Protein Met'
                              : 'Partial Protein'}
                        </span>
                        <span>
                          Target {(weeklyPlan.plan.targets?.weekly_protein_g ?? weeklyPlan.targets?.weekly_protein_g ?? 0).toFixed(0)}g ({weeklyPlan.plan.protein_attainment_pct}%)
                        </span>
                      </div>
                    </div>

                    <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                      <div className="flex items-center justify-between text-xs text-stone-500">
                        <span>7-Day Calories</span>
                        <Flame className="h-4 w-4 text-orange-500" />
                      </div>
                      <div className="mt-1 text-2xl font-bold">
                        {Number(weeklyPlan.plan.total_calories_kcal || 0).toFixed(0)}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-stone-500">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${weeklyPlan.plan.items.length === 0
                            ? 'bg-stone-100 text-stone-600'
                            : (weeklyPlan.plan.macro_status?.calories_met ?? weeklyPlan.plan.calorie_attainment_pct >= 88)
                              ? 'bg-emerald-50 text-emerald-700'
                              : 'bg-sky-50 text-sky-700'
                            }`}
                        >
                          {weeklyPlan.plan.items.length === 0
                            ? 'No Items'
                            : (weeklyPlan.plan.macro_status?.calories_met ?? weeklyPlan.plan.calorie_attainment_pct >= 88)
                              ? 'Calories Met'
                              : 'Budget-Limited Kcal'}
                        </span>
                        <span>
                          Target {(weeklyPlan.plan.targets?.weekly_calories_kcal ?? weeklyPlan.targets?.weekly_calories_kcal ?? 0).toFixed(0)} kcal ({weeklyPlan.plan.calorie_attainment_pct}%)
                        </span>
                      </div>
                    </div>
                  </div>

                  {weeklyPlan.plan.macro_status?.calorie_gap_reason && (
                    <div className="rounded-xl border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs text-sky-900">
                      <strong>Calorie note:</strong> {weeklyPlan.plan.macro_status.calorie_gap_reason}
                    </div>
                  )}

                  {weeklyPlan.plan.reroll_message && (
                    <div className="rounded-xl border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs text-sky-900">
                      {weeklyPlan.plan.reroll_message}
                    </div>
                  )}

                  {weeklyPlan.excludedItems.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-stone-200 bg-white px-3.5 py-2 text-xs">
                      <span className="font-medium text-stone-500">Weekly Disliked / Excluded:</span>
                      {weeklyPlan.excludedItems.map((ex) => (
                        <button
                          key={ex.item_id}
                          type="button"
                          onClick={() => handleRestoreWeeklyExcluded(ex.item_id)}
                          className="rounded-full border border-stone-200 bg-stone-100 px-2.5 py-0.5 text-[11px] text-stone-700 hover:bg-stone-200"
                          title="Click to restore this weekly item and re-plan"
                        >
                          {ex.name} ×
                        </button>
                      ))}
                    </div>
                  )}

                  {weeklyPlan.plan.warnings?.length > 0 && (
                    <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
                      {weeklyPlan.plan.warnings.map((w, i) => (
                        <div key={i}>• {w}</div>
                      ))}
                    </div>
                  )}

                  {/* Weekly Meal Recipes */}
                  {weeklyPlan.showRecipes && weeklyPlan.recipeResult && (
                    <div className="rounded-2xl border border-purple-200 bg-white p-5 shadow-sm">
                      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <ChefHat className="h-4 w-4 text-purple-600" />
                          <h3 className="text-sm font-semibold text-stone-900">
                            Cookable Recipes ({weeklyPlan.recipeResult.recipes.length} matched to your utensils & {weeklyPlan.plan.intake.max_cook_time_min}m cap)
                          </h3>
                        </div>
                        <span className="rounded-full bg-purple-50 px-2.5 py-0.5 text-xs font-medium text-purple-700">
                          Burn-down Coverage: {weeklyPlan.recipeResult.weekly_burn_down_coverage_pct}%
                        </span>
                      </div>
                      {weeklyPlan.recipeResult.recipes.length === 0 ? (
                        <div className="rounded-xl border border-stone-200 bg-stone-50 p-3 text-xs text-stone-600">
                          {(weeklyPlan.recipeResult.notes && weeklyPlan.recipeResult.notes.length > 0)
                            ? weeklyPlan.recipeResult.notes.join(' ')
                            : 'No starter recipes matched your selected appliances and cook time.'}
                        </div>
                      ) : (
                        <div className="space-y-2.5">
                          {weeklyPlan.recipeResult.recipes.map((rec) => (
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
                                <span>{Number(rec.protein_per_rupee || 0).toFixed(2)}g/₹</span>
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

                  {/* Weekly Cart Items */}
                  <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
                    <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <ShoppingBag className="h-4 w-4 text-orange-500" />
                        <h3 className="text-sm font-semibold">
                          Optimized Weekly Cart ({weeklyPlan.plan.items.length} items)
                        </h3>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {monthlyEssentials.plan?.items?.length > 0 && (
                          <label
                            htmlFor="include_monthly_in_sync"
                            className="inline-flex items-center gap-1.5 rounded-lg border border-stone-200 bg-stone-50 px-2.5 py-1 text-[11px] text-stone-700"
                          >
                            <input
                              id="include_monthly_in_sync"
                              name="include_monthly_in_sync"
                              type="checkbox"
                              checked={cartSync.includeMonthlyWithWeekly}
                              onChange={(e) =>
                                setCartSync((s) => ({
                                  ...s,
                                  includeMonthlyWithWeekly: e.target.checked,
                                }))
                              }
                              className="rounded border-stone-300 accent-emerald-600"
                            />
                            Also sync Monthly Essentials (₹{Number(monthlyEssentials.plan.total_cost_inr || 0).toFixed(0)})
                          </label>
                        )}
                        <button
                          type="button"
                          onClick={() => runWeeklyPlanner({ forceRefresh: true })}
                          disabled={weeklyPlan.loading}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-60"
                          title="Bypass cached Swiggy MCP catalog and fetch fresh live data"
                        >
                          <RefreshCw className={`h-3.5 w-3.5 ${weeklyPlan.loading ? 'animate-spin' : ''}`} />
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
                          onClick={() =>
                            handleSyncCart({
                              includeWeekly: true,
                              includeMonthly: Boolean(
                                cartSync.includeMonthlyWithWeekly && monthlyEssentials.plan?.items?.length
                              ),
                            })
                          }
                          disabled={cartSync.syncing}
                          className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                        >
                          {cartSync.syncing
                            ? 'Syncing...'
                            : weeklyPlan.plan.mcp_mode === 'live'
                              ? 'Fill Swiggy Cart'
                              : 'Sync Weekly Cart'}
                        </button>
                      </div>
                    </div>

                    {weeklyPlan.plan.food_items?.length > 1 &&
                      new Set(
                        weeklyPlan.plan.food_items
                          .map((r) => r.item.restaurant_id || r.item.brand_or_restaurant)
                          .filter(Boolean)
                      ).size > 1 && (
                        <div className="mb-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                          Swiggy Food cart supports 1 restaurant at a time. Enable{' '}
                          <strong>Single-restaurant Food cart</strong> to match the whole Food cart, or{' '}
                          Fill Swiggy Cart will sync the primary restaurant and list skipped items.
                        </div>
                      )}

                    {renderSyncBanner()}

                    <div className="divide-y divide-stone-100">
                      {weeklyPlan.plan.items.map((row) => (
                        <div
                          key={`${row.item.channel}:${row.item.item_id}`}
                          className="flex items-start justify-between gap-4 py-3"
                        >
                          <div className="min-w-0 flex-1">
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
                              <span>{Number(row.total_protein_g || 0).toFixed(1)}g protein</span>
                              <span>{Number(row.total_calories_kcal || 0).toFixed(0)} kcal</span>
                              <span>{Number(row.protein_per_rupee || 0).toFixed(2)}g/₹</span>
                              {row.item.nutrition?.source && (
                                <span className="rounded bg-stone-100 px-1.5 text-[10px]">
                                  {row.item.nutrition.source}
                                </span>
                              )}
                            </div>
                          </div>
                          <div className="flex shrink-0 items-center gap-3 text-right">
                            <div className="whitespace-nowrap tabular-nums">
                              <div className="text-sm font-semibold text-stone-900">
                                {`₹${Number(row.line_total_inr || 0).toFixed(0)}`}
                              </div>
                              <div className="text-[11px] text-stone-400">
                                {`₹${Number(row.item.price_inr || 0).toFixed(0)} / unit`}
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleWeeklyRerollItem(row)}
                              disabled={weeklyPlan.rerollingId !== null || weeklyPlan.loading}
                              title="Dislike & reroll this item within its same protein/food line"
                              className="inline-flex items-center gap-1 rounded-lg border border-stone-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-stone-700 hover:border-orange-300 hover:bg-orange-50 hover:text-orange-700 disabled:opacity-50"
                            >
                              <RefreshCw
                                className={`h-3 w-3 ${weeklyPlan.rerollingId === row.item.item_id ? 'animate-spin' : ''}`}
                              />
                              {weeklyPlan.rerollingId === row.item.item_id ? 'Rerolling...' : 'Reroll'}
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </>
              )}
            </section>
          </>
        ) : (
          <>
            {/* Monthly Essentials Input Panel */}
            <section className="lg:col-span-5">
              <form
                onSubmit={handleMonthlySubmit}
                className="space-y-5 rounded-2xl border border-stone-200 bg-white p-5 shadow-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base font-semibold text-stone-900">
                    Monthly Essentials Budget
                  </h2>
                  <span className="rounded-md bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">
                    1-Month Instamart Pantry
                  </span>
                </div>

                {renderProfileSummaryCard()}

                <div>
                  <label
                    htmlFor="monthly_essentials_budget_inr"
                    className="text-xs font-medium text-stone-600"
                    title="Independent 1-month budget for cooking salt, oil, butter/ghee, and pantry staples"
                  >
                    Monthly Essentials Budget (₹ / mo)
                    <input
                      id="monthly_essentials_budget_inr"
                      name="monthly_essentials_budget_inr"
                      type="number"
                      min={50}
                      max={5000}
                      step="any"
                      value={monthlyEssentials.monthlyBudget}
                      onChange={(e) =>
                        setMonthlyEssentials((prev) => ({
                          ...prev,
                          monthlyBudget: e.target.value === '' ? '' : Number(e.target.value),
                        }))
                      }
                      className="mt-1 w-full rounded-lg border border-emerald-300 bg-emerald-50/40 px-2.5 py-1.5 text-sm font-semibold"
                    />
                  </label>
                  <p className="mt-1 text-[11px] text-stone-400">
                    Tracked strictly on its own budget cap, completely separate from your weekly ±10% protein plan.
                  </p>
                </div>

                {renderLocationPicker(false)}

                <div>
                  <p className="mb-1.5 text-xs font-medium text-stone-600">
                    Essentials Scope
                  </p>
                  <div className="grid grid-cols-2 gap-2">
                    {ESSENTIALS_SCOPES.map((sc) => (
                      <button
                        key={sc.id}
                        type="button"
                        aria-pressed={monthlyEssentials.scope === sc.id}
                        onClick={() => handleMonthlyScopeSwitch(sc.id)}
                        className={`rounded-xl border p-2.5 text-left transition ${monthlyEssentials.scope === sc.id
                          ? 'border-emerald-600 bg-emerald-50 text-emerald-900'
                          : 'border-stone-200 bg-white text-stone-700 hover:bg-stone-50'
                          }`}
                      >
                        <div className="text-xs font-semibold">{sc.label}</div>
                        <div className="text-[10px] text-stone-500">{sc.desc}</div>
                      </button>
                    ))}
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={monthlyEssentials.loading}
                  className="w-full rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-700 disabled:opacity-60"
                >
                  {monthlyEssentials.loading
                    ? 'Building Monthly Essentials...'
                    : 'Generate Monthly Essentials'}
                </button>
              </form>
            </section>

            {/* Monthly Essentials Dashboard + Cart */}
            <section className="space-y-5 lg:col-span-7">
              {monthlyEssentials.error && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                  <div className="flex items-center gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0" />
                    <span>{monthlyEssentials.error}</span>
                  </div>
                  {monthlyEssentials.needsAuth && (
                    <a
                      href={`${AUTH_BASE}/oauth/login?redirect=true`}
                      className="rounded-lg bg-orange-500 px-3 py-1 text-xs font-semibold text-white hover:bg-orange-600"
                    >
                      Sign in with Swiggy
                    </a>
                  )}
                </div>
              )}

              {!monthlyEssentials.plan ? (
                <div className="flex h-full min-h-[360px] flex-col items-center justify-center rounded-2xl border border-dashed border-stone-300 bg-white p-8 text-center">
                  <Package className="mb-3 h-10 w-10 text-emerald-500" />
                  <h3 className="text-base font-semibold text-stone-800">
                    Generate Your 1-Month Cooking Essentials Cart
                  </h3>
                  <p className="mt-1 max-w-md text-xs text-stone-500">
                    Picks salt, cooking oil, butter/ghee, and optional dry pantry staples from Instamart within your dedicated monthly budget while honoring your diet, allergies, and appliances.
                  </p>
                </div>
              ) : (
                <>
                  {/* Monthly Summary Cards */}
                  <div className="grid gap-3 sm:grid-cols-3">
                    <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                      <div className="flex items-center justify-between text-xs text-stone-500">
                        <span>Monthly Spend</span>
                        <IndianRupee className="h-4 w-4 text-emerald-600" />
                      </div>
                      <div className="mt-1 text-2xl font-bold">
                        ₹{Number(monthlyEssentials.plan.total_cost_inr || 0).toFixed(0)}
                      </div>
                      <div className="mt-1 text-xs text-stone-500">
                        ₹{Number(monthlyEssentials.plan.total_cost_inr || 0).toFixed(0)} / ₹
                        {Number(monthlyEssentials.plan.monthly_budget_inr || 0).toFixed(0)} monthly budget
                      </div>
                    </div>

                    <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                      <div className="flex items-center justify-between text-xs text-stone-500">
                        <span>Remaining Budget</span>
                        <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                      </div>
                      <div className="mt-1 text-2xl font-bold">
                        ₹{Number(monthlyEssentials.plan.remaining_budget_inr || 0).toFixed(0)}
                      </div>
                      <div className="mt-1 text-xs text-stone-500">
                        {monthlyEssentials.plan.within_budget ? 'Within monthly cap' : 'Over cap'}
                      </div>
                    </div>

                    <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
                      <div className="flex items-center justify-between text-xs text-stone-500">
                        <span>Essentials Scope</span>
                        <Package className="h-4 w-4 text-orange-500" />
                      </div>
                      <div className="mt-1 text-lg font-bold">
                        {monthlyEssentials.plan.items.length} item(s)
                      </div>
                      <div className="mt-1 text-xs text-stone-500">
                        {ESSENTIALS_SCOPES.find((s) => s.id === monthlyEssentials.plan.scope)?.label ||
                          monthlyEssentials.plan.scope}
                      </div>
                    </div>
                  </div>

                  {monthlyEssentials.plan.reroll_message && (
                    <div className="rounded-xl border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs text-sky-900">
                      {monthlyEssentials.plan.reroll_message}
                    </div>
                  )}

                  {monthlyEssentials.excludedItems.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-stone-200 bg-white px-3.5 py-2 text-xs">
                      <span className="font-medium text-stone-500">Monthly Disliked / Excluded:</span>
                      {monthlyEssentials.excludedItems.map((ex) => (
                        <button
                          key={ex.item_id}
                          type="button"
                          onClick={() => handleRestoreMonthlyExcluded(ex.item_id)}
                          className="rounded-full border border-stone-200 bg-stone-100 px-2.5 py-0.5 text-[11px] text-stone-700 hover:bg-stone-200"
                          title="Click to restore this essential and regenerate"
                        >
                          {ex.name} ×
                        </button>
                      ))}
                    </div>
                  )}

                  {monthlyEssentials.plan.warnings?.length > 0 && (
                    <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
                      {monthlyEssentials.plan.warnings.map((w, i) => (
                        <div key={i}>• {w}</div>
                      ))}
                    </div>
                  )}

                  {/* Monthly Essentials Items */}
                  <div className="rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm">
                    <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold text-stone-900">
                          1-Month Essentials Cart ({monthlyEssentials.plan.items.length} items)
                        </h3>
                        <p className="text-[11px] text-stone-500">
                          Independent Instamart essentials priced at ₹
                          {Number(monthlyEssentials.plan.total_cost_inr || 0).toFixed(0)} out of ₹
                          {Number(monthlyEssentials.plan.monthly_budget_inr || 0).toFixed(0)}.
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {weeklyPlan.plan?.items?.length > 0 && (
                          <label
                            htmlFor="include_weekly_in_sync"
                            className="inline-flex items-center gap-1.5 rounded-lg border border-stone-200 bg-stone-50 px-2.5 py-1 text-[11px] text-stone-700"
                          >
                            <input
                              id="include_weekly_in_sync"
                              name="include_weekly_in_sync"
                              type="checkbox"
                              checked={cartSync.includeWeeklyWithMonthly}
                              onChange={(e) =>
                                setCartSync((s) => ({
                                  ...s,
                                  includeWeeklyWithMonthly: e.target.checked,
                                }))
                              }
                              className="rounded border-stone-300 accent-orange-500"
                            />
                            Also sync Weekly Plan (₹{Number(weeklyPlan.plan.total_cost_inr || 0).toFixed(0)})
                          </label>
                        )}
                        <button
                          type="button"
                          onClick={() => runMonthlyPlanner({ forceRefresh: true })}
                          disabled={monthlyEssentials.loading}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-60"
                        >
                          <RefreshCw
                            className={`h-3.5 w-3.5 ${monthlyEssentials.loading ? 'animate-spin' : ''}`}
                          />
                          Refresh Essentials
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            handleSyncCart({
                              includeWeekly: Boolean(
                                cartSync.includeWeeklyWithMonthly && weeklyPlan.plan?.items?.length
                              ),
                              includeMonthly: true,
                            })
                          }
                          disabled={cartSync.syncing || monthlyEssentials.plan.items.length === 0}
                          className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                        >
                          {cartSync.syncing
                            ? 'Syncing...'
                            : monthlyEssentials.plan.mcp_mode === 'live'
                              ? 'Fill Swiggy Cart'
                              : 'Sync Monthly Cart'}
                        </button>
                      </div>
                    </div>

                    {renderSyncBanner()}

                    <div className="divide-y divide-stone-100">
                      {monthlyEssentials.plan.items.map((row) => (
                        <div
                          key={`ess:${row.item.item_id}`}
                          className="flex items-start justify-between gap-4 py-3"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-emerald-700">
                                1-mo pantry
                              </span>
                              <span className="text-sm font-medium text-stone-900">
                                {row.item.name}
                              </span>
                              <span className="text-xs text-stone-400">× {row.quantity}</span>
                            </div>
                            <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-stone-500">
                              {row.item.brand_or_restaurant && (
                                <span className="font-medium text-stone-600">
                                  {row.item.brand_or_restaurant}
                                </span>
                              )}
                              <span>{row.item.pack_or_portion}</span>
                              {row.total_protein_g > 0 && (
                                <span>{Number(row.total_protein_g || 0).toFixed(1)}g protein</span>
                              )}
                              {row.total_protein_g > 0 && (
                                <span>{Number(row.protein_per_rupee || 0).toFixed(2)}g/₹</span>
                              )}
                            </div>
                          </div>
                          <div className="flex shrink-0 items-center gap-3 text-right">
                            <div className="whitespace-nowrap tabular-nums">
                              <div className="text-sm font-semibold text-stone-900">
                                {`₹${Number(row.line_total_inr || 0).toFixed(0)}`}
                              </div>
                              <div className="text-[11px] text-stone-400">
                                {`₹${Number(row.item.price_inr || 0).toFixed(0)} / unit`}
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleMonthlyRerollItem(row)}
                              disabled={
                                monthlyEssentials.rerollingId !== null || monthlyEssentials.loading
                              }
                              title="Swap this 1-month essential"
                              className="inline-flex items-center gap-1 rounded-lg border border-stone-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-stone-700 hover:border-emerald-400 hover:bg-emerald-50 hover:text-emerald-700 disabled:opacity-50"
                            >
                              <RefreshCw
                                className={`h-3 w-3 ${monthlyEssentials.rerollingId === row.item.item_id
                                  ? 'animate-spin'
                                  : ''
                                  }`}
                              />
                              {monthlyEssentials.rerollingId === row.item.item_id
                                ? 'Rerolling...'
                                : 'Reroll'}
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </>
              )}
            </section>
          </>
        )}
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

            <form onSubmit={handleUpdateProfile} noValidate className="space-y-4">
              {/* Body Metrics */}
              <div className="grid grid-cols-3 gap-3">
                <label htmlFor="profile_height_cm" className="text-xs font-medium text-stone-600">
                  Height (cm)
                  <input
                    id="profile_height_cm"
                    name="height_cm"
                    type="text"
                    inputMode="decimal"
                    value={draftProfile.height_cm}
                    onChange={(e) =>
                      setDraftProfile((prev) => ({
                        ...prev,
                        height_cm: e.target.value,
                      }))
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
                    type="text"
                    inputMode="decimal"
                    value={draftProfile.weight_kg}
                    onChange={(e) =>
                      setDraftProfile((prev) => ({
                        ...prev,
                        weight_kg: e.target.value,
                      }))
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
                    type="text"
                    inputMode="numeric"
                    value={draftProfile.age}
                    onChange={(e) =>
                      setDraftProfile((prev) => ({
                        ...prev,
                        age: e.target.value,
                      }))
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

              {draftUnderweightFatLoss && (
                <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900">
                  <div>{draftUnderweightFatLoss}</div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => setDraftProfile({ ...draftProfile, goal: 'maintenance' })}
                      className="rounded-lg border border-amber-400 bg-white px-2.5 py-1 text-[11px] font-semibold text-amber-900 hover:bg-amber-100"
                    >
                      Switch to Maintenance
                    </button>
                    <button
                      type="button"
                      onClick={() => setDraftProfile({ ...draftProfile, goal: 'muscle_gain' })}
                      className="rounded-lg border border-amber-400 bg-white px-2.5 py-1 text-[11px] font-semibold text-amber-900 hover:bg-amber-100"
                    >
                      Switch to Muscle Gain
                    </button>
                  </div>
                </div>
              )}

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
