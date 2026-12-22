const API_BASE =
  import.meta.env.VITE_API_BASE_URL !== undefined
    ? import.meta.env.VITE_API_BASE_URL
    : typeof window !== 'undefined' && window.location.port === '5173'
      ? '/api'
      : ''

async function request(path, options = {}) {
  const resp = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
    ...options,
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    const err = new Error(data.detail || `Request failed (${resp.status})`)
    err.status = resp.status
    err.code = data.code
    err.upstreamStatus = data.upstream_status
    err.loginUrl = data.login_url
    throw err
  }
  return data
}

export function fetchHealth() {
  return request('/health')
}

export function fetchAuthStatus() {
  return request('/auth/status', { cache: 'no-store' })
}

export function demoLogin() {
  return request('/auth/demo', { method: 'POST' })
}

export function phoneLogin(phone) {
  return request('/auth/phone', {
    method: 'POST',
    body: JSON.stringify({ phone }),
  })
}

export function fetchProfile() {
  return request('/profile', { cache: 'no-store' })
}

export function saveProfile(profile) {
  return request('/profile', {
    method: 'PUT',
    body: JSON.stringify(profile),
  })
}

export function mergeProfile(payload) {
  return request('/profile/merge', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function deleteProfile() {
  return request('/profile', {
    method: 'DELETE',
  })
}

export function fetchAddresses() {
  return request('/addresses')
}

export function fetchLoginUrl() {
  return request('/auth/login')
}

export function logoutSwiggy() {
  return request('/auth/logout', { method: 'POST' })
}

export function generatePlan(intake) {
  return request('/plan', {
    method: 'POST',
    body: JSON.stringify(intake),
  })
}

export function generatePlanSchedule(plan) {
  return request('/plan/schedule', {
    method: 'POST',
    body: JSON.stringify(plan),
  })
}

export function rerollPlanItem(plan, excludeItemId) {
  return request('/plan/reroll', {
    method: 'POST',
    body: JSON.stringify({
      plan,
      exclude_item_id: excludeItemId,
      horizon: 'both',
    }),
  })
}

export function syncCart(items, addressId, recoveryEvents = []) {
  return request('/cart/sync', {
    method: 'POST',
    body: JSON.stringify({
      items,
      addressId,
      recovery_events: recoveryEvents,
    }),
  })
}

export function generateRecipePlan(intake) {
  return request('/plan/recipes', {
    method: 'POST',
    body: JSON.stringify(intake),
  })
}

export function rerollRecipeSlot(plan, day, slot, excludeRecipeId) {
  return request('/plan/reroll-slot', {
    method: 'POST',
    body: JSON.stringify({
      plan,
      day,
      slot,
      exclude_recipe_id: excludeRecipeId,
    }),
  })
}

export function fetchCartPreview(plan, horizon = 'weekly', addressId = null, essentialQuantities = {}) {
  return request('/plan/cart-preview', {
    method: 'POST',
    body: JSON.stringify({
      plan,
      horizon,
      addressId,
      essential_quantities: essentialQuantities,
    }),
  })
}

export function fetchPlannerMetrics(windowHours = 24) {
  return request(`/metrics/planner?window_hours=${encodeURIComponent(windowHours)}`, {
    cache: 'no-store',
  })
}
