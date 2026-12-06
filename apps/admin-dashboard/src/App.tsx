import type { Feature, FeatureCollection, LineString, Point } from 'geojson'
import { type GeoJSONSource, Map as MLMap, NavigationControl } from 'maplibre-gl'
import { type FormEvent, type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import {
  type Overview,
  type ReportProps,
  type SegmentProps,
  UnauthorizedError,
  adminKey,
  api,
} from './lib/api'
import { DEFAULT_CENTER, osmRasterStyle } from './lib/mapStyle'

type Segments = FeatureCollection<LineString, SegmentProps>
type Reports = FeatureCollection<Point, ReportProps>

const EMPTY = { type: 'FeatureCollection', features: [] } as const
const REFRESH_MS = 30_000

const SEVERITY = ['', 'Shallow', 'Curb-high', 'Impassable'] as const
const SOURCE_LABEL: Record<ReportProps['source_type'], string> = {
  crowd_report: 'Crowd',
  traffic_anomaly: 'Traffic anomaly',
  historical_basin: 'Historical basin',
  ai_prediction: 'AI prediction',
}

function minutesAgo(iso: string): string {
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  return m < 60 ? `${m} min ago` : `${Math.round(m / 60)} h ago`
}

export default function App() {
  const mapEl = useRef<HTMLDivElement>(null)
  const map = useRef<MLMap | null>(null)
  const [segments, setSegments] = useState<Segments>(EMPTY as unknown as Segments)
  const [reports, setReports] = useState<Reports>(EMPTY as unknown as Reports)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [selected, setSelected] = useState<SegmentProps | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [needKey, setNeedKey] = useState(() => !adminKey.get())

  const refresh = useCallback(async () => {
    try {
      setSegments(await api.segments())
      if (!adminKey.get()) return
      const o = await api.overview()
      setOverview(o)
      setReports(o.active_reports)
      setError(null)
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        adminKey.clear()
        setNeedKey(true)
      } else {
        setError(`API unreachable: ${(e as Error).message}`)
      }
    }
  }, [])

  useEffect(() => {
    if (!mapEl.current) return
    const m = new MLMap({
      container: mapEl.current,
      style: osmRasterStyle,
      center: DEFAULT_CENTER,
      zoom: 12.5,
    })
    m.addControl(new NavigationControl(), 'top-right')
    m.on('load', () => {
      m.addSource('segments', { type: 'geojson', data: EMPTY as unknown as Segments })
      m.addSource('reports', { type: 'geojson', data: EMPTY as unknown as Reports })
      // AI prediction overlay: segment colour and width follow flood probability.
      m.addLayer({
        id: 'segments',
        type: 'line',
        source: 'segments',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-width': ['interpolate', ['linear'], ['get', 'ai_flood_probability'], 0, 4, 1, 10],
          'line-color': [
            'interpolate',
            ['linear'],
            ['get', 'ai_flood_probability'],
            0, '#22c55e',
            0.3, '#eab308',
            0.6, '#f97316',
            0.8, '#dc2626',
          ],
          'line-opacity': 0.85,
        },
      })
      m.addLayer({
        id: 'reports',
        type: 'circle',
        source: 'reports',
        paint: {
          'circle-radius': ['+', 5, ['*', 2, ['get', 'severity_level']]],
          'circle-color': [
            'match',
            ['get', 'source_type'],
            'crowd_report', '#2563eb',
            'traffic_anomaly', '#a855f7',
            'ai_prediction', '#f43f5e',
            '#64748b',
          ],
          'circle-stroke-width': 2,
          'circle-stroke-color': '#fff',
        },
      })
      m.on('click', 'segments', (e) => {
        const f = e.features?.[0]
        if (f) setSelected(f.properties as unknown as SegmentProps)
      })
      m.on('mouseenter', 'segments', () => (m.getCanvas().style.cursor = 'pointer'))
      m.on('mouseleave', 'segments', () => (m.getCanvas().style.cursor = ''))
      void refresh()
    })
    map.current = m
    return () => m.remove()
  }, [refresh])

  useEffect(() => {
    const id = setInterval(refresh, REFRESH_MS)
    return () => clearInterval(id)
  }, [refresh])

  useEffect(() => {
    ;(map.current?.getSource('segments') as GeoJSONSource | undefined)?.setData(segments)
  }, [segments])
  useEffect(() => {
    ;(map.current?.getSource('reports') as GeoJSONSource | undefined)?.setData(reports)
  }, [reports])

  const focus = (f: Feature<Point, ReportProps>) => {
    map.current?.flyTo({ center: f.geometry.coordinates as [number, number], zoom: 16 })
    const seg = segments.features.find((s) => s.properties.segment_id === f.properties.segment_id)
    if (seg) setSelected(seg.properties)
  }

  const anomalies = overview?.traffic_anomalies.features ?? []
  const verifications = overview?.recent_verifications ?? []
  const weather = overview?.weather
  const atRisk = [...segments.features]
    .filter((f) => f.properties.ai_flood_probability >= 0.5)
    .sort((a, b) => b.properties.ai_flood_probability - a.properties.ai_flood_probability)

  return (
    <div className="flex h-full text-slate-100">
      <aside className="flex w-96 shrink-0 flex-col gap-4 overflow-y-auto bg-slate-900 p-4">
        <header>
          <h1 className="text-lg font-bold">FloodGuard Command Center</h1>
          <p className="text-xs text-slate-400">
            {reports.features.length} active hazards · {atRisk.length} segments at high AI risk
          </p>
          {weather && (
            <p className={`mt-1 text-xs ${overview?.is_raining ? 'text-sky-300' : 'text-slate-400'}`}>
              {overview?.is_raining ? 'Raining' : 'Dry'} · {weather.precipitation_mm_h} mm/h
              {weather.soil_moisture_m3m3 !== null && ` · soil ${weather.soil_moisture_m3m3} m³/m³`} ·{' '}
              {weather.is_stale ? 'stale, ' : ''}
              {minutesAgo(weather.observed_at)}
            </p>
          )}
          {error && <p className="mt-2 rounded bg-red-900/60 p-2 text-xs">{error}</p>}
        </header>

        {needKey && (
          <form
            className="rounded-lg bg-slate-800 p-3"
            onSubmit={(e) => {
              e.preventDefault()
              const k = new FormData(e.currentTarget).get('key')
              if (typeof k === 'string' && k) {
                adminKey.set(k)
                setNeedKey(false)
                void refresh()
              }
            }}
          >
            <label className="mb-1 block text-xs text-slate-400">Admin key</label>
            <input name="key" type="password" className="mb-2 w-full rounded bg-slate-900 px-2 py-1 text-sm" />
            <button className="w-full rounded bg-blue-600 py-1 text-sm font-semibold">Unlock</button>
          </form>
        )}

        {anomalies.length > 0 && (
          <Panel title="Traffic anomaly alerts" accent="border-purple-500">
            {anomalies.map((f) => (
              <ReportRow key={f.properties.report_id} f={f} segments={segments} onClick={() => focus(f)} />
            ))}
          </Panel>
        )}

        <Panel title="Highest AI flood probability" accent="border-red-500">
          {atRisk.length === 0 && <p className="text-xs text-slate-400">No segment above 50%.</p>}
          {atRisk.map((f) => (
            <button
              key={f.properties.segment_id}
              onClick={() => setSelected(f.properties)}
              className="flex w-full justify-between rounded px-2 py-1 text-left text-sm hover:bg-slate-800"
            >
              <span className="truncate">{f.properties.road_name}</span>
              <span className="font-mono">{Math.round(f.properties.ai_flood_probability * 100)}%</span>
            </button>
          ))}
        </Panel>

        <Panel title="Live reports" accent="border-blue-500">
          {reports.features.map((f) => (
            <ReportRow key={f.properties.report_id} f={f} segments={segments} onClick={() => focus(f)} />
          ))}
        </Panel>

        <Panel title="Recent field verifications" accent="border-emerald-500">
          {verifications.slice(0, 8).map((v) => (
            <div key={v.verification_id} className="border-b border-slate-800 py-1 text-xs last:border-0">
              <span className={v.actual_verified_state ? 'text-red-400' : 'text-emerald-400'}>
                {v.actual_verified_state ? 'Flooded' : 'Clear'}
              </span>{' '}
              · segment {v.segment_id} · predicted {v.predicted_risk_score ?? '–'} · {v.verified_by}
              {v.ready_for_training && <span className="text-slate-500"> · queued for training</span>}
            </div>
          ))}
        </Panel>
      </aside>

      <main className="relative flex-1">
        <div ref={mapEl} className="absolute inset-0" />
        {selected && (
          <VerifyPanel
            segment={selected}
            onClose={() => setSelected(null)}
            onSaved={() => {
              setSelected(null)
              void refresh()
            }}
          />
        )}
      </main>
    </div>
  )
}

