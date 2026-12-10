import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import HazardDrawer from './components/HazardDrawer'
import MapView from './components/MapView'
import ReportSheet from './components/ReportSheet'
import TopBar from './components/TopBar'
import { confirmedText, markAlerted, useConfirmedAlerts } from './hooks/useConfirmedAlerts'
import { useGeofenceWarnings } from './hooks/useGeofenceWarnings'
import { useGeolocation } from './hooks/useGeolocation'
import { useHazards } from './hooks/useHazards'
import { useTelemetry } from './hooks/useTelemetry'
import {
  type KnownSpots,
  type Severity,
  type StreetName,
  type Verdict,
  fetchKnownSpots,
  fetchStreetName,
  sendAiFeedback,
  submitReport,
  verifyReport,
} from './lib/api'
import { type LngLat, haversineM, nearestPointOnLine } from './lib/geo'
import { COLORS, type ColorKey, aiRiskId, hazardId, isForecast, warningText } from './lib/hazards'
import { getLang, setLang, t } from './lib/i18n'
import { enableNotifications, notifySupported } from './lib/notify'
import { speak, unlockSpeech } from './lib/speech'

const MUTED_KEY = 'fg.audioMuted'
const KNOWN_KEY = 'fg.showPastFloods'
const COLORS_KEY = 'fg.colors'
const NOTIFY_KEY = 'fg.notifications'
const KNOWN_REFRESH_MS = 10 * 60 * 1000

function loadColors(): Set<ColorKey> {
  try {
    const saved = JSON.parse(localStorage.getItem(COLORS_KEY) ?? 'null') as ColorKey[] | null
    if (Array.isArray(saved)) return new Set(saved)
  } catch {
    // fall through to all colors
  }
  return new Set(COLORS.map((c) => c.key))
}

