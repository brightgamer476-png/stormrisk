import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api.js'
import MapView from './map/MapView.jsx'
import Icon from './components/Icon.jsx'
import MapKey from './components/Legend.jsx'
import HomeView from './views/HomeView.jsx'
import RiskView from './views/RiskView.jsx'
import SpotsView from './views/SpotsView.jsx'
import ReplayView from './views/ReplayView.jsx'
import FlowView from './views/FlowView.jsx'
import CaptureView from './views/CaptureView.jsx'
import CrewsView from './views/CrewsView.jsx'
import ReportView from './views/ReportView.jsx'
import AlertsView from './views/AlertsView.jsx'
import AboutView from './views/AboutView.jsx'
import { C } from './theme.js'

// Every screen, grouped the way a first-time visitor thinks about them. `intro` and `tips` head the screen's panel.
const VIEWS = [
  { id: 'home', label: 'Overview', blurb: 'What this map does', C: HomeView },
  {
    id: 'risk', group: 'Predict', label: 'Storm risk', blurb: 'Which roads will be blocked', C: RiskView,
    intro: 'Pick a storm and see the chance that each road is blocked by flooding or by a fallen tree.',
    tips: ['Pick a ready-made storm, or move the sliders.', 'Read the totals, then the riskiest roads.', 'Tap any road or dot on the map for details.'],
  },
  {
    id: 'spots', group: 'Predict', label: 'Flood spots', blurb: 'Why each spot floods', C: SpotsView,
    intro: 'Every known waterlogging spot: how much rain floods it, why, and where its water comes from.',
    tips: ['Search or sort the list, or tap a dot on the map.', 'Open a spot to see when and why it floods.'],
  },
  {
    id: 'flow', group: 'Understand', label: 'Water flow', blurb: 'Where the water comes from', C: FlowView,
    intro: 'How much rain runs off each part of the city instead of soaking in, and where it flows.',
    tips: ['Choose a storm size.', 'Tap a white circle (a flood spot) to light up the areas that feed it.'],
  },
  {
    id: 'replay', group: 'Understand', label: 'Past storms', blurb: 'Was the model right?', C: ReplayView,
    intro: 'Replay a past storm and compare what the model expected with what was actually reported.',
    tips: ['Pick a storm from the list.', 'On the map, black rings mark floods that were reported.'],
  },
  {
    id: 'capture', group: 'Plan', label: 'Rain capture', blurb: 'Where to store rainwater', C: CaptureView,
    intro: 'Set a budget and the planner picks the roofs and open spaces where catching rain keeps the most water off flooded roads.',
    tips: ['Set the budget and the storm to plan for.', 'Tap a site on the map to switch it off or on and see the effect.'],
  },
  {
    id: 'crews', group: 'Plan', label: 'Crews', blurb: 'Where to station pumps and teams', C: CrewsView,
    intro: 'Where to park pumps and tree-cutting teams before a storm so they can reach the most trouble.',
    tips: ['Set how many crews you have, and the storm.', 'Tap a tree in the list to find it on the map.'],
  },
  {
    id: 'report', group: 'Take part', label: 'Report a problem', blurb: 'Flooded road or fallen tree', C: ReportView,
    intro: 'Seen a flooded road or a fallen tree? Report it. Checked reports become training data for the next prediction.',
  },
  {
    id: 'alerts', group: 'Take part', label: 'Route alerts', blurb: 'SMS alerts for your route', C: AlertsView,
    intro: 'Get a text message (SMS) when a flood spot on your daily route is likely to flood.',
  },
  {
    id: 'about', group: 'More', label: 'Data & method', blurb: 'How well it works, data used', C: AboutView,
    intro: 'How well the models work on storms they never saw, what data they use, and how to read the map.',
  },
]
const ICONS = { home: 'home', about: 'about' }
const GROUPS = VIEWS.reduce((gs, v) => {
  const last = gs[gs.length - 1]
  if (last && last.name === v.group) last.items.push(v)
  else gs.push({ name: v.group, items: [v] })
  return gs
}, [])
// links can open one item: #spots/S0123 (a flood spot page) or #replay/<storm id> (one past storm)
const hashParts = () => location.hash.slice(1).split('/')
const viewFromHash = () => {
  const h = hashParts()[0]
  return VIEWS.some((v) => v.id === h) ? h : null
}
const itemFromHash = (view) => (hashParts()[0] === view ? decodeURIComponent(hashParts()[1] || '') || null : null)

const LAYERS = ['spots.geojson', 'segments.geojson', 'catchments.geojson', 'areas.geojson', 'flowlines.geojson',
  'drains.geojson', 'lakes.geojson', 'wards.geojson', 'storms.json', 'hillshade.json']

