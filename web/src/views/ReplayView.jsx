import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { Back, ErrorNote, Loading, Note, RainBars, Section, Stat } from '../components/ui.jsx'
import { C, num, ringRadius, spotRadius, treeRamp, waterRamp } from '../theme.js'
import { fc, midpoint, segFeature, useLoad } from '../util.js'

export default function ReplayView({ base, setOverlay, focusStorm }) {
  const storms = base.storms || []
  const seasons = useMemo(() => [...new Set(storms.map((s) => s.season))].sort(), [storms])
  const [season, setSeason] = useState('all')
  const [onlyReported, setOnlyReported] = useState(true)
  const [id, setId] = useState(focusStorm || null)
  const r = useLoad(() => (id ? api.storm(id) : Promise.resolve(null)), [id])
  const d = r.data

  const list = useMemo(
    () =>
      storms
        .filter((s) => (season === 'all' || s.season === season) && (!onlyReported || (s.obs_floods || 0) + (s.obs_tree_falls || 0) > 0))
        .sort((a, b) => (a.start < b.start ? 1 : -1)),
    [storms, season, onlyReported],
  )
  const maxRain = Math.max(...storms.map((s) => s.max_total_mm), 1)

  const segFC = useMemo(() => {
    if (!d?.seg || !base.segments) return null
    const fell = new Set(d.seg.fell || [])
    return fc(base.segments.features.map((f) => ({ type: 'Feature', geometry: f.geometry,
      properties: { i: f.properties.i, pt: (d.seg.pt[f.properties.i] || 0) / 1000, fell: fell.has(f.properties.i) ? 1 : 0 } })))
  }, [d, base.segments])
  const fellFC = useMemo(() => {
    if (!d?.seg?.fell) return fc([])
    // the API sends where each fall was; older builds only send the segment, found in the map file
    const at = (i, k) => d.seg.fell_mid?.[k] || (segFeature(base.segments, i) && midpoint(segFeature(base.segments, i)))
    return fc(d.seg.fell.map((i, k) => ({ type: 'Feature', properties: { i }, geometry: { type: 'Point', coordinates: at(i, k) } }))
      .filter((f) => f.geometry.coordinates))
  }, [d, base.segments])
  const spotFC = useMemo(() => {
    if (!d?.spots || !base.spots) return null
    const m = Object.fromEntries(d.spots.map((s) => [s.spot_id, s]))
    return fc(base.spots.features.map((f) => {
      const s = m[f.properties.spot_id] || {}
      return { ...f, properties: { name: f.properties.name, p: s.p_test ?? s.p_model ?? 0, y: s.y === 1 ? 1 : 0 } }
    }))
  }, [d, base.spots])

  useEffect(() => {
    if (!segFC || !spotFC) {
      // no storm picked yet: just show where the flood spots are
      setOverlay(base.spots ? {
        sources: { 'rp-all': { type: 'geojson', data: base.spots } },
        layers: [{ id: 'rp-all', type: 'circle', source: 'rp-all', paint: { 'circle-color': '#fff', 'circle-stroke-color': C.water, 'circle-stroke-width': 1.5, 'circle-radius': 4 } }],
        clickable: [],
      } : { sources: {}, layers: [] })
      return
    }
    setOverlay({
      sources: { 'rp-seg': { type: 'geojson', data: segFC }, 'rp-spots': { type: 'geojson', data: spotFC }, 'rp-fell-pts': { type: 'geojson', data: fellFC } },
      layers: [
        { id: 'rp-tree', type: 'line', source: 'rp-seg', filter: ['>=', ['get', 'pt'], 0.02],
          paint: { 'line-color': treeRamp(['*', 3, ['get', 'pt']]), 'line-width': ['interpolate', ['linear'], ['zoom'], 11, ['+', 0.8, ['*', 8, ['get', 'pt']]], 16, ['+', 2, ['*', 20, ['get', 'pt']]]] } },
        { id: 'rp-fell', type: 'circle', source: 'rp-fell-pts', paint: { 'circle-color': C.treeDeep, 'circle-radius': 4, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1 } },
        { id: 'rp-spots', type: 'circle', source: 'rp-spots', paint: { 'circle-color': waterRamp(['get', 'p']), 'circle-radius': spotRadius, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.4 } },
        { id: 'rp-obs', type: 'circle', source: 'rp-spots', filter: ['==', ['get', 'y'], 1],
          paint: { 'circle-color': 'rgba(0,0,0,0)', 'circle-radius': ringRadius(4), 'circle-stroke-color': C.ink, 'circle-stroke-width': 2.5 } },
      ],
      clickable: [],
    })
  }, [segFC, spotFC, fellFC, base.spots, setOverlay])

  const st = d?.storm
  const sm = d?.summary

  if (!id)
    return (
      <div className="view">
        <Section step={1} title="Pick a past storm" hint="Newest first. The bar shows how much rain fell.">
          <div className="row">
            <select className="input" value={season} onChange={(e) => setSeason(e.target.value === 'all' ? 'all' : Number(e.target.value))} aria-label="Season">
              <option value="all">All seasons</option>
              {seasons.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <label className="check">
              <input type="checkbox" checked={onlyReported} onChange={(e) => setOnlyReported(e.target.checked)} /> Only storms with reports
            </label>
          </div>
          <div className="list-head" aria-hidden="true">
            <span>Date</span>
            <span className="grow">Rain</span>
            <span>Floods / trees reported</span>
          </div>
          <ul className="list scroll">
            {list.map((s) => (
              <li key={s.storm_id}>
                <button type="button" onClick={() => setId(s.storm_id)}
                  aria-label={`${s.start.slice(0, 10)}: ${num(s.max_total_mm)} mm, ${s.obs_floods || 0} floods and ${s.obs_tree_falls || 0} tree falls reported`}>
                  <span className="storm-date">{s.start.slice(0, 10)}</span>
                  <span className="rainbar" aria-hidden="true"><span style={{ width: `${(100 * s.max_total_mm) / maxRain}%` }} /></span>
                  <span className="num">{num(s.max_total_mm)} mm</span>
                  <span className="num muted">{s.obs_floods || 0} / {s.obs_tree_falls || 0}</span>
                </button>
              </li>
            ))}
          </ul>
          {!list.length && <p className="muted">No storms match these filters.</p>}
        </Section>
      </div>
    )

  return (
    <div className="view">
      <div className="detail-head">
        <Back onClick={() => setId(null)}>All storms</Back>
        {st && (
          <>
            <h2 className="detail-title">{new Date(st.start).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}</h2>
            <p className="muted">
              {num(st.duration_h, 1)} hours, up to {num(st.max_total_mm)} mm at one gauge, wettest hour {num(st.max_60min_mm)} mm
              {d?.seg?.gust_max_kmh ? `, gusts to ${num(d.seg.gust_max_kmh)} km/h` : ''}.
            </p>
          </>
        )}
      </div>
      <ErrorNote error={r.error} />
      {r.loading && !d && <Loading>Loading this storm…</Loading>}
      {sm && (
        <Section title="How did the model do?">
          <div className="stats">
            <Stat value={`${sm.caught}/${sm.floods_reported}`} label="reported floods it saw coming" tone="water" />
            <Stat value={sm.false_alarms} label="warnings where police logs saw no flood" />
            {d?.seg && <Stat value={`${num(d.seg.expected_falls, 0)} / ${(d.seg.fell || []).length}`} label="tree falls expected / reported" tone="tree" />}
          </div>
          <Note>The flood chances on the map were worked out without showing the model this storm. Tree chances use the final model.</Note>
        </Section>
      )}
      {d?.rain && (
        <Section title="Rain over time" hint="Every 15 minutes, at the wettest rain gauge.">
          <RainBars values={d.rain.max} label="mm per 15 min" />
        </Section>
      )}
    </div>
  )
}
