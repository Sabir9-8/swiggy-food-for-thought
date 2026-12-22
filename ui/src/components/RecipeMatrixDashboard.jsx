import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Bell,
  CheckCircle2,
  Clock,
  Flame,
  Info,
  Leaf,
  Lock,
  Minus,
  Package,
  Pin,
  Plus,
  RefreshCw,
  ShieldCheck,
  ShoppingCart,
  Star,
  UtensilsCrossed,
  X,
  XCircle,
} from 'lucide-react'
import {
  FoodEstimatePill,
  MacroRing,
  RecoveryBadge,
  RecoverySummaryRibbon,
  RolePill,
  StorageBadge,
  SwapDiffPopover,
  SyncBadge,
  TelemetryChip,
} from './IconsAndBadges.jsx'

const DAYS_ORDER = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
const SLOTS_ORDER = ['breakfast', 'lunch', 'dinner']

const REBALANCE_LABELS = {
  balanced: 'Within ±10%',
  below_band_no_upgrade_without_overshoot: 'Under budget (P safe)',
  above_band_no_cheaper_swap: 'Slightly over',
  below_band: 'Under budget',
  above_band: 'Over budget',
  pg_only: 'PG covered',
}

function classifyAlert(message) {
  const low = String(message || '').toLowerCase()
  if (
    low.includes('exceeds') ||
    low.includes('hard budget cap') ||
    low.includes('0 live skus') ||
    low.includes('rate limit')
  ) {
    return { severity: 'critical', label: 'Budget', icon: 'alert' }
  }
  if (
    low.includes('you need at home') ||
    low.includes('already provided by pg') ||
    low.includes('custom pg plan:')
  ) {
    return { severity: 'info', label: low.includes('pg') ? 'PG Covered' : 'Pantry', icon: 'info' }
  }
  if (low.includes('below 90%') || low.includes('budget floor') || low.includes('protein')) {
    return { severity: 'warning', label: 'Nutrition', icon: 'alert' }
  }
  if (low.includes('assumption') || low.includes('estimate')) {
    return { severity: 'info', label: 'Note', icon: 'info' }
  }
  return { severity: 'warning', label: 'Heads up', icon: 'alert' }
}

function StockBadge({ status }) {
  if (status === 'in_stock') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-instamart-50 px-2 py-0.5 text-[10px] font-bold text-instamart-700 ring-1 ring-instamart-100">
        <CheckCircle2 className="h-3 w-3" /> In Stock
      </span>
    )
  }
  if (status === 'substituted') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-800 ring-1 ring-amber-200">
        <RefreshCw className="h-3 w-3" /> Substituted
      </span>
    )
  }
  if (status === 'out_of_stock') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-[10px] font-bold text-rose-700 ring-1 ring-rose-200">
        <XCircle className="h-3 w-3" /> Out of Stock
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-stone-100 px-2 py-0.5 text-[10px] font-bold text-stone-700 ring-1 ring-stone-200">
      <AlertTriangle className="h-3 w-3" /> Unmatched
    </span>
  )
}

