import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import HazardDrawer from './components/HazardDrawer'
import MapView from './components/MapView'
import ReportSheet from './components/ReportSheet'
import TopBar from './components/TopBar'
import { useGeofenceWarnings } from './hooks/useGeofenceWarnings'
import { useGeolocation } from './hooks/useGeolocation'
import { useHazards } from './hooks/useHazards'
import { useTelemetry } from './hooks/useTelemetry'
import { type KnownSpots, type Severity, type Tier, fetchKnownSpots, submitReport, verifyReport } from './lib/api'
import type { LngLat } from './lib/geo'
import { hazardId, isForecast, warningText } from './lib/hazards'
import { speak, unlockSpeech } from './lib/speech'

const TIER_KEY = 'fg.vehicleTier'
const MUTED_KEY = 'fg.audioMuted'
const KNOWN_KEY = 'fg.showPastFloods'
const KNOWN_REFRESH_MS = 10 * 60 * 1000

function loadTier(): Tier {
  const v = Number(localStorage.getItem(TIER_KEY))
  return v === 2 || v === 3 ? v : 1
}

export default function App() {
  const [tier, setTier] = useState<Tier>(loadTier)
  const [muted, setMuted] = useState(() => localStorage.getItem(MUTED_KEY) === '1')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [reportPin, setReportPin] = useState<LngLat | null>(null)
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const [followToken, setFollowToken] = useState(0)
  const [showKnown, setShowKnown] = useState(() => localStorage.getItem(KNOWN_KEY) === '1')
  const [knownSpots, setKnownSpots] = useState<KnownSpots | null>(null)
  const centerRef = useRef<(() => LngLat) | null>(null)

  const geo = useGeolocation()
  const { data, offlineSince, refresh } = useHazards()
  const hazards = useMemo(() => data?.features ?? [], [data])
  useTelemetry(geo)
  const warning = useGeofenceWarnings(hazards, geo, tier, muted)

  useEffect(() => localStorage.setItem(TIER_KEY, String(tier)), [tier])
  useEffect(() => localStorage.setItem(MUTED_KEY, muted ? '1' : '0'), [muted])
  useEffect(() => localStorage.setItem(KNOWN_KEY, showKnown ? '1' : '0'), [showKnown])

  // Past flood spots: fetched only while the layer is on, refreshed every 10 minutes.
  useEffect(() => {
    if (!showKnown) return
    let live = true
    const load = () =>
      fetchKnownSpots()
        .then((d) => live && setKnownSpots(d))
        .catch(() => undefined) // keep the last copy; the layer is reference only
    void load()
    const id = setInterval(load, KNOWN_REFRESH_MS)
    return () => {
      live = false
      clearInterval(id)
    }
  }, [showKnown])

  // Speech must be started once from a user gesture on iOS before timed warnings can play.
  useEffect(() => {
    const unlock = () => {
      unlockSpeech()
      window.removeEventListener('pointerdown', unlock)
    }
    window.addEventListener('pointerdown', unlock)
    return () => window.removeEventListener('pointerdown', unlock)
  }, [])

  useEffect(() => {
    if (!toast) return
    const id = setTimeout(() => setToast(null), 3500)
    return () => clearTimeout(id)
  }, [toast])

  const selected = useMemo(() => hazards.find((h) => hazardId(h) === selectedId) ?? null, [hazards, selectedId])

  const toggleAudio = () => {
    setMuted((m) => {
      if (m) speak('Audio warnings on.')
      return !m
    })
  }

  const openReport = () => {
    setSelectedId(null)
    setReportPin(geo.position ?? centerRef.current?.() ?? null)
  }

  const sendReport = async (severity: Severity) => {
    if (!reportPin) return
    setBusy(true)
    try {
      await submitReport(reportPin, severity)
      setToast('Thanks! Your report is live for other drivers.')
      setReportPin(null)
      void refresh()
    } catch {
      setToast(navigator.onLine ? 'Report failed. Please try again.' : 'You are offline. Try again when you have signal.')
    } finally {
      setBusy(false)
    }
  }

  const verify = useCallback(
    async (action: 'confirm' | 'deny') => {
      if (!selected || selected.properties.hazard_type !== 'report') return
      setBusy(true)
      try {
        const r = await verifyReport(selected.properties.report_id, action)
        setToast(
          action === 'confirm'
            ? 'Thanks for confirming.'
            : r.is_active === false
              ? 'Thanks. The spot is off the map, and remembered as a flood spot for future storms.'
              : 'Thanks, noted. It leaves the map once others confirm the water is gone.',
        )
        setSelectedId(null)
        void refresh()
      } catch {
        setToast('Could not send. Check your connection.')
      } finally {
        setBusy(false)
      }
    },
    [selected, refresh],
  )

  return (
    <div className="relative h-full w-full overflow-hidden bg-slate-900">
      <MapView
        hazards={hazards}
        tier={tier}
        position={geo.position}
        reportPin={reportPin}
        onReportPinMove={setReportPin}
        onSelect={(id) => !reportPin && setSelectedId(id)}
        followToken={followToken}
        centerRef={centerRef}
        knownSpots={showKnown ? knownSpots : null}
      />

      <TopBar
        tier={tier}
        onTier={setTier}
        isRaining={data ? data.is_raining : null}
        offlineSince={offlineSince}
        gpsError={geo.error}
        hazardCount={hazards.length}
        forecastCount={hazards.filter(isForecast).length}
      />

      {warning && (
        <div
          role="alert"
          className="absolute inset-x-3 top-36 z-10 rounded-2xl bg-red-600 px-4 py-3 text-center font-semibold text-white shadow-xl"
        >
          {warningText(warning)}
        </div>
      )}

      {toast && (
        <div className="absolute inset-x-6 top-36 z-30 rounded-xl bg-slate-900/90 px-4 py-2 text-center text-sm text-white shadow">
          {toast}
        </div>
      )}

      {!reportPin && !selected && (
        <div className="absolute inset-x-3 z-10 flex items-end gap-3" style={{ bottom: 'max(1.25rem, env(safe-area-inset-bottom))' }}>
          <div className="flex flex-col gap-3">
            <button
              onClick={toggleAudio}
              aria-pressed={!muted}
              aria-label={muted ? 'Unmute audio warnings' : 'Mute audio warnings'}
              className={`h-14 w-14 rounded-full text-2xl shadow-lg ${muted ? 'bg-white text-slate-500' : 'bg-emerald-600 text-white'}`}
            >
              {muted ? '🔇' : '🔊'}
            </button>
            <button
              onClick={() => {
                setToast(showKnown ? 'Past flood spots hidden.' : 'Showing past flood spots (teal rings).')
                setShowKnown((v) => !v)
              }}
              aria-pressed={showKnown}
              aria-label={showKnown ? 'Hide past flood spots' : 'Show past flood spots'}
              title="Past flood spots"
              className={`h-14 w-14 rounded-full text-3xl font-bold leading-none shadow-lg ${showKnown ? 'bg-teal-600 text-white' : 'bg-white text-teal-700'}`}
            >
              ◌
            </button>
            <button
              onClick={() => setFollowToken((n) => n + 1)}
              aria-label="Centre on my location"
              className="h-14 w-14 rounded-full bg-white text-2xl text-blue-700 shadow-lg"
            >
              ◎
            </button>
          </div>
          <button
            onClick={openReport}
            className="h-16 flex-1 rounded-full bg-red-600 text-lg font-bold text-white shadow-xl active:bg-red-700"
          >
            Report Flood Here
          </button>
        </div>
      )}

      {reportPin && (
        <ReportSheet
          usingGps={geo.position !== null}
          submitting={busy}
          onSubmit={sendReport}
          onClose={() => setReportPin(null)}
        />
      )}

      {selected && !reportPin && (
        <HazardDrawer hazard={selected} tier={tier} busy={busy} onVerify={verify} onClose={() => setSelectedId(null)} />
      )}
    </div>
  )
}
