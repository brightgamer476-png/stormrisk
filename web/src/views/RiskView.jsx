import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { Card, ErrorNote, Loading, Meter, Note, Presets, Section, Segmented, Slider, Stat } from '../components/ui.jsx'
import { label } from '../labels.js'
import { C, num, pct, riskWidth, ringRadius, spotRadius, treeRamp, waterRamp } from '../theme.js'
import { fc, midpoint, segFeature, useDebounced, useLoad } from '../util.js'

export function riskSegmentsFC(segments, seg) {
  if (!segments || !seg) return null
  const { pw, pt } = seg
  return fc(
    segments.features.map((f) => {
      const i = f.properties.i
      const a = (pw[i] || 0) / 1000
      const b = (pt[i] || 0) / 1000
      return { type: 'Feature', geometry: f.geometry, properties: { i, r: f.properties.r, pw: a, pt: b, pb: 1 - (1 - a) * (1 - b), dom: a >= b ? 'w' : 't' } }
    }),
  )
}

export function riskLayers(prefix, selected) {
  return [
    {
      id: `${prefix}-seg`, type: 'line', source: `${prefix}-seg`, filter: ['>=', ['get', 'pb'], 0.05],
      layout: { 'line-cap': 'round', 'line-sort-key': ['get', 'pb'] },
      paint: { 'line-color': ['case', ['==', ['get', 'dom'], 'w'], waterRamp(['get', 'pb']), treeRamp(['get', 'pb'])], 'line-width': riskWidth(['get', 'pb']) },
    },
    {
      id: `${prefix}-seg-sel`, type: 'line', source: `${prefix}-seg`, filter: ['==', ['get', 'i'], selected?.type === 'seg' ? selected.i : -1],
      paint: { 'line-color': C.ink, 'line-width': ['interpolate', ['linear'], ['zoom'], 11, 3, 16, 10], 'line-opacity': 0.35 },
    },
    {
      id: `${prefix}-spots`, type: 'circle', source: `${prefix}-spots`,
      paint: { 'circle-color': waterRamp(['coalesce', ['get', 'p'], 0]), 'circle-radius': spotRadius, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.6 },
    },
    {
      id: `${prefix}-spot-sel`, type: 'circle', source: `${prefix}-spots`, filter: ['==', ['get', 'spot_id'], selected?.type === 'spot' ? selected.id : ''],
      paint: { 'circle-color': 'rgba(0,0,0,0)', 'circle-radius': ringRadius(5), 'circle-stroke-color': C.ink, 'circle-stroke-width': 2.5 },
    },
  ]
}

// Demo and many real side streets have no name in OSM: describe them by the nearest flood spot instead.
function nearestName(spots, [x, y]) {
  let best = null
  let bd = Infinity
  for (const f of spots || []) {
    const [a, b] = f.geometry.coordinates
    const d = (a - x) ** 2 + ((b - y) * 1.0) ** 2
    if (d < bd) {
      bd = d
      best = f
    }
  }
  return best && bd < 1e-5 ? best.properties.name : null
}

export function roadName(base, i, name, highway, mid) {
  if (name) return name
  const f = segFeature(base.segments, i)
  const at = mid || (f ? midpoint(f) : null)
  const near = at ? nearestName(base.spots?.features, at) : null
  if (near) return `Road near ${near}`
  return highway && !/^(road|unclassified)$/.test(highway) ? `Unnamed ${highway.replaceAll('_', ' ')} road` : 'Unnamed road'
}

const when = (iso) => new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })

