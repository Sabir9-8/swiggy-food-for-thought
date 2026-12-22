import React, { useState } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Flame,
  Info,
  Leaf,
  Package,
  RefreshCw,
  UtensilsCrossed,
  X,
  XCircle,
} from 'lucide-react'
import { fetchPlannerMetrics } from '../api.js'

export const BUCKET_META = {
  eggs: { label: 'Eggs', color: 'bg-amber-400', soft: 'bg-amber-50 text-amber-800 ring-amber-200/80' },
  meat: { label: 'Meat', color: 'bg-rose-500', soft: 'bg-rose-50 text-rose-700 ring-rose-200/80' },
  fish: { label: 'Fish', color: 'bg-sky-500', soft: 'bg-sky-50 text-sky-700 ring-sky-200/80' },
  dairy: { label: 'Dairy', color: 'bg-indigo-400', soft: 'bg-indigo-50 text-indigo-700 ring-indigo-200/80' },
  plant_legume: {
    label: 'Plant & Staples',
    color: 'bg-instamart-500',
    soft: 'bg-instamart-50 text-instamart-700 ring-instamart-100',
  },
  supplement: {
    label: 'Supplement',
    color: 'bg-purple-500',
    soft: 'bg-purple-50 text-purple-700 ring-purple-200/80',
  },
  food_meal: {
    label: 'Food Top-Up',
    color: 'bg-swiggy-500',
    soft: 'bg-swiggy-50 text-swiggy-700 ring-swiggy-200/80',
  },
}

export function SwiggyPinLogo({ className = 'h-9 w-9' }) {
  return (
    <div
      className={`flex shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-swiggy-400 to-swiggy-600 text-white shadow-glow ${className}`}
      aria-hidden="true"
    >
      <svg viewBox="0 0 32 32" className="h-5 w-5" fill="currentColor">
        <path d="M16 4C10.5 4 6 8.4 6 13.8c0 6 6.4 12.6 8.7 14.7a1.9 1.9 0 0 0 2.6 0C19.6 26.4 26 19.8 26 13.8 26 8.4 21.5 4 16 4Zm0 13.2a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7Z" />
      </svg>
    </div>
  )
}

export function MacroRing({ percent = 0, label = 'Protein', sublabel = '', size = 88 }) {
  const clamped = Math.max(0, Math.min(percent, 120))
  const visualPct = Math.min(percent, 100)
  const stroke = 8
  const radius = (size - stroke) / 2
  const circumference = 2 * Math.PI * radius
  const dashOffset = circumference - (visualPct / 100) * circumference

  const isOptimal = percent >= 95 && percent <= 108
  const strokeColor = isOptimal ? '#109c72' : percent > 108 ? '#fc8019' : '#f59e0b'

  return (
    <div className="relative flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="#eceef2"
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={strokeColor}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={dashOffset}
          className="transition-all duration-700 ease-out"
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <span className="font-display text-base font-extrabold leading-none text-ink tabular-nums">
          {Math.round(clamped)}%
        </span>
        <span className="mt-0.5 text-[10px] font-semibold uppercase tracking-wide text-muted">
          {sublabel || label}
        </span>
      </div>
    </div>
  )
}

export function StorageBadge({ kind }) {
  if (kind === 'bulk_shelf_stable') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-sky-700 ring-1 ring-sky-200/80">
        <Package className="h-2.5 w-2.5" /> Bulk · Wk 1
      </span>
    )
  }
  if (kind === 'food_topup') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-swiggy-50 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-swiggy-700 ring-1 ring-swiggy-200">
        <UtensilsCrossed className="h-2.5 w-2.5" /> Swiggy Food
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-instamart-50 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-instamart-700 ring-1 ring-instamart-100">
      <Leaf className="h-2.5 w-2.5" /> Fresh
    </span>
  )
}

