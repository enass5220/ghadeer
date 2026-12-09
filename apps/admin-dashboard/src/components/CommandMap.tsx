import type { Feature, FeatureCollection, LineString, Point } from 'geojson'
import {
  type GeoJSONSource,
  LngLatBounds,
  type MapLayerMouseEvent,
  Map as MLMap,
  NavigationControl,
  Popup,
} from 'maplibre-gl'
import { useEffect, useMemo, useRef } from 'react'
import type { Overview, ReportProps, SegmentProps, Segments } from '../lib/api'
import { FIELD_CHECK_FROM, SEVERITY, isUnconfirmedMachine, validForecast } from '../lib/format'
import { DEFAULT_CENTER, osmRasterStyle } from '../lib/mapStyle'
import { type Badge, StillThereBadges, stillThereOpacity } from '../lib/stillThere'

export type LayerKey = 'reports' | 'anomalies' | 'forecast' | 'ai' | 'basins' | 'known'
export type Layers = Record<LayerKey, boolean>

export const LAYER_INFO: { key: LayerKey; label: string; swatch: string }[] = [
  { key: 'reports', label: 'Flood spots (% still there)', swatch: 'bg-gradient-to-r from-yellow-500 via-orange-500 to-red-600' },
  { key: 'anomalies', label: 'Unconfirmed traffic anomalies', swatch: 'bg-amber-400 animate-pulse' },
  { key: 'forecast', label: 'AI forecast risk (next 24 h)', swatch: 'bg-gradient-to-r from-yellow-400 via-orange-500 to-fuchsia-600' },
  { key: 'ai', label: 'AI flood risk now (while raining)', swatch: 'bg-gradient-to-r from-green-500 via-yellow-400 to-red-600' },
  { key: 'basins', label: 'Chronic basins & known flood spots', swatch: 'bg-gradient-to-r from-indigo-500 to-cyan-400' },
  { key: 'known', label: 'Known flood spots (history)', swatch: 'bg-teal-300 ring-2 ring-teal-600' },
]

const LAYER_IDS: Record<LayerKey, string[]> = {
  reports: ['report-pins'],
  anomalies: ['anomaly-lines', 'anomaly-points'],
  forecast: ['forecast-risk'],
  ai: ['ai-risk'],
  basins: ['basins'],
  known: ['known-spots', 'known-spots-count'],
}

export type Selection =
  | { kind: 'segment'; segmentId: number; reportId?: string }
  | { kind: 'report'; reportId: string }

export interface FocusRequest {
  token: number
  coordinates: [number, number][]
}

interface Props {
  overview: Overview | null
  segments: Segments | null
  layers: Layers
  onToggle: (k: LayerKey) => void
  onSelect: (s: Selection) => void
  focus: FocusRequest | null
}

const EMPTY: FeatureCollection = { type: 'FeatureCollection', features: [] }
export const BASIN_ABOVE = 75

