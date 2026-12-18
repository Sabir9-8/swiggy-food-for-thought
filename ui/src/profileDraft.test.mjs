import test from 'node:test'
import assert from 'node:assert/strict'

import {
  INITIAL_PROFILE,
  GUEST_DRAFT_KEY,
  validateProfileDraft,
  commitProfileDraft,
  loadGuestDraft,
} from './profileDraft.js'

function createMemoryStorage() {
  const map = new Map()
  return {
    getItem(k) {
      return map.has(k) ? map.get(k) : null
    },
    setItem(k, v) {
      map.set(k, String(v))
    },
    removeItem(k) {
      map.delete(k)
    },
  }
}

test('validateProfileDraft rejects missing or out-of-range fields with inline field errors', () => {
  const bad = validateProfileDraft({
    ...INITIAL_PROFILE,
    height_cm: '',
    weight_kg: 12,
    age: 14.5,
    max_cook_time_min: -5,
  })
  assert.equal(bad.valid, false)
  assert.ok(bad.fieldErrors.height_cm)
  assert.ok(bad.fieldErrors.weight_kg)
  assert.ok(bad.fieldErrors.age)
  assert.ok(bad.fieldErrors.max_cook_time_min)
  assert.equal(bad.normalized, null)
})

test('invalid Update Profile submit sends zero PUT /profile requests and writes nothing', async () => {
  const calls = []
  const storage = createMemoryStorage()
  const res = await commitProfileDraft({
    draft: { ...INITIAL_PROFILE, weight_kg: '' },
    isSignedIn: true,
    storage,
    fetchFn: async (url, opts) => {
      calls.push({ url, opts })
      return { ok: true, status: 200, json: async () => ({}) }
    },
  })
  assert.equal(res.ok, false)
  assert.equal(calls.length, 0)
  assert.equal(storage.getItem(GUEST_DRAFT_KEY), null)
})

test('logged-out guest Update Profile writes strictly to localStorage without PUT /profile', async () => {
  const calls = []
  const storage = createMemoryStorage()
  const res = await commitProfileDraft({
    draft: { ...INITIAL_PROFILE, dietary_preference: 'jain', allergies: ['Peanut '] },
    isSignedIn: false,
    guestId: 'guest_eval_1',
    storage,
    fetchFn: async (url, opts) => {
      calls.push({ url, opts })
      return { ok: true, status: 200, json: async () => ({}) }
    },
  })
  assert.equal(res.ok, true)
  assert.equal(res.mode, 'guest')
  assert.equal(calls.length, 0)
  const stored = loadGuestDraft(storage)
  assert.equal(stored.guest_id, 'guest_eval_1')
  assert.equal(stored.profile.dietary_preference, 'jain')
  assert.deepEqual(stored.profile.allergies, ['peanut'])
})

test('signed-in Update Profile fires exactly one explicit PUT /profile with validated payload', async () => {
  const calls = []
  const storage = createMemoryStorage()
  const res = await commitProfileDraft({
    draft: {
      ...INITIAL_PROFILE,
      height_cm: 180,
      weight_kg: 76,
      dietary_preference: 'non_veg',
      allergies: ['Gluten', 'dairy'],
      appliances: ['induction', 'pan', 'fridge'],
      max_cook_time_min: 25,
    },
    isSignedIn: true,
    apiBase: '/api',
    storage,
    fetchFn: async (url, opts) => {
      calls.push({ url, method: opts.method, body: JSON.parse(opts.body) })
      return {
        ok: true,
        status: 200,
        json: async () => ({
          authenticated: true,
          source: 'supabase',
          profile: JSON.parse(opts.body),
          updated_at: '2026-12-18T12:00:00Z',
        }),
      }
    },
  })
  assert.equal(res.ok, true)
  assert.equal(res.mode, 'account')
  assert.equal(res.source, 'supabase')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/api/profile')
  assert.equal(calls[0].method, 'PUT')
  assert.deepEqual(calls[0].body.allergies, ['dairy', 'gluten'])
  assert.equal(calls[0].body.weekly_budget_inr, undefined)
})

test('failed signed-in PUT /profile surfaces Supabase error without reporting synced', async () => {
  const errMsg = 'Supabase profile save failed (HTTP 403, code 42501): permission denied for table user_profiles.'
  const res = await commitProfileDraft({
    draft: { ...INITIAL_PROFILE, weight_kg: 79 },
    isSignedIn: true,
    apiBase: '/api',
    fetchFn: async () => ({
      ok: false,
      status: 502,
      json: async () => ({ detail: errMsg, upstream_status: 403, code: '42501' }),
    }),
  })
  assert.equal(res.ok, false)
  assert.equal(res.status, 502)
  assert.equal(res.errors[0], errMsg)
})