function contextLayers(base, basemap) {
  const sources = {}
  const layers = []
  if (base.lakes) {
    sources['ctx-lakes'] = { type: 'geojson', data: base.lakes }
    layers.push({ id: 'ctx-lakes', type: 'fill', source: 'ctx-lakes', paint: { 'fill-color': '#B8CBEF', 'fill-opacity': basemap === 'streets' ? 0.35 : 0.9 } })
  }
  if (basemap !== 'streets' && base.wards) {
    sources['ctx-wards'] = { type: 'geojson', data: base.wards }
    layers.push({ id: 'ctx-wards', type: 'line', source: 'ctx-wards', paint: { 'line-color': '#8E9A9D', 'line-width': 0.8, 'line-dasharray': [3, 2] } })
  }
  // the modelled road stretches under every screen, so the terrain map is never empty (the street map has its own)
  if (basemap !== 'streets' && base.segments) {
    sources['ctx-roads'] = { type: 'geojson', data: base.segments }
    layers.push({ id: 'ctx-roads', type: 'line', source: 'ctx-roads',
      paint: { 'line-color': C.roadLine, 'line-width': ['interpolate', ['linear'], ['zoom'], 11, 0.8, 16, 3.5], 'line-opacity': 0.95 } })
  }
  return { sources, layers }
}