export function BucketPill({ bucket }) {
  const meta = BUCKET_META[bucket] || {
    label: bucket,
    color: 'bg-stone-400',
    soft: 'bg-stone-100 text-stone-700 ring-stone-200',
  }
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ring-1 ${meta.soft}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${meta.color}`} />
      {meta.label}
    </span>
  )
}

export function SyncBadge({ result }) {
  if (!result) return null
  if (result.status === 'added') {
    return (
      <span
        title={result.reason}
        className="inline-flex items-center gap-1 rounded-full bg-instamart-50 px-2.5 py-0.5 text-[11px] font-semibold text-instamart-700 ring-1 ring-instamart-100"
      >
        <CheckCircle2 className="h-3.5 w-3.5" /> Added
      </span>
    )
  }
  if (result.status === 'skipped_stock') {
    return (
      <span
        title={result.reason}
        className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800 ring-1 ring-amber-200"
      >
        <AlertTriangle className="h-3.5 w-3.5" /> Out of Stock
      </span>
    )
  }
  return (
    <span
      title={result.reason}
      className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 text-[11px] font-semibold text-rose-700 ring-1 ring-rose-200"
    >
      <XCircle className="h-3.5 w-3.5" /> Schema Issue
    </span>
  )
}

const RECOVERY_META = {
  available: {
    label: 'Available',
    cls: 'bg-instamart-50 text-instamart-700 ring-instamart-100',
    Icon: CheckCircle2,
  },
  substituted: {
    label: 'Substituted',
    cls: 'bg-amber-50 text-amber-800 ring-amber-200',
    Icon: RefreshCw,
  },
  food_fallback: {
    label: 'Food Fallback',
    cls: 'bg-swiggy-50 text-swiggy-700 ring-swiggy-200',
    Icon: UtensilsCrossed,
  },
  rerolled: {
    label: 'Rerolled',
    cls: 'bg-sky-50 text-sky-700 ring-sky-200',
    Icon: RefreshCw,
  },
  dropped: {
    label: 'Dropped',
    cls: 'bg-rose-50 text-rose-700 ring-rose-200',
    Icon: XCircle,
  },
  carried_over: {
    label: 'Carried Over',
    cls: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
    Icon: Package,
  },
}

const ROLE_META = {
  core_anchor: {
    label: 'Core Anchor',
    cls: 'bg-indigo-50 text-indigo-700 ring-indigo-200/80',
  },
  functional_enabler: {
    label: 'Essential',
    cls: 'bg-amber-50 text-amber-800 ring-amber-200/80',
  },
  optional_swappable: {
    label: 'Optional',
    cls: 'bg-stone-100 text-stone-700 ring-stone-200',
  },
}

export function RecoveryBadge({ status, title = '' }) {
  if (!status) return null
  const meta = RECOVERY_META[status] || RECOVERY_META.available
  const Icon = meta.Icon
  return (
    <span
      title={title || meta.label}
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ring-1 ${meta.cls}`}
    >
      <Icon className="h-2.5 w-2.5" />
      {meta.label}
    </span>
  )
}

