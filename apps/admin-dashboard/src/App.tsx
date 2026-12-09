import { useCallback, useState } from 'react'
import AccessGate from './components/AccessGate'
import CommandMap, { type FocusRequest, type LayerKey, type Layers, type Selection } from './components/CommandMap'
import Sidebar, { type Tab, type VerifyTarget } from './components/Sidebar'
import StatsBar from './components/StatsBar'
import VerifyModal from './components/VerifyModal'
import { useCommandData } from './hooks/useCommandData'
import { type ReportProps, type SegmentProps, UnauthorizedError, adminKey, api } from './lib/api'
import { forecastLine, pct, retrainSummary, validForecast } from './lib/format'

export default function App() {
  const [unlocked, setUnlocked] = useState(() => adminKey.get() !== '')
  const [gateNotice, setGateNotice] = useState<string | null>(null)

  const lock = useCallback((notice: string | null = null) => {
    adminKey.clear()
    setGateNotice(notice)
    setUnlocked(false)
  }, [])

  if (!unlocked) return <AccessGate notice={gateNotice} onUnlock={() => setUnlocked(true)} />
  return <CommandCenter onLock={lock} />
}

function CommandCenter({ onLock }: { onLock: (notice?: string | null) => void }) {
  const onUnauthorized = useCallback(() => onLock('Your access key is no longer accepted.'), [onLock])
  const { overview, segments, error, refresh } = useCommandData(onUnauthorized)

  const [layers, setLayers] = useState<Layers>({ reports: true, anomalies: true, forecast: true, ai: false, basins: true, known: true })
  const [tab, setTab] = useState<Tab>('checks')
  const [verifyTarget, setVerifyTarget] = useState<VerifyTarget | null>(null)
  const [selectedSegmentId, setSelectedSegmentId] = useState<{ id: number; reportId?: string } | null>(null)
  const [highlightReportId, setHighlightReportId] = useState<string | null>(null)
  const [focus, setFocus] = useState<FocusRequest | null>(null)
  const [historyVersion, setHistoryVersion] = useState(0)
  const [retraining, setRetraining] = useState(false)
  const [refreshingForecast, setRefreshingForecast] = useState(false)
  const [toast, setToast] = useState<{ text: string; tone: 'ok' | 'error' } | null>(null)

  // sticky: stays until closed (for results worth reading, like a retrain summary).
  const notify = (text: string, tone: 'ok' | 'error' = 'ok', sticky = false) => {
    const t = { text, tone }
    setToast(t)
    if (!sticky) setTimeout(() => setToast((cur) => (cur === t ? null : cur)), 6000)
  }

  const handleError = (e: unknown) => {
    if (e instanceof UnauthorizedError) onUnauthorized()
    else notify((e as Error).message, 'error')
  }

  const segmentById = (id: number) => segments?.features.find((f) => f.properties.segment_id === id)

  const locateSegment = (id: number) => {
    const f = segmentById(id)
    if (f) setFocus({ token: Date.now(), coordinates: f.geometry.coordinates as [number, number][] })
  }

  const locateReport = (r: ReportProps, coords: [number, number]) => {
    setHighlightReportId(r.report_id)
    setFocus({ token: Date.now(), coordinates: [coords] })
  }

  const onMapSelect = (s: Selection) => {
    if (s.kind === 'report') {
      setSelectedSegmentId(null)
      setTab('reports')
      setHighlightReportId(s.reportId)
    } else {
      setSelectedSegmentId({ id: s.segmentId, reportId: s.reportId })
    }
  }

  const forceClose = async (reportId: string) => {
    try {
      await api.closeReport(reportId)
      notify('Spot removed from the map. Its road is remembered as a known flood spot.')
      await refresh()
    } catch (e) {
      handleError(e)
    }
  }

  const quickVerify = async (segment: SegmentProps, flooded: boolean) => {
    try {
      await api.fieldVerify({
        segment_id: segment.segment_id,
        actual_verified_state: flooded,
        verified_by: localStorage.getItem('fg.operator')?.trim() || null,
      })
      notify(
        flooded
          ? `${segment.road_name ?? 'Road'} logged as flooded. Drivers are now warned.`
          : `${segment.road_name ?? 'Road'} logged as clear.`,
      )
      setHistoryVersion((v) => v + 1)
      await refresh()
    } catch (e) {
      handleError(e)
    }
  }

  const [quickSaving, setQuickSaving] = useState(false)
  const quickFromMap = async (segment: SegmentProps, flooded: boolean) => {
    setQuickSaving(true)
    try {
      await quickVerify(segment, flooded)
      setSelectedSegmentId(null)
    } finally {
      setQuickSaving(false)
    }
  }

  const refreshForecast = async () => {
    setRefreshingForecast(true)
    try {
      const f = await api.refreshForecast()
      notify(forecastLine(f))
      await refresh()
    } catch (e) {
      handleError(e)
    } finally {
      setRefreshingForecast(false)
    }
  }

  const retrain = async () => {
    setRetraining(true)
    try {
      const r = await api.retrain()
      notify(retrainSummary(r.model, r.segments_rescored), 'ok', true)
      await refresh()
    } catch (e) {
      if (e instanceof UnauthorizedError) onUnauthorized()
      else notify(`Retraining failed: ${(e as Error).message}`, 'error', true)
    } finally {
      setRetraining(false)
    }
  }

  const selected = selectedSegmentId ? segmentById(selectedSegmentId.id)?.properties : undefined

  return (
    <div className="flex h-full flex-col bg-slate-950 text-slate-100">
      <StatsBar overview={overview} retraining={retraining} onRetrain={retrain} onLogout={() => onLock()} />
      {error && <div className="bg-red-900/70 px-4 py-1.5 text-sm">{error}</div>}

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <main className="relative h-[55vh] shrink-0 lg:h-auto lg:w-[65%]">
          <CommandMap
            overview={overview}
            segments={segments}
            layers={layers}
            onToggle={(k: LayerKey) => setLayers((l) => ({ ...l, [k]: !l[k] }))}
            onSelect={onMapSelect}
            focus={focus}
          />
          {selected && (
            <div className="absolute bottom-4 left-4 right-4 z-10 rounded-xl bg-slate-900/95 p-4 shadow-xl sm:right-auto sm:w-80">
              <div className="mb-1 flex items-start justify-between">
                <h3 className="font-semibold">{selected.road_name ?? `Segment ${selected.segment_id}`}</h3>
                <button onClick={() => setSelectedSegmentId(null)} className="text-xl leading-none text-slate-400" aria-label="Close">
                  ×
                </button>
              </div>
              {(selected.known_flood_count ?? 0) > 0 && (
                <p className="mb-1 text-xs font-medium text-cyan-300">
                  Known flood spot · flooded {selected.known_flood_count}× before
                </p>
              )}
              <p className="mb-3 text-xs text-slate-400">
                AI now {pct(selected.ai_flood_probability)} · forecast {pct(validForecast(selected))} · basin {Math.round(selected.basin_risk_score)} · elevation{' '}
                {selected.min_elevation ?? '?'}–{selected.max_elevation ?? '?'} m
                {selectedSegmentId?.reportId && ' · unconfirmed traffic anomaly'}
              </p>
              <div className="grid grid-cols-2 gap-2">
                <button
                  disabled={quickSaving}
                  onClick={() => void quickFromMap(selected, true)}
                  className="rounded-lg bg-red-600 py-2 text-sm font-bold hover:bg-red-500 disabled:opacity-50"
                >
                  Flooded now
                </button>
                <button
                  disabled={quickSaving}
                  onClick={() => void quickFromMap(selected, false)}
                  className="rounded-lg bg-emerald-600 py-2 text-sm font-bold hover:bg-emerald-500 disabled:opacity-50"
                >
                  Clear
                </button>
              </div>
              <button
                onClick={() =>
                  setVerifyTarget({
                    segment: selected,
                    reportId: selectedSegmentId?.reportId,
                    context: selectedSegmentId?.reportId ? 'Traffic anomaly' : 'Map',
                  })
                }
                className="mt-2 w-full rounded-lg py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
              >
                Add notes / depth…
              </button>
            </div>
          )}
        </main>
        <div className="min-h-0 flex-1 border-slate-800 lg:w-[35%] lg:border-l">
          <Sidebar
            tab={tab}
            onTab={setTab}
            overview={overview}
            segments={segments}
            highlightReportId={highlightReportId}
            historyVersion={historyVersion}
            onVerify={setVerifyTarget}
            onLocateSegment={locateSegment}
            onLocateReport={locateReport}
            onForceClose={forceClose}
            onQuickVerify={quickVerify}
            onRefreshForecast={refreshForecast}
            refreshingForecast={refreshingForecast}
          />
        </div>
      </div>

      {verifyTarget && (
        <VerifyModal
          target={verifyTarget}
          weather={overview?.weather ?? null}
          onClose={() => setVerifyTarget(null)}
          onDone={async (flooded) => {
            setVerifyTarget(null)
            setSelectedSegmentId(null)
            notify(flooded ? 'Logged as flooded. Drivers are warned on this road.' : 'Logged as clear. Reports on this road closed.')
            setHistoryVersion((v) => v + 1)
            await refresh()
          }}
        />
      )}

      {toast && (
        <div
          role="status"
          className={`fixed bottom-4 left-1/2 z-50 max-w-md -translate-x-1/2 rounded-xl px-4 py-3 text-sm shadow-xl ${
            toast.tone === 'ok' ? 'bg-emerald-700 text-white' : 'bg-red-700 text-white'
          }`}
        >
          <div className="flex items-start gap-3">
            <span className="whitespace-pre-line">{toast.text}</span>
            <button onClick={() => setToast(null)} className="-mr-1 shrink-0 text-white/70 hover:text-white" aria-label="Close">
              ✕
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
