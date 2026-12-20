import React from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Flame,
  Leaf,
  Package,
  UtensilsCrossed,
  X,
  XCircle,
} from 'lucide-react'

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
