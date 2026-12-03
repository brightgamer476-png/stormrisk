import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { BeforeAfter, ErrorNote, Loading, Note, Section, Slider, Stat } from '../components/ui.jsx'
import { C, lakh, num, spotRadius, waterRamp } from '../theme.js'
import { fc, useDebounced, useLoad } from '../util.js'

// satellite footprints and many open spaces have no name: say what and how big
const KINDS = { building: 'Building', school: 'School', college: 'College', hospital: 'Hospital', government: 'Government office',
  park: 'Park', playground: 'Playground', open_space: 'Open space' }
function siteName(s) {
  if (s.name) return s.name
  const what = KINDS[s.kind] || (s.type === 'roof_storage' ? 'Rooftop' : 'Open space')
  return `${what}, ${num(s.area_m2)} m²`
}

export default function CaptureView({ meta, base, setOverlay, mapRef }) {
  const [budget, setBudget] = useState(Math.round((meta.planner?.budget_inr || 5e7) / 1e5))
  const [mm, setMm] = useState(meta.planner?.design_storm_mm || 75)
  const q = useDebounced({ budget, mm }, 400)
  const plan = useLoad(() => api.plan(q.budget, q.mm), [q])
  const [off, setOff] = useState(new Set())
  useEffect(() => setOff(new Set()), [plan.data])
  const active = useMemo(() => (plan.data?.sites || []).filter((s) => !off.has(s.cand_id)).map((s) => s.cand_id), [plan.data, off])
  const qa = useDebounced(active, 350)
  const wi = useLoad(() => (plan.data ? api.whatif(qa, q.mm) : Promise.resolve(null)), [qa, plan.data])

  const spotsById = useMemo(() => Object.fromEntries((base.spots?.features || []).map((f) => [f.properties.spot_id, f.properties])), [base.spots])
  const cut = useMemo(() => Object.fromEntries((wi.data?.spots || []).map((s) => [s.spot_id, s.before > 0 ? 1 - s.after / s.before : 0])), [wi.data])
  const sitesFC = useMemo(() => fc((plan.data?.sites || []).map((s) => ({ type: 'Feature',
    properties: { id: s.cand_id, t: s.type === 'roof_storage' ? 'roof' : 'well', c: s.captured_m3, on: off.has(s.cand_id) ? 0 : 1 },
    geometry: { type: 'Point', coordinates: [s.lon, s.lat] } }))), [plan.data, off])
  const spotsFC = useMemo(() => base.spots && fc(base.spots.features.map((f) => ({ ...f, properties: { spot_id: f.properties.spot_id, cut: cut[f.properties.spot_id] || 0 } }))), [base.spots, cut])

  useEffect(() => {
    if (!spotsFC) return
    setOverlay({
      sources: { 'cap-sites': { type: 'geojson', data: sitesFC }, 'cap-spots': { type: 'geojson', data: spotsFC } },
      layers: [
        { id: 'cap-spots', type: 'circle', source: 'cap-spots', paint: { 'circle-color': waterRamp(['min', 1, ['*', 8, ['get', 'cut']]]), 'circle-radius': spotRadius, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } },
        { id: 'cap-sites', type: 'circle', source: 'cap-sites', paint: {
          'circle-color': ['case', ['==', ['get', 't'], 'roof'], C.water, C.tree],
          'circle-opacity': ['case', ['==', ['get', 'on'], 1], 0.9, 0.15],
          'circle-stroke-color': '#fff', 'circle-stroke-width': 1,
          'circle-radius': ['interpolate', ['linear'], ['sqrt', ['get', 'c']], 0, 3, 10, 6, 30, 12] } },
      ],
      clickable: ['cap-sites'],
      onClick: (f) => {
        if (!f) return
        const id = f.properties.id
        setOff((o) => { const n = new Set(o); n.has(id) ? n.delete(id) : n.add(id); return n })
      },
    })
  }, [sitesFC, spotsFC, setOverlay])

  const p = plan.data
  const rows = useMemo(() => {
    if (!p || !wi.data) return []
    const after = Object.fromEntries(wi.data.spots.map((s) => [s.spot_id, s]))
    return p.top_spots.slice(0, 8).map((t) => ({ id: t.spot_id, name: spotsById[t.spot_id]?.name || t.spot_id, before: after[t.spot_id]?.before || t.before, after: after[t.spot_id]?.after ?? t.after }))
  }, [p, wi.data, spotsById])

  return (
    <div className="view">
      <Section step={1} title="Set the plan">
        <div className="sliders">
          <Slider label="Budget" value={budget} onChange={setBudget} min={25} max={5000} step={25} unit="lakh ₹" />
          <Slider label="Storm to plan for" value={mm} onChange={setMm} min={20} max={150} step={5} unit="mm" hint="The plan picks sites that help most in a storm of this size." />
        </div>
        <Note tone="warn">Costs and recharge capacities are placeholders until the KSCST rainwater harvesting cell and BWSSB share local figures.</Note>
      </Section>

      <Section step={2} title="The plan" hint="Tap a site on the map to switch it off or on. The numbers update.">
        <ErrorNote error={plan.error} />
        {plan.loading && !p && <Loading>Choosing the best sites…</Loading>}
        {p && (
          <>
            <div className={`stats${plan.loading || wi.loading ? ' busy' : ''}`}>
              <Stat value={num(p.sites.length - off.size)} label="sites in the plan" />
              <Stat value={num(wi.data?.captured_m3 ?? p.captured_m3)} label="m³ of water kept off the roads" tone="water" />
              <Stat value={num(p.sites.filter((s) => !off.has(s.cand_id)).reduce((a, s) => a + s.cost_inr, 0) / 1e5)} label={`lakh ₹ spent of ${num(p.budget_inr / 1e5)}`} />
            </div>
            <p className="muted">
              Chosen from {num(p.n_candidates)} roofs and open spaces whose water flows through a flood spot, best value first. On average{' '}
              {num(p.mean_excess_removed_pct, 1)}% of each overloaded spot's extra water is removed, and {p.spots_fixed} of {p.spots_with_excess} such
              spots come back within their capacity.
            </p>
          </>
        )}
      </Section>

      {rows.length > 0 && (
        <Section title="Water reaching the worst spots">
          <BeforeAfter rows={rows} />
          <p className="key-inline"><span className="sw before" /> without the plan <span className="sw after" /> with the plan</p>
        </Section>
      )}

      {p && (
        <Section title="Sites, best first" hint="Tap a site to find it on the map.">
          <ul className="list scroll">
            {p.sites.slice(0, 60).map((s) => (
              <li key={s.cand_id} className={off.has(s.cand_id) ? 'dim' : ''}>
                <button type="button" onClick={() => mapRef.current?.flyTo([s.lon, s.lat], 17)}>
                  <span className={`chip ${s.type === 'roof_storage' ? 'water' : 'tree'}`}>{s.type === 'roof_storage' ? 'Roof' : 'Recharge'}</span>
                  <span className="grow">{siteName(s)}</span>
                  <span className="num">{num(s.captured_m3)} m³</span>
                  <span className="num muted">{lakh(s.cost_inr)}</span>
                </button>
              </li>
            ))}
          </ul>
          <p className="muted">Goal: {p.objective.replace('_', ' ')}; spot capacity from {p.capacity_from}.</p>
        </Section>
      )}
    </div>
  )
}
