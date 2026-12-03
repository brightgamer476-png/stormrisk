import React, { useState } from 'react'
import Icon from './Icon.jsx'
import { C } from '../theme.js'

// What each screen draws on the map. Kept beside the map (not in the panel) so it is always in view.
//   ramps: colour scales;  dot / ring / line / area: one symbol and what it means;  note: a plain sentence
const LAKE = { t: 'area', color: '#B8CBEF', label: 'Lake' }
const KEYS = {
  home: [
    { t: 'ramps', title: 'Flood spot: chance it floods in a 50 mm hour', rows: [['water']], ticks: ['0%', '50%', '100%'] },
    LAKE,
    { t: 'line', color: '#8E9A9D', dash: '3 2', label: 'Ward boundary' },
  ],
  risk: [
    { t: 'ramps', title: 'Chance a road is blocked', rows: [['water', 'by flooding'], ['tree', 'by a fallen tree']], ticks: ['5%', '50%', '90%'] },
    { t: 'note', label: 'Thicker, darker roads are more likely to block.' },
    { t: 'dot', color: C.water, label: 'Known flood spot (darker = likelier to flood)' },
    { t: 'ring', color: C.ink, label: 'What you picked' },
  ],
  spots: [
    { t: 'ramps', title: 'Flood spot: chance it floods in a 50 mm hour', rows: [['water']], ticks: ['0%', '50%', '100%'] },
    { t: 'line', color: C.waterDeep, dash: '4 3', label: 'Everything that drains to the chosen spot' },
    { t: 'area', color: '#6E8EE0', label: 'Squares that send it water (darker = more)' },
    { t: 'ring', color: C.ink, label: 'Chosen spot' },
  ],
  flow: [
    { t: 'ramps', title: 'Share of the rain that runs off', rows: [['water']], ticks: ['0%', '50%', '100%'] },
    { t: 'line', color: C.waterDeep, w: 3, label: 'Where the water flows (thicker = more)' },
    { t: 'line', color: '#4E6E9E', dash: '1 2', label: 'Storm drain' },
    { t: 'ring', color: C.waterDeep, label: 'Flood spot (bigger = more water reaches it)' },
  ],
  replay: [
    { t: 'ramps', title: "The model's chance, before the storm", rows: [['water', 'spot floods'], ['tree', 'tree falls']], ticks: ['low', '', 'high'] },
    { t: 'ring', color: C.ink, label: 'Flood that was reported' },
    { t: 'dot', color: C.treeDeep, small: true, label: 'Tree fall that was reported' },
  ],
  capture: [
    { t: 'dot', color: C.water, label: 'Rain storage on a roof' },
    { t: 'dot', color: C.tree, label: 'Recharge well in an open space' },
    { t: 'dot', color: C.water, faded: true, label: 'Switched off (tap a site to toggle)' },
    { t: 'ramps', title: "Flood spot: share of its water removed", rows: [['water']], ticks: ['0%', '6%', '12%+'] },
  ],
  crews: [
    { t: 'dot', color: C.water, big: true, label: 'Pump station' },
    { t: 'dot', color: C.tree, big: true, label: 'Tree-cutting team' },
    { t: 'area', color: C.water, outline: true, label: 'Area a crew can reach' },
    { t: 'dot', color: C.treeDeep, small: true, label: 'Tree to prune or inspect' },
    { t: 'ring', color: C.water, small: true, label: 'Flood spot' },
  ],
  report: [
    { t: 'dot', color: C.water, label: 'Flooding someone reported' },
    { t: 'dot', color: C.tree, label: 'Fallen tree someone reported' },
    { t: 'dot', color: C.amber, stroke: C.ink, big: true, label: 'Where your report will go' },
  ],
  alerts: [
    { t: 'dot', color: C.water, label: 'Flood spot on your route' },
    { t: 'ring', color: C.water, label: 'Other flood spot (tap to add it)' },
  ],
}

function Symbol({ k }) {
  if (k.t === 'line')
    return (
      <svg width="22" height="12" aria-hidden="true">
        <line x1="1" x2="21" y1="6" y2="6" stroke={k.color} strokeWidth={k.w || 2} strokeDasharray={k.dash || ''} strokeLinecap="round" />
      </svg>
    )
  if (k.t === 'area')
    return (
      <svg width="18" height="14" aria-hidden="true">
        <rect x="1" y="1" width="16" height="12" rx="3" fill={k.color} fillOpacity={k.outline ? 0.12 : 0.8} stroke={k.outline ? k.color : 'none'} />
      </svg>
    )
  const r = k.big ? 7 : k.small ? 3.5 : 5.5
  if (k.t === 'ring')
    return (
      <svg width="18" height="18" aria-hidden="true">
        <circle cx="9" cy="9" r={r} fill="#fff" stroke={k.color} strokeWidth="2" />
      </svg>
    )
  return (
    <svg width="18" height="18" aria-hidden="true">
      <circle cx="9" cy="9" r={r} fill={k.color} fillOpacity={k.faded ? 0.2 : 1} stroke={k.stroke || '#fff'} strokeWidth={k.stroke ? 1.6 : 1.2} />
    </svg>
  )
}

function Ramps({ k }) {
  const named = k.rows.some((r) => r[1])
  return (
    <div className={`key-ramps${named ? ' named' : ''}`}>
      <p className="key-title">{k.title}</p>
      {k.rows.map(([kind, name]) => (
        <div key={kind} className="key-ramp-row">
          {named && <span>{name}</span>}
          <span className={`bar ${kind}`} />
        </div>
      ))}
      <div className="key-ramp-row">
        {named && <span />}
        <span className="key-ticks">{k.ticks.map((t, i) => <span key={i}>{t}</span>)}</span>
      </div>
    </div>
  )
}

export default function MapKey({ view }) {
  // open on desktops; folded on phones, where the map is small
  const [open, setOpen] = useState(() => typeof window === 'undefined' || window.innerWidth >= 900)
  const keys = KEYS[view] || KEYS.home
  return (
    <div className={`mapkey${open ? ' open' : ''}`}>
      <button type="button" className="mapkey-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="layers" size={17} />
        <span className="grow">Map key</span>
        <Icon name={open ? 'down' : 'up'} size={16} />
      </button>
      {open && (
        <div className="mapkey-body">
          {keys.map((k, i) =>
            k.t === 'ramps' ? (
              <Ramps key={i} k={k} />
            ) : k.t === 'note' ? (
              <p key={i} className="key-note">{k.label}</p>
            ) : (
              <div key={i} className="key-row">
                <span className="key-sw"><Symbol k={k} /></span>
                <span>{k.label}</span>
              </div>
            ),
          )}
        </div>
      )}
    </div>
  )
}
