import { type GeoJSONSource, Map as MLMap, NavigationControl } from 'maplibre-gl'
import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import {
  type Clearance,
  type Hazards,
  type ReportHazardProps,
  type Severity,
  fetchHazards,
  isReport,
  isSegment,
  sendTelemetry,
  submitReport,
  verifyReport,
} from './lib/api'
import { haversineM } from './lib/geo'
import { DEFAULT_CENTER, osmRasterStyle } from './lib/mapStyle'
import { hazardAnnouncement, segmentAnnouncement, speak } from './lib/speech'

const ALERT_RADIUS_M = 400
const REFRESH_MS = 60_000
const TELEMETRY_EVERY_MS = 30_000
const EMPTY: Hazards = { type: 'FeatureCollection', features: [] }

const CLEARANCE_LABELS: Record<Clearance, string> = { 1: 'Sedan', 2: 'SUV', 3: 'Truck/4x4' }
const SEVERITY_OPTIONS: { level: Severity; label: string; hint: string; cls: string }[] = [
  { level: 1, label: 'Shallow', hint: 'Splashing', cls: 'bg-yellow-500' },
  { level: 2, label: 'Curb-high', hint: 'Sedans at risk', cls: 'bg-orange-500' },
  { level: 3, label: 'Impassable', hint: 'Cars stalled', cls: 'bg-red-600' },
]

function loadClearance(): Clearance {
  const v = Number(localStorage.getItem('fg.clearance'))
  return v === 2 || v === 3 ? v : 1
}

