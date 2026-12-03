import React, { forwardRef, useEffect, useImperativeHandle, useRef } from 'react'
import maplibregl from 'maplibre-gl'
import { prefersReducedMotion } from '../util.js'

export const STREETS = 'https://tiles.openfreemap.org/styles/positron'
const BLANK = {
  version: 8,
  sources: {},
  layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#E9EDEA' } }],
}
const styleFor = (basemap) => (basemap === 'streets' ? STREETS : BLANK)

/**
 * MapLibre wrapper. Views describe what they want on the map as an "overlay" spec:
 *   { sources: {id: {type:'geojson', data}}, layers: [maplibre layer objects], clickable: [layer ids] }
 * The wrapper adds, updates and removes sources/layers to match, and re-applies everything after a
 * basemap change.
 */
const MapView = forwardRef(function MapView({ bbox, overlay, basemap, hillshade, onFeatureClick, onBasemapFail }, ref) {
  const el = useRef(null)
  const map = useRef(null)
  const ready = useRef(false)
  const ov = useRef(overlay)
  const applied = useRef({ sources: new Set(), layers: [], data: new Map() })
  const clickRef = useRef(onFeatureClick)
  const baseRef = useRef(basemap)
  const hsRef = useRef(hillshade)
  ov.current = overlay
  clickRef.current = onFeatureClick
  hsRef.current = hillshade

  useImperativeHandle(ref, () => ({
    flyTo(center, zoom = 15) {
      const m = map.current
      if (!m) return
      if (prefersReducedMotion()) m.jumpTo({ center, zoom })
      else m.flyTo({ center, zoom, speed: 1.4 })
    },
    fitBounds(b) {
      map.current?.fitBounds(b, { padding: 50, maxZoom: 16, duration: prefersReducedMotion() ? 0 : 700 })
    },
    get map() {
      return map.current
    },
  }))

  function addHillshade(m) {
    const hs = hsRef.current
    if (!hs || m.getSource('hs')) return
    m.addSource('hs', { type: 'image', url: '/api/data/hillshade.png', coordinates: hs.coordinates })
    m.addLayer({ id: 'hs', type: 'raster', source: 'hs', paint: { 'raster-opacity': baseRef.current === 'streets' ? 0.2 : 0.6 } })
  }

  function apply(m, spec) {
    const prev = applied.current
    const layers = spec?.layers || []
    const sources = spec?.sources || {}
    const want = new Set(layers.map((l) => l.id))
    for (const id of prev.layers) if (!want.has(id) && m.getLayer(id)) m.removeLayer(id)
    for (const id of prev.sources) {
      if (id in sources) continue
      const used = (m.getStyle().layers || []).some((l) => l.source === id)
      if (!used && m.getSource(id)) m.removeSource(id)
      prev.data.delete(id)
    }
    for (const [id, src] of Object.entries(sources)) {
      const s = m.getSource(id)
      if (!s) {
        m.addSource(id, src)
        prev.data.set(id, src.data)
      } else if (src.type === 'geojson' && prev.data.get(id) !== src.data) {
        s.setData(src.data)
        prev.data.set(id, src.data)
      }
    }
    for (const l of layers) {
      if (!m.getLayer(l.id)) m.addLayer(l)
      else {
        for (const [k, v] of Object.entries(l.paint || {})) m.setPaintProperty(l.id, k, v)
        for (const [k, v] of Object.entries(l.layout || {})) m.setLayoutProperty(l.id, k, v)
        m.setFilter(l.id, l.filter || null)
      }
    }
    for (const l of layers) m.moveLayer(l.id)
    applied.current = { sources: new Set(Object.keys(sources)), layers: layers.map((l) => l.id), data: prev.data }
  }

  useEffect(() => {
    const m = new maplibregl.Map({
      container: el.current,
      style: styleFor(basemap),
      bounds: bbox,
      fitBoundsOptions: { padding: 24 },
      attributionControl: false,
      maxZoom: 18.5,
      dragRotate: false,
      pitchWithRotate: false,
    })
    m.touchZoomRotate.disableRotation()
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
    m.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-right')
    m.addControl(
      new maplibregl.AttributionControl({
        compact: true,
        customAttribution: 'Data: OpenCity, KSRSAC, KSNDMC, Copernicus, ESA, OSM contributors',
      }),
      'bottom-right',
    )
    m.on('style.load', () => {
      ready.current = true
      applied.current = { sources: new Set(), layers: [], data: new Map() }
      addHillshade(m)
      apply(m, ov.current)
    })
    // the credits start folded behind the (i) button so they never cover the map; MapLibre can unfold them
    // again when the first data arrives, so fold them on load and once more when the first frame settles
    const foldCredits = () => {
      const a = el.current?.querySelector('.maplibregl-ctrl-attrib')
      a?.classList.remove('maplibregl-compact-show')
      a?.removeAttribute('open')
    }
    m.once('load', foldCredits)
    m.once('idle', foldCredits)
    m.on('error', (e) => {
      const msg = String(e?.error?.message || e?.error || '')
      console.warn('[map]', msg)
      if (baseRef.current === 'streets' && !ready.current && /fetch|network|Failed|style/i.test(msg)) onBasemapFail?.()
    })
    m.on('click', (e) => {
      const ids = (ov.current?.clickable || []).filter((id) => m.getLayer(id))
      const hit = ids.length ? m.queryRenderedFeatures(e.point, { layers: ids }) : []
      clickRef.current?.(hit[0] || null, e.lngLat)
    })
    m.on('mousemove', (e) => {
      const ids = (ov.current?.clickable || []).filter((id) => m.getLayer(id))
      const hit = ids.length ? m.queryRenderedFeatures(e.point, { layers: ids }) : []
      m.getCanvas().style.cursor = hit.length ? 'pointer' : ''
    })
    map.current = m
    window.__stormMap = m // handy in the browser console when debugging layers
    return () => m.remove()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const m = map.current
    if (!m || baseRef.current === basemap) return
    baseRef.current = basemap
    ready.current = false
    // diff: false forces a full reload, so "style.load" fires and the overlay is put back on the new basemap
    m.setStyle(styleFor(basemap), { diff: false })
  }, [basemap])

  useEffect(() => {
    const m = map.current
    if (m && ready.current) apply(m, overlay)
  }, [overlay])

  useEffect(() => {
    const m = map.current
    if (m && ready.current && hillshade && !m.getSource('hs')) {
      addHillshade(m)
      apply(m, ov.current)
    }
  }, [hillshade])

  return <div ref={el} className="map" aria-label="Map" />
})

export default MapView