export default function App() {
  const [meta, setMeta] = useState(null)
  const [base, setBase] = useState({})
  const [fatal, setFatal] = useState(null)
  const [view, setView] = useState(() => viewFromHash() || 'home')
  const [overlay, setOverlay] = useState(null)
  const [basemap, setBasemap] = useState(null)
  const [sheet, setSheet] = useState('peek')
  const [navOpen, setNavOpen] = useState(false)
  const [toast, setToast] = useState(null)
  const [focusSpot, setFocusSpot] = useState(() => itemFromHash('spots'))
  const [focusStorm] = useState(() => itemFromHash('replay'))
  const mapRef = useRef(null)
  const bodyRef = useRef(null)
  const toastTimer = useRef(null)
  const keepView = useRef(true) // the first screen opens on the city by itself

  useEffect(() => {
    api
      .meta()
      .then((m) => {
        setMeta(m)
        setBasemap(m.demo ? 'terrain' : 'streets')
        document.title = m.title
        return Promise.all(LAYERS.map((n) => api.data(n).then((d) => [n, d]).catch(() => [n, null])))
      })
      .then((pairs) => {
        if (!pairs) return
        const b = {}
        for (const [n, d] of pairs) b[n.replace(/\.(geo)?json$/, '')] = d
        setBase(b)
      })
      .catch((e) => setFatal(e))
  }, [])

  useEffect(() => {
    if (location.hash.slice(1) !== view) history.pushState(null, '', `#${view}`)
    bodyRef.current?.scrollTo(0, 0)
    // each screen starts on the whole city, unless it was opened to show one place (a spot page)
    if (keepView.current) keepView.current = false
    else if (meta) mapRef.current?.fitBounds(meta.bbox)
  }, [view]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    // back / forward buttons and pasted links switch views; Escape closes the phone menu
    const on = () => {
      const h = viewFromHash()
      if (h) setView(h)
    }
    const key = (e) => e.key === 'Escape' && setNavOpen(false)
    window.addEventListener('hashchange', on)
    window.addEventListener('popstate', on)
    window.addEventListener('keydown', key)
    return () => {
      window.removeEventListener('hashchange', on)
      window.removeEventListener('popstate', on)
      window.removeEventListener('keydown', key)
    }
  }, [])

  const showToast = useCallback((text) => {
    clearTimeout(toastTimer.current)
    setToast(text)
    toastTimer.current = setTimeout(() => setToast(null), 4500)
  }, [])

  const ctx = useMemo(() => contextLayers(base, basemap), [base, basemap])
  const merged = useMemo(() => {
    const o = overlay || { sources: {}, layers: [] }
    return { sources: { ...ctx.sources, ...o.sources }, layers: [...ctx.layers, ...(o.layers || [])], clickable: o.clickable || [], onClick: o.onClick }
  }, [overlay, ctx])

  const onFeatureClick = useCallback((f, lngLat) => merged.onClick?.(f, lngLat), [merged])
  const go = useCallback((id) => {
    setView(id)
    setNavOpen(false)
    setSheet('open')
  }, [])
  const goSpot = useCallback((id) => {
    setFocusSpot(id)
    keepView.current = true
    go('spots')
  }, [go])

  if (fatal)
    return (
      <div className="fatal">
        <h1>The map data is not ready</h1>
        <p>{String(fatal.message)}</p>
        <p>The data has to be built before the map can open. The steps are in the project's README file.</p>
      </div>
    )
  if (!meta || !basemap)
    return (
      <div className="loading">
        <span className="spinner" aria-hidden="true" />
        Loading the map…
      </div>
    )

  const V = VIEWS.find((v) => v.id === view)
  const props = { meta, base, setOverlay, mapRef, showToast, go, goSpot, focusSpot, setFocusSpot, focusStorm }

  return (
    <div className={`app sheet-${sheet}${navOpen ? ' nav-open' : ''}`}>
      <header className="topbar">
        <button type="button" className="icon-btn" onClick={() => setNavOpen(true)} aria-label="Open menu" aria-expanded={navOpen}>
          <Icon name="menu" size={22} />
        </button>
        <div className="topbar-title">
          <strong>{V.label}</strong>
          <span>{meta.title}</span>
        </div>
        {meta.demo ? <span className="pill amber">Demo data</span>
          : meta.provenance?.simulated_incidents ? <span className="pill info">Prototype</span> : null}
      </header>

      <nav className="sidebar" aria-label="Screens">
        <div className="brand">
          <span className="brand-mark"><Icon name="risk" size={19} /></span>
          <div className="brand-text">
            <strong>{meta.title}</strong>
            <span>Storm road-blockage forecasts</span>
          </div>
          <button type="button" className="icon-btn nav-close" onClick={() => setNavOpen(false)} aria-label="Close menu">
            <Icon name="close" />
          </button>
        </div>
        {meta.demo ? (
          <p className="demo-pill" title="A synthetic city made to test the software. Nothing on this map is real.">
            <strong>Demo city</strong>
            <span>: synthetic data for testing</span>
          </p>
        ) : meta.provenance?.simulated_incidents ? (
          <button type="button" className="demo-pill info" onClick={() => go('about')}
            title="Real map, terrain, trees and weather; the flood and tree-fall history is simulated. Open Data & method.">
            <strong>Prototype</strong>
            <span>: real map and weather, simulated incident history</span>
          </button>
        ) : null}
        <div className="nav-scroll">
          {GROUPS.map((g) => (
            <div className="nav-group" key={g.name || 'top'}>
              {g.name && <p className="nav-label">{g.name}</p>}
              {g.items.map((v) => (
                <button key={v.id} type="button" className={`nav-item${v.id === view ? ' on' : ''}`} aria-current={v.id === view ? 'page' : undefined}
                  title={`${v.label}: ${v.blurb}`} onClick={() => go(v.id)}>
                  <Icon name={ICONS[v.id] || v.id} />
                  <span className="nav-text">
                    <span className="nav-name">{v.label}</span>
                    <span className="nav-blurb">{v.blurb}</span>
                  </span>
                </button>
              ))}
            </div>
          ))}
        </div>
      </nav>
      <div className="scrim" onClick={() => setNavOpen(false)} aria-hidden="true" />

      <aside className="panel" aria-label={V.label}>
        <button type="button" className="sheet-handle" onClick={() => setSheet(sheet === 'open' ? 'peek' : 'open')}
          aria-label={sheet === 'open' ? 'Show more map' : 'Show more of the panel'}>
          <span />
        </button>
        <div className="panel-body" ref={bodyRef}>
          {V.intro && (
            <header className="panel-head">
              <p className="eyebrow">{V.group}</p>
              <h1>{V.label}</h1>
              <p className="lede">{V.intro}</p>
              {V.tips && (
                <details className="howto">
                  <summary>How to use this screen</summary>
                  <ol>{V.tips.map((t) => <li key={t}>{t}</li>)}</ol>
                </details>
              )}
            </header>
          )}
          <V.C key={view} {...props} />
        </div>
      </aside>

      <main className="stage">
        <MapView
          ref={mapRef}
          bbox={meta.bbox}
          overlay={merged}
          basemap={basemap}
          hillshade={base.hillshade}
          onFeatureClick={onFeatureClick}
          onBasemapFail={() => {
            setBasemap('terrain')
            showToast('The street map could not load (offline?). Showing terrain instead.')
          }}
        />
        <div className="basemap-switch" role="radiogroup" aria-label="Background map">
          {[['streets', 'Streets'], ['terrain', 'Terrain']].map(([k, l]) => (
            <button key={k} type="button" role="radio" aria-checked={basemap === k} className={basemap === k ? 'on' : ''} onClick={() => setBasemap(k)}>
              {l}
            </button>
          ))}
        </div>
        <MapKey view={view} />
        {toast && <div className="toast" role="status">{toast}</div>}
      </main>
    </div>
  )
}
