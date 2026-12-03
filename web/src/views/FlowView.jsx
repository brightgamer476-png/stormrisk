import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { Back, ErrorNote, Loading, Section, Segmented } from '../components/ui.jsx'
import { C, num, pct, waterRamp } from '../theme.js'
import { fc, useLoad } from '../util.js'

export default function FlowView({ meta, base, setOverlay }) {
  const sizes = meta.design_storms_mm || [25, 50, 75, 100]
  const [mm, setMm] = useState(sizes[Math.min(1, sizes.length - 1)])
  const [spot, setSpot] = useState(null)
  const r = useLoad(() => api.runoff(mm), [mm])
  const det = useLoad(() => (spot ? api.spot(spot, mm) : Promise.resolve(null)), [spot, mm])

  const areasFC = useMemo(() => {
    if (!r.data || !base.areas) return null
    const m = Object.fromEntries(r.data.areas.map((a) => [a.area_id, a.mm]))
    return fc(base.areas.features.map((f) => ({ ...f, properties: { area_id: f.properties.area_id, v: (m[f.properties.area_id] || 0) / mm } })))
  }, [r.data, base.areas, mm])
  const spotsFC = useMemo(() => {
    if (!r.data || !base.spots) return null
    const m = Object.fromEntries(r.data.spots.map((s) => [s.spot_id, s.m3]))
    return fc(base.spots.features.map((f) => ({ ...f, properties: { spot_id: f.properties.spot_id, name: f.properties.name, m3: m[f.properties.spot_id] || 0 } })))
  }, [r.data, base.spots])
  const feedFC = useMemo(() => {
    const a = det.data?.inflow?.areas
    if (!a || !base.areas) return fc([])
    const tot = a.reduce((s, x) => s + x.m3, 0) || 1
    const m = Object.fromEntries(a.map((x) => [x.area_id, x.m3 / tot]))
    const mx = Math.max(...Object.values(m), 1e-9)
    return fc(base.areas.features.filter((f) => m[f.properties.area_id]).map((f) => ({ ...f, properties: { s: m[f.properties.area_id] / mx } })))
  }, [det.data, base.areas])
  const catch_ = useMemo(() => (base.catchments && spot ? fc(base.catchments.features.filter((f) => f.properties.spot_id === spot)) : fc([])), [base.catchments, spot])

  useEffect(() => {
    if (!areasFC || !spotsFC) return
    const sources = { 'fl-areas': { type: 'geojson', data: areasFC }, 'fl-spots': { type: 'geojson', data: spotsFC }, 'fl-feed': { type: 'geojson', data: feedFC }, 'fl-catch': { type: 'geojson', data: catch_ } }
    const layers = [
      { id: 'fl-areas', type: 'fill', source: 'fl-areas', paint: { 'fill-color': waterRamp(['get', 'v']), 'fill-opacity': spot ? 0.18 : 0.6 } },
      { id: 'fl-feed', type: 'fill', source: 'fl-feed', paint: { 'fill-color': waterRamp(['+', 0.25, ['*', 0.75, ['get', 's']]]), 'fill-opacity': 0.8 } },
    ]
    if (base.flowlines) {
      sources['fl-lines'] = { type: 'geojson', data: base.flowlines }
      layers.push({ id: 'fl-lines', type: 'line', source: 'fl-lines', layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': C.waterDeep, 'line-opacity': 0.75, 'line-width': ['interpolate', ['linear'], ['ln', ['+', 1, ['get', 'up_area_km2']]], 0, 0.6, 3, 3.5, 5, 6] } })
    }
    if (base.drains) {
      sources['fl-drains'] = { type: 'geojson', data: base.drains }
      layers.push({ id: 'fl-drains', type: 'line', source: 'fl-drains', paint: { 'line-color': '#4E6E9E', 'line-width': 1, 'line-dasharray': [1, 1.5] } })
    }
    layers.push(
      { id: 'fl-catch', type: 'line', source: 'fl-catch', paint: { 'line-color': C.ink, 'line-width': 2, 'line-dasharray': [2, 1.5] } },
      { id: 'fl-spots', type: 'circle', source: 'fl-spots', paint: {
        'circle-color': '#FFFFFF', 'circle-stroke-color': C.waterDeep, 'circle-stroke-width': 2,
        'circle-radius': ['interpolate', ['linear'], ['sqrt', ['get', 'm3']], 0, 3, 300, 8, 1500, 16] } },
      { id: 'fl-sel', type: 'circle', source: 'fl-spots', filter: ['==', ['get', 'spot_id'], spot || ''], paint: { 'circle-color': C.waterDeep, 'circle-radius': 6 } },
    )
    setOverlay({ sources, layers, clickable: ['fl-spots'], onClick: (f) => setSpot(f ? f.properties.spot_id : null) })
  }, [areasFC, spotsFC, feedFC, catch_, spot, base.flowlines, base.drains, setOverlay])

  const sp = base.spots?.features.find((f) => f.properties.spot_id === spot)?.properties
  const inf = det.data?.inflow
  const share = inf?.areas?.length ? inf.areas.slice(0, 5).reduce((s, a) => s + a.m3, 0) / inf.areas.reduce((s, a) => s + a.m3, 0) : null
  const tot = r.data ? r.data.areas.reduce((s, a) => s + a.m3, 0) : null
  const sizePicker = (
    <Segmented label="Storm size" value={mm} onChange={setMm} options={sizes.map((v) => ({ value: v, label: `${v} mm` }))} />
  )

  if (spot)
    return (
      <div className="view">
        <div className="detail-head">
          <Back onClick={() => setSpot(null)}>Whole city</Back>
          <h2 className="detail-title">{sp?.name || spot}</h2>
          <p className="muted">The squares lit up on the map send their water here. The dashed line outlines everything upstream.</p>
        </div>
        <Section title="Storm size">{sizePicker}</Section>
        <Section title="Water reaching this spot">
          <ErrorNote error={det.error} />
          {det.loading && !inf && <Loading>Tracing the water…</Loading>}
          {inf && (
            <>
              <p className="big-line">
                <strong>{num(inf.drain_m3)} m³</strong> reaches this spot's drain in a {mm} mm storm, from {inf.areas.length} squares
                {share != null && inf.areas.length > 5 ? `. The five biggest send ${pct(share)} of it.` : '.'}
              </p>
              <p className="muted">Water from its own small catchment: {num(inf.local_m3)} m³.</p>
            </>
          )}
        </Section>
      </div>
    )

  return (
    <div className="view">
      <Section step={1} title="Choose a storm size">{sizePicker}</Section>
      <Section step={2} title="See where the water goes">
        <ErrorNote error={r.error} />
        {r.loading && !r.data && <Loading>Working out the runoff…</Loading>}
        {tot != null && (
          <p className="big-line">
            About <strong>{num(tot / 1e6, 2)} million m³</strong> of a {mm} mm storm runs off across the map instead of soaking in.
          </p>
        )}
        <ul className="key-list">
          <li><span className="sw ramp" />Shaded squares: how much of the rain runs off there.</li>
          <li><span className="sw line" />Blue lines: where that water flows.</li>
          <li><span className="sw ring" />White circles: flood spots, sized by the water that reaches them.</li>
        </ul>
      </Section>
      <Section step={3} title="Pick a flood spot" hint="Tap a white circle on the map to see which areas feed it." />
    </div>
  )
}
