import React, { useEffect } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Activity,
  Sparkles,
  UserRound,
  UtensilsCrossed,
  Wallet,
  X,
} from 'lucide-react'
import { DIET_OPTIONS, PG_PRESET_OPTIONS } from './PlannerPanel.jsx'
import { DietDot } from './IconsAndBadges.jsx'

export default function ConfigureSheet({
  open,
  onClose,
  plannerEngine,
  setPlannerEngine,
  state,
  handlers,
  loadingPlan,
  needsAuth,
  onSubmit,
}) {
  const selectedPg = PG_PRESET_OPTIONS.find((p) => p.id === state.pgPreset) || PG_PRESET_OPTIONS[0]
  const dietLabel = DIET_OPTIONS.find((d) => d.id === state.diet)?.label || state.diet

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  return (
    <AnimatePresence>
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-end sm:items-stretch"
          role="dialog"
          aria-modal="true"
          aria-label="Configure meal plan"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="absolute inset-0 bg-ink/45 backdrop-blur-[2px]"
          />

          <motion.div
            initial={{ x: '100%', opacity: 0.9 }}
            animate={{ x: 0, opacity: 1 }}
            exit={{ x: '100%', opacity: 0.9 }}
            transition={{ type: 'spring', stiffness: 360, damping: 34 }}
            className="relative z-10 flex h-[92vh] w-full flex-col rounded-t-3xl bg-white shadow-2xl sm:h-full sm:max-w-lg sm:rounded-none sm:rounded-l-3xl"
          >
            {/* Header */}
            <div className="border-b border-line px-5 pt-4 pb-3.5">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <span className="text-[10px] font-extrabold uppercase tracking-widest text-swiggy-500">
                    Layer 02 · Run Setup
                  </span>
                  <h2 className="font-display text-lg font-extrabold text-ink">
                    Budget & Planner Mode
                  </h2>
                </div>
                <button
                  type="button"
                  onClick={onClose}
                  className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-canvas text-muted hover:bg-stone-200 hover:text-ink"
                  aria-label="Close setup drawer"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              {/* Engine Switch */}
              <div className="mt-3 grid grid-cols-2 gap-1.5 rounded-2xl bg-canvas p-1">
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
            </div>

            {/* Body: Budget + Active Saved Profile Snapshot */}
            <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5">
              <section className="rounded-2xl bg-canvas/80 p-4 ring-1 ring-line">
                <div className="mb-3 flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-muted">
                    <Wallet className="h-3.5 w-3.5 text-swiggy-500" />
                    Weekly / Monthly Budget
                  </span>
                  <span className="font-display text-sm font-extrabold text-swiggy-600 tabular-nums">
                    ₹{Number(state.monthlyBudget || 0).toLocaleString('en-IN')}/mo
                  </span>
                </div>

                <input
                  id="configure_budget_slider"
                  name="weekly_budget_slider"
                  aria-label="Weekly food budget slider"
                  type="range"
                  min="800"
                  max="3500"
                  step="100"
                  value={Math.min(Math.max(state.weeklyBudget, 800), 3500)}
                  onChange={(e) => handlers.onWeeklyBudgetChange(e.target.value)}
                  className="swiggy-range mb-3.5 w-full"
                />

                <div className="grid grid-cols-2 gap-3">
                  <label
                    htmlFor="configure_weekly_budget"
                    className="block rounded-xl bg-white px-3 py-2.5 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500"
                  >
                    <span className="block text-[10px] font-semibold uppercase text-muted">Weekly (₹)</span>
                    <input
                      id="configure_weekly_budget"
                      name="weekly_budget_inr"
                      type="number"
                      min="400"
                      step="50"
                      value={state.weeklyBudget}
                      onChange={(e) => handlers.onWeeklyBudgetChange(e.target.value)}
                      className="w-full bg-transparent text-base font-extrabold text-ink tabular-nums outline-none"
                    />
                  </label>
                  <label
                    htmlFor="configure_monthly_budget"
                    className="block rounded-xl bg-white px-3 py-2.5 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500"
                  >
                    <span className="block text-[10px] font-semibold uppercase text-muted">Monthly (₹)</span>
                    <input
                      id="configure_monthly_budget"
                      name="monthly_budget_inr"
                      type="number"
                      min="1600"
                      step="200"
                      value={state.monthlyBudget}
                      onChange={(e) => handlers.onMonthlyBudgetChange(e.target.value)}
                      className="w-full bg-transparent text-base font-extrabold text-ink tabular-nums outline-none"
                    />
                  </label>
                </div>

                <div className="mt-3 flex flex-wrap gap-2">
                  {[1000, 1200, 1500, 2000, 2500].map((amt) => (
                    <button
                      key={amt}
                      type="button"
                      onClick={() => handlers.onWeeklyBudgetChange(amt)}
                      className={`rounded-full px-3.5 py-1.5 text-xs font-bold tabular-nums transition ${
                        Number(state.weeklyBudget) === amt
                          ? 'bg-ink text-white'
                          : 'bg-white text-muted ring-1 ring-line hover:text-ink'
                      }`}
                    >
                      ₹{amt.toLocaleString('en-IN')}/wk
                    </button>
                  ))}
                </div>
              </section>

              {/* Read-Only Active Profile Summary (Always Used) */}
              <section className="space-y-3 rounded-2xl bg-white p-4 ring-1 ring-line shadow-xs">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-muted">
                    <UserRound className="h-3.5 w-3.5 text-swiggy-500" />
                    Using Saved Profile
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      onClose()
                      handlers.onOpenProfile()
                    }}
                    className="rounded-lg bg-swiggy-50 px-2.5 py-1 text-[11px] font-bold text-swiggy-700 ring-1 ring-swiggy-200 hover:bg-swiggy-100"
                  >
                    Edit in Profile
                  </button>
                </div>

                <div className="space-y-2 text-xs">
                  <div className="flex items-center justify-between gap-2 rounded-xl bg-canvas/70 px-3 py-2">
                    <span className="font-semibold text-muted">Diet & Allergies</span>
                    <span className="inline-flex items-center gap-1.5 font-bold text-ink">
                      <DietDot diet={state.diet} />
                      {dietLabel}
                      {state.allergies?.length > 0 ? ` · No ${state.allergies.join(', ')}` : ''}
                    </span>
                  </div>

                  <div className="flex items-center justify-between gap-2 rounded-xl bg-canvas/70 px-3 py-2">
                    <span className="font-semibold text-muted">PG / Hostel Meals</span>
                    <span className="font-bold text-instamart-700 tabular-nums">
                      {selectedPg.label}
                      {state.pgPreset !== 'none'
                        ? ` (-${selectedPg.p}g P · ${
                            state.pgIncludedInRent ? 'in rent' : `₹${state.pgWeeklyFee || 0}/wk`
                          })`
                        : ''}
                    </span>
                  </div>

                  <div className="flex items-center justify-between gap-2 rounded-xl bg-canvas/70 px-3 py-2">
                    <span className="inline-flex items-center gap-1 font-semibold text-muted">
                      <Activity className="h-3.5 w-3.5 text-swiggy-500" />
                      Body & Goal
                    </span>
                    <span className="font-bold text-ink capitalize">
                      {state.heightCm && state.weightKg
                        ? `${state.heightCm}cm · ${state.weightKg}kg`
                        : 'Smart Default'}
                      {state.age ? ` · ${state.age}y` : ''} · {String(state.goal || '').replace(/_/g, ' ')}
                    </span>
                  </div>

                  <div className="flex items-center justify-between gap-2 rounded-xl bg-canvas/70 px-3 py-2">
                    <span className="inline-flex items-center gap-1 font-semibold text-muted">
                      <UtensilsCrossed className="h-3.5 w-3.5 text-instamart-600" />
                      Kitchen
                    </span>
                    <span className="max-w-[60%] truncate text-right font-bold text-ink capitalize">
                      {state.appliances?.length ? state.appliances.join(', ') : 'No cooking'} · ≤{state.maxCookMinutes}m
                    </span>
                  </div>
                </div>
              </section>
            </div>

            {/* Footer Actions */}
            <div className="flex items-center gap-2.5 border-t border-line bg-canvas/40 px-5 py-4 pb-safe">
              <button
                type="button"
                onClick={onClose}
                className="inline-flex h-12 items-center rounded-2xl bg-white px-4 text-xs font-bold text-ink ring-1 ring-line hover:bg-canvas"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onSubmit()
                }}
                disabled={loadingPlan}
                className="btn-sheen inline-flex h-12 flex-1 items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-swiggy-500 to-swiggy-600 px-5 text-sm font-extrabold text-white shadow-glow transition hover:brightness-105 disabled:opacity-60"
              >
                <Sparkles className="h-4 w-4" />
                {needsAuth ? 'Connect' : 'Build Plan with Saved Profile'}
              </button>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
