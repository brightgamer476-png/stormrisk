import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { ErrorNote, Loading, Section, Slider, Stat } from '../components/ui.jsx'
import { C, num, pct } from '../theme.js'
import { circlePolygon, fc, useDebounced, useLoad } from '../util.js'

export default function CrewsView({ base, setOverlay, mapRef }) {
  const [pumps, setPumps] = useState(6)
  const [teams, setTeams] = useState(6)
  const [rain, setRain] = useState(50)
  const [gust, setGust] = useState(70)
  const q = useDebounced({ pumps, teams, rain_mm: rain, gust_kmh: gust }, 400)
  const r = useLoad(() => api.crews(q), [q])
  const d = r.data

  const fcs = useMemo(() => {
    if (!d) return null
    const pts = (list, kind) => list.map((s) => ({ type: 'Feature', properties: { kind, rank: s.rank, name: s.name }, geometry: { type: 'Point', coordinates: [s.lon, s.lat] } }))
    const rings = (list, kind) => list.map((s) => ({ ...circlePolygon([s.lon, s.lat], d.radius_m), properties: { kind } }))
    return {
      sites: fc([...pts(d.pumps.sites, 'pump'), ...pts(d.tree_teams.sites, 'tree')]),
      rings: fc([...rings(d.pumps.sites, 'pump'), ...rings(d.tree_teams.sites, 'tree')]),
      prune: fc(d.pruning.map((t) => ({ type: 'Feature', properties: { id: t.tree_id }, geometry: { type: 'Point', coordinates: [t.lon, t.lat] } }))),
    }
  }, [d])

  useEffect(() => {
    if (!fcs) return
    const sources = { 'cr-rings': { type: 'geojson', data: fcs.rings }, 'cr-sites': { type: 'geojson', data: fcs.sites }, 'cr-prune': { type: 'geojson', data: fcs.prune } }
    const layers = []
    if (base.spots) {
      sources['cr-spots'] = { type: 'geojson', data: base.spots }
      layers.push({ id: 'cr-spots', type: 'circle', source: 'cr-spots', paint: { 'circle-color': '#fff', 'circle-stroke-color': C.water, 'circle-stroke-width': 1.5, 'circle-radius': 4 } })
    }
    layers.push(
      { id: 'cr-rings', type: 'fill', source: 'cr-rings', paint: { 'fill-color': ['case', ['==', ['get', 'kind'], 'pump'], C.water, C.tree], 'fill-opacity': 0.09 } },
      { id: 'cr-rings-line', type: 'line', source: 'cr-rings', paint: { 'line-color': ['case', ['==', ['get', 'kind'], 'pump'], C.water, C.tree], 'line-width': 1, 'line-opacity': 0.6 } },
      { id: 'cr-prune', type: 'circle', source: 'cr-prune', paint: { 'circle-color': C.treeDeep, 'circle-radius': 3 } },
      { id: 'cr-sites', type: 'circle', source: 'cr-sites', paint: {
        'circle-color': ['case', ['==', ['get', 'kind'], 'pump'], C.water, C.tree], 'circle-radius': 9,
        'circle-stroke-color': '#fff', 'circle-stroke-width': 2.5 } },
    )
    setOverlay({ sources, layers, clickable: [] })
  }, [fcs, base.spots, setOverlay])

  const fly = (t) => mapRef.current?.flyTo([t.lon, t.lat], 18)

  return (
    <div className="view">
      <Section step={1} title="Your crews">
        <div className="sliders">
          <Slider label="Pumps" value={pumps} onChange={setPumps} min={0} max={20} />
          <Slider label="Tree-cutting teams" value={teams} onChange={setTeams} min={0} max={20} />
        </div>
      </Section>
      <Section step={2} title="The storm">
        <div className="sliders">
          <Slider label="Total rain" value={rain} onChange={setRain} min={10} max={200} step={5} unit="mm" />
          <Slider label="Strongest wind gust" value={gust} onChange={setGust} min={20} max={120} step={5} unit="km/h" />
        </div>
      </Section>
      <Section step={3} title="Where to station them"
        hint={d ? `Each circle on the map is a crew's reach: about ${num(d.radius_m / 1000, 1)} km in a straight line.` : null}>
        <ErrorNote error={r.error} />
        {r.loading && !d && <Loading>Placing the crews…</Loading>}
        {d && (
          <div className={`stats${r.loading ? ' busy' : ''}`}>
            <Stat value={pct(d.pumps.covered_share)} label={`of the expected flooding is within reach of ${pumps} pump${pumps === 1 ? '' : 's'}`} tone="water" />
            <Stat value={pct(d.tree_teams.covered_share)} label={`of the expected tree falls are within reach of ${teams} team${teams === 1 ? '' : 's'}`} tone="tree" />
          </div>
        )}
      </Section>
      {d && (
        <Section title="Trees to prune or inspect first" hint="Ranked by their road's fall risk in this storm, then by size, fall-prone species and poor health. Tap a row to find the tree.">
          <table className="mini clickable">
            <thead><tr><th>Tree</th><th>Girth</th><th>Health</th><th>Road</th></tr></thead>
            <tbody>
              {d.pruning.slice(0, 30).map((t) => (
                <tr key={t.tree_id} tabIndex={0} onClick={() => fly(t)} onKeyDown={(e) => e.key === 'Enter' && fly(t)}>
                  <td>{t.species}</td>
                  <td>{t.girth_cm ? `${num(t.girth_cm)} cm` : '–'}</td>
                  <td>{t.health}</td>
                  <td>{t.road || 'Unnamed'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
    </div>
  )
}
