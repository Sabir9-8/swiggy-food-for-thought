import React, { useEffect, useMemo, useState } from 'react'
import {
  Activity,
  AlertCircle,
  Clock,
  Database,
  LogOut,
  Phone,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  UserRound,
  UtensilsCrossed,
  X,
} from 'lucide-react'
import { validateProfileDraft } from '../profileDraft.js'
import { ALLERGY_OPTIONS, DIET_OPTIONS, PG_PRESET_OPTIONS } from './PlannerPanel.jsx'
import { DietDot } from './IconsAndBadges.jsx'

const APPLIANCE_OPTIONS = ['kettle', 'induction', 'pan', 'pot', 'fridge', 'microwave']

function computeQuickBMI(heightCm, weightKg) {
  const h = Number(heightCm)
  const w = Number(weightKg)
  if (!h || !w || h < 100 || w < 25) return null
  const bmi = w / ((h / 100) * (h / 100))
  const rounded = Math.round(bmi * 10) / 10
  if (bmi < 18.5) return { value: rounded, label: 'Underweight', tone: 'text-amber-700 bg-amber-50 ring-amber-200' }
  if (bmi < 25) return { value: rounded, label: 'Healthy', tone: 'text-instamart-700 bg-instamart-50 ring-instamart-100' }
  if (bmi < 30) return { value: rounded, label: 'Overweight', tone: 'text-swiggy-700 bg-swiggy-50 ring-swiggy-200' }
  return { value: rounded, label: 'Obese', tone: 'text-rose-700 bg-rose-50 ring-rose-200' }
}

