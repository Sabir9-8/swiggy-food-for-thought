import React, { useEffect, useRef, useState } from 'react'
import { animate, motion } from 'framer-motion'

/**
 * ReactBits-inspired SpotlightCard: subtle cursor-following radial glow.
 */
export function SpotlightCard({
  children,
  className = '',
  glowColor = 'rgba(252, 128, 25, 0.14)',
  onClick,
  as = 'div',
}) {
  const ref = useRef(null)
  const [pos, setPos] = useState({ x: 50, y: 50, active: false })

  function handleMove(e) {
    if (!ref.current) return
    const rect = ref.current.getBoundingClientRect()
    setPos({
      x: ((e.clientX - rect.left) / rect.width) * 100,
      y: ((e.clientY - rect.top) / rect.height) * 100,
      active: true,
    })
  }

  const Tag = as === 'button' ? 'button' : 'div'
  return (
    <Tag
      ref={ref}
      type={as === 'button' ? 'button' : undefined}
      onClick={onClick}
      onMouseMove={handleMove}
      onMouseLeave={() => setPos((p) => ({ ...p, active: false }))}
      className={`relative overflow-hidden ${className}`}
    >
      <div
        className="pointer-events-none absolute inset-0 transition-opacity duration-300"
        style={{
          opacity: pos.active ? 1 : 0,
          background: `radial-gradient(360px circle at ${pos.x}% ${pos.y}%, ${glowColor}, transparent 65%)`,
        }}
      />
      <div className="relative z-10 h-full">{children}</div>
    </Tag>
  )
}

/**
 * Smooth spring-interpolated numeric counter for ₹ prices, macros, and counts.
 */
export function AnimatedNumber({ value = 0, prefix = '', suffix = '', decimals = 0 }) {
  const [display, setDisplay] = useState(Number(value) || 0)
  const prevRef = useRef(Number(value) || 0)

  useEffect(() => {
    const next = Number(value) || 0
    const controls = animate(prevRef.current, next, {
      duration: 0.65,
      ease: [0.22, 1, 0.36, 1],
      onUpdate: (latest) => setDisplay(latest),
    })
    prevRef.current = next
    return () => controls.stop()
  }, [value])

  const formatted =
    decimals > 0
      ? display.toFixed(decimals)
      : Math.round(display).toLocaleString('en-IN')

  return (
    <span className="tabular-nums">
      {prefix}
      {formatted}
      {suffix}
    </span>
  )
}

/**
 * Framer-motion shared-element sliding pill tab group (ReactBits-style fluidity).
 */
export function SlidingTabs({
  tabs,
  activeId,
  onChange,
  layoutId = 'active-pill',
  variant = 'dark',
  className = '',
}) {
  const activeClass =
    variant === 'orange'
      ? 'bg-swiggy-500 shadow-glow'
      : variant === 'white'
        ? 'bg-white shadow-card ring-1 ring-line'
        : 'bg-ink shadow-sm'

  const textActive = variant === 'white' ? 'text-ink' : 'text-white'
  const textInactive = variant === 'white' ? 'text-muted hover:text-ink' : 'text-muted hover:text-ink'

  return (
    <div className={`no-scrollbar inline-flex max-w-full items-center gap-1 overflow-x-auto rounded-2xl bg-canvas p-1 ring-1 ring-line/80 ${className}`}>
      {tabs.map((tab) => {
        const active = tab.id === activeId
        const Icon = tab.icon
        return (
          <button
            key={tab.id}
            type="button"
            onClick={() => onChange(tab.id)}
            className={`relative flex shrink-0 items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-bold transition-colors ${
              active ? textActive : textInactive
            }`}
          >
            {active && (
              <motion.span
                layoutId={layoutId}
                transition={{ type: 'spring', stiffness: 420, damping: 32 }}
                className={`absolute inset-0 rounded-xl ${activeClass}`}
              />
            )}
            <span className="relative z-10 inline-flex items-center gap-1.5">
              {Icon && <Icon className="h-3.5 w-3.5" />}
              {tab.label}
              {tab.badge !== undefined && tab.badge !== null && (
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[10px] font-extrabold leading-none ${
                    active
                      ? variant === 'white'
                        ? 'bg-swiggy-500 text-white'
                        : 'bg-white/20 text-white'
                      : 'bg-white text-ink ring-1 ring-line'
                  }`}
                >
                  {tab.badge}
                </span>
              )}
            </span>
          </button>
        )
      })}
    </div>
  )
}

/**
 * Full-bleed layer entrance wrapper for silky step-by-step UX transitions.
 */
export function LayerTransition({ children, layerKey, className = '' }) {
  return (
    <motion.div
      key={layerKey}
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
      className={className}
    >
      {children}
    </motion.div>
  )
}

/**
 * Subtle warm Swiggy aurora backdrop for hero sections.
 */
export function AuroraBackdrop() {
  return (
    <div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden="true">
      <div className="aurora-blob absolute -right-24 -top-28 h-80 w-80 rounded-full bg-swiggy-500/30 blur-3xl" />
      <div
        className="aurora-blob absolute -bottom-24 left-1/3 h-72 w-72 rounded-full bg-instamart-500/20 blur-3xl"
        style={{ animationDelay: '-4s' }}
      />
      <div
        className="aurora-blob absolute -left-20 top-10 h-64 w-64 rounded-full bg-amber-400/15 blur-3xl"
        style={{ animationDelay: '-7s' }}
      />
    </div>
  )
}