export default function CommandMap({ overview, segments, layers, onToggle, onSelect, focus }: Props) {
  const el = useRef<HTMLDivElement>(null)
  const map = useRef<MLMap | null>(null)
  const ready = useRef(false)
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect
  const badgeLayer = useRef<StillThereBadges | null>(null)
  const layersRef = useRef(layers)

  const data = useMemo(() => {
    const segs = segments?.features ?? []
    const byId = new Map(segs.map((f) => [f.properties.segment_id, f]))
    const anomalies = overview?.traffic_anomalies.features ?? []
    const anomalyLines: Feature<LineString, SegmentProps & { report_id: string }>[] = []
    const anomalyPoints: Feature<Point, ReportProps>[] = []
    for (const a of anomalies) {
      const seg = a.properties.segment_id !== null ? byId.get(a.properties.segment_id) : undefined
      if (seg) anomalyLines.push({ ...seg, properties: { ...seg.properties, report_id: a.properties.report_id } })
      else anomalyPoints.push(a)
    }
    const pins = (overview?.active_reports.features ?? []).filter((f) => !isUnconfirmedMachine(f.properties))
    return {
      segments: { type: 'FeatureCollection', features: segs } as FeatureCollection,
      basins: {
        type: 'FeatureCollection',
        features: segs
          .filter((f) => f.properties.basin_risk_score > BASIN_ABOVE || (f.properties.known_flood_count ?? 0) > 0)
          .map((f) => ({ ...f, properties: { ...f.properties, known: (f.properties.known_flood_count ?? 0) > 0 } })),
      } as FeatureCollection,
      forecast: {
        type: 'FeatureCollection',
        features: segs
          .map((f) => ({ ...f, properties: { ...f.properties, forecast_risk: validForecast(f.properties) } }))
          .filter((f) => f.properties.forecast_risk >= FIELD_CHECK_FROM),
      } as FeatureCollection,
      anomalyLines: { type: 'FeatureCollection', features: anomalyLines } as FeatureCollection,
      anomalyPoints: { type: 'FeatureCollection', features: anomalyPoints } as FeatureCollection,
      pins: {
        type: 'FeatureCollection',
        features: pins.map((f) => ({
          ...f,
          properties: {
            ...f.properties,
            color: SEVERITY[f.properties.severity_level].color,
            fade: stillThereOpacity(f.properties.confidence_score),
          },
        })),
      } as FeatureCollection,
      known: {
        type: 'FeatureCollection',
        features: (overview?.known_spots?.features ?? []).map((f) => ({
          ...f,
          properties: { ...f.properties, times: f.properties.times_reported + f.properties.times_confirmed_flooded },
        })),
      } as FeatureCollection,
      badges: pins.map((f) => ({
        id: f.properties.report_id,
        lngLat: f.geometry.coordinates as [number, number],
        confidence: f.properties.confidence_score,
      })) as Badge[],
    }
  }, [overview, segments])
  const latest = useRef(data)
  latest.current = data

  useEffect(() => {
    if (!el.current) return
    const m = new MLMap({ container: el.current, style: osmRasterStyle, center: DEFAULT_CENTER, zoom: 12.5 })
    m.addControl(new NavigationControl(), 'top-right')
    let raf = 0

    m.on('load', () => {
      for (const id of ['segments', 'basins', 'forecast', 'anomaly-lines', 'anomaly-points', 'known', 'pins']) {
        m.addSource(id, { type: 'geojson', data: EMPTY })
      }
      // Every road, faint: click any road to mark it flooded or clear.
      m.addLayer({
        id: 'roads',
        type: 'line',
        source: 'segments',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#94a3b8', 'line-width': ['interpolate', ['linear'], ['zoom'], 11, 1.5, 16, 6], 'line-opacity': 0.35 },
      })
      m.addLayer({
        id: 'basins',
        type: 'line',
        source: 'basins',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        // indigo: terrain basin; cyan: a road an operator has confirmed flooded
        paint: { 'line-color': ['case', ['get', 'known'], '#22d3ee', '#6366f1'], 'line-width': 16, 'line-opacity': 0.45, 'line-blur': 2 },
      })
      m.addLayer({
        id: 'ai-risk',
        type: 'line',
        source: 'segments',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-width': ['interpolate', ['linear'], ['get', 'ai_flood_probability'], 0, 3, 1, 9],
          'line-color': ['interpolate', ['linear'], ['get', 'ai_flood_probability'], 0, '#22c55e', 0.3, '#eab308', 0.6, '#f97316', 0.8, '#dc2626'],
          'line-opacity': 0.9,
        },
      })
      m.addLayer({
        id: 'forecast-risk',
        type: 'line',
        source: 'forecast',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-width': ['interpolate', ['linear'], ['get', 'forecast_risk'], 0.15, 5, 1, 12],
          'line-color': ['interpolate', ['linear'], ['get', 'forecast_risk'], 0.15, '#facc15', 0.4, '#f97316', 0.7, '#c026d3'],
          'line-opacity': 0.9,
        },
      })
      m.addLayer({
        id: 'anomaly-lines',
        type: 'line',
        source: 'anomaly-lines',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#f59e0b', 'line-width': 10, 'line-opacity': 0.8 },
      })
      m.addLayer({
        id: 'anomaly-points',
        type: 'circle',
        source: 'anomaly-points',
        paint: { 'circle-color': '#f59e0b', 'circle-radius': 10, 'circle-opacity': 0.8, 'circle-stroke-width': 2, 'circle-stroke-color': '#fff' },
      })
      // Every place people reported or operators confirmed flooded, kept after it is cleared:
      // a hollow teal ring (solid while water is on the map there), bigger the more often seen.
      m.addLayer({
        id: 'known-spots',
        type: 'circle',
        source: 'known',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['get', 'times'], 1, 7, 10, 14],
          'circle-color': '#5eead4',
          'circle-opacity': ['case', ['get', 'active_now'], 0.55, 0.12],
          'circle-stroke-color': ['match', ['get', 'max_severity'], 3, '#0f766e', 2, '#0d9488', '#14b8a6'],
          'circle-stroke-width': ['case', ['>', ['get', 'times_confirmed_flooded'], 0], 3, 2],
        },
      })
      m.addLayer({
        id: 'known-spots-count',
        type: 'symbol',
        source: 'known',
        minzoom: 14,
        filter: ['>', ['get', 'times'], 1],
        layout: { 'text-field': ['to-string', ['get', 'times']], 'text-size': 11, 'text-allow-overlap': true },
        paint: { 'text-color': '#134e4a', 'text-halo-color': '#ffffff', 'text-halo-width': 1.5 },
      })
      m.addLayer({
        id: 'report-pins',
        type: 'circle',
        source: 'pins',
        paint: {
          'circle-color': ['get', 'color'],
          'circle-radius': ['+', 5, ['*', 2, ['get', 'severity_level']]],
          // a spot nobody has confirmed lately dims, but stays until someone clears it
          'circle-opacity': ['get', 'fade'],
          'circle-stroke-opacity': ['get', 'fade'],
          'circle-stroke-width': 2,
          'circle-stroke-color': '#ffffff',
        },
      })

      const pick = (e: MapLayerMouseEvent) => {
        const f = e.features?.[0]
        if (!f) return
        const p = f.properties as Record<string, unknown>
        if (f.layer.id === 'known-spots') {
          new Popup({ closeButton: true, maxWidth: '260px' })
            .setLngLat((f.geometry as Point).coordinates as [number, number])
            .setDOMContent(knownSpotPopup(p))
            .addTo(m)
          if (typeof p.segment_id === 'number') onSelectRef.current({ kind: 'segment', segmentId: p.segment_id })
          return
        }
        if (f.layer.id === 'report-pins' || f.layer.id === 'anomaly-points') {
          if (f.layer.id === 'anomaly-points' && typeof p.segment_id === 'number') {
            onSelectRef.current({ kind: 'segment', segmentId: p.segment_id, reportId: String(p.report_id) })
          } else onSelectRef.current({ kind: 'report', reportId: String(p.report_id) })
        } else {
          const reportId = f.layer.id === 'anomaly-lines' ? String(p.report_id) : undefined
          onSelectRef.current({ kind: 'segment', segmentId: Number(p.segment_id), reportId })
        }
      }
      // Topmost first, so a click on a pin over a segment selects the pin.
      const clickable = ['report-pins', 'known-spots', 'anomaly-points', 'anomaly-lines', 'forecast-risk', 'ai-risk', 'basins', 'roads']
      m.on('click', (e) => {
        const visible = clickable.filter((id) => m.getLayoutProperty(id, 'visibility') !== 'none')
        const hit = m.queryRenderedFeatures(e.point, { layers: visible })[0]
        if (hit) pick({ ...e, features: [hit] } as MapLayerMouseEvent)
      })
      for (const id of clickable) {
        m.on('mouseenter', id, () => (m.getCanvas().style.cursor = 'pointer'))
        m.on('mouseleave', id, () => (m.getCanvas().style.cursor = ''))
      }

      if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        let last = 0
        const tick = (t: number) => {
          raf = requestAnimationFrame(tick)
          if (t - last < 50) return
          last = t
          const wave = 0.5 + 0.5 * Math.sin((t / 1400) * 2 * Math.PI)
          m.setPaintProperty('anomaly-lines', 'line-width', 7 + wave * 9)
          m.setPaintProperty('anomaly-lines', 'line-opacity', 0.45 + wave * 0.5)
          m.setPaintProperty('anomaly-points', 'circle-radius', 8 + wave * 8)
        }
        raf = requestAnimationFrame(tick)
      }
      badgeLayer.current = new StillThereBadges(m, (reportId) => onSelectRef.current({ kind: 'report', reportId }))
      badgeLayer.current.setVisible(layersRef.current.reports)
      ready.current = true
      push(m)
    })
    map.current = m
    return () => {
      cancelAnimationFrame(raf)
      ready.current = false
      badgeLayer.current?.clear()
      badgeLayer.current = null
      m.remove()
    }
  }, [])

  function push(m: MLMap) {
    const d = latest.current
    ;(m.getSource('segments') as GeoJSONSource).setData(d.segments)
    ;(m.getSource('basins') as GeoJSONSource).setData(d.basins)
    ;(m.getSource('forecast') as GeoJSONSource).setData(d.forecast)
    ;(m.getSource('anomaly-lines') as GeoJSONSource).setData(d.anomalyLines)
    ;(m.getSource('anomaly-points') as GeoJSONSource).setData(d.anomalyPoints)
    ;(m.getSource('known') as GeoJSONSource).setData(d.known)
    ;(m.getSource('pins') as GeoJSONSource).setData(d.pins)
    badgeLayer.current?.set(d.badges)
  }

  useEffect(() => {
    if (ready.current && map.current) push(map.current)
  }, [data])

  useEffect(() => {
    layersRef.current = layers
    badgeLayer.current?.setVisible(layers.reports)
    const m = map.current
    if (!m) return
    const apply = () => {
      for (const [key, ids] of Object.entries(LAYER_IDS) as [LayerKey, string[]][]) {
        for (const id of ids) if (m.getLayer(id)) m.setLayoutProperty(id, 'visibility', layers[key] ? 'visible' : 'none')
      }
    }
    if (ready.current) apply()
    else m.once('load', apply)
  }, [layers])

  useEffect(() => {
    const m = map.current
    if (!m || !focus || focus.coordinates.length === 0) return
    if (focus.coordinates.length === 1) {
      m.flyTo({ center: focus.coordinates[0], zoom: 16 })
    } else {
      const b = focus.coordinates.reduce((acc, c) => acc.extend(c), new LngLatBounds(focus.coordinates[0], focus.coordinates[0]))
      m.fitBounds(b, { padding: 80, maxZoom: 16 })
    }
  }, [focus])

  return (
    <div className="relative h-full w-full">
      {/* h-full, not absolute inset-0: maplibre-gl.css forces position: relative on the map element */}
      <div ref={el} className="h-full w-full" aria-label="Command map" />
      <fieldset className="absolute left-3 top-3 rounded-xl bg-slate-900/90 p-3 text-sm text-slate-200 shadow-lg backdrop-blur">
        <legend className="sr-only">Map layers</legend>
        <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400">Layers</div>
        {LAYER_INFO.map((l) => (
          <label key={l.key} className="flex cursor-pointer items-center gap-2 py-1">
            <input type="checkbox" checked={layers[l.key]} onChange={() => onToggle(l.key)} className="h-4 w-4 accent-blue-500" />
            <span className={`inline-block h-2.5 w-6 rounded-full ${l.swatch}`} />
            <span>{l.label}</span>
          </label>
        ))}
      </fieldset>
    </div>
  )
}

