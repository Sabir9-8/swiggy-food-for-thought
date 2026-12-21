import React from 'react'
import {
  Briefcase,
  CheckCircle2,
  Home,
  MapPin,
  RefreshCw,
  Users,
  X,
} from 'lucide-react'

function CategoryIcon({ category = '' }) {
  const key = category.toUpperCase()
  if (key === 'HOME') return <Home className="h-4 w-4" />
  if (key === 'WORK' || key === 'OFFICE') return <Briefcase className="h-4 w-4" />
  if (key === 'FRIENDS_AND_FAMILY') return <Users className="h-4 w-4" />
  return <MapPin className="h-4 w-4" />
}

export default function AddressSheet({
  open,
  onClose,
  addresses,
  selectedAddressId,
  onSelect,
  loading,
  error,
  onRefresh,
  needsAuth,
  onConnect,
}) {
  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-ink/45 backdrop-blur-[2px] sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Select delivery address"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-t-3xl bg-white shadow-2xl sm:rounded-3xl animate-fade-up pb-safe"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Mobile grab handle */}
        <div className="mx-auto mt-2.5 h-1.5 w-10 rounded-full bg-stone-200 sm:hidden" />

        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div>
            <h2 className="font-display text-base font-extrabold text-ink">
              Delivery Address
            </h2>
            <p className="text-xs text-muted">
              Used for real Swiggy Instamart & Food pricing & stock.
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            {!needsAuth && (
              <button
                type="button"
                onClick={onRefresh}
                disabled={loading}
                className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-canvas text-ink transition hover:bg-swiggy-50 hover:text-swiggy-600 disabled:opacity-50"
                aria-label="Refresh addresses"
              >
                <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-canvas text-muted transition hover:bg-stone-200 hover:text-ink"
              aria-label="Close address picker"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="max-h-[65vh] space-y-2.5 overflow-y-auto px-5 py-4">
          {needsAuth ? (
            <div className="rounded-2xl bg-swiggy-50 p-5 text-center ring-1 ring-swiggy-200">
              <MapPin className="mx-auto h-7 w-7 text-swiggy-500" />
              <p className="mt-2 font-display text-sm font-bold text-ink">
                Connect Swiggy to load saved addresses
              </p>
              <p className="mt-1 text-xs text-muted">
                No mock addresses are used in Live MCP mode.
              </p>
              <button
                type="button"
                onClick={onConnect}
                className="mt-4 rounded-2xl bg-swiggy-500 px-5 py-2.5 text-xs font-bold text-white shadow-glow hover:bg-swiggy-600"
              >
                Connect Swiggy Account
              </button>
            </div>
          ) : error && addresses.length === 0 ? (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-center">
              <p className="text-xs font-semibold text-amber-900">{error}</p>
              <button
                type="button"
                onClick={onRefresh}
                disabled={loading}
                className="mt-3 rounded-xl bg-amber-600 px-4 py-2 text-xs font-bold text-white hover:bg-amber-700 disabled:opacity-60"
              >
                {loading ? 'Retrying…' : 'Retry Addresses'}
              </button>
            </div>
          ) : addresses.length === 0 && !loading ? (
            <div className="rounded-2xl bg-canvas p-5 text-center text-xs text-muted">
              No saved addresses found on this Swiggy account.
            </div>
          ) : (
            addresses.map((addr) => {
              const id = addr.id || addr.addressId
              const isSelected = id === selectedAddressId
              const tag = addr.addressTag || addr.label || addr.addressCategory || 'Saved Address'
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => {
                    onSelect(id)
                    onClose()
                  }}
                  className={`flex w-full items-start gap-3 rounded-2xl p-3.5 text-left transition ring-1 ${
                    isSelected
                      ? 'bg-swiggy-50/70 ring-2 ring-swiggy-500'
                      : 'bg-white ring-line hover:bg-canvas/60 hover:ring-stone-300'
                  }`}
                >
                  <div
                    className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                      isSelected
                        ? 'bg-swiggy-500 text-white'
                        : 'bg-canvas text-ink'
                    }`}
                  >
                    <CategoryIcon category={addr.addressCategory || ''} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-display text-sm font-extrabold text-ink">
                        {tag}
                      </span>
                      {isSelected && (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-swiggy-600" />
                      )}
                    </div>
                    {addr.addressLine && (
                      <p className="mt-0.5 line-clamp-2 text-xs leading-relaxed text-muted">
                        {addr.addressLine}
                      </p>
                    )}
                    {addr.addressCategory && addr.addressTag && (
                      <span className="mt-1.5 inline-block rounded-full bg-white px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-muted ring-1 ring-line">
                        {addr.addressCategory.replace(/_/g, ' ')}
                      </span>
                    )}
                  </div>
                </button>
              )
            })
          )}
        </div>
      </div>
    </div>
  )
}