function SlotCard({ entry, loadingSlotKey, onRerollSlot }) {
  const key = `${entry.day}:${entry.slot}`
  const isSpinning = loadingSlotKey === key

  if (entry.is_pg_covered) {
    return (
      <div className="flex h-full flex-col justify-between rounded-2xl bg-instamart-50/80 p-3 ring-1 ring-instamart-100">
        <div>
          <div className="flex items-center justify-between gap-1.5">
            <span className="text-[10px] font-extrabold uppercase tracking-wider text-instamart-700">
              {entry.slot}
            </span>
            <span className="rounded-full bg-instamart-600 px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-white">
              PG · {entry.pg_extra_cost_inr === 0 ? '₹0' : `₹${Math.round(entry.pg_extra_cost_inr)}`}
            </span>
          </div>
          <div className="mt-1.5 font-display text-xs font-bold leading-snug text-instamart-700">
            {entry.title}
          </div>
          <p className="mt-1 text-[10px] leading-snug text-instamart-700/80">
            Baseline subtracted from weekly gap
          </p>
        </div>
        <div className="mt-2.5 flex flex-wrap gap-1.5 text-[10px] font-semibold text-instamart-700 tabular-nums">
          <span>{Math.round(entry.calories_kcal)} kcal</span>
          <span>•</span>
          <span>{Math.round(entry.protein_g)}g P</span>
          <span>•</span>
          <span>{Math.round(entry.fiber_g)}g F</span>
        </div>
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col justify-between rounded-2xl bg-white p-3 ring-1 ring-line transition hover:shadow-cardHover hover:ring-swiggy-200">
      <div>
        <div className="flex items-center justify-between gap-1.5">
          <span className="text-[10px] font-extrabold uppercase tracking-wider text-muted">
            {entry.slot}
          </span>
          <span className="inline-flex items-center gap-0.5 text-[10px] font-semibold text-muted tabular-nums">
            <Clock className="h-2.5 w-2.5" />
            {entry.active_cook_minutes === 0 ? '0m' : `${entry.active_cook_minutes}m`}
          </span>
        </div>
        <div className="mt-1 font-display text-xs font-bold leading-snug text-ink">
          {entry.title}
        </div>
        {(entry.recovery_status === 'food_fallback' ||
          entry.recovery_status === 'rerolled' ||
          entry.recovery_status === 'substituted') && (
          <div className="mt-1.5 flex flex-wrap items-center gap-1">
            <RecoveryBadge status={entry.recovery_status} title={entry.recovery_note || ''} />
          </div>
        )}
        <div className="mt-1.5 flex flex-wrap gap-1 text-[10px] font-semibold tabular-nums">
          <span className="rounded-md bg-swiggy-50 px-1.5 py-0.5 text-swiggy-700">
            {Math.round(entry.calories_kcal)} kcal
          </span>
          <span className="rounded-md bg-instamart-50 px-1.5 py-0.5 text-instamart-700">
            {Math.round(entry.protein_g)}g P
          </span>
          <span className="rounded-md bg-canvas px-1.5 py-0.5 text-muted">
            {Math.round(entry.fiber_g)}g F
          </span>
        </div>
      </div>

      <div className="mt-2.5 flex items-center justify-between border-t border-line/70 pt-2">
        <span className="text-[11px] font-extrabold text-ink tabular-nums">
          ₹{Math.round(entry.est_cost_inr)}
        </span>
        <button
          type="button"
          onClick={() => onRerollSlot(entry.day, entry.slot, entry.recipe_id)}
          disabled={isSpinning}
          className="inline-flex items-center gap-1 rounded-lg bg-canvas px-2 py-1 text-[10px] font-bold text-ink transition hover:bg-swiggy-50 hover:text-swiggy-700 active:scale-95 disabled:opacity-50"
        >
          <RefreshCw className={`h-2.5 w-2.5 ${isSpinning ? 'animate-spin text-swiggy-500' : ''}`} />
          Reroll
        </button>
      </div>
    </div>
  )
}

export default function RecipeMatrixDashboard({
  plan,
  cartPreview,
  horizon,
  setHorizon,
  subTab: controlledSubTab,
  setSubTab: setControlledSubTab,
  loadingPreview,
  loadingSlotKey,
  loadingSync,
  syncMap,
  syncSummary,
  essentialQtyMap = {},
  liveCartTotal,
  liveCartCount,
  onUpdateEssentialQty,
  onAddAllEssentials,
  onClearAllEssentials,
  onRerollSlot,
  onPreviewCart,
  onOpenCartDrawer,
  onFillCartFromRecipes,
}) {
  const [localSubTab, setLocalSubTab] = useState('matrix')
  const [selectedDay, setSelectedDay] = useState('all')
  const [pinnedBomIds, setPinnedBomIds] = useState(() => new Set())
  const [alertsOpen, setAlertsOpen] = useState(false)
  const [seenAlertsKey, setSeenAlertsKey] = useState('')
  const alertsRef = useRef(null)
  const subTab = controlledSubTab || localSubTab
  const setSubTab = setControlledSubTab || setLocalSubTab

  const warningItems = useMemo(() => {
    const raw = plan?.warnings || []
    return raw.map((text, idx) => ({ id: `${idx}-${text.slice(0, 24)}`, text, ...classifyAlert(text) }))
  }, [plan?.warnings])
  const alertsKey = useMemo(() => (plan?.warnings || []).join('||'), [plan?.warnings])
  const hasUnreadAlerts = warningItems.length > 0 && seenAlertsKey !== alertsKey
  const criticalAlertCount = useMemo(
    () => warningItems.filter((a) => a.severity === 'critical').length,
    [warningItems],
  )

  useEffect(() => {
    if (!alertsOpen) return undefined
    function handlePointerDown(e) {
      if (alertsRef.current && !alertsRef.current.contains(e.target)) {
        setAlertsOpen(false)
      }
    }
    function handleKeyDown(e) {
      if (e.key === 'Escape') setAlertsOpen(false)
    }
    document.addEventListener('mousedown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [alertsOpen])

  function togglePinBom(bomId) {
    setPinnedBomIds((prev) => {
      const next = new Set(prev)
      if (next.has(bomId)) next.delete(bomId)
      else next.add(bomId)
      return next
    })
  }

  const matrixByDay = useMemo(() => {
    const map = {}
    for (const day of DAYS_ORDER) map[day] = {}
    for (const entry of plan?.meal_matrix || []) {
      if (!map[entry.day]) map[entry.day] = {}
      map[entry.day][entry.slot] = entry
    }
    return map
  }, [plan])

  if (!plan) return null

  const coveredCount = (plan.meal_matrix || []).filter((e) => e.is_pg_covered).length
  const calPct = Math.round(plan.calories_pct || 0)
  const protPct = Math.round(plan.protein_pct || 0)
  const fibPct = Math.round(plan.fiber_pct || 0)

  const essentialBoms = (plan.bom_items || []).filter((b) => b.is_essential)
  const nonEssBulk = (plan.bulk_bom_items || []).filter((b) => !b.is_essential)
  const nonEssPerish = (plan.perishable_bom_items || []).filter((b) => !b.is_essential)
  const allEssentialsSum = essentialBoms.reduce(
    (s, b) => s + (b.matched_sku?.unit_price_inr || b.est_weekly_cost_inr || 0),
    0,
  )
  const activeEssentialSum = essentialBoms.reduce((s, b) => {
    const q = essentialQtyMap[b.bom_id] || 0
    return s + q * (b.matched_sku?.unit_price_inr || b.est_weekly_cost_inr || 0)
  }, 0)
  const allEssentialsSelected =
    essentialBoms.length > 0 && essentialBoms.every((b) => (essentialQtyMap[b.bom_id] || 0) > 0)

  const displayPreviewTotal =
    liveCartTotal !== undefined ? liveCartTotal : cartPreview?.total_cost_inr || 0
  const displayPreviewCount =
    liveCartCount !== undefined ? liveCartCount : cartPreview?.items?.length || 0
  const previewBudget = cartPreview?.budget_inr || (horizon === 'monthly' ? plan.monthly_budget_inr : plan.weekly_budget_inr)
  const previewWithin =
    previewBudget > 0 && displayPreviewTotal >= previewBudget * 0.9 - 0.01 && displayPreviewTotal <= previewBudget * 1.1 + 0.01

  async function handleOpenPreview() {
    setSubTab('preview')
    await onPreviewCart(horizon)
    if (onOpenCartDrawer) onOpenCartDrawer()
  }

  return (
    <div className="space-y-4 animate-fade-up">
      {/* Hero Satiety Summary Card */}
      <section className="rounded-3xl bg-white p-4 shadow-card ring-1 ring-line/80 sm:p-5">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center">
            <div className="flex items-center gap-3 shrink-0">
              <MacroRing percent={protPct} sublabel="Protein" size={84} />
              <MacroRing percent={calPct} sublabel="Calories" size={84} />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="inline-flex items-center gap-1 rounded-full bg-swiggy-50 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-swiggy-700">
                  Recipe-First → BOM
                </span>
                <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-[10px] font-bold text-amber-900 ring-1 ring-amber-200">
                  Check labels for allergens
                </span>
                {coveredCount > 0 && (
                  <span className="rounded-full bg-instamart-50 px-2.5 py-0.5 text-[10px] font-bold text-instamart-700">
                    {coveredCount}/21 PG slots · {plan.pg_baseline_macros?.included_in_rent ? '₹0 extra' : 'fee deducted'}
                  </span>
                )}
                {warningItems.length > 0 && (
                  <div className="relative" ref={alertsRef}>
                    <button
                      type="button"
                      onClick={() => {
                        setAlertsOpen((prev) => !prev)
                        setSeenAlertsKey(alertsKey)
                      }}
                      aria-expanded={alertsOpen}
                      aria-haspopup="dialog"
                      aria-label={`View ${warningItems.length} plan alerts`}
                      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10px] font-extrabold ring-1 transition ${
                        criticalAlertCount > 0
                          ? 'bg-rose-50 text-rose-700 ring-rose-200 hover:bg-rose-100'
                          : 'bg-amber-50 text-amber-900 ring-amber-200 hover:bg-amber-100'
                      }`}
                    >
                      <span className="relative inline-flex">
                        <Bell className="h-3 w-3" />
                        {hasUnreadAlerts && (
                          <span
                            className={`absolute -right-0.5 -top-0.5 h-1.5 w-1.5 rounded-full ${
                              criticalAlertCount > 0 ? 'bg-rose-600' : 'bg-amber-600'
                            }`}
                          />
                        )}
                      </span>
                      <span>Alerts</span>
                      <span
                        className={`inline-flex h-4 min-w-[16px] items-center justify-center rounded-full px-1 text-[9px] font-extrabold text-white ${
                          criticalAlertCount > 0 ? 'bg-rose-600' : 'bg-amber-600'
                        }`}
                      >
                        {warningItems.length}
                      </span>
                    </button>

                    {alertsOpen && (
                      <div
                        role="dialog"
                        aria-label="Plan alerts"
                        className="absolute left-0 top-full z-40 mt-2 w-[min(90vw,24rem)] overflow-hidden rounded-2xl bg-white shadow-2xl ring-1 ring-line sm:left-0"
                      >
                        <div className="flex items-center justify-between border-b border-line bg-canvas/70 px-3.5 py-2.5">
                          <div className="flex items-center gap-2">
                            <Bell className="h-3.5 w-3.5 text-ink" />
                            <span className="font-display text-xs font-extrabold text-ink">
                              Plan Alerts
                            </span>
                            <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold text-muted ring-1 ring-line">
                              {warningItems.length}
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => setAlertsOpen(false)}
                            className="inline-flex h-6 w-6 items-center justify-center rounded-lg text-muted hover:bg-white hover:text-ink"
                            aria-label="Close alerts"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>

                        <ul className="max-h-72 divide-y divide-line overflow-y-auto">
                          {warningItems.map((alert) => {
                            const isCritical = alert.severity === 'critical'
                            const isInfo = alert.severity === 'info'
                            return (
                              <li
                                key={alert.id}
                                className="flex items-start gap-2.5 px-3.5 py-3 text-xs text-ink"
                              >
                                <span
                                  className={`mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-xl ${
                                    isCritical
                                      ? 'bg-rose-50 text-rose-600'
                                      : isInfo
                                        ? 'bg-sky-50 text-sky-600'
                                        : 'bg-amber-50 text-amber-600'
                                  }`}
                                >
                                  {isInfo ? (
                                    <Info className="h-3.5 w-3.5" />
                                  ) : (
                                    <AlertTriangle className="h-3.5 w-3.5" />
                                  )}
                                </span>
                                <div className="min-w-0 flex-1">
                                  <span
                                    className={`inline-block rounded-full px-1.5 py-0.5 text-[9px] font-extrabold uppercase tracking-wide ${
                                      isCritical
                                        ? 'bg-rose-50 text-rose-700'
                                        : isInfo
                                          ? 'bg-sky-50 text-sky-700'
                                          : 'bg-amber-50 text-amber-800'
                                    }`}
                                  >
                                    {alert.label}
                                  </span>
                                  <p className="mt-1 leading-relaxed text-ink/90">{alert.text}</p>
                                </div>
                              </li>
                            )
                          })}
                        </ul>

                        <div className="border-t border-line bg-canvas/50 px-3.5 py-2 text-[10px] font-medium text-muted">
                          Click outside or press Esc to dismiss.
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
              <h2 className="mt-1 font-display text-lg font-extrabold tracking-tight text-ink">
                7×3 PG-Aware Meal Matrix
              </h2>
              <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-muted tabular-nums">
                <span>
                  <strong className="text-base font-extrabold text-ink">
                    ₹{Math.round(plan.weekly_recipe_cost_inr).toLocaleString('en-IN')}
                  </strong>
                  /wk meal value
                </span>
                {plan.weekly_bom_cost_inr > 0 && Math.abs(plan.weekly_bom_cost_inr - plan.weekly_recipe_cost_inr) > 50 && (
                  <>
                    <span>•</span>
                    <span
                      className={
                        plan.weekly_bom_cost_inr > plan.weekly_budget_inr * 1.1
                          ? 'font-bold text-rose-700'
                          : 'font-semibold text-ink'
                      }
                    >
                      ₹{Math.round(plan.weekly_bom_cost_inr).toLocaleString('en-IN')} retail packs
                    </span>
                  </>
                )}
                <span>•</span>
                <span>
                  <strong className="text-ink">{Math.round(plan.total_weekly_protein_g)}g</strong>/{Math.round(plan.target_weekly_protein_g)}g P
                </span>
                <span>•</span>
                <span>
                  <strong className="text-ink">{Math.round(plan.total_weekly_calories_kcal).toLocaleString('en-IN')}</strong> kcal
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-col gap-2 sm:shrink-0">
            <button
              type="button"
              onClick={handleOpenPreview}
              disabled={loadingPreview}
              className="inline-flex items-center justify-center gap-2 rounded-2xl bg-ink px-4 py-2.5 text-xs font-bold text-white transition hover:bg-ink/90 active:scale-[0.99] disabled:opacity-50"
            >
              <ArrowRight className="h-3.5 w-3.5" />
              {loadingPreview ? 'Mapping SKUs…' : 'Preview Cart Mapping'}
            </button>
            <button
              type="button"
              onClick={onFillCartFromRecipes}
              disabled={loadingSync}
              className="inline-flex items-center justify-center gap-2 rounded-2xl bg-instamart-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm transition hover:bg-instamart-700 active:scale-[0.99] disabled:opacity-50"
            >
              <ShoppingCart className="h-3.5 w-3.5" />
              {loadingSync ? 'Filling Cart…' : 'Fill Cart From Recipes'}
            </button>
          </div>
        </div>

        {/* Supporting Fiber Floor + Budget Fit strip */}
        <div className="mt-4 grid gap-2 border-t border-line pt-3.5 sm:grid-cols-3">
          <div className="flex min-w-0 items-center justify-between gap-2 rounded-xl bg-canvas/80 px-3 py-2 text-xs tabular-nums">
            <span className="inline-flex shrink-0 items-center gap-1.5 font-semibold text-ink">
              <Leaf className="h-3.5 w-3.5 text-instamart-600" /> Fiber floor
            </span>
            <span className={`truncate font-bold ${plan.fiber_floor_met ? 'text-instamart-700' : 'text-amber-700'}`}>
              {Math.round(plan.total_weekly_fiber_g)}g / {Math.round(plan.target_weekly_fiber_g)}g ({fibPct}%)
            </span>
          </div>
          <div className="flex min-w-0 items-center justify-between gap-2 rounded-xl bg-canvas/80 px-3 py-2 text-xs tabular-nums">
            <span className="inline-flex shrink-0 items-center gap-1.5 font-semibold text-ink">
              <Flame className="h-3.5 w-3.5 text-swiggy-500" /> Budget fit
            </span>
            <span className={`truncate font-bold ${plan.within_budget_tolerance ? 'text-instamart-700' : 'text-amber-700'}`}>
              {REBALANCE_LABELS[plan.rebalance_status] || (plan.within_budget_tolerance ? 'Within ±10%' : plan.rebalance_status)}
            </span>
          </div>
          <div className="flex min-w-0 items-center justify-between gap-2 rounded-xl bg-canvas/80 px-3 py-2 text-xs tabular-nums">
            <span className="inline-flex shrink-0 items-center gap-1.5 font-semibold text-ink">
              <Package className="h-3.5 w-3.5 text-sky-600" /> Reverse-BOM
            </span>
            <span className="truncate font-bold text-ink">
              {plan.bulk_bom_items?.length || 0} bulk · {plan.perishable_bom_items?.length || 0} fresh
            </span>
          </div>
        </div>
      </section>

      {/* Sub-navigation Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1">
          <RecoverySummaryRibbon summary={plan.recovery_summary} />
        </div>
        <TelemetryChip windowHours={24} />
      </div>

      <div className="no-scrollbar flex gap-2 overflow-x-auto pb-0.5">
        {[
          { id: 'matrix', label: '7×3 Meal Matrix' },
          { id: 'bom', label: `Shopping BOM (${plan.bom_items?.length || 0})` },
          { id: 'preview', label: 'Cart Preview (Recipe → SKU)' },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => {
              setSubTab(tab.id)
              if (tab.id === 'preview' && !cartPreview) {
                onPreviewCart(horizon)
              }
            }}
            className={`shrink-0 rounded-2xl px-4 py-2 text-xs font-bold transition ${
              subTab === tab.id
                ? 'bg-ink text-white shadow-sm'
                : 'bg-white text-muted ring-1 ring-line hover:text-ink'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* TAB 1: 7x3 MEAL MATRIX */}
      {subTab === 'matrix' && (
        <section className="space-y-3">
          {/* Compact Day Filter Rail (super handy on mobile phones!) */}
          <div className="no-scrollbar flex gap-1.5 overflow-x-auto pb-0.5">
            {[{ id: 'all', label: 'All Days' }, ...DAYS_ORDER.map((d) => ({ id: d, label: d.slice(0, 3) }))].map((chip) => (
              <button
                key={chip.id}
                type="button"
                onClick={() => setSelectedDay(chip.id)}
                className={`shrink-0 rounded-full px-3.5 py-1.5 text-[11px] font-bold transition ${
                  selectedDay === chip.id
                    ? 'bg-swiggy-500 text-white shadow-sm'
                    : 'bg-white text-muted ring-1 ring-line hover:text-ink'
                }`}
              >
                {chip.label}
              </button>
            ))}
          </div>

          {(selectedDay === 'all' ? DAYS_ORDER : [selectedDay]).map((day) => {
            const slots = matrixByDay[day] || {}
            const dayCal = SLOTS_ORDER.reduce((s, k) => s + (slots[k]?.calories_kcal || 0), 0)
            const dayProt = SLOTS_ORDER.reduce((s, k) => s + (slots[k]?.protein_g || 0), 0)
            const dayFib = SLOTS_ORDER.reduce((s, k) => s + (slots[k]?.fiber_g || 0), 0)
            return (
              <div key={day} className="rounded-3xl bg-white p-3.5 shadow-card ring-1 ring-line/80">
                <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 px-1">
                  <span className="font-display text-sm font-extrabold text-ink">{day}</span>
                  <div className="flex items-center gap-2 text-[11px] font-semibold text-muted tabular-nums">
                    <span>{Math.round(dayCal)} kcal</span>
                    <span>•</span>
                    <span className="text-instamart-700">{Math.round(dayProt)}g P</span>
                    <span>•</span>
                    <span>{Math.round(dayFib)}g F</span>
                  </div>
                </div>
                <div className="grid gap-2.5 md:grid-cols-3">
                  {SLOTS_ORDER.map((slot) =>
                    slots[slot] ? (
                      <SlotCard
                        key={`${day}-${slot}`}
                        entry={slots[slot]}
                        loadingSlotKey={loadingSlotKey}
                        onRerollSlot={onRerollSlot}
                      />
                    ) : null,
                  )}
                </div>
              </div>
            )
          })}
        </section>
      )}

      {/* TAB 2: UNIFIED REVERSE-BOM (Bulk vs Perishable — side-by-side full width on desktop!) */}
      {subTab === 'bom' && (
        <div className="space-y-4">
          {essentialBoms.length > 0 && (
            <section className="overflow-hidden rounded-3xl bg-white shadow-card ring-1 ring-amber-200/80">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-100 bg-amber-50/70 px-4 py-3">
                <div>
                  <h3 className="font-display text-sm font-extrabold text-amber-900">
                    Pantry Essentials — Have at home?
                  </h3>
                  <p className="text-[11px] text-amber-800/80">
                    Default <strong>₹0</strong> (not counted in weekly food budget). Tap <strong>+</strong> only for basics you&apos;re out of.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={allEssentialsSelected ? onClearAllEssentials : onAddAllEssentials}
                  className="rounded-xl bg-amber-600 px-3 py-1.5 text-[11px] font-bold text-white hover:bg-amber-700"
                >
                  {allEssentialsSelected
                    ? 'Mark all in pantry'
                    : `Add all (+₹${Math.round(allEssentialsSum)})`}
                </button>
              </div>
              <div className="divide-y divide-line">
                {essentialBoms.map((bom) => {
                  const qty = essentialQtyMap[bom.bom_id] || 0
                  const unitPrice = bom.matched_sku?.unit_price_inr || bom.est_weekly_cost_inr || 0
                  return (
                    <div
                      key={bom.bom_id}
                      className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-display text-sm font-bold text-ink">
                            {bom.canonical_name}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ring-1 ${
                              qty > 0
                                ? 'bg-instamart-50 text-instamart-700 ring-instamart-100'
                                : 'bg-stone-100 text-stone-600 ring-stone-200'
                            }`}
                          >
                            {qty > 0 ? `Added · ₹${Math.round(qty * unitPrice)}` : 'In pantry · ₹0'}
                          </span>
                          <RecoveryBadge status={bom.recovery_status} title={bom.recovery_note || ''} />
                        </div>
                        <p className="mt-0.5 text-[11px] text-muted">
                          {bom.matched_sku ? `${bom.matched_sku.name} (${bom.matched_sku.pack_size_text})` : 'Pack price est.'} · ₹{Math.round(unitPrice)} each
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <div className="inline-flex items-center rounded-xl bg-canvas p-0.5 ring-1 ring-line">
                          <button
                            type="button"
                            onClick={() => onUpdateEssentialQty?.(bom.bom_id, -1)}
                            disabled={qty === 0}
                            className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-ink hover:bg-white disabled:opacity-35"
                            aria-label={`Decrease ${bom.canonical_name}`}
                          >
                            <Minus className="h-3.5 w-3.5" />
                          </button>
                          <span className="min-w-[24px] text-center font-display text-xs font-extrabold text-ink tabular-nums">
                            {qty}
                          </span>
                          <button
                            type="button"
                            onClick={() => onUpdateEssentialQty?.(bom.bom_id, 1)}
                            disabled={!bom.matched_sku?.in_stock}
                            className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-swiggy-500 text-white hover:bg-swiggy-600 disabled:opacity-35"
                            aria-label={`Increase ${bom.canonical_name}`}
                          >
                            <Plus className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>
              {activeEssentialSum > 0 && (
                <div className="border-t border-amber-100 bg-amber-50/40 px-4 py-2 text-right text-[11px] font-bold text-amber-900 tabular-nums">
                  Pantry add-ons added to cart: +₹{Math.round(activeEssentialSum)}
                </div>
              )}
            </section>
          )}

          <div className="grid gap-4 xl:grid-cols-2">
          {[
            { title: 'Monthly / Week 1 Bulk Pantry', items: nonEssBulk, badge: 'Order Once' },
            { title: 'Weekly Fresh & Perishables', items: nonEssPerish, badge: 'Fresh Refill' },
          ].map((section) => (
            <section
              key={section.title}
              className="overflow-hidden rounded-3xl bg-white shadow-card ring-1 ring-line/80"
            >
              <div className="flex items-center justify-between border-b border-line bg-canvas/50 px-4 py-3">
                <h3 className="font-display text-sm font-extrabold text-ink">{section.title}</h3>
                <span className="rounded-full bg-white px-2.5 py-0.5 text-[10px] font-bold text-muted ring-1 ring-line">
                  {section.items.length} items · {section.badge}
                </span>
              </div>
              <div className="divide-y divide-line">
                {section.items.map((bom) => (
                  <div
                    key={bom.bom_id}
                    className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-display text-sm font-bold text-ink">
                          {bom.canonical_name}
                        </span>
                        <RolePill role={bom.role} />
                        <StorageBadge kind={bom.storage_kind} />
                        {bom.is_essential && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-800 ring-1 ring-amber-200">
                            <Lock className="h-2.5 w-2.5" /> Essential
                          </span>
                        )}
                        {bom.recovery_status === 'dropped' ? (
                          <RecoveryBadge status="dropped" title={bom.recovery_note || ''} />
                        ) : bom.matched_sku && bom.stock_status !== 'unmatched' && bom.stock_status !== 'out_of_stock' ? (
                          <RecoveryBadge status={bom.recovery_status} title={bom.recovery_note || ''} />
                        ) : (
                          <StockBadge status={bom.stock_status || 'unmatched'} />
                        )}
                        <SwapDiffPopover item={bom} note={bom.recovery_note || ''} />
                      </div>
                      <p className="mt-0.5 text-xs text-muted">
                        Need <strong>{Math.round(bom.required_grams)}g</strong>
                        {bom.required_units > 0 ? ` (${Math.round(bom.required_units)} units)` : ''} · Used in{' '}
                        {bom.recipe_refs.slice(0, 2).join(', ')}
                        {bom.recipe_refs.length > 2 ? ` +${bom.recipe_refs.length - 2} more` : ''}
                        {bom.recovery_note ? ` · ${bom.recovery_note}` : ''}
                      </p>
                    </div>
                    <div className="text-left sm:text-right tabular-nums">
                      <div className="font-display text-sm font-extrabold text-ink">
                        ₹{Math.round(bom.est_weekly_cost_inr)}/wk
                      </div>
                      <div className="text-[11px] text-muted">
                        {bom.weekly_packs} wk · {bom.monthly_packs} mo packs
                      </div>
                    </div>
                  </div>
                ))}
                {section.items.length === 0 && (
                  <div className="px-4 py-6 text-center text-xs text-muted">No items in this group.</div>
                )}
              </div>
            </section>
          ))}
          </div>
        </div>
      )}

      {/* TAB 3: CART PREVIEW (RECIPE -> SKU MAPPING) */}
      {subTab === 'preview' && (
        <section className="overflow-hidden rounded-3xl bg-white shadow-card ring-1 ring-line/80">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-canvas/50 px-4 py-3">
            <div className="flex items-center gap-2">
              {['weekly', 'monthly'].map((h) => (
                <button
                  key={h}
                  type="button"
                  onClick={() => {
                    setHorizon(h)
                    onPreviewCart(h)
                  }}
                  className={`rounded-xl px-3 py-1.5 text-xs font-bold capitalize transition ${
                    horizon === h ? 'bg-ink text-white' : 'bg-white text-muted ring-1 ring-line'
                  }`}
                >
                  {h} pack list
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={onFillCartFromRecipes}
              disabled={loadingSync || !(cartPreview?.items?.length || plan.cart_items?.length)}
              className="inline-flex items-center gap-2 rounded-xl bg-instamart-600 px-4 py-2 text-xs font-bold text-white hover:bg-instamart-700 disabled:opacity-50"
            >
              <ShoppingCart className="h-3.5 w-3.5" />
              {loadingSync ? 'Syncing…' : 'Fill Cart From Recipes'}
            </button>
          </div>

          {cartPreview && (
            <>
              <div className="grid grid-cols-2 gap-2 border-b border-line px-4 py-3 text-xs sm:grid-cols-4 tabular-nums">
                <div>
                  <div className="text-[10px] font-bold uppercase text-muted">In Stock</div>
                  <div className="font-display text-base font-extrabold text-instamart-700">
                    {cartPreview.in_stock_count}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] font-bold uppercase text-muted">Substituted</div>
                  <div className="font-display text-base font-extrabold text-amber-700">
                    {cartPreview.substituted_count}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] font-bold uppercase text-muted">OOS / Unmatched</div>
                  <div className="font-display text-base font-extrabold text-rose-700">
                    {cartPreview.out_of_stock_count + cartPreview.unmatched_count}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] font-bold uppercase text-muted">
                    Cart Total ({cartPreview.horizon})
                  </div>
                  <div
                    className={`font-display text-base font-extrabold ${
                      previewBudget > 0 && displayPreviewTotal > previewBudget * 1.1
                        ? 'text-rose-700'
                        : 'text-ink'
                    }`}
                  >
                    ₹{Math.round(displayPreviewTotal).toLocaleString('en-IN')}
                  </div>
                  {previewBudget > 0 && (
                    <div
                      className={`text-[10px] font-bold ${
                        displayPreviewTotal > previewBudget * 1.1
                          ? 'text-rose-600'
                          : previewWithin
                            ? 'text-instamart-700'
                            : 'text-amber-700'
                      }`}
                    >
                      vs ₹{Math.round(previewBudget).toLocaleString('en-IN')} budget (
                      {displayPreviewTotal > previewBudget * 1.1
                        ? `+${Math.round((displayPreviewTotal / previewBudget - 1) * 100)}% over`
                        : previewWithin
                          ? 'within ±10%'
                          : `${Math.round((displayPreviewTotal / previewBudget - 1) * 100)}%`}
                      )
                    </div>
                  )}
                </div>
              </div>
              {previewBudget > 0 && displayPreviewTotal > previewBudget * 1.1 && (
                <div className="flex items-start gap-2 border-b border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-900">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
                  <span>
                    <strong>Full retail pack total exceeds {cartPreview.horizon} budget.</strong>{' '}
                    Swiggy sells whole packs (not fractional grams), so{' '}
                    <strong>{displayPreviewCount} SKUs</strong> add up to{' '}
                    <strong>₹{Math.round(displayPreviewTotal).toLocaleString('en-IN')}</strong>{' '}
                    vs <strong>₹{Math.round(previewBudget).toLocaleString('en-IN')}</strong>.
                    {cartPreview.horizon === 'monthly'
                      ? ' Switch to Weekly Pack List to order week-by-week, or raise your budget.'
                      : ' Try fewer unique recipes, enable PG meals, or raise your weekly budget.'}
                  </span>
                </div>
              )}
              <RecoverySummaryRibbon summary={cartPreview.recovery_summary} compact />
            </>
          )}

          {syncSummary && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-instamart-100 bg-instamart-50 px-4 py-2.5 text-xs text-instamart-700">
              <span className="inline-flex items-center gap-1.5 font-bold">
                <ShieldCheck className="h-4 w-4" /> Cart synced · No order placed
              </span>
              <span>Added: <strong>{syncSummary.added_count}</strong></span>
              <span>Skipped OOS: <strong>{syncSummary.skipped_stock_count}</strong></span>
              <span>Schema: <strong>{syncSummary.failed_schema_count}</strong></span>
            </div>
          )}

          <div className="divide-y divide-line">
            {(cartPreview?.mappings || []).map((m) => {
              const sku = m.sku
              const essQty = m.is_essential ? essentialQtyMap[m.bom_id] || 0 : null
              const rowPrice = m.is_essential
                ? (essQty || 0) * (sku?.unit_price_inr || 0)
                : sku?.total_price_inr || 0
              return (
                <div
                  key={m.bom_id}
                  className={`flex flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between ${
                    m.is_essential && essQty === 0 ? 'bg-canvas/40' : ''
                  }`}
                >
                  <div className="flex min-w-0 flex-1 items-start gap-3">
                    <div className="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-2xl bg-canvas ring-1 ring-line">
                      {sku?.image_url ? (
                        <img src={sku.image_url} alt={sku.name} className="h-full w-full object-cover" />
                      ) : (
                        <UtensilsCrossed className="h-4 w-4 text-muted/60" />
                      )}
                    </div>
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs font-bold text-muted">{m.ingredient_name}</span>
                        <ArrowRight className="h-3 w-3 text-muted" />
                        <span className="font-display text-sm font-bold text-ink">
                          {sku ? sku.name : 'No SKU matched'}
                        </span>
                        {sku?.rating && (
                          <span className="inline-flex items-center gap-0.5 rounded-md bg-instamart-50 px-1.5 py-0.5 text-[10px] font-bold text-instamart-700">
                            <Star className="h-2.5 w-2.5 fill-instamart-600 text-instamart-600" />
                            {sku.rating}
                          </span>
                        )}
                        <RolePill role={m.role} />
                        {m.is_essential && (
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ring-1 ${
                              essQty > 0
                                ? 'bg-instamart-50 text-instamart-700 ring-instamart-100'
                                : 'bg-stone-100 text-stone-600 ring-stone-200'
                            }`}
                          >
                            {essQty > 0 ? 'Added to budget' : 'In pantry · ₹0'}
                          </span>
                        )}
                        {m.recovery_status === 'dropped' ? (
                          <RecoveryBadge status="dropped" title={m.swap_suggestion || ''} />
                        ) : sku && m.stock_status !== 'unmatched' && m.stock_status !== 'out_of_stock' ? (
                          <RecoveryBadge status={m.recovery_status} title={m.swap_suggestion || ''} />
                        ) : (
                          <StockBadge status={m.stock_status || 'unmatched'} />
                        )}
                        {sku && (!m.is_essential || essQty > 0) && <SyncBadge result={syncMap[sku.item_id]} />}
                      </div>
                      <p className="text-[11px] text-muted">
                        Recipes: {m.recipe_refs.slice(0, 3).join(', ')}
                        {m.recipe_refs.length > 3 ? ` +${m.recipe_refs.length - 3}` : ''}
                        {m.original_ingredient && m.original_ingredient !== m.ingredient_name
                          ? ` · Replaced '${m.original_ingredient}'`
                          : ''}
                        {m.swap_suggestion ? ` · ${m.swap_suggestion}` : ''}
                      </p>
                    </div>
                  </div>
                  {sku && (
                    <div className="flex items-center gap-3 sm:flex-col sm:items-end sm:gap-1 tabular-nums">
                      <div className="font-display text-sm font-extrabold text-ink">
                        ₹{Math.round(rowPrice).toLocaleString('en-IN')}
                      </div>
                      {m.is_essential ? (
                        <div className="inline-flex items-center rounded-xl bg-canvas p-0.5 ring-1 ring-line">
                          <button
                            type="button"
                            onClick={() => onUpdateEssentialQty?.(m.bom_id, -1)}
                            disabled={essQty === 0}
                            className="inline-flex h-6 w-6 items-center justify-center rounded-lg text-ink hover:bg-white disabled:opacity-35"
                            aria-label={`Remove ${m.ingredient_name}`}
                          >
                            <Minus className="h-3 w-3" />
                          </button>
                          <span className="min-w-[20px] text-center font-display text-[11px] font-extrabold text-ink">
                            {essQty}
                          </span>
                          <button
                            type="button"
                            onClick={() => onUpdateEssentialQty?.(m.bom_id, 1)}
                            disabled={!sku.in_stock}
                            className="inline-flex h-6 w-6 items-center justify-center rounded-lg bg-swiggy-500 text-white hover:bg-swiggy-600 disabled:opacity-35"
                            aria-label={`Add ${m.ingredient_name}`}
                          >
                            <Plus className="h-3 w-3" />
                          </button>
                        </div>
                      ) : (
                        <div className="text-[11px] text-muted">
                          {sku.pack_size_text} × {sku.quantity}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )
            })}
            {!loadingPreview && !(cartPreview?.mappings?.length) && (
              <div className="px-4 py-8 text-center text-xs text-muted">
                Click <strong>Preview Cart Mapping</strong> to inspect recipe → SKU links before syncing.
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  )
}
