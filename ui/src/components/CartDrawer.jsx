import React, { useMemo, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Minus,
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
  RecoveryBadge,
  RecoverySummaryRibbon,
  SwapDiffPopover,
  SyncBadge,
  TelemetryChip,
} from './IconsAndBadges.jsx'
import { AnimatedNumber } from './MotionPrimitives.jsx'

function MiniStockBadge({ status }) {
  if (status === 'in_stock') {
    return (
      <span className="inline-flex items-center gap-0.5 rounded-full bg-instamart-50 px-2 py-0.5 text-[10px] font-bold text-instamart-700">
        <CheckCircle2 className="h-2.5 w-2.5" /> In Stock
      </span>
    )
  }
  if (status === 'substituted') {
    return (
      <span className="inline-flex items-center gap-0.5 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-800">
        <RefreshCw className="h-2.5 w-2.5" /> Substituted
      </span>
    )
  }
  if (status === 'out_of_stock') {
    return (
      <span className="inline-flex items-center gap-0.5 rounded-full bg-rose-50 px-2 py-0.5 text-[10px] font-bold text-rose-700">
        <XCircle className="h-2.5 w-2.5" /> OOS
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-0.5 rounded-full bg-stone-100 px-2 py-0.5 text-[10px] font-bold text-stone-700">
      <AlertTriangle className="h-2.5 w-2.5" /> Unmatched
    </span>
  )
}

export default function CartDrawer({
  open,
  onClose,
  plannerEngine,
  cartPreview,
  horizon,
  onChangeHorizon,
  directItems = [],
  directTotal = 0,
  essentialQtyMap = {},
  liveRecipeTotal,
  liveRecipeCount,
  onUpdateEssentialQty,
  onAddAllEssentials,
  onClearAllEssentials,
  syncMap,
  syncSummary,
  loadingPreview,
  loadingSync,
  onFillCart,
}) {
  const [pinnedIds, setPinnedIds] = useState(() => new Set())
  const [safePlanAccepted, setSafePlanAccepted] = useState(false)
  const [acceptedCount, setAcceptedCount] = useState(0)

  const isRecipes = plannerEngine === 'recipes'
  const mappings = isRecipes ? cartPreview?.mappings || [] : []

  const liveMacros = useMemo(() => {
    let prot = 0
    let cals = 0
    for (const m of mappings) {
      const sku = m.sku
      if (!sku) continue
      const qty = m.is_essential ? essentialQtyMap[m.bom_id] || 0 : sku.quantity || 1
      if (qty <= 0) continue
      prot += (sku.protein_g_per_unit || 0) * qty
      cals += (sku.calories_kcal_per_unit || 0) * qty
    }
    return { protein: Math.round(prot), calories: Math.round(cals) }
  }, [mappings, essentialQtyMap])

  const pendingNonAnchorSwaps = useMemo(
    () =>
      mappings.filter(
        (m) =>
          m.role !== 'core_anchor' &&
          !pinnedIds.has(m.bom_id) &&
          (m.recovery_status === 'substituted' ||
            m.recovery_status === 'food_fallback' ||
            m.recovery_status === 'rerolled'),
      ),
    [mappings, pinnedIds],
  )

  function togglePin(bomId) {
    setSafePlanAccepted(false)
    setPinnedIds((prev) => {
      const next = new Set(prev)
      if (next.has(bomId)) next.delete(bomId)
      else next.add(bomId)
      return next
    })
  }

  function handleAcceptSafePlan() {
    setAcceptedCount(pendingNonAnchorSwaps.length)
    setSafePlanAccepted(true)
  }
  const totalCost = isRecipes
    ? liveRecipeTotal !== undefined
      ? liveRecipeTotal
      : cartPreview?.total_cost_inr || 0
    : directTotal || 0
  const itemCount = isRecipes
    ? liveRecipeCount !== undefined
      ? liveRecipeCount
      : cartPreview?.items?.length || 0
    : directItems.length
  const drawerWithin =
    cartPreview?.budget_inr > 0 &&
    totalCost >= cartPreview.budget_inr * 0.9 - 0.01 &&
    totalCost <= cartPreview.budget_inr * 1.1 + 0.01
  const essentialMappings = mappings.filter((m) => m.is_essential)
  const allEssOn =
    essentialMappings.length > 0 && essentialMappings.every((m) => (essentialQtyMap[m.bom_id] || 0) > 0)
  const allEssPrice = essentialMappings.reduce((s, m) => s + (m.sku?.unit_price_inr || 0), 0)

  return (
    <AnimatePresence>
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-end sm:items-stretch"
          role="dialog"
          aria-modal="true"
          aria-label="Swiggy cart preview drawer"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="absolute inset-0 bg-ink/45 backdrop-blur-[2px]"
          />

          <motion.aside
            initial={{ x: '100%' }}
            animate={{ x: 0 }}
            exit={{ x: '100%' }}
            transition={{ type: 'spring', stiffness: 360, damping: 34 }}
            className="relative z-10 flex h-[92vh] w-full flex-col rounded-t-3xl bg-white shadow-2xl sm:h-full sm:max-w-lg sm:rounded-none sm:rounded-l-3xl"
          >
            {/* Header */}
            <div className="border-b border-line px-5 py-4">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-instamart-50 text-instamart-600">
                    <ShoppingCart className="h-5 w-5" />
                  </div>
                  <div>
                    <h2 className="font-display text-base font-extrabold text-ink">
                      Swiggy Cart Drawer
                    </h2>
                    <p className="text-[11px] font-medium text-muted">
                      {itemCount} ready SKUs · Stops safely at cart read-back
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onClose}
                  className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-canvas text-muted hover:bg-stone-200 hover:text-ink"
                  aria-label="Close cart drawer"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              {isRecipes && (
                <div className="mt-3 grid grid-cols-2 gap-1.5 rounded-2xl bg-canvas p-1">
                  {['weekly', 'monthly'].map((h) => (
                    <button
                      key={h}
                      type="button"
                      onClick={() => onChangeHorizon(h)}
                      className={`rounded-xl py-1.5 text-xs font-bold capitalize transition ${
                        horizon === h ? 'bg-ink text-white shadow-sm' : 'text-muted hover:text-ink'
                      }`}
                    >
                      {h} packs
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Recovery Summary Ribbon (before checkout!) */}
            {isRecipes && (
              <div className="space-y-1.5 border-b border-line bg-canvas/50 px-5 py-2">
                <RecoverySummaryRibbon summary={cartPreview?.recovery_summary || syncSummary?.recovery_summary} compact />
                <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] tabular-nums">
                  <div className="flex flex-wrap items-center gap-1.5 font-bold">
                    <span className="rounded-md bg-instamart-50 px-1.5 py-0.5 text-instamart-700">
                      {liveMacros.protein}g P
                    </span>
                    <span className="rounded-md bg-swiggy-50 px-1.5 py-0.5 text-swiggy-700">
                      {liveMacros.calories} kcal
                    </span>
                    {pinnedIds.size > 0 && (
                      <span className="rounded-md bg-indigo-50 px-1.5 py-0.5 text-indigo-700">
                        {pinnedIds.size} pinned
                      </span>
                    )}
                  </div>
                  <TelemetryChip windowHours={24} />
                </div>
              </div>
            )}

            {/* Quick Pantry Essentials Strip */}
            {isRecipes && essentialMappings.length > 0 && (
              <div className="flex items-center justify-between gap-2 border-b border-amber-100 bg-amber-50/70 px-5 py-2 text-[11px] text-amber-900">
                <span>
                  Pantry basics default to <strong>₹0</strong>. Tap <strong>+</strong> only if you&apos;re out.
                </span>
                <button
                  type="button"
                  onClick={allEssOn ? onClearAllEssentials : onAddAllEssentials}
                  className="shrink-0 rounded-lg bg-amber-600 px-2.5 py-1 text-[10px] font-bold text-white hover:bg-amber-700"
                >
                  {allEssOn ? 'All in pantry' : `Add all (+₹${Math.round(allEssPrice)})`}
                </button>
              </div>
            )}

            {/* Sync Summary Strip */}
            {syncSummary && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-instamart-100 bg-instamart-50 px-5 py-2.5 text-xs text-instamart-700">
                <span className="inline-flex items-center gap-1 font-bold">
                  <ShieldCheck className="h-3.5 w-3.5" /> Synced · No order placed
                </span>
                <span>Added: <strong>{syncSummary.added_count}</strong></span>
                <span>OOS: <strong>{syncSummary.skipped_stock_count}</strong></span>
                <span>Schema: <strong>{syncSummary.failed_schema_count}</strong></span>
              </div>
            )}

            {/* Items Body */}
            <div className="flex-1 divide-y divide-line overflow-y-auto px-5 py-2">
              {loadingPreview ? (
                <div className="space-y-3 py-4">
                  {[1, 2, 3, 4].map((n) => (
                    <div key={n} className="flex items-center gap-3">
                      <div className="skeleton h-12 w-12 rounded-2xl" />
                      <div className="flex-1 space-y-2">
                        <div className="skeleton h-3.5 w-44 rounded-full" />
                        <div className="skeleton h-3 w-32 rounded-full" />
                      </div>
                    </div>
                  ))}
                </div>
              ) : isRecipes ? (
                mappings.length > 0 ? (
                  mappings.map((m) => {
                    const sku = m.sku
                    const essQty = m.is_essential ? essentialQtyMap[m.bom_id] || 0 : null
                    const rowPrice = m.is_essential
                      ? (essQty || 0) * (sku?.unit_price_inr || 0)
                      : sku?.total_price_inr || 0
                    return (
                      <div
                        key={m.bom_id}
                        className={`flex items-start gap-3 py-3.5 ${
                          m.is_essential && essQty === 0 ? 'opacity-80' : ''
                        }`}
                      >
                        <div className="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-2xl bg-canvas ring-1 ring-line">
                          {sku?.image_url ? (
                            <img src={sku.image_url} alt={sku.name} className="h-full w-full object-cover" />
                          ) : (
                            <UtensilsCrossed className="h-4 w-4 text-muted/60" />
                          )}
                        </div>
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1 text-[10px] font-bold text-muted">
                            <span>{m.ingredient_name}</span>
                            <ArrowRight className="h-2.5 w-2.5" />
                            {m.is_essential && (
                              <span
                                className={`rounded-full px-1.5 py-0.5 text-[9px] font-bold ${
                                  essQty > 0
                                    ? 'bg-instamart-50 text-instamart-700'
                                    : 'bg-stone-100 text-stone-600'
                                }`}
                              >
                                {essQty > 0 ? 'Added' : 'In pantry'}
                              </span>
                            )}
                            {m.recovery_status === 'dropped' ? (
                              <RecoveryBadge status="dropped" title={m.swap_suggestion || ''} />
                            ) : sku && m.stock_status !== 'unmatched' && m.stock_status !== 'out_of_stock' ? (
                              <RecoveryBadge status={m.recovery_status} title={m.swap_suggestion || ''} />
                            ) : (
                              <MiniStockBadge status={m.stock_status || 'unmatched'} />
                            )}
                            {m.carryover_from_week && (
                              <RecoveryBadge status="carried_over" title={`Carried over from Week ${m.carryover_from_week}`} />
                            )}
                            <FoodEstimatePill
                              nutritionSource={sku?.nutrition_source}
                              variancePct={sku?.estimate_variance_pct}
                              confidence={sku?.portion_confidence}
                            />
                            <SwapDiffPopover item={m} note={m.swap_suggestion || ''} />
                            <button
                              type="button"
                              onClick={() => togglePin(m.bom_id)}
                              aria-pressed={pinnedIds.has(m.bom_id)}
                              title={pinnedIds.has(m.bom_id) ? 'Pinned (locked from Safe Plan batch)' : 'Pin item'}
                              className={`inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[9px] font-bold ring-1 transition ${
                                pinnedIds.has(m.bom_id)
                                  ? 'bg-indigo-50 text-indigo-700 ring-indigo-200'
                                  : 'bg-canvas text-muted ring-line hover:text-ink'
                              }`}
                            >
                              <Pin className="h-2.5 w-2.5" />
                            </button>
                            {sku && (!m.is_essential || essQty > 0) && <SyncBadge result={syncMap[sku.item_id]} />}
                          </div>
                          <div className="truncate font-display text-xs font-extrabold text-ink">
                            {sku ? sku.name : 'No SKU matched'}
                          </div>
                          <div className="flex items-center gap-2 text-[11px] text-muted tabular-nums">
                            {sku ? (
                              <>
                                <span>
                                  {m.is_essential
                                    ? `${sku.pack_size_text} · ₹${Math.round(sku.unit_price_inr)} ea`
                                    : `${sku.pack_size_text} × ${sku.quantity}`}
                                </span>
                                {sku.rating && (
                                  <span className="inline-flex items-center gap-0.5 text-instamart-700 font-semibold">
                                    <Star className="h-2.5 w-2.5 fill-instamart-600 text-instamart-600" />
                                    {sku.rating}
                                  </span>
                                )}
                              </>
                            ) : (
                              <span>{m.swap_suggestion || 'Search Swiggy manually'}</span>
                            )}
                          </div>
                        </div>
                        {sku && (
                          <div className="flex flex-col items-end gap-1.5 text-right tabular-nums">
                            <div className="font-display text-xs font-extrabold text-ink">
                              ₹{Math.round(rowPrice)}
                            </div>
                            {m.is_essential && (
                              <div className="inline-flex items-center rounded-lg bg-canvas p-0.5 ring-1 ring-line">
                                <button
                                  type="button"
                                  onClick={() => onUpdateEssentialQty?.(m.bom_id, -1)}
                                  disabled={essQty === 0}
                                  className="inline-flex h-5 w-5 items-center justify-center rounded-md text-ink hover:bg-white disabled:opacity-35"
                                  aria-label={`Remove ${m.ingredient_name}`}
                                >
                                  <Minus className="h-2.5 w-2.5" />
                                </button>
                                <span className="min-w-[16px] text-center text-[10px] font-extrabold text-ink">
                                  {essQty}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => onUpdateEssentialQty?.(m.bom_id, 1)}
                                  disabled={!sku.in_stock}
                                  className="inline-flex h-5 w-5 items-center justify-center rounded-md bg-swiggy-500 text-white hover:bg-swiggy-600 disabled:opacity-35"
                                  aria-label={`Add ${m.ingredient_name}`}
                                >
                                  <Plus className="h-2.5 w-2.5" />
                                </button>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    )
                  })
                ) : (
                  <div className="py-16 text-center text-xs text-muted">
                    Generate a 7×3 meal plan first to preview live recipe → SKU cart mappings.
                  </div>
                )
              ) : directItems.length > 0 ? (
                directItems.map((sku) => (
                  <div key={sku.item_id} className="flex items-center gap-3 py-3.5">
                    <div className="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-2xl bg-canvas ring-1 ring-line">
                      {sku.image_url ? (
                        <img src={sku.image_url} alt={sku.name} className="h-full w-full object-cover" />
                      ) : (
                        <UtensilsCrossed className="h-4 w-4 text-muted/60" />
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate font-display text-xs font-extrabold text-ink">
                          {sku.name}
                        </span>
                        <SyncBadge result={syncMap[sku.item_id]} />
                      </div>
                      <div className="mt-0.5 text-[11px] text-muted tabular-nums">
                        {sku.pack_size_text} × {sku.quantity}
                      </div>
                    </div>
                    <div className="font-display text-xs font-extrabold text-ink tabular-nums">
                      ₹{Math.round(sku.total_price_inr)}
                    </div>
                  </div>
                ))
              ) : (
                <div className="py-16 text-center text-xs text-muted">
                  Your cart preview is empty. Build a plan first!
                </div>
              )}
            </div>

            {/* Sticky Drawer Footer */}
            <div className="border-t border-line bg-canvas/50 px-5 py-4 pb-safe">
              <div className="mb-1 flex items-center justify-between text-xs">
                <span className="font-semibold text-muted">
                  Estimated cart total {isRecipes ? `(${horizon})` : ''}
                </span>
                <span
                  className={`font-display text-xl font-extrabold ${
                    isRecipes && cartPreview?.budget_inr > 0 && totalCost > cartPreview.budget_inr * 1.1
                      ? 'text-rose-700'
                      : 'text-ink'
                  }`}
                >
                  <AnimatedNumber value={totalCost} prefix="₹" />
                </span>
              </div>
              {isRecipes && cartPreview?.budget_inr > 0 && (
                <div className="mb-3 flex items-center justify-end gap-1.5 text-[11px] font-bold tabular-nums">
                  <span className="text-muted">
                    vs ₹{Math.round(cartPreview.budget_inr).toLocaleString('en-IN')} budget
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] ${
                      totalCost > cartPreview.budget_inr * 1.1
                        ? 'bg-rose-100 text-rose-700'
                        : drawerWithin
                          ? 'bg-instamart-50 text-instamart-700'
                          : 'bg-amber-50 text-amber-800'
                    }`}
                  >
                    {totalCost > cartPreview.budget_inr * 1.1
                      ? `+${Math.round((totalCost / cartPreview.budget_inr - 1) * 100)}% over`
                      : drawerWithin
                        ? 'Within ±10%'
                        : `${Math.round((totalCost / cartPreview.budget_inr - 1) * 100)}%`}
                  </span>
                </div>
              )}
              {isRecipes && pendingNonAnchorSwaps.length > 0 && (
                <button
                  type="button"
                  onClick={handleAcceptSafePlan}
                  className={`mb-2 flex h-9 w-full items-center justify-center gap-1.5 rounded-xl px-3 text-xs font-bold ring-1 transition ${
                    safePlanAccepted
                      ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                      : 'bg-amber-50 text-amber-900 ring-amber-200 hover:bg-amber-100'
                  }`}
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {safePlanAccepted
                    ? `Safe Plan Accepted (${acceptedCount} non-anchor swap${acceptedCount === 1 ? '' : 's'})`
                    : `Accept Safe Plan (${pendingNonAnchorSwaps.length} non-anchor swap${pendingNonAnchorSwaps.length === 1 ? '' : 's'})`}
                </button>
              )}
              <button
                type="button"
                onClick={onFillCart}
                disabled={loadingSync || itemCount === 0}
                className="btn-sheen flex h-12 w-full items-center justify-center gap-2 rounded-2xl bg-instamart-600 px-5 text-sm font-extrabold text-white shadow-sm transition hover:bg-instamart-700 active:scale-[0.99] disabled:opacity-50"
              >
                <ShoppingCart className="h-4 w-4" />
                {loadingSync
                  ? 'Syncing items to Swiggy…'
                  : isRecipes
                    ? `Fill Cart From Recipes (${itemCount})`
                    : `Sync Basket to Swiggy (${itemCount})`}
              </button>
              <p className="mt-2 text-center text-[10px] font-medium text-muted">
                Zero auto-checkout — review & pay inside the official Swiggy app.
              </p>
            </div>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  )
}
