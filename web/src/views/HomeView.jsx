import React, { useEffect } from 'react'
import Icon from '../components/Icon.jsx'
import { Section, Stat } from '../components/ui.jsx'
import { num, pct, spotRadius, waterRamp } from '../theme.js'

// The landing page: what the map is for, where to start, and how far to trust it.
const QUESTIONS = [
  { icon: 'risk', q: 'Which roads will a storm block?', a: "Choose a storm and see every road's chance of flooding or of a fallen tree.", links: [['risk', 'Storm risk']] },
  { icon: 'spots', q: 'Why does a spot keep flooding?', a: 'How much rain it takes, the main causes, and where its water comes from.', links: [['spots', 'Flood spots'], ['flow', 'Water flow']] },
  { icon: 'capture', q: 'Where should the city act?', a: 'Plan rain capture within a budget, and station pumps and tree teams.', links: [['capture', 'Rain capture'], ['crews', 'Crews']] },
  { icon: 'replay', q: 'Was the model right?', a: 'Replay past storms and compare the predictions with what was reported.', links: [['replay', 'Past storms'], ['about', 'Data & method']] },
  { icon: 'report', q: 'Out on the roads?', a: 'Report flooding or a fallen tree, or get alerts for your daily route.', links: [['report', 'Report a problem'], ['alerts', 'Route alerts']] },
]

// every flood spot, coloured by its chance of flooding in a 50 mm hour; tapping one opens its page
export function spotsOverlay(spots, goSpot) {
  if (!spots) return { sources: {}, layers: [] }
  return {
    sources: { 'hm-spots': { type: 'geojson', data: spots } },
    layers: [{ id: 'hm-spots', type: 'circle', source: 'hm-spots',
      paint: { 'circle-color': waterRamp(['coalesce', ['get', 'p_at_50mm'], 0]), 'circle-radius': spotRadius, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.6 } }],
    clickable: ['hm-spots'],
    onClick: (f) => f && goSpot(f.properties.spot_id),
  }
}

// Says plainly what the map is built on: the demo city, or real Bengaluru with a simulated incident history.
function DataNote({ meta, go }) {
  if (meta.demo)
    return (
      <p className="note warn">
        You are looking at the <strong>demo city</strong>: synthetic data made to test the software. Its places and numbers are not real.
      </p>
    )
  const p = meta.provenance
  if (!p?.simulated_incidents) return null
  return (
    <div className="note real">
      <p>
        Built on <strong>real Bengaluru data</strong>: the street map, terrain, storm-water drains, KSRSAC flood spots, the BBMP tree
        census, ward complaints and {p.weather === 'era5' ? 'hourly weather' : 'rain-gauge records'} since {p.storm_period?.[0]?.slice(0, 4)}.
      </p>
      <p>
        The <strong>flood and tree-fall history</strong> the models learn from <strong>is simulated</strong>, because no open record of it
        exists yet. Treat the numbers as a working prototype.
      </p>
      <button type="button" className="link-btn" onClick={() => go('about')}>
        What is real, what is simulated <Icon name="arrow" size={14} />
      </button>
    </div>
  )
}

export default function HomeView({ meta, base, setOverlay, go, goSpot }) {
  useEffect(() => setOverlay(spotsOverlay(base.spots, goSpot)), [base.spots, setOverlay, goSpot])

  const w = meta.waterlogging_metrics
  const t = meta.treefall_metrics?.all_segments
  const prov = meta.provenance
  const trees = meta.demo ? 0 : prov?.counts?.trees || 0
  const since = meta.demo ? null : prov?.storm_period?.[0]?.slice(0, 4)

  return (
    <div className="view home">
      <section className="hero">
        <h1>Know which roads a storm will block, before it arrives.</h1>
        <p>
          For every stretch of road in the city, this map estimates the chance of waterlogging and of a fallen tree in a storm,
          explains why, and helps plan pumps, tree teams and rain capture. It runs only on open and government data.
        </p>
        <div className="row">
          <button type="button" className="btn" onClick={() => go('risk')}>
            Try a storm <Icon name="arrow" size={16} />
          </button>
          <button type="button" className="btn secondary" onClick={() => go('spots')}>Browse flood spots</button>
        </div>
        <DataNote meta={meta} go={go} />
      </section>

      {base.spots && (
        <div className={`stats${trees ? ' two-rows' : ''}`}>
          <Stat value={num(base.spots.features.length)} label="known flood spots" />
          {base.segments && <Stat value={num(prov?.counts?.segments || base.segments.features.length)} label="road stretches, about 100 m each" />}
          {trees > 0 && <Stat value={num(trees)} label="trees from the BBMP census" />}
          {base.storms && <Stat value={num(base.storms.length)} label={since ? `storms since ${since}` : 'past storms on record'} />}
        </div>
      )}

      <Section title="What you can do here">
        <div className="qa">
          {QUESTIONS.map((x) => (
            <div key={x.q} className="qa-card">
              <span className="qa-icon"><Icon name={x.icon} /></span>
              <div>
                <h3>{x.q}</h3>
                <p>{x.a}</p>
                <div className="qa-links">
                  {x.links.map(([id, l]) => (
                    <button key={id} type="button" className="link-btn" onClick={() => go(id)}>
                      {l} <Icon name="arrow" size={14} />
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ))}
        </div>
      </Section>

      {(w || t) && (
        <Section title="How well it works"
          hint={prov?.simulated_incidents
            ? 'Measured on storms the models did not see while learning. The incidents are simulated, so this shows the method works, not real-world accuracy.'
            : 'Measured only on storms the models did not see while learning.'}>
          <div className="stats">
            {w && (
              <Stat tone="water" value={num(w.models?.lgbm?.all_weighted?.pr_auc, 2)}
                label={`flood model score (PR-AUC, higher is better), against ${num(w.models?.rule?.all_weighted?.pr_auc, 2)} for rain alone`} />
            )}
            {t && (
              <Stat tone="tree" value={pct(t.topk_recall_model)}
                label={`of tree falls were on the 5% of roads it flagged, against ${pct(t.topk_recall_biggest_trees)} by tree size alone`} />
            )}
          </div>
          <button type="button" className="link-btn" onClick={() => go('about')}>
            Full results and data sources <Icon name="arrow" size={14} />
          </button>
        </Section>
      )}

      <Section title="Reading the map">
        <ul className="key-list">
          <li><span className="sw water" />Blue means water: flooded roads and flood spots.</li>
          <li><span className="sw tree" />Green means trees: roads where a tree may fall.</li>
          <li><span className="sw ramp" />Darker and thicker means more likely.</li>
          <li><span className="sw amber" />Amber marks the city's alert line, {meta.rule_mm_per_hour} mm of rain in an hour.</li>
        </ul>
        <p className="muted">Tap any dot on the map to open that flood spot.</p>
      </Section>
    </div>
  )
}
