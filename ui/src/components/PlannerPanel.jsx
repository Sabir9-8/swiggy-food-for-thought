import React from 'react'
import {
  ChevronDown,
  SlidersHorizontal,
  Sparkles,
  Wallet,
} from 'lucide-react'
import { DietDot } from './IconsAndBadges.jsx'

export const DIET_OPTIONS = [
  { id: 'non_veg', label: 'Non-Veg' },
  { id: 'egg', label: 'Eggetarian' },
  { id: 'veg', label: 'Pure Veg' },
  { id: 'vegan', label: 'Vegan' },
  { id: 'jain', label: 'Jain' },
]

export const ALLERGY_OPTIONS = [
  { id: 'dairy', label: 'Dairy' },
  { id: 'egg', label: 'Egg' },
  { id: 'soy', label: 'Soy' },
  { id: 'gluten', label: 'Gluten' },
  { id: 'peanut', label: 'Peanut' },
  { id: 'tree_nuts', label: 'Tree Nuts' },
  { id: 'fish', label: 'Fish' },
]

export const PG_PRESET_OPTIONS = [
  { id: 'none', label: 'No PG', meta: '0g P · 0 kcal', p: 0, kcal: 0 },
  { id: 'breakfast_only', label: 'Breakfast', meta: '-12g P/day', p: 12, kcal: 450 },
  { id: 'dinner_only', label: 'Dinner', meta: '-28g P/day', p: 28, kcal: 700 },
  { id: 'breakfast_and_dinner', label: 'Bfast + Dinner', meta: '-40g P/day', p: 40, kcal: 1150 },
  { id: 'custom', label: 'Custom', meta: 'Your menu', p: 20, kcal: 600 },
]

