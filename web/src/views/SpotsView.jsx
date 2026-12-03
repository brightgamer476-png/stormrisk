import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { Back, ErrorNote, LineChart, Loading, Meter, Section, Segmented } from '../components/ui.jsx'
import { C, num, pct, ringRadius, spotRadius, waterRamp } from '../theme.js'
import { bboxOf, fc, useLoad } from '../util.js'

const SORTS = [
  { value: 'risk', label: 'Most at risk' },
  { value: 'floods', label: 'Most reports' },
  { value: 'name', label: 'A to Z' },
]

export default function SpotsView({ meta, base, setOverlay, mapRef, focusSpot, setFocusSpot }) {
  const spots = base.spots?.features || []
  const [q, setQ] = useState('')
  const [sort, setSort] = useState('risk')
  const [id, setId] = useState(focusSpot || null)
  const [mm, setMm] = useState(50)
  const detail = useLoad(() => (id ? api.spot(id, mm) : Promise.resolve(null)), [id, mm])
  const d = detail.data

  useEffect(() => {
    if (focusSpot) {
      setId(focusSpot)
      setFocusSpot(null)
    }
  }, [focusSpot, setFocusSpot])

  const list = useMemo(() => {
    const t = q.trim().toLowerCase()
    let l = spots.filter((f) => !t || `${f.properties.name} ${f.properties.names} ${f.properties.spot_id}`.toLowerCase().includes(t))
    const key = {
      risk: (f) => -(f.properties.p_at_50mm ?? 0),
      floods: (f) => -(f.properties.n_floods_observed ?? 0),
      name: (f) => f.properties.name,
    }[sort]
    l = [...l].sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0))
    return l
  }, [spots, q, sort])

  const areasFC = useMemo(() => {
    if (!d?.inflow?.areas || !base.areas) return null
    const m = Object.fromEntries(d.inflow.areas.map((a) => [a.area_id, a.m3]))
    const max = Math.max(...d.inflow.areas.map((a) => a.m3), 1)
    return fc(base.areas.features.filter((f) => m[f.properties.area_id]).map((f) => ({ ...f, properties: { s: m[f.properties.area_id] / max } })))
  }, [d, base.areas])
  const catch_ = useMemo(() => base.catchments && id ? fc(base.catchments.features.filter((f) => f.properties.spot_id === id)) : fc([]), [base.catchments, id])

  useEffect(() => {
    if (!base.spots) return
    const sources = { 'sp-spots': { type: 'geojson', data: base.spots }, 'sp-catch': { type: 'geojson', data: catch_ } }
    const layers = []
    if (areasFC) {
      sources['sp-areas'] = { type: 'geojson', data: areasFC }
      layers.push({ id: 'sp-areas', type: 'fill', source: 'sp-areas', paint: { 'fill-color': waterRamp(['get', 's']), 'fill-opacity': 0.55 } })
    }
    layers.push(
      { id: 'sp-catch', type: 'line', source: 'sp-catch', paint: { 'line-color': C.waterDeep, 'line-width': 2, 'line-dasharray': [2, 1.5] } },
      { id: 'sp-spots', type: 'circle', source: 'sp-spots', paint: { 'circle-color': waterRamp(['coalesce', ['get', 'p_at_50mm'], 0]), 'circle-radius': spotRadius, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.6 } },
      { id: 'sp-sel', type: 'circle', source: 'sp-spots', filter: ['==', ['get', 'spot_id'], id || ''], paint: { 'circle-color': 'rgba(0,0,0,0)', 'circle-radius': ringRadius(5), 'circle-stroke-color': C.ink, 'circle-stroke-width': 2.5 } },
    )
    setOverlay({ sources, layers, clickable: ['sp-spots'], onClick: (f) => f && setId(f.properties.spot_id) })
  }, [base.spots, areasFC, catch_, id, setOverlay])

  useEffect(() => {
    if (!id) return
    const c = catch_.features[0]
    const f = spots.find((s) => s.properties.spot_id === id)
    if (c) mapRef.current?.fitBounds(bboxOf(c.geometry))
    else if (f) mapRef.current?.flyTo(f.geometry.coordinates, 15)
  }, [id]) // eslint-disable-line react-hooks/exhaustive-deps

  const sp = spots.find((s) => s.properties.spot_id === id)?.properties
  const th = d?.threshold

  if (!id)
    return (
      <div className="view">
        <Section step={1} title="Find a spot" hint={`The percentage is each spot's chance of flooding if ${meta.rule_mm_per_hour} mm of rain falls in an hour.`}>
          <input className="input search" type="search" placeholder="Search by name" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search spots" />
          <Segmented label="Sort spots" value={sort} onChange={setSort} options={SORTS} />
          <p className="count">{list.length === spots.length ? `${num(spots.length)} spots` : `${num(list.length)} of ${num(spots.length)} spots`}</p>
          <ul className="list scroll">
            {list.map((f) => (
              <li key={f.properties.spot_id}>
                <button type="button" onClick={() => setId(f.properties.spot_id)}>
                  <span className="grow">
                    {f.properties.name}
                    {f.properties.underpass ? <span className="tag">underpass</span> : null}
                  </span>
                  <Meter p={f.properties.p_at_50mm} />
                  <span className="num" title={`Chance of flooding if the wettest hour brings ${meta.rule_mm_per_hour} mm`}>{pct(f.properties.p_at_50mm)}</span>
                </button>
              </li>
            ))}
          </ul>
          {!list.length && <p className="muted">No spot matches “{q}”.</p>}
        </Section>
      </div>
    )

  return (
    <div className="view">
      <div className="detail-head">
        <Back onClick={() => setId(null)}>All flood spots</Back>
        <h2 className="detail-title">{sp?.name || id}</h2>
        <p className="muted">
          {[sp?.sources && `Listed by ${sp.sources.replaceAll(',', ', ')}`, sp?.ward, sp?.underpass && 'Underpass'].filter(Boolean).join(' · ')}
        </p>
      </div>
      <ErrorNote error={detail.error} />
      {detail.loading && !d && <Loading>Loading this spot…</Loading>}

      {d && (
        <Section title="When it floods">
          {th?.threshold_60min_mm ? (
            <p className="big-line">
              Floods when the wettest hour brings about <strong>{num(th.threshold_60min_mm)} mm</strong>
              {th.threshold_60min_mm < meta.rule_mm_per_hour ? `, well before the city alert at ${meta.rule_mm_per_hour} mm.` : '.'}
            </p>
          ) : (
            <p className="big-line">Stays below a 50% chance even in a 150 mm hour of rain.</p>
          )}
          {d.curve && (
            <LineChart x={d.curve.x} y={d.curve.p} xLabel="mm in the wettest hour"
              markers={[...(th?.threshold_60min_mm ? [{ x: th.threshold_60min_mm, label: 'floods', color: C.water }] : []),
                { x: meta.rule_mm_per_hour, label: 'city alert', color: C.amber, dash: true }]} />
          )}
          <p className="muted">The line is the chance of flooding for each amount of rain in the wettest hour.</p>
        </Section>
      )}

      {d?.reasons?.length > 0 && (
        <Section title="Why it floods" hint="What pushes this spot's prediction up the most, strongest first.">
          <ul className="reasons-list">
            {d.reasons.map((r) => (
              <li key={r.feature}>
                <span className="bar" style={{ width: `${Math.min(100, Math.abs(r.contribution) * 60)}%` }} />
                <span>{r.label}</span>
              </li>
            ))}
          </ul>
          <p className="muted">From the model's explanations (SHAP), averaged over {d.reasons_based_on}.</p>
        </Section>
      )}

      {d?.inflow && (
        <Section title="Where its water comes from">
          <Segmented label="Storm size" value={mm} onChange={setMm}
            options={(meta.design_storms_mm || [25, 50, 75, 100]).map((v) => ({ value: v, label: `${v} mm` }))} />
          <p>
            In a {mm} mm storm about <strong>{num(d.inflow.drain_m3)} m³</strong> of water passes the nearby drain and{' '}
            <strong>{num(d.inflow.local_m3)} m³</strong> drains to the spot itself. The shaded squares on the map show where it comes from.
          </p>
          {d.hydro && (
            <dl className="facts">
              <dt>Area draining here</dt><dd>{num(d.hydro.drain_area_km2, 2)} km²</dd>
              <dt>Paved upstream</dt><dd>{pct(d.hydro.built_share_up)}</dd>
              <dt>Local dip</dt><dd>{num(d.hydro.depression_depth_m, 1)} m deep</dd>
              <dt>Height above the drain</dt><dd>{num(d.hydro.hand_m, 1)} m</dd>
            </dl>
          )}
        </Section>
      )}

      {d?.history?.length > 0 && (
        <Section title="Past storms at this spot" hint="The model's chance was worked out without seeing that storm.">
          <table className="mini">
            <thead>
              <tr><th>Storm</th><th>Wettest hour</th><th>Model</th><th>What happened</th></tr>
            </thead>
            <tbody>
              {d.history.slice(0, 14).map((r) => (
                <tr key={r.storm_id} className={r.flooded ? 'hit' : ''}>
                  <td>{r.date.slice(0, 10)}</td>
                  <td>{num(r.gauge_peak60_mm)} mm</td>
                  <td>{pct(r.p_model)}</td>
                  <td>{r.flooded ? 'Flooded' : r.weight < 0.99 ? 'No report*' : 'Dry'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted">*Only the news was watching then, so no report is weak evidence that it stayed dry.</p>
        </Section>
      )}
    </div>
  )
}
