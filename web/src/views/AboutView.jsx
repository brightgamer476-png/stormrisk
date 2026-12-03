import React, { useEffect } from 'react'
import { Note, Section, Stat } from '../components/ui.jsx'
import { num, pct } from '../theme.js'
import { spotsOverlay } from './HomeView.jsx'

function M({ v, d = 2 }) {
  return <>{v === null || v === undefined ? '–' : num(v, d)}</>
}

export default function AboutView({ meta, base, setOverlay, goSpot }) {
  useEffect(() => setOverlay(spotsOverlay(base.spots, goSpot)), [base.spots, setOverlay, goSpot])
  const w = meta.waterlogging_metrics
  const t = meta.treefall_metrics
  const p = meta.plan_summary
  const prov = meta.provenance
  const c = prov?.counts || {}
  const sim = prov?.simulation
  return (
    <div className="view prose">
      {meta.demo && (
        <Section>
          <Note tone="warn">You are looking at the synthetic demo city. It exists to test the software; its numbers are not results.</Note>
        </Section>
      )}
      <Section title="What it does">
        <p>
          The map predicts, before and during a storm, which roads are likely to be blocked by water or by fallen trees, explains why,
          shows where flood water comes from, and ranks where capturing rain would help most. It runs only on open and government data.
        </p>
      </Section>
      {prov?.simulated_incidents && (
        <Section title="What is real, what is simulated">
          <h3 className="mini-head real">Real data</h3>
          <ul>
            <li>Street map and roads: OpenStreetMap{c.segments ? ` (${num(c.segments)} road stretches of about 100 m)` : ''}.</li>
            <li>Terrain: Copernicus 30 m elevation model, routed to find where water flows and pools.</li>
            <li>Land cover (ESA WorldCover) and soil (SoilGrids), which decide how much rain runs off.</li>
            <li>BBMP storm-water drains, KSRSAC flood spots{c.spots ? ` (${num(c.spots)})` : ''}, BBMP wards and the BBMP tree census
              {c.trees ? ` (${num(c.trees)} trees)` : ''}, all through OpenCity.</li>
            <li>BBMP grievances 2020 to 2025: flood and tree-fall complaints per ward.</li>
            <li>
              {prov.weather === 'era5'
                ? 'Weather: Open-Meteo / ERA5 hourly rain and gusts on a 10 km grid. It smooths out cloudbursts, so rain amounts look lower than at a street-level gauge.'
                : 'Weather: rain-gauge and wind-station records.'}
              {prov.storm_period ? ` ${num(c.storms)} storms between ${prov.storm_period[0]} and ${prov.storm_period[1]}.` : ''}
            </li>
            {prov.imd_rain && (
              <li>
                Daily rain totals corrected to IMD's gauge-based daily rainfall grid (0.25°, India Meteorological Department)
                for {prov.imd_rain.first_day} to {prov.imd_rain.last_day}: each day keeps its hourly pattern and is scaled to
                IMD's total. Later days are not corrected yet.
              </li>
            )}
          </ul>
          <h3 className="mini-head sim">Simulated</h3>
          <ul>
            <li>
              Which flood spots went under and which trees fell in each past storm
              {sim ? ` (${num(sim.n_floods)} floods and ${num(sim.n_treefalls)} tree falls)` : ''}. No open record of these exists: the
              traffic-police and forest-cell logs are only quoted as totals in the news.
            </li>
            <li>
              They are drawn from the real rain, gusts, terrain and trees, and steered by the real ward complaints: a ward that complained
              more after a storm gets more incidents in that storm.
            </li>
            <li>So the scores below show that the method works on realistic data, not how accurate it is in the real city.</li>
          </ul>
          <p className="muted">To make it real: add the traffic-police (ASTraM) and forest-cell logs in place of the simulated
            incidents and rebuild the models.</p>
        </Section>
      )}
      {w && (
        <Section title="How good is the flood model?"
          hint={prov?.simulated_incidents ? 'Tested on storms it never saw while learning, against the simulated incidents.' : 'Tested on storms it never saw while learning.'}>
          <div className="stats">
            <Stat tone="water" value={<M v={w.models?.lgbm?.all_weighted?.pr_auc} />} label="model score (PR-AUC)" />
            <Stat value={<M v={w.models?.rule?.all_weighted?.pr_auc} />} label="rain intensity alone" />
            <Stat value={pct(w.models?.lgbm?.all_weighted_at_threshold?.recall)} label="of reported floods caught at a 50% alert" />
          </div>
          <p>
            The difference over rain alone is <M v={w.delta_pr_auc_vs_rule?.[0]} d={3} /> (95% range <M v={w.delta_pr_auc_vs_rule?.[1]} d={3} /> to{' '}
            <M v={w.delta_pr_auc_vs_rule?.[2]} d={3} />). Physics-based inflow adds <M v={w.delta_pr_auc_inflow?.[0]} d={3} /> (95% range{' '}
            <M v={w.delta_pr_auc_inflow?.[1]} d={3} /> to <M v={w.delta_pr_auc_inflow?.[2]} d={3} />). Based on {num(w.n_pos)} reported floods in{' '}
            {num(w.n_storms)} storms.
          </p>
        </Section>
      )}
      {t?.all_segments && (
        <Section title="And the tree-fall model?">
          <div className="stats">
            <Stat tone="tree" value={pct(t.all_segments.topk_recall_model)} label="of tree falls on the riskiest 5% of roads it flagged" />
            <Stat value={pct(t.all_segments.topk_recall_biggest_trees)} label="when ranking roads by their biggest trees" />
          </div>
        </Section>
      )}
      {p && (
        <Section title="Rain capture plan">
          <p>
            The current plan uses {num(p.n_sites)} sites for ₹{num(p.spent_inr / 1e5)} lakh and keeps {num(p.captured_m3)} m³ off the roads in a{' '}
            {num(p.design_storm_mm)} mm storm. Costs are placeholders until local figures arrive.
          </p>
        </Section>
      )}
      <Section title="How to read the map">
        <ul>
          <li>Blue lines and dots: water. Green lines: fallen trees. Darker and thicker: more likely.</li>
          <li>A spot's threshold is the rain in the wettest hour at which it usually floods. The city alert goes off at {meta.rule_mm_per_hour} mm.</li>
          <li>Predictions are chances, not certainties. Use them to decide where to look first.</li>
        </ul>
      </Section>
      <Section title="Data sources">
        <ul className="credits">{(meta.credits || []).map((c) => <li key={c}>{c}</li>)}</ul>
        <p className="muted">Built {new Date(meta.generated_at).toLocaleString('en-IN')} in {meta.mode} mode.</p>
      </Section>
    </div>
  )
}