// One click sets every slider; the sliders then fine-tune it. With a real storm record the presets are its
// typical, heavy, severe and worst storms, so they stay inside the range the models learned from.
const FIXED = [
  { id: 'light', label: 'Light', rain: 25, peak: 15, gust: 35, ante: 10 },
  { id: 'heavy', label: 'Heavy', rain: 70, peak: 40, gust: 55, ante: 20 },
  { id: 'severe', label: 'Severe', rain: 120, peak: 70, gust: 75, ante: 40 },
  { id: 'extreme', label: 'Extreme', rain: 180, peak: 100, gust: 100, ante: 80 },
]
const step5 = (v, lo) => Math.max(lo, Math.round(v / 5) * 5)
function presetsFor(meta) {
  const q = meta.provenance?.storm_quantiles
  const list = !q?.['0.97'] ? FIXED : [
    ['typical', 'Typical', '0.5', 10], ['heavy', 'Heavy', '0.9', 20], ['severe', 'Severe', '0.97', 40], ['worst', 'Worst', '1.0', 60],
  ].map(([id, label, k, ante]) => {
    const rain = step5(q[k].total_mm, 10)
    return { id, label, rain, peak: Math.min(rain, step5(q[k].peak60_mm, 5)), gust: step5(q[k].gust_kmh ?? 40, 10), ante }
  })
  return list.map((p) => ({ ...p, sub: `${p.rain} mm` }))
}