const SEVERITY_WORDS: Record<number, string> = { 1: 'shallow', 2: 'curb-high', 3: 'impassable' }

/** Popup body for a known flood spot, built with DOM nodes so notes are never parsed as HTML. */
function knownSpotPopup(p: Record<string, unknown>): HTMLElement {
  const root = document.createElement('div')
  root.className = 'text-xs text-slate-800 space-y-0.5'
  const line = (text: string, bold = false) => {
    const d = document.createElement('div')
    d.textContent = text
    if (bold) d.className = 'font-semibold text-sm'
    root.appendChild(d)
  }
  const date = (v: unknown) => (typeof v === 'string' && v ? new Date(v).toLocaleString() : 'never')
  line(String(p.road_name || 'Known flood spot'), true)
  line(p.active_now ? 'Flooded now (on the live map)' : 'Cleared: historical reference')
  line(`Worst seen: ${SEVERITY_WORDS[Number(p.max_severity)] ?? p.max_severity}`)
  line(`Reported ${p.times_reported}x, confirmed on site ${p.times_confirmed_flooded}x`)
  line(`Last flooded: ${date(p.last_flooded_at)}`)
  const terrain = [
    p.is_underpass_or_ford === true ? 'underpass/ford' : null,
    p.near_lowland_or_sabkha === true ? 'near sabkha/lowland' : null,
    typeof p.distance_to_coast_km === 'number' ? `${Number(p.distance_to_coast_km).toFixed(1)} km from coast` : null,
  ].filter(Boolean)
  if (terrain.length) line(terrain.join(' · '))
  if (typeof p.notes === 'string' && p.notes) line(`Notes: ${p.notes}`)
  return root
}