export default function App() {
  const mapEl = useRef<HTMLDivElement>(null)
  const map = useRef<MLMap | null>(null)
  const alerted = useRef<Set<string>>(new Set())

  const [clearance, setClearance] = useState<Clearance>(loadClearance)
  const [hazards, setHazards] = useState<Hazards>(EMPTY)
  const [position, setPosition] = useState<[number, number] | null>(null)
  const [audioOn, setAudioOn] = useState(false)
  const [reporting, setReporting] = useState(false)
  const [selected, setSelected] = useState<ReportHazardProps | null>(null)
  const [status, setStatus] = useState<string | null>(null)

  // Map setup
  useEffect(() => {
    if (!mapEl.current) return
    const m = new MLMap({
      container: mapEl.current,
      style: osmRasterStyle,
      center: DEFAULT_CENTER,
      zoom: 13,
    })
    m.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    m.on('load', () => {
      m.addSource('hazards', { type: 'geojson', data: EMPTY })
      // Risky road segments (shown while raining): dashed red lines under the pins.
      m.addLayer({
        id: 'segment-hazards',
        type: 'line',
        source: 'hazards',
        filter: ['==', ['get', 'hazard_type'], 'segment_risk'],
        layout: { 'line-cap': 'round' },
        paint: { 'line-color': '#dc2626', 'line-width': 6, 'line-opacity': 0.7, 'line-dasharray': [2, 1] },
      })
      m.addLayer({
        id: 'hazards',
        type: 'circle',
        source: 'hazards',
        filter: ['==', ['get', 'hazard_type'], 'report'],
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 5, 16, 14],
          'circle-color': [
            'match',
            ['get', 'severity_level'],
            1, '#eab308',
            2, '#f97316',
            '#dc2626',
          ],
          'circle-stroke-width': 2,
          'circle-stroke-color': '#ffffff',
        },
      })
      m.on('click', 'hazards', (e) => {
        const f = e.features?.[0]
        if (f) setSelected(f.properties as unknown as ReportHazardProps)
      })
    })
    map.current = m
    return () => m.remove()
  }, [])

  // Hazard data
  const refresh = useCallback(async () => {
    try {
      setHazards(await fetchHazards(clearance))
      setStatus(null)
    } catch {
      setStatus(navigator.onLine ? 'Could not load hazards' : 'Offline: showing last known hazards')
    }
  }, [clearance])

  useEffect(() => {
    void refresh()
    const id = setInterval(refresh, REFRESH_MS)
    return () => clearInterval(id)
  }, [refresh])

  useEffect(() => {
    const src = map.current?.getSource('hazards') as GeoJSONSource | undefined
    src?.setData(hazards)
  }, [hazards])

  useEffect(() => localStorage.setItem('fg.clearance', String(clearance)), [clearance])

  // Location, plus an anonymous speed ping every 30 s while moving (feeds anomaly detection)
  const lastPing = useRef(0)
  useEffect(() => {
    if (!('geolocation' in navigator)) return
    const id = navigator.geolocation.watchPosition(
      (p) => {
        const here: [number, number] = [p.coords.longitude, p.coords.latitude]
        setPosition(here)
        const speed = p.coords.speed // m/s, null when unknown
        if (speed !== null && Date.now() - lastPing.current > TELEMETRY_EVERY_MS) {
          lastPing.current = Date.now()
          void sendTelemetry(here, speed * 3.6)
        }
      },
      () => setStatus('Location unavailable: alerts need location access'),
      { enableHighAccuracy: true, maximumAge: 5000 },
    )
    return () => navigator.geolocation.clearWatch(id)
  }, [])

  // Geofence audio alerts: announce each hazard once when it comes within range.
  useEffect(() => {
    if (!audioOn || !position) return
    for (const f of hazards.features) {
      if (isReport(f)) {
        const id = f.properties.report_id
        const d = haversineM(position, f.geometry.coordinates as [number, number])
        if (d <= ALERT_RADIUS_M && !alerted.current.has(id)) {
          alerted.current.add(id)
          speak(hazardAnnouncement(f.properties.severity_level, d))
          break // one announcement at a time
        }
      } else if (isSegment(f)) {
        const id = `segment-${f.properties.segment_id}`
        const d = Math.min(...f.geometry.coordinates.map((c) => haversineM(position, c as [number, number])))
        if (d <= ALERT_RADIUS_M && !alerted.current.has(id)) {
          alerted.current.add(id)
          speak(segmentAnnouncement(f.properties.road_name, d))
          break
        }
      }
    }
  }, [audioOn, position, hazards])

  const enableAudio = () => {
    setAudioOn((on) => {
      if (!on) speak('Audio alerts on.') // must start from a user gesture on iOS
      return !on
    })
  }

  const sendReport = async (severity: Severity) => {
    const where = position ?? (map.current?.getCenter().toArray() as [number, number])
    setReporting(false)
    try {
      await submitReport(where, severity)
      setStatus('Thanks, report sent')
      void refresh()
    } catch {
      setStatus('Report failed. Try again when online.')
    }
  }

  const vote = async (confirm: boolean) => {
    if (!selected) return
    setSelected(null)
    try {
      await verifyReport(selected.report_id, confirm ? 'confirm' : 'deny')
      void refresh()
    } catch {
      setStatus('Vote failed')
    }
  }

  return (
    <div className="relative h-full w-full">
      <div ref={mapEl} className="absolute inset-0" />

      <header className="absolute left-3 right-14 top-3 flex items-center gap-2">
        <div className="rounded-xl bg-slate-900/90 px-3 py-2 text-sm font-semibold text-white shadow">
          FloodGuard
        </div>
        <div className="flex overflow-hidden rounded-xl bg-white shadow" role="group" aria-label="Vehicle">
          {([1, 2, 3] as Clearance[]).map((c) => (
            <button
              key={c}
              onClick={() => setClearance(c)}
              className={`px-3 py-2 text-xs font-medium ${clearance === c ? 'bg-blue-700 text-white' : 'text-slate-700'}`}
            >
              {CLEARANCE_LABELS[c]}
            </button>
          ))}
        </div>
      </header>

      {status && (
        <div className="absolute left-3 right-3 top-16 rounded-lg bg-slate-800/90 px-3 py-2 text-center text-sm text-white">
          {status}
        </div>
      )}

      <div className="absolute bottom-6 left-3 right-3 flex gap-3">
        <button
          onClick={enableAudio}
          className={`flex-1 rounded-2xl py-4 text-base font-semibold shadow-lg ${audioOn ? 'bg-emerald-600 text-white' : 'bg-white text-slate-800'}`}
        >
          {audioOn ? 'Audio alerts on' : 'Turn on audio alerts'}
        </button>
        <button
          onClick={() => setReporting(true)}
          className="flex-1 rounded-2xl bg-red-600 py-4 text-base font-semibold text-white shadow-lg"
        >
          Report flood
        </button>
      </div>

      {reporting && (
        <Sheet title="How deep is the water?" onClose={() => setReporting(false)}>
          <div className="grid gap-3">
            {SEVERITY_OPTIONS.map((o) => (
              <button
                key={o.level}
                onClick={() => sendReport(o.level)}
                className={`${o.cls} rounded-xl py-4 text-left text-white`}
              >
                <span className="block px-4 text-lg font-bold">{o.label}</span>
                <span className="block px-4 text-sm opacity-90">{o.hint}</span>
              </button>
            ))}
          </div>
        </Sheet>
      )}

      {selected && (
        <Sheet title="Is it still flooded here?" onClose={() => setSelected(null)}>
          <p className="mb-4 text-sm text-slate-600">
            {SEVERITY_OPTIONS[selected.severity_level - 1].label} water ·{' '}
            {selected.confirmations_count} confirmations · confidence {Math.round(selected.confidence_score)}%
          </p>
          <div className="flex gap-3">
            <button onClick={() => vote(true)} className="flex-1 rounded-xl bg-red-600 py-4 font-semibold text-white">
              Still flooded
            </button>
            <button onClick={() => vote(false)} className="flex-1 rounded-xl bg-emerald-600 py-4 font-semibold text-white">
              It's clear
            </button>
          </div>
        </Sheet>
      )}
    </div>
  )
}

function Sheet({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="absolute inset-0 flex items-end bg-black/40" onClick={onClose}>
      <div className="w-full rounded-t-3xl bg-white p-5 pb-8" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-bold text-slate-900">{title}</h2>
          <button onClick={onClose} className="px-2 text-2xl leading-none text-slate-500" aria-label="Close">
            ×
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}
