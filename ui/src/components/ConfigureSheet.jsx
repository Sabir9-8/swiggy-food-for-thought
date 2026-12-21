import React, { useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  Clock,
  Sparkles,
  UtensilsCrossed,
  Wallet,
  X,
} from 'lucide-react'
import { DIET_OPTIONS, ALLERGY_OPTIONS, PG_PRESET_OPTIONS } from './PlannerPanel.jsx'
import { DietDot } from './IconsAndBadges.jsx'
import { SlidingTabs } from './MotionPrimitives.jsx'

const APPLIANCE_OPTIONS = ['kettle', 'induction', 'pan', 'pot', 'fridge', 'microwave']

const STEPS = [
  { id: 'budget', label: 'Budget & PG' },
  { id: 'diet', label: 'Diet' },
  { id: 'kitchen', label: 'Body & Kitchen' },
]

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
  const [step, setStep] = useState('budget')
  const selectedPg = PG_PRESET_OPTIONS.find((p) => p.id === state.pgPreset) || PG_PRESET_OPTIONS[0]

  const stepIndex = STEPS.findIndex((s) => s.id === step)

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
                    Layer 02 · Setup Studio
                  </span>
                  <h2 className="font-display text-lg font-extrabold text-ink">
                    Tune your Swiggy plan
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

              {/* Step Tabs */}
              <div className="mt-3 flex justify-center">
                <SlidingTabs
                  tabs={STEPS}
                  activeId={step}
                  onChange={setStep}
                  layoutId="configure-step-pill"
                  variant="dark"
                  className="w-full justify-between"
                />
              </div>
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto px-5 py-5">
              {step === 'budget' && (
                  <motion.div
                    key="step-budget"
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.16, ease: 'easeOut' }}
                    className="space-y-6"
                  >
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
                        type="range"
                        min="800"
                        max="3500"
                        step="100"
                        value={Math.min(Math.max(state.weeklyBudget, 800), 3500)}
                        onChange={(e) => handlers.onWeeklyBudgetChange(e.target.value)}
                        className="swiggy-range mb-3.5 w-full"
                      />

                      <div className="grid grid-cols-2 gap-3">
                        <label className="block rounded-xl bg-white px-3 py-2.5 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500">
                          <span className="block text-[10px] font-semibold uppercase text-muted">Weekly (₹)</span>
                          <input
                            type="number"
                            min="400"
                            step="50"
                            value={state.weeklyBudget}
                            onChange={(e) => handlers.onWeeklyBudgetChange(e.target.value)}
                            className="w-full bg-transparent text-base font-extrabold text-ink tabular-nums outline-none"
                          />
                        </label>
                        <label className="block rounded-xl bg-white px-3 py-2.5 ring-1 ring-line focus-within:ring-2 focus-within:ring-swiggy-500">
                          <span className="block text-[10px] font-semibold uppercase text-muted">Monthly (₹)</span>
                          <input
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

                    <section>
                      <div className="mb-2.5 flex items-center justify-between">
                        <span className="text-xs font-bold uppercase tracking-wider text-muted">
                          PG / Hostel Meals Covered
                        </span>
                        {state.pgPreset !== 'none' && (
                          <span className="text-[11px] font-bold text-instamart-600 tabular-nums">
                            -{selectedPg.p}g P · -{selectedPg.kcal} kcal/d
                          </span>
                        )}
                      </div>
                      <div className="grid grid-cols-2 gap-2.5">
                        {PG_PRESET_OPTIONS.map((opt) => {
                          const active = state.pgPreset === opt.id
                          return (
                            <button
                              key={opt.id}
                              type="button"
                              onClick={() => handlers.setPgPreset(opt.id)}
                              className={`rounded-2xl p-3 text-left transition ring-1 ${
                                active
                                  ? 'bg-instamart-50 ring-2 ring-instamart-500 text-instamart-700'
                                  : 'bg-canvas/70 ring-line text-ink hover:bg-white'
                              }`}
                            >
                              <div className="text-xs font-extrabold">{opt.label}</div>
                              <div className="mt-0.5 text-[11px] text-muted">{opt.meta}</div>
                            </button>
                          )
                        })}
                      </div>

                      {state.pgPreset !== 'none' && (
                        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-instamart-50/80 px-3.5 py-2.5 ring-1 ring-instamart-100">
                          <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-bold text-instamart-700">
                            <input
                              type="checkbox"
                              checked={state.pgIncludedInRent}
                              onChange={(e) => handlers.setPgIncludedInRent(e.target.checked)}
                              className="h-4 w-4 accent-instamart-600"
                            />
                            Included in rent (₹0 extra spend)
                          </label>
                          {!state.pgIncludedInRent && (
                            <input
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
                          rows={2}
                          placeholder="e.g., PG gives poha breakfast & dal roti dinner"
                          value={state.pgCustomDesc}
                          onChange={(e) => handlers.setPgCustomDesc(e.target.value)}
                          className="mt-3 w-full rounded-xl bg-canvas px-3 py-2 text-xs ring-1 ring-line outline-none focus:bg-white focus:ring-2 focus:ring-swiggy-500"
                        />
                      )}
                    </section>
                  </motion.div>
                )}

                {step === 'diet' && (
                  <motion.div
                    key="step-diet"
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.16, ease: 'easeOut' }}
                    className="space-y-6"
                  >
                    <section>
                      <div className="mb-3 text-xs font-bold uppercase tracking-wider text-muted">
                        Choose your diet
                      </div>
                      <div className="grid grid-cols-2 gap-2.5">
                        {DIET_OPTIONS.map((opt) => {
                          const active = state.diet === opt.id
                          return (
                            <button
                              key={opt.id}
                              type="button"
                              onClick={() => handlers.setDiet(opt.id)}
                              className={`flex items-center gap-2.5 rounded-2xl p-3.5 text-left transition ring-1 ${
                                active
                                  ? 'bg-swiggy-500 text-white shadow-glow ring-swiggy-500'
                                  : 'bg-canvas/70 text-ink ring-line hover:bg-white'
                              }`}
                            >
                              <span className={active ? 'rounded-[3px] bg-white p-[1px]' : ''}>
                                <DietDot diet={opt.id} />
                              </span>
                              <span className="text-sm font-extrabold">{opt.label}</span>
                            </button>
                          )
                        })}
                      </div>
                    </section>

                    <section>
                      <div className="mb-3 flex items-center justify-between">
                        <span className="text-xs font-bold uppercase tracking-wider text-muted">
                          Allergies to strictly block
                        </span>
                        {state.allergies.length > 0 && (
                          <button
                            type="button"
                            onClick={() => handlers.setAllergies([])}
                            className="text-xs font-bold text-swiggy-600 hover:underline"
                          >
                            Clear all
                          </button>
                        )}
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {ALLERGY_OPTIONS.map((a) => {
                          const active = state.allergies.includes(a.id)
                          return (
                            <button
                              key={a.id}
                              type="button"
                              onClick={() => handlers.onToggleAllergy(a.id)}
                              className={`rounded-full px-4 py-2 text-xs font-bold transition ring-1 ${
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
                    </section>
                  </motion.div>
                )}

                {step === 'kitchen' && (
                  <motion.div
                    key="step-kitchen"
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.16, ease: 'easeOut' }}
                    className="space-y-6"
                  >
                    <section className="space-y-3">
                      <div className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-muted">
                        <Activity className="h-3.5 w-3.5 text-swiggy-500" />
                        Body Stats (Optional — BMI Calibrated)
                      </div>
                      <div className="grid grid-cols-3 gap-2.5">
                        <input
                          type="number"
                          placeholder="Height cm"
                          value={state.heightCm}
                          onChange={(e) => handlers.setHeightCm(e.target.value)}
                          className="rounded-xl bg-canvas px-3 py-2.5 text-sm font-bold tabular-nums ring-1 ring-line outline-none focus:bg-white focus:ring-2 focus:ring-swiggy-500"
                        />
                        <input
                          type="number"
                          placeholder="Weight kg"
                          value={state.weightKg}
                          onChange={(e) => handlers.setWeightKg(e.target.value)}
                          className="rounded-xl bg-canvas px-3 py-2.5 text-sm font-bold tabular-nums ring-1 ring-line outline-none focus:bg-white focus:ring-2 focus:ring-swiggy-500"
                        />
                        <input
                          type="number"
                          placeholder="Age"
                          value={state.age}
                          onChange={(e) => handlers.setAge(e.target.value)}
                          className="rounded-xl bg-canvas px-3 py-2.5 text-sm font-bold tabular-nums ring-1 ring-line outline-none focus:bg-white focus:ring-2 focus:ring-swiggy-500"
                        />
                      </div>
                      <div className="grid grid-cols-3 gap-2.5">
                        <select
                          value={state.sex}
                          onChange={(e) => handlers.setSex(e.target.value)}
                          className="rounded-xl bg-canvas px-3 py-2.5 text-xs font-bold ring-1 ring-line"
                        >
                          <option value="male">Male</option>
                          <option value="female">Female</option>
                          <option value="other">Other</option>
                        </select>
                        <select
                          value={state.activityLevel}
                          onChange={(e) => handlers.setActivityLevel(e.target.value)}
                          className="rounded-xl bg-canvas px-3 py-2.5 text-xs font-bold ring-1 ring-line"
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
                          className="rounded-xl bg-canvas px-3 py-2.5 text-xs font-bold ring-1 ring-line"
                        >
                          <option value="maintenance">Maintain</option>
                          <option value="muscle_gain">Muscle Gain</option>
                          <option value="fat_loss">Fat Loss</option>
                          <option value="recomp">Recomp</option>
                        </select>
                      </div>
                    </section>

                    <section className="space-y-3">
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
                              onClick={() => handlers.onToggleAppliance(app)}
                              className={`rounded-xl px-3 py-2.5 text-xs font-bold capitalize transition ring-1 ${
                                active
                                  ? 'bg-instamart-50 text-instamart-700 ring-2 ring-instamart-500'
                                  : 'bg-canvas text-muted ring-line hover:text-ink'
                              }`}
                            >
                              {app}
                            </button>
                          )
                        })}
                      </div>

                      <div className="pt-2">
                        <div className="mb-1.5 flex items-center justify-between text-xs">
                          <span className="inline-flex items-center gap-1.5 font-bold text-ink">
                            <Clock className="h-3.5 w-3.5 text-swiggy-500" />
                            Max cook time per meal
                          </span>
                          <span className="font-extrabold text-swiggy-600 tabular-nums">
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

                      <label className="flex cursor-pointer items-center justify-between rounded-xl bg-canvas px-4 py-3 text-xs font-bold text-ink ring-1 ring-line">
                        <span>Allow Swiggy Food top-up bowls</span>
                        <input
                          type="checkbox"
                          checked={state.allowFoodTopup}
                          onChange={(e) => handlers.setAllowFoodTopup(e.target.checked)}
                          className="h-4 w-4 accent-swiggy-500"
                        />
                      </label>
                    </section>
                  </motion.div>
                )}
            </div>

            {/* Footer Actions */}
            <div className="flex items-center gap-2.5 border-t border-line bg-canvas/40 px-5 py-4 pb-safe">
              {stepIndex > 0 && (
                <button
                  type="button"
                  onClick={() => setStep(STEPS[stepIndex - 1].id)}
                  className="inline-flex h-12 items-center gap-1 rounded-2xl bg-white px-4 text-xs font-bold text-ink ring-1 ring-line hover:bg-canvas"
                >
                  <ArrowLeft className="h-4 w-4" />
                  Back
                </button>
              )}
              {stepIndex < STEPS.length - 1 ? (
                <button
                  type="button"
                  onClick={() => setStep(STEPS[stepIndex + 1].id)}
                  className="inline-flex h-12 flex-1 items-center justify-center gap-2 rounded-2xl bg-ink px-5 text-sm font-bold text-white hover:bg-ink/90"
                >
                  Next: {STEPS[stepIndex + 1].label}
                  <ArrowRight className="h-4 w-4" />
                </button>
              ) : null}
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onSubmit()
                }}
                disabled={loadingPlan}
                className={`btn-sheen inline-flex h-12 items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-swiggy-500 to-swiggy-600 px-5 text-sm font-extrabold text-white shadow-glow transition hover:brightness-105 disabled:opacity-60 ${
                  stepIndex === STEPS.length - 1 ? 'flex-1' : ''
                }`}
              >
                <Sparkles className="h-4 w-4" />
                {needsAuth ? 'Connect' : 'Build Plan'}
              </button>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