function SegmentCard({ i, props, name, onClose }) {
  const d = useLoad(() => api.segment(i), [i])
  const t = d.data?.trees_summary
  return (
    <Card title={name} onClose={onClose}>
      <p className="big-line">
        <strong>{pct(props.pb)}</strong> chance this stretch is blocked
      </p>
      <dl className="facts">
        <dt>By flooding</dt><dd>{pct(props.pw)}</dd>
        <dt>By a fallen tree</dt><dd>{pct(props.pt)}</dd>
        {t && <><dt>Trees within 15 m</dt><dd>{num(t.n_trees)}{t.n_big ? `, ${num(t.n_big)} big` : ''}</dd></>}
        {t?.max_girth_cm > 0 && <><dt>Biggest trunk girth</dt><dd>{num(t.max_girth_cm)} cm</dd></>}
        {t?.concrete_pct != null && <><dt>Concrete around roots</dt><dd>{num(t.concrete_pct)}% ({t.concrete_src})</dd></>}
      </dl>
      {d.data?.trees?.length > 0 && (
        <table className="mini">
          <thead><tr><th>Tree</th><th>Girth</th><th>Health</th></tr></thead>
          <tbody>
            {d.data.trees.slice(0, 6).map((tr) => (
              <tr key={tr.tree_id}>
                <td>{tr.species}{tr.prone ? ' (fall-prone)' : ''}</td>
                <td>{tr.girth_cm ? `${num(tr.girth_cm)} cm` : '–'}</td>
                <td>{tr.health}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}

function SpotCard({ id, p, reasons, spot, onClose, goSpot }) {
  const th = spot?.properties?.threshold_60min_mm
  return (
    <Card title={spot?.properties?.name || id} onClose={onClose}>
      <p className="big-line">
        <strong>{pct(p)}</strong> chance it floods in this storm
      </p>
      <p className="muted">{th ? `It usually floods when the wettest hour brings about ${num(th)} mm.` : 'It rarely floods in the storms on record.'}</p>
      {reasons && <p className="reasons">Main reasons: {reasons.split(',').map(label).join('; ').toLowerCase()}.</p>}
      <button type="button" className="btn secondary" onClick={() => goSpot(id)}>Open the full spot page</button>
    </Card>
  )
}

export default function RiskView({ meta, base, setOverlay, mapRef, goSpot }) {
  const PRESETS = useMemo(() => presetsFor(meta), [meta])
  const start = PRESETS[1]
  const [mode, setMode] = useState('whatif')
  const [rain, setRain] = useState(start.rain)
  const [peak, setPeak] = useState(start.peak)
  const [gust, setGust] = useState(start.gust)
  const [ante, setAnte] = useState(start.ante)
  const [h, setH] = useState(0)
  const [sel, setSel] = useState(null)
  const q = useDebounced({ rain, peak: Math.min(peak, rain), gust, ante }, 250)
  // separate loaders, so switching to the forecast never shows the what-if result while it downloads
  const whatif = useLoad(
    () => (mode === 'whatif' ? api.scenario({ rain_mm: q.rain, peak60_mm: q.peak, gust_kmh: q.gust, ante5_mm: q.ante }) : null),
    [mode, q],
  )
  const forecast = useLoad(() => (mode === 'live' ? api.live(h) : null), [mode, h])
  const res = mode === 'whatif' ? whatif : forecast
  const data = res.data
  const segFC = useMemo(() => riskSegmentsFC(base.segments, data?.seg), [base.segments, data])
  const spotP = useMemo(() => Object.fromEntries((data?.spots || []).map((s) => [s.spot_id, s])), [data])
  const spotFC = useMemo(
    () => base.spots && fc(base.spots.features.map((f) => ({ ...f, properties: { ...f.properties, p: spotP[f.properties.spot_id]?.p ?? null } }))),
    [base.spots, spotP],
  )

  useEffect(() => {
    if (!segFC || !spotFC) return
    setOverlay({
      sources: { 'risk-seg': { type: 'geojson', data: segFC }, 'risk-spots': { type: 'geojson', data: spotFC } },
      layers: riskLayers('risk', sel),
      clickable: ['risk-spots', 'risk-seg'],
      onClick: (f) => {
        if (!f) return setSel(null)
        if (f.layer.id === 'risk-spots') setSel({ type: 'spot', id: f.properties.spot_id })
        else setSel({ type: 'seg', i: f.properties.i })
      },
    })
  }, [segFC, spotFC, sel, setOverlay])

  // read the picked stretch's chances straight from the risk arrays: it may not be in the map file
  const selSeg = useMemo(() => {
    if (sel?.type !== 'seg' || !data?.seg) return null
    const pw = (data.seg.pw[sel.i] || 0) / 1000
    const pt = (data.seg.pt[sel.i] || 0) / 1000
    return { pw, pt, pb: 1 - (1 - pw) * (1 - pt), r: segFeature(base.segments, sel.i)?.properties.r || sel.road || '' }
  }, [sel, data, base.segments])
  const topSpots = useMemo(() => [...(data?.spots || [])].filter((s) => s.p != null).sort((a, b) => b.p - a.p).slice(0, 8), [data])
  const spotById = useMemo(() => Object.fromEntries((base.spots?.features || []).map((f) => [f.properties.spot_id, f])), [base.spots])
  // one row per road: the riskiest stretch of each
  const topRoads = useMemo(() => {
    const seen = new Set()
    const out = []
    for (const t of data?.top_segments || []) {
      const name = roadName(base, t.i, t.road, t.highway, t.mid)
      if (seen.has(name)) continue
      seen.add(name)
      out.push({ ...t, name })
      if (out.length === 8) break
    }
    return out
  }, [data, base])
  const s = data?.summary
  const live = data?.live
  const shownPeak = Math.min(peak, rain)
  const preset = PRESETS.find((p) => p.rain === rain && p.peak === shownPeak && p.gust === gust && p.ante === ante)?.id
  const applyPreset = (p) => {
    setRain(p.rain)
    setPeak(p.peak)
    setGust(p.gust)
    setAnte(p.ante)
  }

  return (
    <div className="view">
      <Section step={1} title="Choose a storm">
        <Segmented label="Storm source" value={mode} onChange={(v) => { setMode(v); setSel(null) }}
          options={[{ value: 'whatif', label: 'Make a storm' }, { value: 'live', label: 'Live forecast' }]} />

        {mode === 'whatif' ? (
          <>
            <Presets label="Ready-made storms" options={PRESETS} value={preset} onPick={applyPreset} />
            {meta.provenance?.storm_quantiles?.['0.97'] && (
              <p className="hint">Ready-made storms come from the {num(meta.provenance.counts?.storms)} storms on record since{' '}
                {meta.provenance.storm_period?.[0]?.slice(0, 4)}: a typical one, the heaviest tenth, the heaviest 3% and the worst.
                {meta.provenance.weather === 'era5' ? ' Rain is from a 10 km weather grid, so street-level downpours read lower.' : ''}</p>
            )}
            <div className="sliders">
              <Slider label="Total rain" value={rain} onChange={setRain} min={10} max={200} step={5} unit="mm" />
              <Slider label="Rain in the wettest hour" value={shownPeak} onChange={setPeak} min={5} max={Math.max(10, rain)} step={5} unit="mm"
                hint={`Matters most for flooding. The city's alert goes off at ${meta.rule_mm_per_hour} mm in an hour.`} />
              <Slider label="Strongest wind gust" value={gust} onChange={setGust} min={10} max={120} step={5} unit="km/h" hint="Strong gusts bring trees down." />
              <Slider label="Rain in the 5 days before" value={ante} onChange={setAnte} min={0} max={150} step={5} unit="mm"
                hint="Wet ground sends more water onto the roads." />
            </div>
          </>
        ) : (
          <>
            <Segmented label="Time ahead" value={h} onChange={setH}
              options={[{ value: 0, label: 'Now' }, { value: 1, label: 'In 1 h' }, { value: 3, label: 'In 3 h' }, { value: 6, label: 'In 6 h' }]} />
            {live && (
              <p className="muted">
                {live.source}, made {when(live.generated_at)}. {h ? `Uses the rain of the last 3 hours and the next ${h} h.` : 'Uses the rain of the last 3 hours.'}
              </p>
            )}
            {live?.stale && (
              <Note tone="warn">
                {live.refresh_error ? 'The forecast service could not be reached, so this' : 'This'} is the last saved forecast, from{' '}
                {when(live.generated_at)}.{live.refresh_error ? ' Check the internet connection.' : ''}
              </Note>
            )}
            <Note>Forecast rain is coarse (about 10 km cells). Treat it as a heads-up and use "Make a storm" to explore.</Note>
          </>
        )}
      </Section>

      <Section step={2} title="What to expect" hint="Tap any road or dot on the map for details.">
        <ErrorNote error={res.error} />
        {res.loading && !data && (
          <Loading>{mode === 'live' ? 'Fetching the forecast. This can take up to 20 seconds.' : 'Working out the risk. The first run can take a few seconds.'}</Loading>
        )}
        {s && (
          <div className={`stats${res.loading ? ' busy' : ''}`} aria-live="polite">
            <Stat value={num(s.expected_flooded_spots, 1)} label="flood spots likely to go under" tone="water" />
            <Stat value={num(s.expected_tree_falls, 1)} label="trees likely to fall on roads" tone="tree" />
            <Stat value={num(s.segments_blocked_50)} label="road stretches more likely blocked than not" />
          </div>
        )}
        {sel?.type === 'seg' && selSeg && <SegmentCard i={sel.i} props={selSeg} name={sel.name || roadName(base, sel.i, selSeg.r)} onClose={() => setSel(null)} />}
        {sel?.type === 'spot' && (
          <SpotCard id={sel.id} p={spotP[sel.id]?.p} reasons={spotP[sel.id]?.reasons} spot={spotById[sel.id]} goSpot={goSpot} onClose={() => setSel(null)} />
        )}
      </Section>

      {topRoads.length > 0 && (
        <Section title="Riskiest roads" hint="The worst stretch of each road, and what is most likely to block it. Tap one to find it.">
          <ul className="list">
            {topRoads.map((t) => (
              <li key={t.i}>
                <button type="button" onClick={() => {
                  setSel({ type: 'seg', i: t.i, name: t.name })
                  const f = segFeature(base.segments, t.i)
                  const at = t.mid || (f && midpoint(f))
                  if (at) mapRef.current?.flyTo(at, 16)
                }}>
                  <span className={`chip ${t.dominant}`}>{t.dominant === 'water' ? 'Flooding' : 'Tree'}</span>
                  <span className="grow">{t.name}</span>
                  <Meter p={t.p} tone={t.dominant === 'water' ? 'water' : 'tree'} />
                  <span className="num">{pct(t.p)}</span>
                </button>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {topSpots.length > 0 && (
        <Section title="Flood spots most likely to go under">
          <ul className="list">
            {topSpots.map((t) => (
              <li key={t.spot_id}>
                <button type="button" onClick={() => { setSel({ type: 'spot', id: t.spot_id }); mapRef.current?.flyTo(spotById[t.spot_id].geometry.coordinates, 16) }}>
                  <span className="grow">{spotById[t.spot_id]?.properties.name || t.spot_id}</span>
                  <Meter p={t.p} />
                  <span className="num">{pct(t.p)}</span>
                </button>
              </li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  )
}