export function RolePill({ role }) {
  if (!role) return null
  const meta = ROLE_META[role]
  if (!meta) return null
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide ring-1 ${meta.cls}`}>
      {meta.label}
    </span>
  )
}

export function FoodEstimatePill({ nutritionSource, variancePct, confidence }) {
  if (nutritionSource !== 'food_estimate') return null
  const pct = typeof variancePct === 'number' ? Math.round(variancePct * 100) : 22
  return (
    <span
      title={`Restaurant estimate${confidence ? ` (${confidence} confidence)` : ''}: macros may vary ±${pct}%`}
      className="inline-flex items-center gap-0.5 rounded-full bg-orange-50 px-1.5 py-0.5 text-[9px] font-bold text-orange-800 ring-1 ring-orange-200 tabular-nums"
    >
      <UtensilsCrossed className="h-2.5 w-2.5" /> Est. ±{pct}%
    </span>
  )
}

export function SwapDiffPopover({ item, note = '' }) {
  const [open, setOpen] = useState(false)
  const sku = item?.sku || item?.matched_sku
  const hasDiff =
    item?.original_ingredient ||
    item?.recovery_status === 'substituted' ||
    item?.recovery_status === 'food_fallback' ||
    item?.recovery_status === 'rerolled' ||
    Boolean(item?.carryover_from_week)
  if (!hasDiff) return null

  const oldName = item?.original_ingredient || item?.ingredient_name || item?.canonical_name || 'Original'
  const newName = sku?.name || item?.swap_suggestion || 'Replacement pending'
  const priceVal = sku?.total_price_inr ?? sku?.unit_price_inr ?? item?.est_weekly_cost_inr ?? null
  const protVal = sku?.total_protein_g ?? sku?.protein_g_per_unit ?? null
  const calVal = sku?.total_calories_kcal ?? sku?.calories_kcal_per_unit ?? null

  return (
    <span className="relative inline-flex">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-0.5 rounded-full bg-canvas px-1.5 py-0.5 text-[9px] font-bold text-ink ring-1 ring-line hover:bg-white"
        aria-expanded={open}
        aria-label={`View swap diff for ${oldName}`}
      >
        <Info className="h-2.5 w-2.5 text-swiggy-600" />
        Diff
      </button>
      {open && (
        <span
          role="tooltip"
          className="absolute left-0 top-full z-30 mt-1 w-60 rounded-xl bg-white p-2.5 text-left text-[10px] text-ink shadow-xl ring-1 ring-line"
        >
          <span className="flex items-center justify-between gap-1 font-extrabold text-ink">
            <span>Swap Details</span>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="text-[9px] font-bold text-muted hover:text-ink"
            >
              Close
            </button>
          </span>
          <span className="mt-1 flex items-center gap-1 text-[10px] text-muted">
            <span className="truncate font-semibold text-rose-700 line-through">{oldName}</span>
            <ArrowRight className="h-2.5 w-2.5 shrink-0" />
            <span className="truncate font-bold text-instamart-700">{newName}</span>
          </span>
          <span className="mt-1.5 flex flex-wrap gap-1 tabular-nums">
            {priceVal !== null && (
              <span className="rounded bg-canvas px-1.5 py-0.5 font-bold">₹{Math.round(priceVal)}</span>
            )}
            {protVal !== null && (
              <span className="rounded bg-instamart-50 px-1.5 py-0.5 font-bold text-instamart-700">
                {Math.round(protVal)}g P
              </span>
            )}
            {calVal !== null && (
              <span className="rounded bg-swiggy-50 px-1.5 py-0.5 font-bold text-swiggy-700">
                {Math.round(calVal)} kcal
              </span>
            )}
            {item?.carryover_from_week && (
              <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-bold text-emerald-700">
                Wk {item.carryover_from_week} carryover
              </span>
            )}
          </span>
          {(note || item?.recovery_note || item?.swap_suggestion) && (
            <span className="mt-1 block text-[9px] leading-snug text-muted">
              {note || item?.recovery_note || item?.swap_suggestion}
            </span>
          )}
        </span>
      )}
    </span>
  )
}

export function TelemetryChip({ windowHours = 24 }) {
  const [open, setOpen] = useState(false)
  const [metrics, setMetrics] = useState(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')

  async function toggle() {
    const next = !open
    setOpen(next)
    if (next && !metrics && !loading) {
      setLoading(true)
      setErr('')
      try {
        const data = await fetchPlannerMetrics(windowHours)
        setMetrics(data)
      } catch (e) {
        setErr(e?.message || 'Unavailable')
      } finally {
        setLoading(false)
      }
    }
  }

  async function refresh() {
    setLoading(true)
    setErr('')
    try {
      const data = await fetchPlannerMetrics(windowHours)
      setMetrics(data)
    } catch (e) {
      setErr(e?.message || 'Unavailable')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        onClick={toggle}
        className="inline-flex items-center gap-1 rounded-full bg-canvas px-2.5 py-1 text-[10px] font-bold text-muted ring-1 ring-line transition hover:bg-white hover:text-ink"
      >
        <Activity className="h-3 w-3 text-swiggy-600" />
        {open ? 'Hide Telemetry' : 'Telemetry'}
      </button>
      {open && (
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 rounded-xl bg-canvas/90 px-3 py-1.5 text-[10px] text-ink ring-1 ring-line tabular-nums">
          {loading ? (
            <span className="text-muted">Loading…</span>
          ) : err ? (
            <span className="text-rose-700">{err}</span>
          ) : metrics ? (
            <>
              <span>
                429s: <strong className={metrics.mcp_429_count > 0 ? 'text-amber-800' : 'text-instamart-700'}>{metrics.mcp_429_count}</strong>
              </span>
              <span>
                Cache: <strong>{Math.round((metrics.ai_cache_hit_ratio || 0) * 100)}%</strong>
              </span>
              <span>
                MCP avg: <strong>{Math.round(metrics.mcp_avg_latency_ms || 0)}ms</strong>
              </span>
              <span>
                Recoveries: <strong>{metrics.recovery_total}</strong>
              </span>
              <button
                type="button"
                onClick={refresh}
                className="font-bold text-swiggy-600 hover:underline"
              >
                Refresh
              </button>
            </>
          ) : null}
        </div>
      )}
    </div>
  )
}

export function RecoverySummaryRibbon({ summary, compact = false }) {
  if (!summary) return null
  const counts = [
    { key: 'available', label: 'Available', cls: 'text-instamart-700 bg-instamart-50 ring-instamart-100' },
    { key: 'substituted', label: 'Substituted', cls: 'text-amber-800 bg-amber-50 ring-amber-200' },
    { key: 'food_fallback', label: 'Food Fallback', cls: 'text-swiggy-700 bg-swiggy-50 ring-swiggy-200' },
    { key: 'rerolled', label: 'Rerolled', cls: 'text-sky-700 bg-sky-50 ring-sky-200' },
    { key: 'dropped', label: 'Dropped', cls: 'text-rose-700 bg-rose-50 ring-rose-200' },
  ]
  const total = counts.reduce((acc, c) => acc + (summary[c.key] || 0), 0)
  if (total === 0) return null
  const hasRecoveries =
    (summary.substituted || 0) +
      (summary.food_fallback || 0) +
      (summary.rerolled || 0) +
      (summary.dropped || 0) >
    0

  return (
    <div
      className={`flex flex-wrap items-center gap-1.5 ${
        compact ? 'px-5 py-2 border-b border-line bg-canvas/50' : 'rounded-2xl bg-white px-3.5 py-2.5 shadow-card ring-1 ring-line/80'
      }`}
    >
      <span className="mr-1 text-[10px] font-extrabold uppercase tracking-wider text-muted">
        {hasRecoveries ? 'Partial-BOM Recovery' : 'BOM Status'}
      </span>
      {counts.map(({ key, label, cls }) => {
        const val = summary[key] || 0
        if (val === 0 && key !== 'available') return null
        return (
          <span
            key={key}
            className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-bold ring-1 tabular-nums ${cls}`}
          >
            <span>{label}:</span>
            <strong>{val}</strong>
          </span>
        )
      })}
    </div>
  )
}

