export const GUEST_DRAFT_KEY = 'swiggy_fft_v2_guest_profile'

export const INITIAL_PROFILE = {
  diet: 'non_veg',
  allergies: [],
  pg_preset: 'breakfast_and_dinner',
  pg_included_in_rent: true,
  pg_weekly_fee_inr: 0,
  pg_custom_description: '',
  height_cm: '',
  weight_kg: '',
  age: '',
  sex: 'male',
  activity_level: 'moderate',
  goal: 'maintenance',
  max_cook_minutes_per_day: 20,
  appliances: ['kettle', 'induction', 'pan', 'pot', 'fridge'],
  allow_food_topup: true,
  planner_mode: 'monthly_first_4week_split',
}

const VALID_DIETS = new Set(['veg', 'egg', 'non_veg', 'vegan', 'jain'])
const VALID_PG_PRESETS = new Set([
  'none',
  'breakfast_only',
  'dinner_only',
  'breakfast_and_dinner',
  'custom',
])
const VALID_SEXES = new Set(['male', 'female', 'other'])
const VALID_ACTIVITIES = new Set(['sedentary', 'light', 'moderate', 'active', 'very_active'])
const VALID_GOALS = new Set(['maintenance', 'muscle_gain', 'fat_loss', 'recomp'])

export function extractProfileFields(raw = {}) {
  const src = raw && typeof raw === 'object' ? raw : {}
  return {
    diet: VALID_DIETS.has(src.diet) ? src.diet : INITIAL_PROFILE.diet,
    allergies: Array.isArray(src.allergies)
      ? Array.from(new Set(src.allergies.map((a) => String(a).trim().toLowerCase()).filter(Boolean))).sort()
      : [...INITIAL_PROFILE.allergies],
    pg_preset: VALID_PG_PRESETS.has(src.pg_preset) ? src.pg_preset : INITIAL_PROFILE.pg_preset,
    pg_included_in_rent:
      typeof src.pg_included_in_rent === 'boolean'
        ? src.pg_included_in_rent
        : INITIAL_PROFILE.pg_included_in_rent,
    pg_weekly_fee_inr:
      src.pg_weekly_fee_inr === '' || src.pg_weekly_fee_inr == null
        ? 0
        : Number(src.pg_weekly_fee_inr) || 0,
    pg_custom_description:
      typeof src.pg_custom_description === 'string' ? src.pg_custom_description : '',
    height_cm:
      src.height_cm === '' || src.height_cm == null ? '' : Number(src.height_cm),
    weight_kg:
      src.weight_kg === '' || src.weight_kg == null ? '' : Number(src.weight_kg),
    age: src.age === '' || src.age == null ? '' : Number(src.age),
    sex: VALID_SEXES.has(src.sex) ? src.sex : INITIAL_PROFILE.sex,
    activity_level: VALID_ACTIVITIES.has(src.activity_level)
      ? src.activity_level
      : INITIAL_PROFILE.activity_level,
    goal: VALID_GOALS.has(src.goal) ? src.goal : INITIAL_PROFILE.goal,
    max_cook_minutes_per_day:
      src.max_cook_minutes_per_day === '' || src.max_cook_minutes_per_day == null
        ? INITIAL_PROFILE.max_cook_minutes_per_day
        : Number(src.max_cook_minutes_per_day),
    appliances: Array.isArray(src.appliances)
      ? Array.from(new Set(src.appliances.map((a) => String(a).trim().toLowerCase()).filter(Boolean))).sort()
      : [...INITIAL_PROFILE.appliances].sort(),
    allow_food_topup:
      typeof src.allow_food_topup === 'boolean'
        ? src.allow_food_topup
        : INITIAL_PROFILE.allow_food_topup,
    planner_mode:
      src.planner_mode === 'weekly_only' ? 'weekly_only' : 'monthly_first_4week_split',
  }
}

