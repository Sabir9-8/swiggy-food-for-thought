import React, { useMemo } from 'react'
import {
  Activity,
  Clock,
  LogOut,
  ShieldCheck,
  Sparkles,
  UserRound,
  UtensilsCrossed,
  X,
} from 'lucide-react'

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
  state,
  handlers,
  onConnect,
  onDisconnect,
}) {
  const bmi = useMemo(
    () => computeQuickBMI(state.heightCm, state.weightKg),
    [state.heightCm, state.weightKg],
  )

  if (!open) return null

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

          {/* BMI & Goals */}
          <section className="space-y-3">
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

        <div className="border-t border-line px-5 py-3.5">
          <button
            type="button"
            onClick={onClose}
            className="w-full rounded-2xl bg-ink px-4 py-3 text-xs font-bold text-white hover:bg-ink/90 active:scale-[0.99]"
          >
            Save & Return to Planner
          </button>
        </div>
      </div>
    </div>
  )
}
