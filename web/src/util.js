import { useEffect, useRef, useState } from 'react'

// Debounce by content, not identity: views pass fresh objects like {rain, gust} on every render,
// and the returned value must only change (and trigger a new request) when the numbers change.
export function useDebounced(value, ms = 300) {
  const key = JSON.stringify(value)
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, ms])
  return v
}

// Run an async loader whenever deps change; keeps the last good result while loading.
export function useLoad(fn, deps) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const seq = useRef(0)
  useEffect(() => {
    const n = ++seq.current
    setState((s) => ({ ...s, loading: true, error: null }))
    Promise.resolve()
      .then(fn)
      .then((data) => n === seq.current && setState({ data: data ?? null, error: null, loading: false }))
      .catch((error) => n === seq.current && setState((s) => ({ data: s.data, error, loading: false })))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  return state
}

export const prefersReducedMotion = () =>
  typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches

// polygon approximating a circle of radius r metres around [lon, lat]
export function circlePolygon([lon, lat], r, n = 48) {
  const coords = []
  const dLat = r / 111320
  const dLon = r / (111320 * Math.cos((lat * Math.PI) / 180))
  for (let k = 0; k <= n; k++) {
    const a = (k / n) * 2 * Math.PI
    coords.push([lon + dLon * Math.cos(a), lat + dLat * Math.sin(a)])
  }
  return { type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [coords] } }
}

export const fc = (features) => ({ type: 'FeatureCollection', features })

// The map file may hold only some road segments (a big city's side streets are left out), so look them up by
// their `i` (row in the risk arrays) instead of by position.
const segIndex = new WeakMap()
export function segFeature(segments, i) {
  if (!segments) return null
  let m = segIndex.get(segments)
  if (!m) {
    m = new Map(segments.features.map((f) => [f.properties.i, f]))
    segIndex.set(segments, m)
  }
  return m.get(i) || null
}

export function midpoint(feature) {
  const g = feature.geometry
  const c = g.type === 'LineString' ? g.coordinates : g.type === 'MultiLineString' ? g.coordinates[0] : null
  if (!c) return g.coordinates
  return c[Math.floor(c.length / 2)]
}

export function bboxOf(geom) {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity
  const walk = (c) => {
    if (typeof c[0] === 'number') {
      w = Math.min(w, c[0]); e = Math.max(e, c[0]); s = Math.min(s, c[1]); n = Math.max(n, c[1])
    } else c.forEach(walk)
  }
  walk(geom.coordinates)
  return [w, s, e, n]
}
