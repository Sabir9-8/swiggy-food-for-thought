import React, { useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Flame,
  Leaf,
  Lock,
  Package,
  RefreshCw,
  ShieldCheck,
  ShoppingCart,
  Star,
  UtensilsCrossed,
  XCircle,
} from 'lucide-react'
import { MacroRing, StorageBadge, SyncBadge } from './IconsAndBadges.jsx'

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
  onRerollSlot,
  onPreviewCart,
  onOpenCartDrawer,
  onFillCartFromRecipes,
}) {
  const [localSubTab, setLocalSubTab] = useState('matrix')
  const [selectedDay, setSelectedDay] = useState('all')
  const subTab = controlledSubTab || localSubTab
  const setSubTab = setControlledSubTab || setLocalSubTab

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

  async function handleOpenPreview() {
    setSubTab('preview')
    await onPreviewCart(horizon)
    if (onOpenCartDrawer) onOpenCartDrawer()
  }

  return (
    <div className="space-y-4 animate-fade-up">
      {/* Warnings */}
      {plan.warnings?.length > 0 && (
        <div className="space-y-1.5 rounded-2xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900">
          {plan.warnings.map((w, idx) => (
            <div key={idx} className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
              <span>{w}</span>
            </div>
          ))}
        </div>
      )}

      {/* Hero Satiety Summary Card */}
      <section className="overflow-hidden rounded-3xl bg-white p-4 shadow-card ring-1 ring-line/80 sm:p-5">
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
                {coveredCount > 0 && (
                  <span className="rounded-full bg-instamart-50 px-2.5 py-0.5 text-[10px] font-bold text-instamart-700">
                    {coveredCount}/21 PG slots · {plan.pg_baseline_macros?.included_in_rent ? '₹0 extra' : 'fee deducted'}
                  </span>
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
                  /wk recipes
                </span>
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
        <div className="grid gap-4 xl:grid-cols-2">
          {[
            { title: 'Monthly / Week 1 Bulk Pantry', items: plan.bulk_bom_items || [], badge: 'Order Once' },
            { title: 'Weekly Fresh & Perishables', items: plan.perishable_bom_items || [], badge: 'Fresh Refill' },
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
                        <StorageBadge kind={bom.storage_kind} />
                        {bom.is_essential && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-800 ring-1 ring-amber-200">
                            <Lock className="h-2.5 w-2.5" /> Essential
                          </span>
                        )}
                        <StockBadge status={bom.stock_status} />
                      </div>
                      <p className="mt-0.5 text-xs text-muted">
                        Need <strong>{Math.round(bom.required_grams)}g</strong>
                        {bom.required_units > 0 ? ` (${Math.round(bom.required_units)} units)` : ''} · Used in{' '}
                        {bom.recipe_refs.slice(0, 2).join(', ')}
                        {bom.recipe_refs.length > 2 ? ` +${bom.recipe_refs.length - 2} more` : ''}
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
                <div className="text-[10px] font-bold uppercase text-muted">Cart Total</div>
                <div className="font-display text-base font-extrabold text-ink">
                  ₹{Math.round(cartPreview.total_cost_inr).toLocaleString('en-IN')}
                </div>
              </div>
            </div>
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
              return (
                <div
                  key={m.bom_id}
                  className="flex flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between"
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
                        <StockBadge status={m.stock_status} />
                        {sku && <SyncBadge result={syncMap[sku.item_id]} />}
                      </div>
                      <p className="text-[11px] text-muted">
                        Recipes: {m.recipe_refs.slice(0, 3).join(', ')}
                        {m.recipe_refs.length > 3 ? ` +${m.recipe_refs.length - 3}` : ''}
                        {m.swap_suggestion ? ` · ${m.swap_suggestion}` : ''}
                      </p>
                    </div>
                  </div>
                  {sku && (
                    <div className="text-left sm:text-right tabular-nums">
                      <div className="font-display text-sm font-extrabold text-ink">
                        ₹{Math.round(sku.total_price_inr).toLocaleString('en-IN')}
                      </div>
                      <div className="text-[11px] text-muted">
                        {sku.pack_size_text} × {sku.quantity}
                      </div>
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