export function DietDot({ diet = 'veg' }) {
  const isNonVeg = diet === 'non_veg'
  const isEgg = diet === 'egg'
  const border = isNonVeg ? 'border-rose-600' : isEgg ? 'border-amber-500' : 'border-instamart-600'
  const fill = isNonVeg ? 'bg-rose-600' : isEgg ? 'bg-amber-500' : 'bg-instamart-600'
  return (
    <span
      className={`inline-flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-[3px] border-[1.5px] ${border}`}
      aria-hidden="true"
    >
      <span className={`h-1.5 w-1.5 rounded-full ${fill}`} />
    </span>
  )
}

export function PlanSkeleton() {
  return (
    <div className="space-y-4 animate-fade-up" aria-busy="true" aria-label="Optimizing meal plan">
      <div className="rounded-3xl bg-white p-5 shadow-card">
        <div className="flex items-center gap-5">
          <div className="skeleton h-[88px] w-[88px] shrink-0 rounded-full" />
          <div className="flex-1 space-y-2.5">
            <div className="skeleton h-4 w-40 rounded-full" />
            <div className="skeleton h-7 w-56 rounded-xl" />
            <div className="skeleton h-3 w-full max-w-xs rounded-full" />
          </div>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[1, 2, 3, 4].map((n) => (
          <div key={n} className="rounded-2xl bg-white p-4 shadow-card space-y-2">
            <div className="skeleton h-3 w-16 rounded-full" />
            <div className="skeleton h-6 w-20 rounded-lg" />
            <div className="skeleton h-2 w-full rounded-full" />
          </div>
        ))}
      </div>
      <div className="rounded-3xl bg-white p-4 shadow-card space-y-3">
        {[1, 2, 3, 4].map((n) => (
          <div key={n} className="flex items-center justify-between gap-3 py-2">
            <div className="space-y-2 flex-1">
              <div className="skeleton h-4 w-48 rounded-full" />
              <div className="skeleton h-3 w-64 max-w-full rounded-full" />
            </div>
            <div className="skeleton h-8 w-20 rounded-xl" />
          </div>
        ))}
      </div>
    </div>
  )
}

export function Toast({ toast, onDismiss }) {
  if (!toast) return null
  const isError = toast.type === 'error'
  return (
    <div
      role="status"
      className="fixed bottom-24 left-1/2 z-50 w-[calc(100%-2rem)] max-w-md -translate-x-1/2 lg:bottom-6 lg:left-auto lg:right-6 lg:translate-x-0 animate-fade-up"
    >
      <div
        className={`flex items-center gap-3 rounded-2xl px-4 py-3 text-sm font-medium shadow-xl ring-1 ${
          isError
            ? 'bg-rose-600 text-white ring-rose-500'
            : 'bg-ink text-white ring-white/10'
        }`}
      >
        {isError ? (
          <AlertTriangle className="h-4 w-4 shrink-0 text-rose-100" />
        ) : (
          <Flame className="h-4 w-4 shrink-0 text-swiggy-400" />
        )}
        <span className="flex-1 text-[13px] leading-snug">{toast.message}</span>
        <button
          type="button"
          onClick={onDismiss}
          className="rounded-lg p-1 text-white/70 hover:bg-white/10 hover:text-white"
          aria-label="Dismiss notification"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
    </div>
  )
}