export default function PlannerPanel({
  state,
  handlers,
  loadingPlan,
  canSubmit = true,
  requireAuthHint = false,
}) {
  const {
    weeklyBudget,
    monthlyBudget,
    diet,
    allergies,
    pgPreset,
    pgIncludedInRent,
    pgWeeklyFee,
    showCustomize,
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
  } = state

  const selectedPg = PG_PRESET_OPTIONS.find((p) => p.id === pgPreset) || PG_PRESET_OPTIONS[0]

  return (
    <form
      id="planner-form"
      onSubmit={handlers.onSubmit}
      className="rounded-3xl bg-white p-5 shadow-card ring-1 ring-line/80"
    >
      <div className="mb-5 flex items-start justify-between gap-3">
        <div>
          <span className="inline-flex items-center gap-1 rounded-full bg-swiggy-50 px-2.5 py-0.5 text-[11px] font-bold text-swiggy-700">
            3-Tap Quick Start
          </span>
          <h2 className="mt-1.5 font-display text-lg font-extrabold tracking-tight text-ink">
            Plan your month smartly
          </h2>
          <p className="text-xs text-muted">
            Monthly-first bulk pricing split into 4 shelf-life-safe weekly orders.
          </p>
        </div>
      </div>

      <div className="space-y-5">
        {/* Step 1: Synced Weekly <-> Monthly Budget */}
        <section className="rounded-2xl bg-canvas/80 p-4 ring-1 ring-line">
          <div className="mb-3 flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-muted">
              <Wallet className="h-3.5 w-3.5 text-swiggy-500" />
              1. Budget (Synced)
            </span>
            <span className="text-xs font-extrabold text-swiggy-600 tabular-nums">
              ₹{Number(monthlyBudget || 0).toLocaleString('en-IN')}/mo
            </span>
          </div>

          <input
            type="range"
            min="800"
            max="3500"
            step="100"
            value={Math.min(Math.max(weeklyBudget, 800), 3500)}
            onChange={(e) => handlers.onWeeklyBudgetChange(e.target.value)}
            className="swiggy-range mb-3 w-full"
            aria-label="Weekly budget slider"
          />

          <div className="grid grid-cols-2 gap-2.5">
            <label className="block rounded-xl bg-white px-3 py-2 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500">
              <span className="block text-[10px] font-semibold uppercase tracking-wide text-muted">
                Weekly (₹)
              </span>
              <input
                type="number"
                min="400"
                step="50"
                value={weeklyBudget}
                onChange={(e) => handlers.onWeeklyBudgetChange(e.target.value)}
                className="w-full bg-transparent text-sm font-bold text-ink tabular-nums outline-none"
              />
            </label>
            <label className="block rounded-xl bg-white px-3 py-2 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500">
              <span className="block text-[10px] font-semibold uppercase tracking-wide text-muted">
                Monthly (₹)
              </span>
              <input
                type="number"
                min="1600"
                step="200"
                value={monthlyBudget}
                onChange={(e) => handlers.onMonthlyBudgetChange(e.target.value)}
                className="w-full bg-transparent text-sm font-bold text-ink tabular-nums outline-none"
              />
            </label>
          </div>

          <div className="no-scrollbar mt-3 flex gap-1.5 overflow-x-auto pb-0.5">
            {[1000, 1500, 2000, 2500].map((amt) => (
              <button
                key={amt}
                type="button"
                onClick={() => handlers.onWeeklyBudgetChange(amt)}
                className={`shrink-0 rounded-full px-3 py-1 text-[11px] font-semibold tabular-nums transition ${
                  Number(weeklyBudget) === amt
                    ? 'bg-ink text-white'
                    : 'bg-white text-muted ring-1 ring-line hover:text-ink'
                }`}
              >
                ₹{amt.toLocaleString('en-IN')}/wk
              </button>
            ))}
          </div>
        </section>

        {/* Step 2: Diet & Allergies */}
        <section>
          <div className="mb-2.5 text-xs font-bold uppercase tracking-wider text-muted">
            2. Diet Preference
          </div>
          <div className="no-scrollbar flex gap-2 overflow-x-auto pb-1">
            {DIET_OPTIONS.map((opt) => {
              const active = diet === opt.id
              return (
                <button
                  key={opt.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => handlers.setDiet(opt.id)}
                  className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-3.5 py-2 text-xs font-bold transition ${
                    active
                      ? 'bg-swiggy-500 text-white shadow-glow'
                      : 'bg-canvas text-ink ring-1 ring-line hover:bg-white'
                  }`}
                >
                  <span className={active ? 'rounded-[3px] bg-white p-[1px]' : ''}>
                    <DietDot diet={opt.id} />
                  </span>
                  {opt.label}
                </button>
              )
            })}
          </div>

          <div className="mt-3 flex items-center justify-between">
            <span className="text-[11px] font-semibold text-muted">Exclude allergens</span>
            {allergies.length > 0 && (
              <button
                type="button"
                onClick={() => handlers.setAllergies([])}
                className="text-[11px] font-semibold text-swiggy-600 hover:underline"
              >
                Clear ({allergies.length})
              </button>
            )}
          </div>
          <div className="no-scrollbar mt-1.5 flex gap-1.5 overflow-x-auto pb-0.5">
            {ALLERGY_OPTIONS.map((a) => {
              const active = allergies.includes(a.id)
              return (
                <button
                  key={a.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => handlers.onToggleAllergy(a.id)}
                  className={`shrink-0 rounded-full px-3 py-1 text-[11px] font-semibold transition ${
                    active
                      ? 'bg-rose-600 text-white shadow-sm'
                      : 'bg-white text-muted ring-1 ring-line hover:ring-rose-200 hover:text-rose-700'
                  }`}
                >
                  No {a.label}
                </button>
              )
            })}
          </div>
        </section>

        {/* Step 3: PG Meal Preset */}
        <section>
          <div className="mb-2.5 flex items-center justify-between">
            <span className="text-xs font-bold uppercase tracking-wider text-muted">
              3. PG / Hostel Meals
            </span>
            {pgPreset !== 'none' && (
              <span className="text-[11px] font-semibold text-instamart-600 tabular-nums">
                -{selectedPg.p}g P · -{selectedPg.kcal} kcal/day
              </span>
            )}
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-2">
            {PG_PRESET_OPTIONS.map((opt) => {
              const active = pgPreset === opt.id
              return (
                <button
                  key={opt.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => handlers.setPgPreset(opt.id)}
                  className={`rounded-2xl p-2.5 text-left transition ring-1 ${
                    active
                      ? 'bg-instamart-50 ring-instamart-500 text-instamart-700'
                      : 'bg-canvas/70 ring-line text-ink hover:bg-white'
                  }`}
                >
                  <div className="text-xs font-bold leading-tight">{opt.label}</div>
                  <div className={`mt-0.5 text-[10px] tabular-nums ${active ? 'text-instamart-600 font-semibold' : 'text-muted'}`}>
                    {opt.meta}
                  </div>
                </button>
              )
            })}
          </div>

          {pgPreset !== 'none' && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-instamart-50/70 px-3 py-2.5 ring-1 ring-instamart-100">
              <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-semibold text-instamart-700">
                <input
                  type="checkbox"
                  checked={pgIncludedInRent}
                  onChange={(e) => handlers.setPgIncludedInRent(e.target.checked)}
                  className="h-4 w-4 rounded border-instamart-500 accent-instamart-600"
                />
                Included in rent (₹0 extra)
              </label>
              {!pgIncludedInRent && (
                <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink">
                  <span className="text-muted">₹/wk</span>
                  <input
                    type="number"
                    min="0"
                    value={pgWeeklyFee}
                    onChange={(e) => handlers.setPgWeeklyFee(e.target.value)}
                    className="w-20 rounded-lg bg-white px-2 py-1 text-right text-xs font-bold tabular-nums ring-1 ring-instamart-100 outline-none focus:ring-2 focus:ring-instamart-500"
                  />
                </label>
              )}
            </div>
          )}

          {pgPreset === 'custom' && (
            <textarea
              rows={2}
              placeholder="e.g., PG serves poha breakfast and dal roti dinner with egg curry twice a week"
              value={pgCustomDesc}
              onChange={(e) => handlers.setPgCustomDesc(e.target.value)}
              className="mt-2.5 w-full rounded-xl bg-canvas px-3 py-2 text-xs text-ink ring-1 ring-line outline-none focus:bg-white focus:ring-2 focus:ring-swiggy-500"
            />
          )}
        </section>

        {/* Profile & Kitchen Shortcut (opens full ProfileSheet!) */}
        <section className="border-t border-line pt-4">
          <button
            type="button"
            onClick={handlers.onOpenProfile}
            className="flex w-full items-center justify-between rounded-2xl bg-canvas/70 px-3.5 py-2.5 text-left transition ring-1 ring-line hover:bg-white hover:ring-swiggy-200"
          >
            <div>
              <div className="inline-flex items-center gap-1.5 text-xs font-bold text-ink">
                <SlidersHorizontal className="h-3.5 w-3.5 text-swiggy-500" />
                BMI, Appliances & Cook Time
              </div>
              <div className="mt-0.5 text-[11px] text-muted tabular-nums">
                {heightCm && weightKg ? `${heightCm}cm · ${weightKg}kg` : 'Smart student defaults'} ·{' '}
                {appliances.length} appliances · ≤{maxCookMinutes}m
              </div>
            </div>
            <ChevronDown className="h-4 w-4 -rotate-90 text-muted" />
          </button>
        </section>

        {/* Primary CTA (visible cleanly on both mobile & desktop) */}
        <button
          type="submit"
          disabled={loadingPlan || !canSubmit}
          className="flex w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-swiggy-500 to-swiggy-600 px-5 py-3.5 text-sm font-bold text-white shadow-glow transition hover:brightness-105 active:scale-[0.99] disabled:opacity-60"
        >
          <Sparkles className="h-4 w-4" />
          {loadingPlan
            ? 'Building 7×3 Plan + Fetching Live SKUs…'
            : requireAuthHint
              ? 'Connect Swiggy to Plan'
              : 'Build My Meal Plan'}
        </button>

        <p className="text-center text-[11px] text-muted">
          Stops safely at cart sync & read-back · never auto-places real orders.
        </p>
      </div>
    </form>
  )
}
