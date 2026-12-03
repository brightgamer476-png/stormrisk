import React, { useEffect, useRef } from 'react'
import Icon from './Icon.jsx'
import { C } from '../theme.js'
import { prefersReducedMotion } from '../util.js'

// A block of the panel. Numbered steps tell a first-time visitor what to do first.
export function Section({ step, title, hint, children, className = '' }) {
  return (
    <section className={`sec ${className}`}>
      {title && (
        <div className="sec-head">
          {step != null && <span className="step" aria-hidden="true">{step}</span>}
          <h2>{title}</h2>
        </div>
      )}
      {hint && <p className="sec-hint">{hint}</p>}
      {children}
    </section>
  )
}

export function Slider({ label, value, onChange, min, max, step = 1, unit = '', hint }) {
  const id = `s-${label.replace(/\W+/g, '-')}`
  const fill = Math.max(0, Math.min(100, (100 * (value - min)) / (max - min || 1)))
  return (
    <div className="slider">
      <div className="slider-top">
        <label htmlFor={id}>{label}</label>
        <output htmlFor={id}>
          {value}
          {unit && <span className="unit"> {unit}</span>}
        </output>
      </div>
      <input id={id} type="range" min={min} max={max} step={step} value={value} style={{ '--fill': `${fill}%` }}
        onChange={(e) => onChange(Number(e.target.value))} />
      {hint && <p className="hint">{hint}</p>}
    </div>
  )
}

export function Stat({ value, label, tone }) {
  return (
    <div className={`stat ${tone || ''}`}>
      <span className="stat-value">{value}</span>
      <span className="stat-label">{label}</span>
    </div>
  )
}

export function Segmented({ options, value, onChange, label }) {
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} className={value === o.value ? 'on' : ''}
          onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

// Ready-made choices shown as buttons with a second line (e.g. storm presets).
export function Presets({ options, value, onPick, label }) {
  return (
    <div className="presets" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.id} type="button" className={`preset${value === o.id ? ' on' : ''}`} aria-pressed={value === o.id} onClick={() => onPick(o)}>
          {o.label}
          <span>{o.sub}</span>
        </button>
      ))}
    </div>
  )
}

