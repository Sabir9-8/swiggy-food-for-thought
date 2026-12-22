import React, { useMemo, useState } from 'react'
import {
  AlertTriangle,
  Calendar,
  Flame,
  Package,
  RefreshCw,
  Search,
  ShieldCheck,
  ShoppingCart,
  Sparkles,
  Star,
} from 'lucide-react'
import {
  BUCKET_META,
  BucketPill,
  MacroRing,
  StorageBadge,
  SyncBadge,
} from './IconsAndBadges.jsx'

const HORIZON_TABS = [
  { id: 'monthly', label: '28-Day' },
  { id: 'w1', label: 'Wk 1' },
  { id: 'w2', label: 'Wk 2' },
  { id: 'w3', label: 'Wk 3' },
  { id: 'w4', label: 'Wk 4' },
  { id: 'weekly', label: '7-Day' },
]

function DiversityCard({ diversity }) {
  if (!diversity || !diversity.protein_buckets) return null
  const entries = Object.entries(diversity.protein_buckets).filter(([, count]) => count > 0)
  const total = entries.reduce((sum, [, count]) => sum + count, 0)
  if (!total) return null

  return (
    <div className="rounded-3xl bg-white p-4 shadow-card ring-1 ring-line/80">
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-bold uppercase tracking-wider text-muted">
          Nutrition Diversity
        </span>
        <span className="rounded-full bg-canvas px-2.5 py-0.5 text-[11px] font-semibold text-ink tabular-nums">
          {diversity.unique_protein_buckets} protein sources · {diversity.unique_category_groups} categories
        </span>
      </div>
      <div className="flex h-3 w-full overflow-hidden rounded-full bg-canvas">
        {entries.map(([bucket, count]) => (
          <div
            key={bucket}
            className={`${BUCKET_META[bucket]?.color || 'bg-stone-400'} transition-all duration-500`}
            style={{ width: `${(count / total) * 100}%` }}
            title={`${BUCKET_META[bucket]?.label || bucket}: ${count} units`}
          />
        ))}
      </div>
      <div className="no-scrollbar mt-3 flex gap-1.5 overflow-x-auto pb-0.5">
        {entries.map(([bucket, count]) => {
          const meta = BUCKET_META[bucket] || { label: bucket, color: 'bg-stone-400' }
          return (
            <span
              key={bucket}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-canvas px-2.5 py-1 text-[11px] font-medium text-ink tabular-nums"
            >
              <span className={`h-2 w-2 rounded-full ${meta.color}`} />
              {meta.label}: <strong>{count}</strong>
            </span>
          )
        })}
      </div>
    </div>
  )
}

