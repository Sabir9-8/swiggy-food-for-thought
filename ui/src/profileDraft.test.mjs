import test from 'node:test'
import assert from 'node:assert/strict'

import {
  INITIAL_PROFILE,
  GUEST_DRAFT_KEY,
  extractProfileFields,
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

test('extractProfileFields excludes per-run budgets and Swiggy addressId', () => {
  const extracted = extractProfileFields({
    diet: 'veg',
    allergies: ['Dairy', 'peanut '],
    weekly_budget_inr: 2200,
    monthly_budget_inr: 8800,
    address_id: 'addr_123',
    addressId: 'addr_123',
  })
  assert.equal(extracted.diet, 'veg')
  assert.deepEqual(extracted.allergies, ['dairy', 'peanut'])
  assert.equal(extracted.weekly_budget_inr, undefined)
  assert.equal(extracted.monthly_budget_inr, undefined)
  assert.equal(extracted.address_id, undefined)
  assert.equal(extracted.addressId, undefined)
})

test('validateProfileDraft allows optional blank metrics and rejects out-of-range inputs', () => {
  const blankOk = validateProfileDraft({ ...INITIAL_PROFILE, height_cm: '', weight_kg: '', age: '' })
  assert.equal(blankOk.valid, true)
  assert.equal(blankOk.normalized.height_cm, null)
  assert.equal(blankOk.normalized.weight_kg, null)
  assert.equal(blankOk.normalized.age, null)

  const bad = validateProfileDraft({
    ...INITIAL_PROFILE,
    height_cm: 95,
    weight_kg: 12,
    age: 13,
    max_cook_minutes_per_day: -5,
  })
  assert.equal(bad.valid, false)
  assert.ok(bad.fieldErrors.height_cm)
  assert.ok(bad.fieldErrors.weight_kg)
  assert.ok(bad.fieldErrors.age)
  assert.ok(bad.fieldErrors.max_cook_minutes_per_day)
  assert.equal(bad.normalized, null)
})

test('logged-out guest commitProfileDraft writes strictly to localStorage without remote call', async () => {
  let remoteCalls = 0
  const storage = createMemoryStorage()
  const res = await commitProfileDraft({
    draft: { ...INITIAL_PROFILE, diet: 'jain', allergies: ['Soy '] },
    isSignedIn: false,
    guestId: 'guest_v2_1',
    storage,
    saveRemoteFn: async () => {
      remoteCalls += 1
      return {}
    },
  })
  assert.equal(res.ok, true)
  assert.equal(res.mode, 'guest')
  assert.equal(remoteCalls, 0)
  const stored = loadGuestDraft(storage)
  assert.equal(stored.guest_id, 'guest_v2_1')
  assert.equal(stored.profile.diet, 'jain')
  assert.deepEqual(stored.profile.allergies, ['soy'])
})

test('signed-in commitProfileDraft fires one explicit PUT and clears guest draft', async () => {
  const sent = []
  const storage = createMemoryStorage()
  const res = await commitProfileDraft({
    draft: {
      ...INITIAL_PROFILE,
      height_cm: 175,
      weight_kg: 68,
      diet: 'egg',
      allergies: ['Gluten', 'dairy'],
      appliances: ['kettle', 'fridge'],
      max_cook_minutes_per_day: 25,
    },
    isSignedIn: true,
    storage,
    saveRemoteFn: async (profile) => {
      sent.push(profile)
      return {
        authenticated: true,
        source: 'supabase',
        profile,
        updated_at: '2026-12-20T15:00:00Z',
      }
    },
  })
  assert.equal(res.ok, true)
  assert.equal(res.mode, 'account')
  assert.equal(res.source, 'supabase')
  assert.equal(sent.length, 1)
  assert.deepEqual(sent[0].allergies, ['dairy', 'gluten'])
  assert.equal(sent[0].weekly_budget_inr, undefined)
  assert.equal(storage.getItem(GUEST_DRAFT_KEY), null)
})

test('failed signed-in saveProfile surfaces upstream Supabase error cleanly', async () => {
  const err = new Error('Supabase profile save failed (HTTP 403, code 42501): permission denied.')
  err.status = 502
  const res = await commitProfileDraft({
    draft: { ...INITIAL_PROFILE, weight_kg: 70 },
    isSignedIn: true,
    saveRemoteFn: async () => {
      throw err
    },
  })
  assert.equal(res.ok, false)
  assert.equal(res.status, 502)
  assert.match(res.errors[0], /403/)
})
