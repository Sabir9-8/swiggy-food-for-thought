import React from 'react'
import { motion } from 'framer-motion'
import {
  ArrowRight,
  Calendar,
  Flame,
  MapPin,
  Package,
  SlidersHorizontal,
  Sparkles,
  UtensilsCrossed,
  Zap,
} from 'lucide-react'
import { AnimatedNumber, AuroraBackdrop, SpotlightCard } from './MotionPrimitives.jsx'
import { PG_PRESET_OPTIONS } from './PlannerPanel.jsx'

const QUICK_LAUNCH_CARDS = [
  {
    id: 'recipes_pg',
    badge: 'RECOMMENDED',
    title: '7×3 Recipe Planner',
    subtitle: 'PG-aware meals → Reverse-BOM → live Swiggy cart',
    gradient: 'from-swiggy-500 to-amber-500',
    icon: Calendar,
    action: 'recipes',
    preset: { pgPreset: 'breakfast_and_dinner', plannerEngine: 'recipes' },
  },
  {
    id: 'monthly_bulk',
    badge: 'SAVE MORE',
    title: 'Monthly 4-Wk Split',
    subtitle: 'Bulk pantry once in Week 1, fresh refills Weeks 2–4',
    gradient: 'from-instamart-500 to-teal-600',
    icon: Package,
    action: 'cart',
    preset: { plannerEngine: 'cart', pgPreset: 'none' },
  },
  {
    id: 'dorm_kettle',
    badge: 'HOSTEL HACK',
    title: 'Kettle-Only Plan',
    subtitle: 'Zero-gas meals in ≤10 mins using just a kettle & fridge',
    gradient: 'from-indigo-500 to-violet-600',
    icon: Zap,
    action: 'recipes',
    preset: {
      plannerEngine: 'recipes',
      appliances: ['kettle', 'fridge'],
      maxCookMinutes: 10,
    },
  },
  {
    id: 'high_protein_veg',
    badge: 'HIGH PROTEIN',
    title: 'Pure Veg Gains',
    subtitle: 'Paneer, curd, soya, dal & oats matched to 95–105% P',
    gradient: 'from-emerald-600 to-lime-600',
    icon: Flame,
    action: 'recipes',
    preset: { plannerEngine: 'recipes', diet: 'veg', weeklyBudget: 1500 },
  },
]

const SHOWCASE_RECIPES = [
  { title: 'Pepper Chicken & Rice', kcal: 695, protein: 42, mins: 18, tag: 'Lunch', color: 'from-rose-500/15 to-swiggy-500/10' },
  { title: 'PB Banana Kettle Oats', kcal: 560, protein: 19, mins: 5, tag: 'Breakfast', color: 'from-amber-400/20 to-orange-400/10' },
  { title: 'Moong Dal Khichdi & Dahi', kcal: 665, protein: 27, mins: 18, tag: 'Comfort', color: 'from-instamart-500/15 to-lime-400/10' },
  { title: 'Paneer Bhurji & Toast', kcal: 515, protein: 26, mins: 10, tag: 'Jain / Veg', color: 'from-indigo-400/15 to-sky-400/10' },
  { title: 'Boiled Eggs & Masala Poha', kcal: 510, protein: 20, mins: 10, tag: 'Student Fav', color: 'from-amber-500/15 to-yellow-400/10' },
  { title: 'Soya Pulao & Fresh Curd', kcal: 655, protein: 32, mins: 15, tag: 'Budget King', color: 'from-teal-500/15 to-emerald-400/10' },
  { title: 'Tofu Rice Stir-Bowl', kcal: 615, protein: 24, mins: 14, tag: 'Vegan', color: 'from-emerald-500/15 to-cyan-400/10' },
  { title: 'Ragi Roti & Moong Dal', kcal: 600, protein: 23, mins: 18, tag: 'High Fiber', color: 'from-orange-500/15 to-rose-400/10' },
]