export default function ProfileSheet({
  open,
  onClose,
  health,
  authStatus,
  profileMeta,
  profileDirty,
  savingProfile,
  loggingInPhone,
  state,
  handlers,
  onConnect,
  onDisconnect,
  onPhoneLogin,
  onSaveProfile,
  onResetProfile,
}) {
  const [phoneInput, setPhoneInput] = useState('')
  const bmi = useMemo(
    () => computeQuickBMI(state.heightCm, state.weightKg),
    [state.heightCm, state.weightKg],
  )
  const validation = useMemo(
    () =>
      validateProfileDraft({
        diet: state.diet,
        allergies: state.allergies,
        pg_preset: state.pgPreset,
        pg_included_in_rent: state.pgIncludedInRent,
        pg_weekly_fee_inr: state.pgWeeklyFee,
        pg_custom_description: state.pgCustomDesc,
        height_cm: state.heightCm,
        weight_kg: state.weightKg,
        age: state.age,
        sex: state.sex,
        activity_level: state.activityLevel,
        goal: state.goal,
        max_cook_minutes_per_day: state.maxCookMinutes,
        appliances: state.appliances,
        allow_food_topup: state.allowFoodTopup,
        planner_mode: 'monthly_first_4week_split',
      }),
    [state],
  )
  const isProfileSignedIn = Boolean(authStatus?.profile_authenticated || authStatus?.authenticated)
  const selectedPg = PG_PRESET_OPTIONS.find((p) => p.id === state.pgPreset) || PG_PRESET_OPTIONS[0]

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  if (!open) return null

  const submitPhone = async (e) => {
    e.preventDefault()
    if (!phoneInput.trim() || loggingInPhone) return
    const ok = await onPhoneLogin(phoneInput.trim())
    if (ok) setPhoneInput('')
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-ink/45 backdrop-blur-[2px] sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Profile, BMI and kitchen settings"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-t-3xl bg-white shadow-2xl sm:rounded-3xl animate-fade-up pb-safe"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mx-auto mt-2.5 h-1.5 w-10 rounded-full bg-stone-200 sm:hidden" />

        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-2xl bg-swiggy-50 text-swiggy-600">
              <UserRound className="h-5 w-5" />
            </div>
            <div>
              <h2 className="font-display text-base font-extrabold text-ink">
                Profile & Kitchen Setup
              </h2>
              <p className="text-xs text-muted">
                BMI targets, hostel appliances, PG plan & connections.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-canvas text-muted hover:bg-stone-200 hover:text-ink"
            aria-label="Close profile"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-[70vh] space-y-5 overflow-y-auto px-5 py-4">
          {/* Connection Status Card */}
          <section className="rounded-2xl bg-canvas/80 p-3.5 ring-1 ring-line">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-bold ring-1 ${
                    health.use_mock_mcp
                      ? 'bg-amber-50 text-amber-800 ring-amber-200'
                      : health.authenticated
                        ? 'bg-instamart-50 text-instamart-700 ring-instamart-100'
                        : 'bg-swiggy-50 text-swiggy-700 ring-swiggy-200'
                  }`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  {health.use_mock_mcp
                    ? 'Mock MCP Sandbox'
                    : health.authenticated
                      ? 'Swiggy Live Connected'
                      : 'Swiggy Not Connected'}
                </span>
                {health.gemini_enabled && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-1 text-[11px] font-bold text-indigo-700 ring-1 ring-indigo-200">
                    <Sparkles className="h-3 w-3" />
                    {health.gemini_model || 'Gemini AI'}
                  </span>
                )}
              </div>

              {!health.use_mock_mcp &&
                (health.authenticated ? (
                  <button
                    type="button"
                    onClick={onDisconnect}
                    className="inline-flex items-center gap-1 rounded-xl bg-white px-3 py-1.5 text-[11px] font-bold text-rose-600 ring-1 ring-rose-200 hover:bg-rose-50"
                  >
                    <LogOut className="h-3 w-3" /> Disconnect
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={onConnect}
                    className="rounded-xl bg-swiggy-500 px-3 py-1.5 text-[11px] font-bold text-white hover:bg-swiggy-600"
                  >
                    Connect Swiggy
                  </button>
                ))}
            </div>
          </section>

          {/* Supabase Profile Persistence & Evaluator Sign-In */}
          <section className="space-y-2.5 rounded-2xl bg-canvas/80 p-3.5 ring-1 ring-line">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-bold ring-1 ${
                    profileMeta?.syncError
                      ? 'bg-rose-50 text-rose-700 ring-rose-200'
                      : isProfileSignedIn && !profileDirty
                        ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                        : isProfileSignedIn && profileDirty
                          ? 'bg-amber-50 text-amber-800 ring-amber-200'
                          : 'bg-white text-muted ring-line'
                  }`}
                >
                  <Database className="h-3.5 w-3.5" />
                  {profileMeta?.syncError
                    ? 'Supabase Save Failed'
                    : isProfileSignedIn
                      ? profileDirty
                        ? 'Unsaved Edits'
                        : profileMeta?.source === 'supabase'
                          ? 'Supabase Synced'
                          : 'Profile Saved'
                      : profileDirty
                        ? 'Guest Draft (Unsaved)'
                        : 'Guest Draft (Local)'}
                </span>
                {authStatus?.auth_method && (
                  <span className="text-[10px] font-semibold uppercase tracking-wide text-muted">
                    {authStatus.auth_method === 'phone' ? 'Phone Session' : 'Swiggy Session'}
                  </span>
                )}
              </div>

              {isProfileSignedIn && (
                <button
                  type="button"
                  onClick={onDisconnect}
                  className="inline-flex items-center gap-1 rounded-xl bg-white px-2.5 py-1 text-[11px] font-bold text-stone-700 ring-1 ring-line hover:bg-stone-100"
                >
                  <LogOut className="h-3 w-3" /> Sign out
                </button>
              )}
            </div>

            <form onSubmit={submitPhone} className="flex items-center gap-2">
              <div className="relative flex-1">
                <Phone className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
                <input
                  id="profile_phone_input"
                  name="phone"
                  type="tel"
                  autoComplete="tel"
                  aria-label="Phone number for account profile persistence"
                  placeholder="Phone (+91...) to sync profile"
                  value={phoneInput}
                  onChange={(e) => setPhoneInput(e.target.value)}
                  className="w-full rounded-xl bg-white py-1.5 pl-8 pr-3 text-xs font-semibold text-ink ring-1 ring-line outline-none focus:ring-2 focus:ring-swiggy-500"
                />
              </div>
              <button
                type="submit"
                disabled={loggingInPhone || !phoneInput.trim()}
                className="rounded-xl bg-white px-3 py-1.5 text-[11px] font-bold text-ink ring-1 ring-line hover:bg-stone-100 disabled:opacity-50"
              >
                {loggingInPhone ? 'Signing in…' : isProfileSignedIn ? 'Switch Phone' : 'Phone Sign-In'}
              </button>
            </form>

            {profileMeta?.syncError && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] text-rose-700"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{profileMeta.syncError}</span>
              </div>
            )}

            <p className="text-[11px] text-muted">
              Your diet, allergies, PG offset, body & kitchen settings live here and are always used in every plan. Click{' '}
              <strong className="text-ink">Save Profile</strong> to sync; weekly budget & delivery address stay per session.
            </p>
          </section>

          {/* Diet & Allergies */}
          <section className="space-y-3 border-t border-line pt-4">
            <div className="text-xs font-bold uppercase tracking-wider text-muted">
              Dietary Preference & Allergies
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {DIET_OPTIONS.map((opt) => {
                const active = state.diet === opt.id
                return (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => handlers.setDiet(opt.id)}
                    className={`flex items-center gap-2 rounded-xl px-3 py-2 text-left text-xs font-bold transition ring-1 ${
                      active
                        ? 'bg-swiggy-500 text-white ring-swiggy-500 shadow-sm'
                        : 'bg-canvas/70 text-ink ring-line hover:bg-white'
                    }`}
                  >
                    <span className={active ? 'rounded-[3px] bg-white p-[1px]' : ''}>
                      <DietDot diet={opt.id} />
                    </span>
                    <span>{opt.label}</span>
                  </button>
                )
              })}
            </div>

            <div>
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-bold text-muted">Allergies to strictly block</span>
                {state.allergies.length > 0 && (
                  <button
                    type="button"
                    onClick={() => handlers.setAllergies([])}
                    className="text-[11px] font-bold text-swiggy-600 hover:underline"
                  >
                    Clear all
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {ALLERGY_OPTIONS.map((a) => {
                  const active = state.allergies.includes(a.id)
                  return (
                    <button
                      key={a.id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => handlers.onToggleAllergy(a.id)}
                      className={`rounded-full px-3 py-1.5 text-[11px] font-bold transition ring-1 ${
                        active
                          ? 'bg-rose-600 text-white ring-rose-600 shadow-sm'
                          : 'bg-white text-ink ring-line hover:ring-rose-300 hover:text-rose-700'
                      }`}
                    >
                      No {a.label}
                    </button>
                  )
                })}
              </div>
            </div>
          </section>

          {/* PG / Hostel Meals Covered */}
          <section className="space-y-3 border-t border-line pt-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-muted">
                PG / Hostel Meals Covered
              </span>
              {state.pgPreset !== 'none' && (
                <span className="text-[11px] font-bold text-instamart-600 tabular-nums">
                  -{selectedPg.p}g P · -{selectedPg.kcal} kcal/d
                </span>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2">
              {PG_PRESET_OPTIONS.map((opt) => {
                const active = state.pgPreset === opt.id
                return (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => handlers.setPgPreset(opt.id)}
                    className={`rounded-xl p-2.5 text-left transition ring-1 ${
                      active
                        ? 'bg-instamart-50 ring-2 ring-instamart-500 text-instamart-700'
                        : 'bg-canvas/70 ring-line text-ink hover:bg-white'
                    }`}
                  >
                    <div className="text-xs font-extrabold">{opt.label}</div>
                    <div className="mt-0.5 text-[10px] text-muted">{opt.meta}</div>
                  </button>
                )
              })}
            </div>

            {state.pgPreset !== 'none' && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-instamart-50/80 px-3 py-2 ring-1 ring-instamart-100">
                <label
                  htmlFor="profile_pg_included_in_rent"
                  className="inline-flex cursor-pointer items-center gap-2 text-xs font-bold text-instamart-700"
                >
                  <input
                    id="profile_pg_included_in_rent"
                    name="pg_included_in_rent"
                    type="checkbox"
                    checked={state.pgIncludedInRent}
                    onChange={(e) => handlers.setPgIncludedInRent(e.target.checked)}
                    className="h-4 w-4 accent-instamart-600"
                  />
                  Included in rent (₹0 extra spend)
                </label>
                {!state.pgIncludedInRent && (
                  <input
                    id="profile_pg_weekly_fee"
                    name="pg_weekly_fee_inr"
                    aria-label="PG weekly fee in INR"
                    type="number"
                    min="0"
                    placeholder="Fee/wk"
                    value={state.pgWeeklyFee}
                    onChange={(e) => handlers.setPgWeeklyFee(e.target.value)}
                    className="w-24 rounded-lg bg-white px-2.5 py-1 text-right text-xs font-bold ring-1 ring-instamart-200"
                  />
                )}
              </div>
            )}

            {state.pgPreset === 'custom' && (
              <textarea
                id="profile_pg_custom_desc"
                name="pg_custom_description"
                aria-label="Custom PG meals description"
                rows={2}
                placeholder="e.g., PG gives poha breakfast & dal roti dinner"
                value={state.pgCustomDesc}
                onChange={(e) => handlers.setPgCustomDesc(e.target.value)}
                className="w-full rounded-xl bg-canvas px-3 py-2 text-xs ring-1 ring-line outline-none focus:bg-white focus:ring-2 focus:ring-swiggy-500"
              />
            )}
          </section>

          {/* BMI & Goals */}
          <section className="space-y-3 border-t border-line pt-4">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-muted">
                <Activity className="h-3.5 w-3.5 text-swiggy-500" />
                BMI & Nutrition Targets
              </span>
              {bmi && (
                <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ring-1 tabular-nums ${bmi.tone}`}>
                  BMI {bmi.value} · {bmi.label}
                </span>
              )}
            </div>
            <div className="grid grid-cols-3 gap-2.5">
              <label className="block rounded-xl bg-canvas/80 px-3 py-2 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500">
                <span className="block text-[10px] font-semibold text-muted">Height (cm)</span>
                <input
                  type="number"
                  placeholder="172"
                  value={state.heightCm}
                  onChange={(e) => handlers.setHeightCm(e.target.value)}
                  className="w-full bg-transparent text-sm font-bold text-ink tabular-nums outline-none"
                />
              </label>
              <label className="block rounded-xl bg-canvas/80 px-3 py-2 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500">
                <span className="block text-[10px] font-semibold text-muted">Weight (kg)</span>
                <input
                  type="number"
                  placeholder="66"
                  value={state.weightKg}
                  onChange={(e) => handlers.setWeightKg(e.target.value)}
                  className="w-full bg-transparent text-sm font-bold text-ink tabular-nums outline-none"
                />
              </label>
              <label className="block rounded-xl bg-canvas/80 px-3 py-2 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500">
                <span className="block text-[10px] font-semibold text-muted">Age</span>
                <input
                  type="number"
                  placeholder="20"
                  value={state.age}
                  onChange={(e) => handlers.setAge(e.target.value)}
                  className="w-full bg-transparent text-sm font-bold text-ink tabular-nums outline-none"
                />
              </label>
            </div>
            {(validation.fieldErrors.height_cm ||
              validation.fieldErrors.weight_kg ||
              validation.fieldErrors.age) && (
              <div className="space-y-0.5 text-[11px] font-medium text-rose-600">
                {validation.fieldErrors.height_cm && <div>{validation.fieldErrors.height_cm}</div>}
                {validation.fieldErrors.weight_kg && <div>{validation.fieldErrors.weight_kg}</div>}
                {validation.fieldErrors.age && <div>{validation.fieldErrors.age}</div>}
              </div>
            )}
            <div className="grid grid-cols-3 gap-2.5">
              <select
                value={state.sex}
                onChange={(e) => handlers.setSex(e.target.value)}
                className="rounded-xl bg-canvas/80 px-3 py-2 text-xs font-bold ring-1 ring-line outline-none focus:ring-2 focus:ring-swiggy-500"
              >
                <option value="male">Male</option>
                <option value="female">Female</option>
                <option value="other">Other</option>
              </select>
              <select
                value={state.activityLevel}
                onChange={(e) => handlers.setActivityLevel(e.target.value)}
                className="rounded-xl bg-canvas/80 px-3 py-2 text-xs font-bold ring-1 ring-line outline-none focus:ring-2 focus:ring-swiggy-500"
              >
                <option value="sedentary">Sedentary</option>
                <option value="light">Light</option>
                <option value="moderate">Moderate</option>
                <option value="active">Active</option>
                <option value="very_active">Very Active</option>
              </select>
              <select
                value={state.goal}
                onChange={(e) => handlers.setGoal(e.target.value)}
                className="rounded-xl bg-canvas/80 px-3 py-2 text-xs font-bold ring-1 ring-line outline-none focus:ring-2 focus:ring-swiggy-500"
              >
                <option value="maintenance">Maintain</option>
                <option value="muscle_gain">Muscle Gain</option>
                <option value="fat_loss">Fat Loss</option>
                <option value="recomp">Recomp</option>
              </select>
            </div>
          </section>

          {/* Hostel Appliances & Cook Time */}
          <section className="space-y-3 border-t border-line pt-4">
            <div className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-muted">
              <UtensilsCrossed className="h-3.5 w-3.5 text-instamart-600" />
              Hostel Appliances
            </div>
            <div className="grid grid-cols-3 gap-2">
              {APPLIANCE_OPTIONS.map((app) => {
                const active = state.appliances.includes(app)
                return (
                  <button
                    key={app}
                    type="button"
                    aria-pressed={active}
                    onClick={() => handlers.onToggleAppliance(app)}
                    className={`rounded-xl px-3 py-2 text-xs font-bold capitalize transition ring-1 ${
                      active
                        ? 'bg-instamart-50 text-instamart-700 ring-instamart-500'
                        : 'bg-canvas/70 text-muted ring-line hover:text-ink'
                    }`}
                  >
                    {app}
                  </button>
                )
              })}
            </div>

            <div className="pt-1">
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <span className="inline-flex items-center gap-1.5 font-semibold text-ink">
                  <Clock className="h-3.5 w-3.5 text-swiggy-500" />
                  Max active cook time per meal
                </span>
                <span className="font-bold text-swiggy-600 tabular-nums">
                  {state.maxCookMinutes} min
                </span>
              </div>
              <input
                type="range"
                min="0"
                max="45"
                step="5"
                value={state.maxCookMinutes}
                onChange={(e) => handlers.setMaxCookMinutes(e.target.value)}
                className="swiggy-range w-full"
              />
            </div>

            <label className="flex cursor-pointer items-center justify-between rounded-xl bg-canvas/70 px-3.5 py-2.5 text-xs font-bold text-ink ring-1 ring-line">
              <span>Allow Swiggy Food top-up bowls</span>
              <input
                type="checkbox"
                checked={state.allowFoodTopup}
                onChange={(e) => handlers.setAllowFoodTopup(e.target.checked)}
                className="h-4 w-4 accent-swiggy-500"
              />
            </label>
          </section>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-5 py-3.5">
          <button
            type="button"
            onClick={onResetProfile}
            className="inline-flex items-center gap-1.5 rounded-2xl bg-canvas px-3.5 py-2.5 text-xs font-bold text-stone-700 ring-1 ring-line hover:bg-stone-200"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reset Demo
          </button>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-2xl bg-white px-4 py-2.5 text-xs font-bold text-muted ring-1 ring-line hover:bg-canvas hover:text-ink"
            >
              Close
            </button>
            <button
              type="button"
              disabled={!validation.valid || savingProfile}
              onClick={onSaveProfile}
              className="inline-flex items-center gap-1.5 rounded-2xl bg-ink px-4 py-2.5 text-xs font-bold text-white hover:bg-ink/90 active:scale-[0.99] disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              {savingProfile
                ? 'Saving…'
                : isProfileSignedIn
                  ? 'Save Profile'
                  : 'Save Guest Draft'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
