export const INITIAL_PROFILE = {
  height_cm: 175,
  weight_kg: 70,
  age: 21,
  sex: 'male',
  activity_level: 'moderate',
  goal: 'muscle_gain',
  dietary_preference: 'veg',
  allergies: [],
  appliances: ['kettle', 'fridge'],
  max_cook_time_min: 15,
}

export const GUEST_DRAFT_KEY = 'swiggy_fft_guest_draft_v1'

const VALID_SEXES = new Set(['male', 'female', 'other'])
const VALID_ACTIVITIES = new Set(['sedentary', 'light', 'moderate', 'active', 'very_active'])
const VALID_GOALS = new Set(['fat_loss', 'maintenance', 'muscle_gain'])
const VALID_DIETS = new Set(['veg', 'eggetarian', 'non_veg', 'jain'])

export function extractProfileFields(src = {}) {
  return {
    height_cm: src.height_cm === '' || src.height_cm == null ? '' : Number(src.height_cm),
    weight_kg: src.weight_kg === '' || src.weight_kg == null ? '' : Number(src.weight_kg),
    age: src.age === '' || src.age == null ? '' : Number(src.age),
    sex: src.sex || INITIAL_PROFILE.sex,
    activity_level: src.activity_level || INITIAL_PROFILE.activity_level,
    goal: src.goal || INITIAL_PROFILE.goal,
    dietary_preference: src.dietary_preference || INITIAL_PROFILE.dietary_preference,
    allergies: Array.isArray(src.allergies) ? [...src.allergies] : [],
    appliances: Array.isArray(src.appliances) ? [...src.appliances] : [],
    max_cook_time_min:
      src.max_cook_time_min === '' || src.max_cook_time_min == null
        ? ''
        : Number(src.max_cook_time_min),
  }
}

export function validateProfileDraft(draft = {}) {
  const fieldErrors = {}

  const h = draft.height_cm === '' || draft.height_cm == null ? NaN : Number(draft.height_cm)
  if (!Number.isFinite(h) || h < 100 || h > 240) {
    fieldErrors.height_cm = 'Height must be between 100 and 240 cm.'
  }

  const w = draft.weight_kg === '' || draft.weight_kg == null ? NaN : Number(draft.weight_kg)
  if (!Number.isFinite(w) || w < 30 || w > 220) {
    fieldErrors.weight_kg = 'Weight must be between 30 and 220 kg.'
  }

  const a = draft.age === '' || draft.age == null ? NaN : Number(draft.age)
  if (!Number.isFinite(a) || !Number.isInteger(a) || a < 15 || a > 90) {
    fieldErrors.age = 'Age must be a whole number between 15 and 90.'
  }

  if (!VALID_SEXES.has(draft.sex)) {
    fieldErrors.sex = 'Select a valid sex option.'
  }
  if (!VALID_ACTIVITIES.has(draft.activity_level)) {
    fieldErrors.activity_level = 'Select a valid activity level.'
  }
  if (!VALID_GOALS.has(draft.goal)) {
    fieldErrors.goal = 'Select a valid fitness goal.'
  }
  if (!VALID_DIETS.has(draft.dietary_preference)) {
    fieldErrors.dietary_preference = 'Select a valid dietary preference.'
  }

  const cookMin =
    draft.max_cook_time_min === '' || draft.max_cook_time_min == null
      ? NaN
      : Number(draft.max_cook_time_min)
  if (!Number.isFinite(cookMin) || cookMin < 0 || cookMin > 180) {
    fieldErrors.max_cook_time_min = 'Max cook time must be between 0 and 180 minutes.'
  }

  const errors = Object.values(fieldErrors)
  const valid = errors.length === 0

  const normalized = valid
    ? {
        height_cm: h,
        weight_kg: w,
        age: Math.round(a),
        sex: draft.sex,
        activity_level: draft.activity_level,
        goal: draft.goal,
        dietary_preference: draft.dietary_preference,
        allergies: Array.isArray(draft.allergies)
          ? Array.from(
              new Set(
                draft.allergies
                  .map((item) => String(item).trim().toLowerCase())
                  .filter(Boolean)
              )
            ).sort()
          : [],
        appliances: Array.isArray(draft.appliances) ? [...draft.appliances] : [],
        max_cook_time_min: Math.round(cookMin),
      }
    : null

  return { valid, errors, fieldErrors, normalized }
}

export function createGuestId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `guest_${crypto.randomUUID()}`
  }
  return `guest_${Math.random().toString(36).slice(2, 12)}`
}

export function loadGuestDraft(storage = typeof window !== 'undefined' ? window.localStorage : null) {
  if (!storage) return null
  try {
    const raw = storage.getItem(GUEST_DRAFT_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || !parsed.profile) return null
    const check = validateProfileDraft(parsed.profile)
    if (!check.valid || !check.normalized) return null
    return {
      guest_id: parsed.guest_id || createGuestId(),
      updated_at: parsed.updated_at || new Date().toISOString(),
      dirty: Boolean(parsed.dirty),
      profile: check.normalized,
    }
  } catch {
    return null
  }
}

export function saveGuestDraft(
  draft,
  storage = typeof window !== 'undefined' ? window.localStorage : null
) {
  if (!storage) return
  try {
    storage.setItem(GUEST_DRAFT_KEY, JSON.stringify(draft))
  } catch {
    // ignore storage quota errors
  }
}

export function clearGuestDraft(storage = typeof window !== 'undefined' ? window.localStorage : null) {
  if (!storage) return
  try {
    storage.removeItem(GUEST_DRAFT_KEY)
  } catch {
    // ignore storage errors
  }
}

export async function commitProfileDraft({
  draft,
  isSignedIn,
  guestId,
  apiBase = '/api',
  fetchFn = typeof fetch !== 'undefined' ? fetch : null,
  storage = typeof window !== 'undefined' ? window.localStorage : null,
  parseJsonFn = async (res) => res.json(),
}) {
  const validation = validateProfileDraft(draft)
  if (!validation.valid || !validation.normalized) {
    return {
      ok: false,
      errors: validation.errors,
      fieldErrors: validation.fieldErrors,
    }
  }

  const normalized = validation.normalized
  const nowIso = new Date().toISOString()

  if (!isSignedIn) {
    const nextGuestId = guestId || createGuestId()
    saveGuestDraft(
      {
        guest_id: nextGuestId,
        updated_at: nowIso,
        dirty: true,
        profile: normalized,
      },
      storage
    )
    return {
      ok: true,
      mode: 'guest',
      guestId: nextGuestId,
      profile: normalized,
      source: 'guest',
      updated_at: nowIso,
    }
  }

  if (!fetchFn) {
    throw new Error('fetch is unavailable')
  }

  const res = await fetchFn(`${apiBase}/profile`, {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(normalized),
  })
  const data = await parseJsonFn(res)
  if (!res.ok) {
    return {
      ok: false,
      errors: [data?.detail || 'Failed to update profile in Supabase.'],
      fieldErrors: {},
      status: res.status,
      needsAuth: res.status === 401 || Boolean(data?.needs_auth),
    }
  }

  return {
    ok: true,
    mode: 'account',
    profile: data.profile || normalized,
    source: data.source || 'supabase',
    updated_at: data.updated_at || nowIso,
  }
}