export default function DiscoverLayer({
  weeklyBudget,
  monthlyBudget,
  diet,
  pgPreset,
  heightCm,
  weightKg,
  selectedAddress,
  health,
  needsAuth,
  onConnect,
  onOpenConfigure,
  onOpenAddress,
  onOpenProfile,
  onQuickLaunch,
  onStartGenerate,
}) {
  const pg = PG_PRESET_OPTIONS.find((p) => p.id === pgPreset) || PG_PRESET_OPTIONS[0]
  const dietLabel =
    { non_veg: 'Non-Veg', egg: 'Eggetarian', veg: 'Pure Veg', vegan: 'Vegan', jain: 'Jain' }[diet] || diet
  const addrTag = selectedAddress?.addressTag || selectedAddress?.label || selectedAddress?.addressCategory

  return (
    <div className="space-y-8 pb-8">
      {/* FULL-BLEED SWIGGY SUPER-APP HERO */}
      <section className="relative w-full overflow-hidden rounded-[2rem] bg-gradient-to-br from-[#171722] via-[#222234] to-[#2e1e13] px-6 py-10 text-white shadow-cardHover sm:px-10 sm:py-12 lg:px-14 lg:py-14">
        <AuroraBackdrop />

        <div className="relative z-10 grid items-center gap-8 lg:grid-cols-12">
          <div className="space-y-5 lg:col-span-7">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3.5 py-1 text-[11px] font-bold uppercase tracking-wider text-swiggy-200 ring-1 ring-white/15 backdrop-blur">
                <Sparkles className="h-3.5 w-3.5 text-swiggy-400" />
                Swiggy Food for Thought 2.0
              </span>
              {health.gemini_enabled && (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-indigo-500/25 px-3 py-1 text-[11px] font-bold text-indigo-100 ring-1 ring-indigo-400/30">
                  Gemini AI Curated
                </span>
              )}
              {addrTag && (
                <button
                  type="button"
                  onClick={onOpenAddress}
                  className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-[11px] font-semibold text-white/90 ring-1 ring-white/15 transition hover:bg-white/20"
                >
                  <MapPin className="h-3 w-3 text-swiggy-400" />
                  {addrTag}
                </button>
              )}
            </div>

            <h1 className="font-display text-3xl font-extrabold leading-[1.08] tracking-tight sm:text-5xl xl:text-6xl">
              Your Swiggy,
              <br />
              <span className="bg-gradient-to-r from-swiggy-400 via-amber-300 to-swiggy-500 bg-clip-text text-transparent">
                planned for the week.
              </span>
            </h1>

            <p className="max-w-xl text-sm leading-relaxed text-white/75 sm:text-base">
              Pick a budget, diet, and PG meals. We build your BMI-calibrated <strong>7×3 menu</strong>,
              query <strong>live Instamart & Food SKUs</strong> for the exact ingredients, preview every
              stock swap, and fill your cart safely — zero auto-orders.
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              {needsAuth ? (
                <button
                  type="button"
                  onClick={onConnect}
                  className="btn-sheen inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-swiggy-500 to-swiggy-600 px-6 py-3.5 text-sm font-extrabold text-white shadow-glow transition hover:brightness-105 active:scale-[0.98]"
                >
                  Connect Swiggy Account
                  <ArrowRight className="h-4 w-4" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={onStartGenerate}
                  className="btn-sheen inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-swiggy-500 to-swiggy-600 px-6 py-3.5 text-sm font-extrabold text-white shadow-glow transition hover:brightness-105 active:scale-[0.98]"
                >
                  <Sparkles className="h-4 w-4" />
                  Build My 7×3 Meal Plan
                  <ArrowRight className="h-4 w-4" />
                </button>
              )}
              <button
                type="button"
                onClick={onOpenConfigure}
                className="inline-flex items-center gap-2 rounded-2xl bg-white/10 px-5 py-3.5 text-sm font-bold text-white ring-1 ring-white/20 backdrop-blur transition hover:bg-white/20 active:scale-[0.98]"
              >
                <SlidersHorizontal className="h-4 w-4 text-swiggy-300" />
                Customize Preferences
              </button>
            </div>
          </div>

          {/* Right Live Bento Snapshot spanning remaining desktop width */}
          <div className="grid grid-cols-2 gap-3 lg:col-span-5">
            <SpotlightCard
              as="button"
              onClick={onOpenConfigure}
              glowColor="rgba(252,128,25,0.28)"
              className="rounded-3xl bg-white/10 p-5 text-left ring-1 ring-white/15 backdrop-blur-md transition hover:bg-white/15"
            >
              <div className="text-[11px] font-bold uppercase tracking-wider text-white/60">
                Weekly Budget
              </div>
              <div className="mt-1.5 font-display text-2xl font-extrabold sm:text-3xl">
                <AnimatedNumber value={weeklyBudget} prefix="₹" />
              </div>
              <div className="mt-1 text-xs text-white/65">
                ₹{Number(monthlyBudget || 0).toLocaleString('en-IN')}/month synced
              </div>
            </SpotlightCard>

            <SpotlightCard
              as="button"
              onClick={onOpenConfigure}
              glowColor="rgba(16,156,114,0.3)"
              className="rounded-3xl bg-white/10 p-5 text-left ring-1 ring-white/15 backdrop-blur-md transition hover:bg-white/15"
            >
              <div className="text-[11px] font-bold uppercase tracking-wider text-white/60">
                PG Offset
              </div>
              <div className="mt-1.5 font-display text-2xl font-extrabold text-instamart-100 sm:text-3xl">
                -<AnimatedNumber value={pg.p} suffix="g" />
              </div>
              <div className="mt-1 text-xs text-white/65">
                {pg.label} · -{pg.kcal} kcal/day
              </div>
            </SpotlightCard>

            <SpotlightCard
              as="button"
              onClick={onOpenConfigure}
              glowColor="rgba(252,128,25,0.25)"
              className="rounded-3xl bg-white/10 p-5 text-left ring-1 ring-white/15 backdrop-blur-md transition hover:bg-white/15"
            >
              <div className="text-[11px] font-bold uppercase tracking-wider text-white/60">
                Active Diet
              </div>
              <div className="mt-1.5 font-display text-xl font-extrabold sm:text-2xl">
                {dietLabel}
              </div>
              <div className="mt-1 text-xs text-white/65">Strict regex & allergy guard</div>
            </SpotlightCard>

            <SpotlightCard
              as="button"
              onClick={onOpenProfile}
              glowColor="rgba(99,102,241,0.3)"
              className="rounded-3xl bg-white/10 p-5 text-left ring-1 ring-white/15 backdrop-blur-md transition hover:bg-white/15"
            >
              <div className="text-[11px] font-bold uppercase tracking-wider text-white/60">
                BMI & Kitchen
              </div>
              <div className="mt-1.5 font-display text-xl font-extrabold sm:text-2xl">
                {heightCm && weightKg ? `${heightCm}cm · ${weightKg}kg` : 'Smart Default'}
              </div>
              <div className="mt-1 text-xs text-white/65">Tap to calibrate targets</div>
            </SpotlightCard>
          </div>
        </div>
      </section>

      {/* LAYER 1: SWIGGY SERVICE LAUNCH TILES (4-wide edge-to-edge) */}
      <section>
        <div className="mb-4 flex items-end justify-between">
          <div>
            <h2 className="font-display text-xl font-extrabold tracking-tight text-ink sm:text-2xl">
              Pick your planning mode
            </h2>
            <p className="text-xs text-muted sm:text-sm">
              One-tap Swiggy presets — launches right into the interactive planner layer.
            </p>
          </div>
        </div>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {QUICK_LAUNCH_CARDS.map((card, idx) => {
            const Icon = card.icon
            return (
              <motion.div
                key={card.id}
                initial={{ opacity: 0, y: 14 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: idx * 0.05, duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
              >
                <SpotlightCard
                  as="button"
                  onClick={() => onQuickLaunch(card.preset)}
                  className="group flex h-full w-full flex-col justify-between rounded-3xl bg-white p-5 text-left shadow-card ring-1 ring-line transition duration-200 hover:-translate-y-1 hover:shadow-cardHover hover:ring-swiggy-200"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`inline-flex h-11 w-11 items-center justify-center rounded-2xl bg-gradient-to-br ${card.gradient} text-white shadow-sm transition group-hover:scale-105`}
                      >
                        <Icon className="h-5 w-5" />
                      </span>
                      <span className="rounded-full bg-canvas px-2.5 py-0.5 text-[10px] font-extrabold tracking-wider text-muted">
                        {card.badge}
                      </span>
                    </div>
                    <h3 className="mt-4 font-display text-lg font-extrabold text-ink">
                      {card.title}
                    </h3>
                    <p className="mt-1 text-xs leading-relaxed text-muted">{card.subtitle}</p>
                  </div>
                  <div className="mt-5 inline-flex items-center gap-1.5 text-xs font-extrabold text-swiggy-600 transition group-hover:translate-x-1">
                    Launch layer <ArrowRight className="h-3.5 w-3.5" />
                  </div>
                </SpotlightCard>
              </motion.div>
            )
          })}
        </div>
      </section>

      {/* HORIZONTAL SWIGGY-STYLE RECIPE SHOWCASE */}
      <section>
        <div className="mb-4 flex items-end justify-between">
          <div>
            <h2 className="font-display text-xl font-extrabold tracking-tight text-ink sm:text-2xl">
              Popular hostel meals in our matrix
            </h2>
            <p className="text-xs text-muted sm:text-sm">
              Balanced for satiety, protein target band (~95–105%), carb volume & fiber floor.
            </p>
          </div>
          <button
            type="button"
            onClick={onOpenConfigure}
            className="hidden shrink-0 items-center gap-1 text-xs font-extrabold text-swiggy-600 hover:underline sm:inline-flex"
          >
            Build yours <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="no-scrollbar -mx-4 flex snap-x snap-mandatory gap-4 overflow-x-auto px-4 pb-2 sm:mx-0 sm:px-0">
          {SHOWCASE_RECIPES.map((r, i) => (
            <motion.button
              key={r.title}
              type="button"
              onClick={onOpenConfigure}
              initial={{ opacity: 0, x: 12 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: i * 0.04, duration: 0.3 }}
              className="group min-w-[235px] shrink-0 snap-start rounded-3xl bg-white p-4 text-left shadow-card ring-1 ring-line transition hover:-translate-y-1 hover:shadow-cardHover hover:ring-swiggy-200"
            >
              <div className={`flex h-24 items-end justify-between rounded-2xl bg-gradient-to-br ${r.color} p-3`}>
                <span className="rounded-full bg-white/90 px-2.5 py-0.5 text-[10px] font-extrabold text-ink shadow-sm">
                  {r.tag}
                </span>
                <UtensilsCrossed className="h-7 w-7 text-ink/25 transition group-hover:scale-110 group-hover:text-swiggy-500/60" />
              </div>
              <h3 className="mt-3 font-display text-sm font-extrabold text-ink leading-snug">
                {r.title}
              </h3>
              <div className="mt-2 flex items-center gap-2 text-[11px] font-semibold text-muted tabular-nums">
                <span className="rounded-md bg-swiggy-50 px-1.5 py-0.5 text-swiggy-700">{r.kcal} kcal</span>
                <span className="rounded-md bg-instamart-50 px-1.5 py-0.5 text-instamart-700">{r.protein}g P</span>
                <span>{r.mins}m</span>
              </div>
            </motion.button>
          ))}
        </div>
      </section>

      {/* LAYERED HOW-IT-WORKS STRIP */}
      <section className="grid gap-4 rounded-3xl bg-white p-6 shadow-card ring-1 ring-line md:grid-cols-4">
        {[
          { step: '01', title: 'Discover & Pick Mode', desc: 'Choose Recipes → BOM, Monthly Split, or Kettle-only.' },
          { step: '02', title: 'Layer Your Setup', desc: '3-step slide-over: Budget & PG, Diet, and BMI/Kitchen.' },
          { step: '03', title: 'Interactive 7×3 Studio', desc: 'Full-screen weekly menu with one-tap single-slot reroll.' },
          { step: '04', title: 'Preview & Fill Cart', desc: 'Slide-over Swiggy cart maps every recipe to live SKUs.' },
        ].map((item) => (
          <div key={item.step} className="flex flex-col gap-1.5">
            <span className="font-display text-xs font-extrabold tracking-widest text-swiggy-500">
              LAYER {item.step}
            </span>
            <h3 className="font-display text-sm font-extrabold text-ink">{item.title}</h3>
            <p className="text-xs leading-relaxed text-muted">{item.desc}</p>
          </div>
        ))}
      </section>
    </div>
  )
}