export default function PlanDashboard({
  plan,
  activeTab,
  setActiveTab,
  syncMap,
  syncSummary,
  loadingRerollId,
  loadingSync,
  onReroll,
  onSyncCart,
}) {
  const [filterKind, setFilterKind] = useState('all')
  const [searchQuery, setSearchQuery] = useState('')

  const view = useMemo(() => {
    if (!plan) return null
    if (activeTab === 'monthly') {
      return {
        title: '28-Day Monthly Master Plan',
        items: plan.monthly_items || [],
        cost: plan.monthly_total_cost_inr,
        budget: plan.monthly_budget_inr,
        protein: plan.monthly_total_protein_g,
        targetP: plan.monthly_protein_target_g,
        proteinPct: plan.monthly_protein_pct,
        calories: plan.monthly_total_calories_kcal,
        targetC: plan.monthly_calories_target_kcal,
        badge: plan.monthly_within_budget_tolerance
          ? 'In budget band'
          : plan.monthly_total_cost_inr < plan.monthly_budget_inr * 0.9
            ? 'Under budget'
            : 'Capped safely',
      }
    }
    if (activeTab === 'weekly') {
      return {
        title: '7-Day Quick Basket',
        items: plan.items || [],
        cost: plan.total_cost_inr,
        budget: plan.weekly_budget_inr,
        protein: plan.total_protein_g,
        targetP: plan.protein_target_g,
        proteinPct: plan.protein_pct,
        calories: plan.total_calories_kcal,
        targetC: plan.calories_target_kcal,
        badge: plan.within_budget_tolerance
          ? 'In budget band'
          : plan.total_cost_inr < plan.weekly_budget_inr * 0.9
            ? 'Under budget'
            : 'Capped safely',
      }
    }
    const weekNum = Number(activeTab.replace('w', ''))
    const slice = (plan.weekly_splits || []).find((w) => w.week_number === weekNum)
    if (!slice) return null
    return {
      title: slice.label,
      items: slice.items || [],
      cost: slice.total_cost_inr,
      budget: plan.weekly_budget_inr,
      protein: slice.consumed_protein_g,
      targetP: plan.protein_target_g,
      proteinPct: slice.weekly_protein_pct,
      calories: slice.consumed_calories_kcal,
      targetC: plan.calories_target_kcal,
      badge: weekNum === 1 ? 'Bulk + Fresh' : 'Fresh Refill',
    }
  }, [plan, activeTab])

  const filteredItems = useMemo(() => {
    if (!view) return []
    const q = searchQuery.trim().toLowerCase()
    return view.items.filter((item) => {
      if (filterKind === 'bulk' && item.storage_kind !== 'bulk_shelf_stable') return false
      if (filterKind === 'fresh' && item.storage_kind !== 'perishable') return false
      if (filterKind === 'food' && item.storage_kind !== 'food_topup') return false
      if (filterKind === 'issues') {
        const res = syncMap[item.item_id]
        if (!res || res.status === 'added') return false
      }
      if (q && !`${item.name} ${item.category_group} ${item.protein_bucket}`.toLowerCase().includes(q)) {
        return false
      }
      return true
    })
  }, [view, filterKind, searchQuery, syncMap])

  if (!plan || !view) return null

  const calPct = view.targetC > 0 ? Math.min(100, Math.round((view.calories / view.targetC) * 100)) : 0

  return (
    <div className="space-y-4 animate-fade-up">
      {/* Warnings strip */}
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

      {/* Hero Summary Card with SVG Macro Ring */}
      <section className="rounded-3xl bg-white p-5 shadow-card ring-1 ring-line/80">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-4">
            <MacroRing percent={view.proteinPct} sublabel="Protein" size={92} />
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 rounded-full bg-instamart-50 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-instamart-700">
                  <Sparkles className="h-3 w-3" /> {view.badge}
                </span>
                {plan.ai_curated && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-indigo-700 ring-1 ring-indigo-200/80">
                    Gemini AI Curated
                  </span>
                )}
                {plan.pg_baseline_macros?.daily_protein_g > 0 && (
                  <span className="rounded-full bg-canvas px-2.5 py-0.5 text-[10px] font-semibold text-muted tabular-nums">
                    PG offset -{plan.pg_baseline_macros.daily_protein_g}g P/day
                  </span>
                )}
              </div>
              <h2 className="mt-1 font-display text-lg font-extrabold tracking-tight text-ink sm:text-xl">
                {view.title}
              </h2>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-xs text-muted tabular-nums">
                <span>
                  <strong className="text-lg font-extrabold text-ink">
                    ₹{Math.round(view.cost).toLocaleString('en-IN')}
                  </strong>{' '}
                  / ₹{Math.round(view.budget).toLocaleString('en-IN')} budget
                </span>
                <span>•</span>
                <span>
                  <strong className="text-ink">{Math.round(view.protein)}g</strong> / {Math.round(view.targetP)}g protein
                </span>
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={onSyncCart}
            disabled={loadingSync || view.items.length === 0}
            className="hidden shrink-0 items-center justify-center gap-2 rounded-2xl bg-instamart-600 px-5 py-3 text-sm font-bold text-white shadow-sm transition hover:bg-instamart-700 active:scale-[0.99] disabled:opacity-50 lg:inline-flex"
          >
            <ShoppingCart className="h-4 w-4" />
            {loadingSync ? 'Syncing…' : `Sync to Swiggy (${view.items.length})`}
          </button>
        </div>

        {/* Calorie progress bar */}
        <div className="mt-4 border-t border-line pt-3.5">
          <div className="mb-1.5 flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5 font-semibold text-ink">
              <Flame className="h-3.5 w-3.5 text-swiggy-500" />
              Energy coverage
            </span>
            <span className="font-semibold text-muted tabular-nums">
              {Math.round(view.calories).toLocaleString('en-IN')} /{' '}
              {Math.round(view.targetC).toLocaleString('en-IN')} kcal ({calPct}%)
            </span>
          </div>
          <div className="h-2 w-full overflow-hidden rounded-full bg-canvas">
            <div
              className="h-full rounded-full bg-gradient-to-r from-swiggy-400 to-swiggy-500 transition-all duration-700"
              style={{ width: `${calPct}%` }}
            />
          </div>
        </div>
      </section>

      {/* 4-Week Shelf-Life Split Strip (Snap scroll on mobile, 4-col grid on tablet+) */}
      <section className="no-scrollbar -mx-4 flex snap-x snap-mandatory gap-3 overflow-x-auto px-4 pb-1 sm:mx-0 sm:grid sm:grid-cols-4 sm:overflow-visible sm:px-0">
        {(plan.weekly_splits || []).map((wk) => {
          const tabId = `w${wk.week_number}`
          const active = activeTab === tabId
          const total = Math.max(wk.total_cost_inr, 1)
          const bulkPct = Math.round((wk.bulk_cost_inr / total) * 100)
          return (
            <button
              key={wk.week_number}
              type="button"
              onClick={() => setActiveTab(tabId)}
              className={`min-w-[210px] shrink-0 snap-start rounded-2xl p-4 text-left transition sm:min-w-0 ${
                active
                  ? 'bg-swiggy-50 ring-2 ring-swiggy-500 shadow-card'
                  : 'bg-white ring-1 ring-line/80 shadow-card hover:shadow-cardHover'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-extrabold text-ink">
                  <Calendar className="h-3.5 w-3.5 text-swiggy-500" />
                  Week {wk.week_number}
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[10px] font-bold tabular-nums ${
                    wk.weekly_protein_pct >= 95 && wk.weekly_protein_pct <= 108
                      ? 'bg-instamart-50 text-instamart-700'
                      : 'bg-amber-50 text-amber-800'
                  }`}
                >
                  {Math.round(wk.weekly_protein_pct)}% P
                </span>
              </div>
              <div className="mt-2 font-display text-xl font-extrabold text-ink tabular-nums">
                ₹{Math.round(wk.total_cost_inr).toLocaleString('en-IN')}
              </div>
              {/* Bulk vs Fresh proportional bar */}
              <div className="mt-2 flex h-1.5 w-full overflow-hidden rounded-full bg-canvas">
                <div className="bg-sky-500" style={{ width: `${bulkPct}%` }} />
                <div className="bg-instamart-500" style={{ width: `${100 - bulkPct}%` }} />
              </div>
              <div className="mt-1.5 flex items-center justify-between text-[10px] font-semibold text-muted tabular-nums">
                <span>Bulk ₹{Math.round(wk.bulk_cost_inr)}</span>
                <span>Fresh ₹{Math.round(wk.perishable_cost_inr)}</span>
              </div>
            </button>
          )
        })}
      </section>

      {/* Diversity Bar */}
      <DiversityCard diversity={plan.category_diversity} />

      {/* Gemini 7-Day Hostel Meal Schedule (when GEMINI_API_KEY is configured) */}
      {plan.meal_schedule?.length > 0 && (
        <section className="rounded-3xl bg-white p-5 shadow-card ring-1 ring-line/80">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="font-display text-sm font-extrabold text-ink">
                7-Day Hostel Meal Schedule
              </h3>
              <p className="text-[11px] text-muted">
                Generated by {plan.ai_provider || 'Gemini AI'} using only items in your basket & appliances.
              </p>
            </div>
            <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-[10px] font-bold text-indigo-700 ring-1 ring-indigo-200">
              AI Schedule
            </span>
          </div>
          <div className="no-scrollbar -mx-1 flex snap-x snap-mandatory gap-3 overflow-x-auto px-1 pb-1 sm:grid sm:grid-cols-2 sm:overflow-visible lg:grid-cols-3">
            {plan.meal_schedule.map((row, idx) => (
              <div
                key={row.day || idx}
                className="min-w-[230px] shrink-0 snap-start rounded-2xl bg-canvas/70 p-3.5 ring-1 ring-line sm:min-w-0"
              >
                <div className="font-display text-xs font-extrabold uppercase tracking-wide text-swiggy-600">
                  {row.day}
                </div>
                <dl className="mt-2 space-y-1 text-[11px] text-ink">
                  <div>
                    <dt className="inline font-bold text-muted">Bfast: </dt>
                    <dd className="inline">{row.breakfast}</dd>
                  </div>
                  <div>
                    <dt className="inline font-bold text-muted">Lunch: </dt>
                    <dd className="inline">{row.lunch}</dd>
                  </div>
                  <div>
                    <dt className="inline font-bold text-muted">Snack: </dt>
                    <dd className="inline">{row.snack}</dd>
                  </div>
                  <div>
                    <dt className="inline font-bold text-muted">Dinner: </dt>
                    <dd className="inline">{row.dinner}</dd>
                  </div>
                </dl>
                {row.tip && (
                  <p className="mt-2 border-t border-line pt-1.5 text-[10px] italic text-muted">
                    {row.tip}
                  </p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Basket Card */}
      <section className="overflow-hidden rounded-3xl bg-white shadow-card ring-1 ring-line/80">
        {/* Segmented Horizon Tabs */}
        <div className="border-b border-line bg-canvas/50 px-3 pt-3 sm:px-4">
          <div className="no-scrollbar flex gap-1.5 overflow-x-auto pb-3">
            {HORIZON_TABS.map((tab) => {
              const active = activeTab === tab.id
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`shrink-0 rounded-xl px-3.5 py-2 text-xs font-bold transition ${
                    active
                      ? 'bg-ink text-white shadow-sm'
                      : 'bg-white text-muted ring-1 ring-line hover:text-ink'
                  }`}
                >
                  {tab.label}
                </button>
              )
            })}
          </div>
        </div>

        {/* Search & Filter Row */}
        <div className="flex flex-col gap-2.5 border-b border-line px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="no-scrollbar flex gap-1.5 overflow-x-auto">
            {[
              { id: 'all', label: `All (${view.items.length})` },
              { id: 'bulk', label: 'Bulk' },
              { id: 'fresh', label: 'Fresh' },
              { id: 'food', label: 'Food' },
              ...(syncSummary ? [{ id: 'issues', label: 'Issues' }] : []),
            ].map((chip) => (
              <button
                key={chip.id}
                type="button"
                onClick={() => setFilterKind(chip.id)}
                className={`shrink-0 rounded-full px-3 py-1 text-[11px] font-bold transition ${
                  filterKind === chip.id
                    ? 'bg-swiggy-500 text-white'
                    : 'bg-canvas text-muted hover:text-ink'
                }`}
              >
                {chip.label}
              </button>
            ))}
          </div>

          <label className="relative flex items-center">
            <Search className="pointer-events-none absolute left-3 h-3.5 w-3.5 text-muted" />
            <input
              type="text"
              placeholder="Search basket…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full rounded-xl bg-canvas py-1.5 pl-8 pr-3 text-xs font-medium text-ink ring-1 ring-line outline-none focus:bg-white focus:ring-2 focus:ring-swiggy-500 sm:w-48"
            />
          </label>
        </div>

        {/* Sync Summary Ribbon */}
        {syncSummary && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-instamart-100 bg-instamart-50 px-4 py-2.5 text-xs text-instamart-700">
            <span className="inline-flex items-center gap-1.5 font-bold">
              <ShieldCheck className="h-4 w-4" />
              Cart synced · No order placed
            </span>
            <span className="tabular-nums">Added: <strong>{syncSummary.added_count}</strong></span>
            <span className="tabular-nums">Skipped (OOS): <strong>{syncSummary.skipped_stock_count}</strong></span>
            <span className="tabular-nums">Schema: <strong>{syncSummary.failed_schema_count}</strong></span>
          </div>
        )}

        {/* Item Rows */}
        <div className="divide-y divide-line">
          {filteredItems.map((item) => (
            <div
              key={`${activeTab}-${item.item_id}`}
              className="group flex flex-col gap-3 px-4 py-3.5 transition hover:bg-canvas/40 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex min-w-0 flex-1 items-start gap-3">
                {/* Real Swiggy Product Thumbnail */}
                <div className="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-2xl bg-canvas ring-1 ring-line">
                  {item.image_url ? (
                    <img
                      src={item.image_url}
                      alt={item.name}
                      loading="lazy"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <Package className="h-5 w-5 text-muted/60" />
                  )}
                </div>

                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-display text-sm font-bold leading-snug text-ink">
                      {item.name}
                    </span>
                    {item.rating && (
                      <span className="inline-flex items-center gap-0.5 rounded-md bg-instamart-50 px-1.5 py-0.5 text-[10px] font-bold text-instamart-700 tabular-nums">
                        <Star className="h-2.5 w-2.5 fill-instamart-600 text-instamart-600" />
                        {item.rating}
                      </span>
                    )}
                    <StorageBadge kind={item.storage_kind} />
                    <BucketPill bucket={item.protein_bucket} />
                    <SyncBadge result={syncMap[item.item_id]} />
                  </div>
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted tabular-nums">
                    <span className="font-semibold text-ink">
                      {item.pack_size_text} × {item.quantity}
                    </span>
                    <span>•</span>
                    <span>{Math.round(item.total_protein_g)}g protein</span>
                    <span>•</span>
                    <span>{Math.round(item.total_calories_kcal)} kcal</span>
                    {item.restaurant_name && (
                      <>
                        <span>•</span>
                        <span className="font-medium text-swiggy-700">
                          {item.restaurant_name}
                          {item.delivery_time ? ` (${item.delivery_time})` : ''}
                        </span>
                      </>
                    )}
                    {item.reason && !item.restaurant_name && (
                      <>
                        <span className="hidden sm:inline">•</span>
                        <span className="hidden text-muted/90 sm:inline">{item.reason}</span>
                      </>
                    )}
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between gap-3 sm:justify-end">
                <div className="text-left sm:text-right tabular-nums">
                  <div className="flex items-baseline gap-1.5 sm:justify-end">
                    <span className="font-display text-base font-extrabold text-ink">
                      ₹{Math.round(item.total_price_inr).toLocaleString('en-IN')}
                    </span>
                    {item.mrp_inr && item.mrp_inr > item.unit_price_inr && (
                      <span className="text-[11px] text-muted line-through">
                        ₹{Math.round(item.mrp_inr * item.quantity)}
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-muted">
                    ₹{Math.round(item.unit_price_inr)}/pack
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => onReroll(item.item_id)}
                  disabled={loadingRerollId === item.item_id}
                  className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-white px-3 text-xs font-bold text-ink ring-1 ring-line transition hover:bg-swiggy-50 hover:text-swiggy-700 hover:ring-swiggy-200 active:scale-95 disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${
                      loadingRerollId === item.item_id ? 'animate-spin text-swiggy-500' : ''
                    }`}
                  />
                  Swap
                </button>
              </div>
            </div>
          ))}

          {filteredItems.length === 0 && (
            <div className="px-4 py-10 text-center">
              <p className="text-sm font-semibold text-ink">No matching items</p>
              <p className="mt-1 text-xs text-muted">
                Try clearing your search or switching filter chips.
              </p>
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