function Panel({ title, accent, children }: { title: string; accent: string; children: ReactNode }) {
  return (
    <section className={`rounded-lg border-l-4 ${accent} bg-slate-800/50 p-3`}>
      <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">{title}</h2>
      {children}
    </section>
  )
}

function ReportRow({ f, segments, onClick }: { f: Feature<Point, ReportProps>; segments: Segments; onClick: () => void }) {
  const p = f.properties
  const road = segments.features.find((s) => s.properties.segment_id === p.segment_id)?.properties.road_name
  return (
    <button onClick={onClick} className="w-full rounded px-2 py-1 text-left text-sm hover:bg-slate-800">
      <div className="flex justify-between">
        <span className="truncate">{road ?? 'Unmatched location'}</span>
        <span className="text-xs text-slate-400">{minutesAgo(p.last_confirmed_at)}</span>
      </div>
      <div className="text-xs text-slate-400">
        {SEVERITY[p.severity_level]} · {SOURCE_LABEL[p.source_type]} · {Math.round(p.confidence_score)}% ·{' '}
        {p.confirmations_count}✓ {p.denials_count}✗
      </div>
    </button>
  )
}

function VerifyPanel({ segment, onClose, onSaved }: { segment: SegmentProps; onClose: () => void; onSaved: () => void }) {
  const [flooded, setFlooded] = useState<boolean | null>(null)
  const [notes, setNotes] = useState('')
  const [by, setBy] = useState(() => localStorage.getItem('fg.operator') ?? '')
  const [p1, setP1] = useState('')
  const [p24, setP24] = useState('')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (flooded === null) return
    setSaving(true)
    localStorage.setItem('fg.operator', by)
    try {
      await api.fieldVerify({
        segment_id: segment.segment_id,
        precipitation_1h_mm: p1 ? Number(p1) : null,
        precipitation_24h_mm: p24 ? Number(p24) : null,
        actual_verified_state: flooded,
        admin_notes: notes || null,
        verified_by: by || null,
      })
      onSaved()
    } catch (e) {
      setErr((e as Error).message)
      setSaving(false)
    }
  }

  const input = 'w-full rounded bg-slate-800 px-2 py-1 text-sm'
  return (
    <form onSubmit={submit} className="absolute right-4 top-4 w-80 rounded-xl bg-slate-900/95 p-4 shadow-xl">
      <div className="mb-2 flex items-start justify-between">
        <div>
          <h3 className="font-semibold">{segment.road_name}</h3>
          <p className="text-xs text-slate-400">
            AI {Math.round(segment.ai_flood_probability * 100)}% · basin {segment.basin_risk_score} · elev{' '}
            {segment.min_elevation}–{segment.max_elevation} m
          </p>
        </div>
        <button type="button" onClick={onClose} className="text-xl leading-none text-slate-400" aria-label="Close">
          ×
        </button>
      </div>
      <p className="mb-2 text-xs font-semibold uppercase text-slate-400">Field verification</p>
      <div className="mb-3 flex gap-2">
        <button type="button" onClick={() => setFlooded(true)}
          className={`flex-1 rounded py-2 text-sm ${flooded === true ? 'bg-red-600' : 'bg-slate-800'}`}>
          Confirmed flooded
        </button>
        <button type="button" onClick={() => setFlooded(false)}
          className={`flex-1 rounded py-2 text-sm ${flooded === false ? 'bg-emerald-600' : 'bg-slate-800'}`}>
          False alarm
        </button>
      </div>
      <div className="mb-2 grid grid-cols-2 gap-2">
        <input className={input} type="number" min="0" step="0.1" placeholder="Rain 1h mm" value={p1} onChange={(e) => setP1(e.target.value)} />
        <input className={input} type="number" min="0" step="0.1" placeholder="Rain 24h mm" value={p24} onChange={(e) => setP24(e.target.value)} />
      </div>
      <textarea className={`${input} mb-2`} rows={3} placeholder="Notes" value={notes} onChange={(e) => setNotes(e.target.value)} />
      <input className={`${input} mb-3`} placeholder="Operator" maxLength={100} value={by} onChange={(e) => setBy(e.target.value)} />
      {err && <p className="mb-2 text-xs text-red-400">{err}</p>}
      <button disabled={flooded === null || saving} className="w-full rounded bg-blue-600 py-2 text-sm font-semibold disabled:opacity-40">
        {saving ? 'Saving…' : 'Log verification'}
      </button>
    </form>
  )
}