export default function App() {
  const [lang, setLangState] = useState(getLang)
  const [colors, setColors] = useState(loadColors)
  const [notifications, setNotifications] = useState(
    () => localStorage.getItem(NOTIFY_KEY) === '1' && notifySupported() && Notification.permission === 'granted',
  )
  const [reportSegment, setReportSegment] = useState<number | null>(null)
  const [focus, setFocus] = useState<{ at: LngLat; token: number } | null>(null)
  // AI-flagged roads this driver said were dry or a wrong alert: hidden for this session.
  const [answeredAi, setAnsweredAi] = useState<ReadonlySet<number>>(new Set())
  const [muted, setMuted] = useState(() => localStorage.getItem(MUTED_KEY) === '1')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [reportPin, setReportPin] = useState<LngLat | null>(null)
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const [followToken, setFollowToken] = useState(0)
  const [showKnown, setShowKnown] = useState(() => localStorage.getItem(KNOWN_KEY) === '1')
  const [knownSpots, setKnownSpots] = useState<KnownSpots | null>(null)
  const [street, setStreet] = useState<{ loading: boolean; name: string | null }>({ loading: false, name: null })
  const centerRef = useRef<(() => LngLat) | null>(null)

  const geo = useGeolocation()
  const { data, offlineSince, aiRisk: allAiRisk, refresh } = useHazards()
  const hazards = useMemo(() => data?.features ?? [], [data])
  const aiRisk = useMemo(
    () => allAiRisk.filter((a) => !answeredAi.has(a.properties.segment_id)),
    [allAiRisk, answeredAi],
  )
  useTelemetry(geo)
  const warning = useGeofenceWarnings(hazards, geo, muted)
  const confirmed = useConfirmedAlerts(allAiRisk, muted, notifications)

  useEffect(() => localStorage.setItem(COLORS_KEY, JSON.stringify([...colors])), [colors])
  useEffect(() => localStorage.setItem(NOTIFY_KEY, notifications ? '1' : '0'), [notifications])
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

  const selected = useMemo(
    () =>
      hazards.find((h) => hazardId(h) === selectedId) ??
      aiRisk.find((a) => aiRiskId(a.properties.segment_id) === selectedId) ??
      null,
    [hazards, aiRisk, selectedId],
  )

  const toggleAudio = () => {
    setMuted((m) => {
      if (m) speak(t('audioOn'))
      return !m
    })
  }

  const toggleColor = (c: ColorKey) =>
    setColors((prev) => {
      const next = new Set(prev)
      if (!next.delete(c)) next.add(c)
      return next
    })

  const toggleNotifications = async () => {
    if (notifications) {
      setNotifications(false)
      setToast(t('notifyOff'))
    } else if (!notifySupported()) {
      setToast(t('notifyUnsupported'))
    } else if (await enableNotifications()) {
      setNotifications(true)
      setToast(t('notifyOn'))
    } else {
      setToast(t('notifyBlocked'))
    }
  }

  const switchLanguage = () => {
    const next = lang === 'ar' ? 'en' : 'ar'
    setLang(next)
    setLangState(next)
  }

  const openReport = () => {
    setSelectedId(null)
    setReportSegment(null)
    setReportPin(geo.position ?? centerRef.current?.() ?? null)
  }

  /** A spot picked anywhere on the map: moves the report pin, or starts a report there. */
  const pickSpot = (p: LngLat) => {
    if (!reportPin) setReportSegment(null)
    setSelectedId(null)
    setReportPin(p)
  }

  // OpenStreetMap street name at the report pin, looked up once the pin settles.
  useEffect(() => {
    if (!reportPin) return
    const ctl = new AbortController()
    setStreet({ loading: true, name: null })
    const id = setTimeout(() => {
      fetchStreetName(reportPin, ctl.signal)
        .then((r: StreetName) => setStreet({ loading: false, name: r.road_name }))
        .catch(() => !ctl.signal.aborted && setStreet({ loading: false, name: null }))
    }, 500)
    return () => {
      clearTimeout(id)
      ctl.abort()
    }
  }, [reportPin])

  const closeReport = () => {
    setReportPin(null)
    setReportSegment(null)
  }

  const sendReport = async (severity: Severity) => {
    if (!reportPin) return
    setBusy(true)
    try {
      const r = await submitReport(reportPin, severity, reportSegment ?? undefined)
      // the driver confirmed this AI road: no "flooding confirmed" pop-up about their own report
      if (reportSegment !== null) markAlerted([aiRiskId(reportSegment)])
      setToast(r.road_name ? t('reportThanksOn', { road: r.road_name }) : t('reportThanks'))
      closeReport()
      void refresh()
    } catch {
      setToast(t(navigator.onLine ? 'reportFailed' : 'offlineRetry'))
    } finally {
      setBusy(false)
    }
  }

  const verify = useCallback(
    async (action: Verdict) => {
      if (!selected) return
      const p = selected.properties
      if (p.hazard_type === 'ai_risk' && action === 'confirm') {
        // "Flooded" on an AI road is a normal flood report, pinned on that road.
        const from = geo.position ?? centerRef.current?.() ?? (selected.geometry.coordinates[0] as LngLat)
        setReportPin(nearestPointOnLine(from, selected.geometry.coordinates as LngLat[]))
        setReportSegment(p.segment_id)
        setSelectedId(null)
        return
      }
      if (p.hazard_type === 'segment_risk') return
      setBusy(true)
      try {
        if (p.hazard_type === 'ai_risk') {
          await sendAiFeedback(p.segment_id, action === 'deny' ? 'deny' : 'dry')
          setAnsweredAi((prev) => new Set(prev).add(p.segment_id))
          setToast(t('thanksAi'))
        } else {
          const r = await verifyReport(p.report_id, action)
          setToast(t(action === 'confirm' ? 'thanksConfirm' : r.is_active === false ? 'thanksOffMap' : 'thanksNoted'))
        }
        setSelectedId(null)
        void refresh()
      } catch {
        setToast(t('sendFailed'))
      } finally {
        setBusy(false)
      }
    },
    [selected, refresh, geo.position],
  )

  const showAlertOnMap = () => {
    const a = confirmed.alert
    if (!a) return
    const coords = a.geometry.coordinates as LngLat[]
    setFocus({ at: coords[Math.floor(coords.length / 2)], token: Date.now() })
    setSelectedId(aiRiskId(a.properties.segment_id))
    confirmed.dismiss()
  }

  return (
    <div className="relative h-full w-full overflow-hidden bg-slate-900">
      <MapView
        hazards={hazards}
        aiRisk={aiRisk}
        colors={colors}
        focus={focus}
        position={geo.position}
        reportPin={reportPin}
        onReportPinMove={setReportPin}
        onMapPick={pickSpot}
        onSelect={(id) => !reportPin && setSelectedId(id)}
        followToken={followToken}
        centerRef={centerRef}
        knownSpots={showKnown ? knownSpots : null}
      />

      <TopBar
        colors={colors}
        onToggleColor={toggleColor}
        notifications={notifications}
        onToggleNotifications={() => void toggleNotifications()}
        onSwitchLanguage={switchLanguage}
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

      {confirmed.alert && (
        <div className="absolute inset-0 z-40 flex items-center justify-center bg-black/50 px-6">
          <div role="alertdialog" aria-labelledby="confirmed-title" className="w-full max-w-sm rounded-3xl bg-white p-5 shadow-2xl">
            <h2 id="confirmed-title" className="mb-2 text-xl font-bold text-red-700">
              ⚠️ {t('confirmedTitle')}
            </h2>
            <p className="mb-5 text-slate-700">{confirmedText(confirmed.alert)}</p>
            <div className="flex gap-3">
              <button onClick={showAlertOnMap} className="min-h-14 flex-1 rounded-2xl bg-red-600 font-bold text-white shadow">
                {t('showOnMap')}
              </button>
              <button onClick={confirmed.dismiss} className="min-h-14 flex-1 rounded-2xl bg-slate-200 font-bold text-slate-800">
                {t('ok')}
              </button>
            </div>
          </div>
        </div>
      )}

      {toast && (
        <div className="absolute inset-x-6 top-36 z-30 rounded-xl bg-slate-900/90 px-4 py-2 text-center text-sm text-white shadow">
          {toast}
        </div>
      )}

      {!reportPin && !selected && (
        // kept left-to-right in Arabic too, so the buttons never cover the map's zoom control
        <div dir="ltr" className="absolute inset-x-3 z-10 flex items-end gap-3" style={{ bottom: 'max(1.25rem, env(safe-area-inset-bottom))' }}>
          <div className="flex flex-col gap-3">
            <button
              onClick={toggleAudio}
              aria-pressed={!muted}
              aria-label={t(muted ? 'unmuteAudio' : 'muteAudio')}
              className={`h-14 w-14 rounded-full text-2xl shadow-lg ${muted ? 'bg-white text-slate-500' : 'bg-emerald-600 text-white'}`}
            >
              {muted ? '🔇' : '🔊'}
            </button>
            <button
              onClick={() => {
                setToast(t(showKnown ? 'pastHidden' : 'pastShown'))
                setShowKnown((v) => !v)
              }}
              aria-pressed={showKnown}
              aria-label={t(showKnown ? 'pastHide' : 'pastShow')}
              title={t('pastFlood')}
              className={`h-14 w-14 rounded-full text-3xl font-bold leading-none shadow-lg ${showKnown ? 'bg-teal-600 text-white' : 'bg-white text-teal-700'}`}
            >
              ◌
            </button>
            <button
              onClick={() => setFollowToken((n) => n + 1)}
              aria-label={t('centre')}
              className="h-14 w-14 rounded-full bg-white text-2xl text-blue-700 shadow-lg"
            >
              ◎
            </button>
          </div>
          <button
            onClick={openReport}
            className="h-16 flex-1 rounded-full bg-red-600 text-lg font-bold text-white shadow-xl active:bg-red-700"
          >
            {t('reportButton')}
          </button>
        </div>
      )}

      {reportPin && (
        <ReportSheet
          usingGps={geo.position !== null}
          onAiRoad={reportSegment !== null}
          distanceM={geo.position ? haversineM(geo.position, reportPin) : null}
          streetName={street.name}
          streetLoading={street.loading}
          submitting={busy}
          onSubmit={sendReport}
          onClose={closeReport}
        />
      )}

      {selected && !reportPin && (
        <HazardDrawer hazard={selected} busy={busy} onVerify={verify} onClose={() => setSelectedId(null)} />
      )}
    </div>
  )
}
