import React, { useEffect, useMemo, useState } from 'react'
import { Note, Section, Slider } from '../components/ui.jsx'
import { C, spotRadius } from '../theme.js'
import { fc } from '../util.js'

// 10-digit Indian mobile number; a leading +91 / 91 / 0 is allowed and dropped.
const mobileDigits = (s) => s.replace(/\D/g, '').replace(/^(91|0)(?=\d{10}$)/, '')
const isMobile = (s) => /^[6-9]\d{9}$/.test(mobileDigits(s))

// SMS sign-up screen. Sending SMS is not built yet: the form is shown, nothing is saved.
export default function AlertsView({ base, setOverlay, showToast }) {
  const [phone, setPhone] = useState('')
  const [name, setName] = useState('')
  const [chosen, setChosen] = useState(new Set())
  const [minP, setMinP] = useState(50)
  const [q, setQ] = useState('')

  const spotsFC = useMemo(() => base.spots && fc(base.spots.features.map((f) => ({ ...f, properties: { spot_id: f.properties.spot_id, on: chosen.has(f.properties.spot_id) ? 1 : 0 } }))), [base.spots, chosen])
  const toggle = (id) => setChosen((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })

  useEffect(() => {
    if (!spotsFC) return
    setOverlay({
      sources: { 'al-spots': { type: 'geojson', data: spotsFC } },
      layers: [{ id: 'al-spots', type: 'circle', source: 'al-spots', paint: {
        'circle-color': ['case', ['==', ['get', 'on'], 1], C.water, '#fff'], 'circle-radius': spotRadius,
        'circle-stroke-color': C.water, 'circle-stroke-width': 2 } }],
      clickable: ['al-spots'],
      onClick: (f) => f && toggle(f.properties.spot_id),
    })
  }, [spotsFC, setOverlay])

  const list = (base.spots?.features || []).filter((f) => !q || f.properties.name.toLowerCase().includes(q.toLowerCase())).slice(0, 80)
  const phoneOk = isMobile(phone)
  const submit = (e) => {
    e.preventDefault()
    showToast('SMS alerts are coming soon. Your number has not been saved yet.')
  }

  return (
    <form className="view" onSubmit={submit}>
      <Section step={1} title="Connect SMS">
        <ol className="steps">
          <li>Enter your mobile number. Alerts come as an ordinary text message, so any phone works.</li>
          <li>Pick the flood spots on your route and how sure the forecast must be.</li>
        </ol>
        <label className="field">
          <span>Your mobile number</span>
          <input type="tel" inputMode="tel" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)}
            placeholder="e.g. 98765 43210" maxLength={16} required />
          {phone && !phoneOk && <span className="hint">Enter a 10-digit Indian mobile number.</span>}
        </label>
        <label className="field">
          <span>Name for this route (optional)</span>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Home to college" maxLength={60} />
        </label>
      </Section>

      <Section step={2} title="Pick the flood spots on your route" hint="Tick them here or tap them on the map.">
        <input className="input search" type="search" placeholder="Find a spot" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Find a spot" />
        <ul className="list scroll short">
          {list.map((f) => (
            <li key={f.properties.spot_id}>
              <label className="check">
                <input type="checkbox" checked={chosen.has(f.properties.spot_id)} onChange={() => toggle(f.properties.spot_id)} /> {f.properties.name}
              </label>
            </li>
          ))}
        </ul>
        <p className="count">{chosen.size ? `${chosen.size} spot${chosen.size > 1 ? 's' : ''} picked` : 'No spots picked yet'}</p>
      </Section>

      <Section step={3} title="When to text you">
        <Slider label="When the chance of flooding reaches" value={minP} onChange={setMinP} min={20} max={90} step={10} unit="%"
          hint="Lower means earlier warnings but more false alarms." />
      </Section>

      <Section>
        <button className="btn block" type="submit" disabled={!phoneOk || !chosen.size}>
          Register for SMS alerts{chosen.size ? ` on ${chosen.size} spot${chosen.size > 1 ? 's' : ''}` : ''}
        </button>
        <Note>SMS alerts are being set up and registration opens soon. Until then, nothing you enter here is saved.</Note>
      </Section>
    </form>
  )
}