export function validateProfileDraft(draft = {}) {
  const fieldErrors = {}

  const hRaw = draft.height_cm == null ? '' : String(draft.height_cm).trim()
  let hNorm = null
  if (hRaw !== '') {
    const h = Number(hRaw)
    if (!Number.isFinite(h) || h <= 100 || h >= 250) {
      fieldErrors.height_cm = 'Height must be between 101 and 249 cm (or leave blank).'
    } else {
      hNorm = h
    }
  }

  const wRaw = draft.weight_kg == null ? '' : String(draft.weight_kg).trim()
  let wNorm = null
  if (wRaw !== '') {
    const w = Number(wRaw)
    if (!Number.isFinite(w) || w <= 25 || w >= 250) {
      fieldErrors.weight_kg = 'Weight must be between 26 and 249 kg (or leave blank).'
    } else {
      wNorm = w
    }
  }

  const aRaw = draft.age == null ? '' : String(draft.age).trim()
  let aNorm = null
  if (aRaw !== '') {
    const a = Number(aRaw)
    if (!Number.isFinite(a) || !Number.isInteger(a) || a < 14 || a > 90) {
      fieldErrors.age = 'Age must be a whole number between 14 and 90 (or leave blank).'
    } else {
      aNorm = a
    }
  }

  if (!VALID_DIETS.has(draft.diet)) {
    fieldErrors.diet = 'Select a valid dietary preference.'
  }
  if (!VALID_PG_PRESETS.has(draft.pg_preset)) {
    fieldErrors.pg_preset = 'Select a valid PG meal plan.'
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

  const pgFeeRaw = draft.pg_weekly_fee_inr == null ? '' : String(draft.pg_weekly_fee_inr).trim()
  const pgFee = pgFeeRaw === '' ? 0 : Number(pgFeeRaw)
  if (!Number.isFinite(pgFee) || pgFee < 0) {
    fieldErrors.pg_weekly_fee_inr = 'PG weekly fee cannot be negative.'
  }

  const cookRaw =
    draft.max_cook_minutes_per_day == null ? '' : String(draft.max_cook_minutes_per_day).trim()
  const cookMin = cookRaw === '' ? NaN : Number(cookRaw)
  if (!Number.isFinite(cookMin) || cookMin < 0 || cookMin > 180) {
    fieldErrors.max_cook_minutes_per_day = 'Max cook time must be between 0 and 180 minutes.'
  }

  const errors = Object.values(fieldErrors)
  const valid = errors.length === 0

  const normalized = valid
    ? {
        diet: draft.diet,
        allergies: Array.isArray(draft.allergies)
          ? Array.from(
              new Set(draft.allergies.map((a) => String(a).trim().toLowerCase()).filter(Boolean))
            ).sort()
          : [],
        pg_preset: draft.pg_preset,
        pg_included_in_rent: Boolean(draft.pg_included_in_rent),
        pg_weekly_fee_inr: draft.pg_included_in_rent ? 0 : Math.round(pgFee * 100) / 100,
        pg_custom_description:
          draft.pg_preset === 'custom' && typeof draft.pg_custom_description === 'string'
            ? draft.pg_custom_description.trim() || null
            : null,
        height_cm: hNorm,
        weight_kg: wNorm,
        age: aNorm,
        sex: draft.sex,
        activity_level: draft.activity_level,
        goal: draft.goal,
        max_cook_minutes_per_day: Math.round(cookMin),
        appliances: Array.isArray(draft.appliances)
          ? Array.from(
              new Set(draft.appliances.map((a) => String(a).trim().toLowerCase()).filter(Boolean))
            ).sort()
          : [],
        allow_food_topup: Boolean(draft.allow_food_topup),
        planner_mode:
          draft.planner_mode === 'weekly_only' ? 'weekly_only' : 'monthly_first_4week_split',
      }
    : null

  return { valid, errors, fieldErrors, normalized }
}

export function createGuestId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `guest_${crypto.randomUUID()}`
  }
  return `guest_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
}

export function loadGuestDraft(
  storage = typeof window !== 'undefined' ? window.localStorage : null
) {
  if (!storage) return null
  try {
    const raw = storage.getItem(GUEST_DRAFT_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || !parsed.guest_id || !parsed.profile) {
      return null
    }
    return {
      guest_id: String(parsed.guest_id),
      updated_at: parsed.updated_at || null,
      dirty: Boolean(parsed.dirty),
      profile: extractProfileFields(parsed.profile),
    }
  } catch {
    return null
  }
}

export function saveGuestDraft(
  payload,
  storage = typeof window !== 'undefined' ? window.localStorage : null
) {
  if (!storage) return null
  const record = {
    guest_id: payload.guest_id || createGuestId(),
    updated_at: payload.updated_at || new Date().toISOString(),
    dirty: Boolean(payload.dirty),
    profile: extractProfileFields(payload.profile),
  }
  try {
    storage.setItem(GUEST_DRAFT_KEY, JSON.stringify(record))
  } catch {
    // ignore storage errors
  }
  return record
}

export function clearGuestDraft(
  storage = typeof window !== 'undefined' ? window.localStorage : null
) {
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
  saveRemoteFn,
  storage = typeof window !== 'undefined' ? window.localStorage : null,
}) {
  const { valid, errors, fieldErrors, normalized } = validateProfileDraft(draft)
  if (!valid || !normalized) {
    return { ok: false, errors, fieldErrors }
  }

  const nowIso = new Date().toISOString()

  if (!isSignedIn) {
    const saved = saveGuestDraft(
      {
        guest_id: guestId || createGuestId(),
        updated_at: nowIso,
        dirty: true,
        profile: normalized,
      },
      storage
    )
    return {
      ok: true,
      mode: 'guest',
      profile: saved ? saved.profile : normalized,
      guest_id: saved?.guest_id || guestId,
      updated_at: nowIso,
      source: 'guest',
    }
  }

  try {
    const data = await saveRemoteFn(normalized)
    clearGuestDraft(storage)
    return {
      ok: true,
      mode: 'account',
      profile: data.profile ? extractProfileFields(data.profile) : normalized,
      source: data.source || 'supabase',
      updated_at: data.updated_at || nowIso,
    }
  } catch (err) {
    return {
      ok: false,
      status: err?.status ?? 502,
      errors: [err?.message || 'Unable to save profile to Supabase.'],
      fieldErrors: {},
    }
  }
}