// The thing picked on the map (a road stretch, a spot), shown above the lists.
export function Card({ title, onClose, children }) {
  const ref = useRef(null)
  // picked on the map, it can open below the fold: bring it into view
  useEffect(() => {
    ref.current?.scrollIntoView({ block: 'nearest', behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
  }, [title])
  return (
    <div className="card" ref={ref}>
      <div className="card-head">
        <h3>{title}</h3>
        {onClose && (
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close">
            <Icon name="close" size={18} />
          </button>
        )}
      </div>
      {children}
    </div>
  )
}

export function Back({ onClick, children }) {
  return (
    <button type="button" className="back" onClick={onClick}>
      <Icon name="back" size={16} />
      {children}
    </button>
  )
}

// small bar next to a percentage, so long lists can be scanned at a glance
export function Meter({ p, tone = 'water' }) {
  const w = Math.round(Math.max(0, Math.min(1, p || 0)) * 100)
  return (
    <span className={`meter ${tone}`} aria-hidden="true">
      <span style={{ width: `${w}%` }} />
    </span>
  )
}

export function Loading({ children }) {
  return (
    <p className="loading-line" role="status">
      <span className="spinner" aria-hidden="true" />
      {children}
    </p>
  )
}

export function Note({ children, tone = 'info' }) {
  return <p className={`note ${tone}`}>{children}</p>
}

export function ErrorNote({ error }) {
  if (!error) return null
  return <p className="note error">{String(error.message || error)}</p>
}

// Probability line chart (x numeric, y 0-1), with optional vertical markers.
export function LineChart({ x, y, xLabel, markers = [], height = 150, yMax = 1, color = C.water, yFormat = (v) => `${Math.round(v * 100)}%` }) {
  if (!x || !x.length) return null
  const W = 320
  const H = height
  const pad = { l: 34, r: 8, t: 8, b: 26 }
  const x0 = Math.min(...x)
  const x1 = Math.max(...x)
  const sx = (v) => pad.l + ((v - x0) / (x1 - x0 || 1)) * (W - pad.l - pad.r)
  const sy = (v) => pad.t + (1 - v / yMax) * (H - pad.t - pad.b)
  const d = x.map((v, i) => `${i ? 'L' : 'M'}${sx(v).toFixed(1)},${sy(y[i]).toFixed(1)}`).join(' ')
  // round tick values (25, 50, 75...) instead of splitting the range into equal awkward parts
  const raw = (x1 - x0) / 4
  const mag = 10 ** Math.floor(Math.log10(raw || 1))
  const stepX = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((v) => v >= raw) || raw
  const xt = []
  for (let t = Math.ceil(x0 / stepX) * stepX; t <= x1 + 1e-9; t += stepX) xt.push(t)
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label={xLabel}>
      {[0, 0.5, 1].map((t) => (
        <g key={t}>
          <line x1={pad.l} x2={W - pad.r} y1={sy(t * yMax)} y2={sy(t * yMax)} stroke={C.line} />
          <text x={pad.l - 5} y={sy(t * yMax) + 4} textAnchor="end" className="axis">
            {yFormat(t * yMax)}
          </text>
        </g>
      ))}
      {xt.map((t) => (
        <text key={t} x={sx(t)} y={H - 9} textAnchor="middle" className="axis">
          {Math.round(t)}
        </text>
      ))}
      <text x={W - pad.r} y={H - 0.5} textAnchor="end" className="axis">
        {xLabel}
      </text>
      {[...markers].sort((a, b) => a.x - b.x).map((m, k) => {
        // labels sit below the curve's plateau and step down so neighbouring markers never collide
        const right = sx(m.x) > W - 70
        return (
          <g key={m.label}>
            <line x1={sx(m.x)} x2={sx(m.x)} y1={pad.t} y2={H - pad.b} stroke={m.color || C.ink} strokeDasharray={m.dash ? '4 3' : ''} />
            <text x={sx(m.x) + (right ? -4 : 4)} y={pad.t + 26 + 13 * k} textAnchor={right ? 'end' : 'start'} className="axis strong"
              style={{ fill: m.color || C.ink }}>
              {m.label}
            </text>
          </g>
        )
      })}
      <path d={d} fill="none" stroke={color} strokeWidth="2.2" />
    </svg>
  )
}

// Rain bars (15-min steps)
export function RainBars({ values, max, color = C.water, height = 90, label }) {
  if (!values || !values.length) return null
  const W = 320
  const H = height
  const m = max || Math.max(...values, 1)
  const bw = (W - 30) / values.length
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label={label}>
      <line x1="28" x2={W} y1={H - 14} y2={H - 14} stroke={C.line} />
      <text x="24" y="12" textAnchor="end" className="axis">{Math.round(m)}</text>
      <text x="24" y={H - 14} textAnchor="end" className="axis">0</text>
      {values.map((v, i) => (
        <rect key={i} x={28 + i * bw} y={H - 14 - ((H - 26) * v) / m} width={Math.max(1, bw - 1)} height={((H - 26) * v) / m} fill={color} />
      ))}
      <text x={W} y={H - 2} textAnchor="end" className="axis">{label}</text>
    </svg>
  )
}

const cutLabel = (r) => {
  if (!(r.before > 0)) return '–'
  const c = 100 * (1 - r.after / r.before)
  return c < 0.05 ? '<0.1%' : `−${c.toFixed(c < 10 ? 1 : 0)}%`
}

// before / after horizontal bars
export function BeforeAfter({ rows }) {
  if (!rows?.length) return null
  const m = Math.max(...rows.map((r) => r.before), 1)
  return (
    <div className="ba">
      {rows.map((r) => (
        <div key={r.id} className="ba-row" title={`${Math.round(r.before)} → ${Math.round(r.after)} m³`}>
          <span className="ba-name">{r.name}</span>
          <span className="ba-track">
            <span className="ba-before" style={{ width: `${(100 * r.before) / m}%` }} />
            <span className="ba-after" style={{ width: `${(100 * r.after) / m}%` }} />
          </span>
          <span className="ba-pct">{cutLabel(r)}</span>
        </div>
      ))}
    </div>
  )
}
