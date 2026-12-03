import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import Icon from '../components/Icon.jsx'
import { ErrorNote, Note, Section, Segmented } from '../components/ui.jsx'
import { C } from '../theme.js'
import { fc, useLoad } from '../util.js'

export default function ReportView({ setOverlay, showToast }) {
  const [kind, setKind] = useState('water')
  const [pos, setPos] = useState(null)
  const [note, setNote] = useState('')
  const [photo, setPhoto] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [n, setN] = useState(0)
  const [fileKey, setFileKey] = useState(0)
  const reports = useLoad(() => api.reports(), [n])

  const here = useMemo(() => fc(pos ? [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: pos } }] : []), [pos])
  useEffect(() => {
    setOverlay({
      sources: { 'rep-all': { type: 'geojson', data: reports.data || fc([]) }, 'rep-here': { type: 'geojson', data: here } },
      layers: [
        { id: 'rep-all', type: 'circle', source: 'rep-all', paint: {
          'circle-color': ['case', ['==', ['get', 'kind'], 'water'], C.water, C.tree], 'circle-radius': 6, 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } },
        { id: 'rep-here', type: 'circle', source: 'rep-here', paint: { 'circle-color': C.amber, 'circle-radius': 9, 'circle-stroke-color': C.ink, 'circle-stroke-width': 2 } },
      ],
      clickable: [],
      onClick: (_f, ll) => setPos([ll.lng, ll.lat]),
    })
  }, [reports.data, here, setOverlay])

  const locate = () => {
    if (!navigator.geolocation) return setErr(new Error('This browser cannot share its location. Tap the map instead.'))
    navigator.geolocation.getCurrentPosition(
      (p) => setPos([p.coords.longitude, p.coords.latitude]),
      () => setErr(new Error('Location permission was refused. Tap the map instead.')),
      { enableHighAccuracy: true, timeout: 10000 },
    )
  }
  const submit = async (e) => {
    e.preventDefault()
    if (!pos) return setErr(new Error('Set the place first: use your location or tap the map.'))
    setBusy(true)
    setErr(null)
    const f = new FormData()
    f.append('kind', kind)
    f.append('lat', String(pos[1]))
    f.append('lon', String(pos[0]))
    f.append('note', note)
    if (photo) f.append('photo', photo)
    try {
      await api.addReport(f)
      showToast('Report saved. It will be checked and used to improve the model.')
      setNote('')
      setPhoto(null)
      setFileKey((k) => k + 1)
      setPos(null)
      setN((x) => x + 1)
    } catch (ex) {
      setErr(ex)
    } finally {
      setBusy(false)
    }
  }
  const count = reports.data?.features?.length || 0

  return (
    <form className="view" onSubmit={submit}>
      <Section step={1} title="What happened?">
        <Segmented label="What happened" value={kind} onChange={setKind}
          options={[{ value: 'water', label: 'Road flooded' }, { value: 'tree', label: 'Tree down' }]} />
      </Section>

      <Section step={2} title="Where?">
        <div className="row">
          <button type="button" className="btn secondary" onClick={locate}>
            <Icon name="locate" size={17} /> Use my location
          </button>
          <span className="muted">or tap the map</span>
        </div>
        <p className={`place${pos ? ' set' : ''}`}>
          {pos ? `Place set: ${pos[1].toFixed(5)}, ${pos[0].toFixed(5)}` : 'No place set yet.'}
        </p>
      </Section>

      <Section step={3} title="Details (optional)">
        <label className="field">
          <span>What did you see?</span>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} rows={3}
            placeholder={kind === 'water' ? 'Water about knee deep near the bus stop' : 'Large tree blocking both lanes'} />
        </label>
        <label className="field">
          <span>Photo (up to 8 MB)</span>
          <input key={fileKey} type="file" accept="image/*" capture="environment" onChange={(e) => setPhoto(e.target.files?.[0] || null)} />
        </label>
      </Section>

      <Section>
        <ErrorNote error={err} />
        <button className="btn block" type="submit" disabled={busy}>{busy ? 'Sending…' : 'Send report'}</button>
        <Note>Reports are saved on the computer running the app. The team checks them before adding them to the training data.</Note>
        {count > 0 && <p className="muted">{count === 1 ? '1 report' : `${count} reports`} so far, shown on the map.</p>}
      </Section>
    </form>
  )
}
