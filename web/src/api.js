// Thin wrapper around the Python API (stormrisk/export/serve.py).
async function j(url, opts) {
  const r = await fetch(url, opts)
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try {
      const b = await r.json()
      if (b.detail) msg = typeof b.detail === 'string' ? b.detail : JSON.stringify(b.detail)
    } catch {
      /* not json */
    }
    throw new Error(msg)
  }
  return r.json()
}

const qs = (p) => new URLSearchParams(Object.fromEntries(Object.entries(p).filter(([, v]) => v !== null && v !== undefined)))

export const api = {
  meta: () => j('/api/meta'),
  data: (name) => j(`/api/data/${name}`),
  scenario: (p) => j(`/api/risk/scenario?${qs(p)}`),
  live: (h, refresh = false) => j(`/api/live?h=${h}${refresh ? '&refresh=true' : ''}`),
  spot: (id, mm = 50) => j(`/api/spots/${encodeURIComponent(id)}?storm_mm=${mm}`),
  segment: (i) => j(`/api/segments/${i}`),
  storm: (id) => j(`/api/storms/${encodeURIComponent(id)}`),
  runoff: (mm) => j(`/api/runoff?storm_mm=${mm}`),
  plan: (lakh, mm) => j(`/api/plan?budget_lakh=${lakh}&storm_mm=${mm}`),
  whatif: (ids, mm) =>
    j('/api/plan/whatif', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ site_ids: ids, storm_mm: mm }),
    }),
  crews: (p) => j(`/api/crews?${qs(p)}`),
  reports: () => j('/api/reports'),
  addReport: (form) => j('/api/reports', { method: 'POST', body: form }),
  subscribe: (body) =>
    j('/api/alerts/subscribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
}
