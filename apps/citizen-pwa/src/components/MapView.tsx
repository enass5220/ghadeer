import type { FeatureCollection } from 'geojson'
import {
  type GeoJSONSource,
  type MapLayerMouseEvent,
  Map as MLMap,
  Marker,
  NavigationControl,
} from 'maplibre-gl'
import { type RefObject, useEffect, useRef } from 'react'
import type { AiRisk, Hazard, KnownSpots } from '../lib/api'
import type { LngLat } from '../lib/geo'
import {
  COLORS,
  type ColorKey,
  UNCONFIRMED_COLOR,
  aiRiskId,
  colorOf,
  hazardId,
  isForecast,
  isUnconfirmed,
  isUnsafe,
} from '../lib/hazards'
import { t } from '../lib/i18n'
import { DEFAULT_CENTER, osmRasterStyle } from '../lib/mapStyle'
import { type Badge, StillThereBadges, stillThereOpacity } from '../lib/stillThere'

interface Props {
  hazards: Hazard[]
  /** The AI's forecast and live risk per road, drawn as light lines (dashed until confirmed). */
  aiRisk: AiRisk[]
  /** Only these colors are drawn. */
  colors: ReadonlySet<ColorKey>
  position: LngLat | null
  /** When set, a draggable report pin is shown at this location. */
  reportPin: LngLat | null
  onReportPinMove: (p: LngLat) => void
  /**
   * A spot picked on the map for a report: a tap while the report pin is out (moves it, any
   * distance away), or a long-press / right-click at any time (starts a report there).
   */
  onMapPick?: (p: LngLat) => void
  onSelect: (id: string) => void
  followToken: number
  /** Filled with a function returning the current map centre. */
  centerRef?: RefObject<(() => LngLat) | null>
  /** Past flood spots shown as faint reference rings; null hides the layer. */
  knownSpots?: KnownSpots | null
  /** Fly here when the token changes (e.g. "show on map" from an alert). */
  focus?: { at: LngLat; token: number } | null
}

const EMPTY: FeatureCollection = { type: 'FeatureCollection', features: [] }

const HEX: Record<ColorKey, string> = Object.fromEntries(COLORS.map((c) => [c.key, c.color])) as Record<ColorKey, string>

/** Flatten styling decisions into feature properties so the paint expressions stay simple. */
function styled(hazards: Hazard[], aiRisk: AiRisk[], colors: ReadonlySet<ColorKey>): FeatureCollection {
  // A road in the AI layer is drawn there once, not again as a hazard segment.
  const inAi = new Set(aiRisk.map((a) => a.properties.segment_id))
  const shown = hazards.filter(
    (h) =>
      colors.has(colorOf(h.properties)) &&
      !(h.properties.hazard_type === 'segment_risk' && inAi.has(h.properties.segment_id)),
  )
  return {
    type: 'FeatureCollection',
    features: shown.map((h) => {
      const report = h.properties.hazard_type === 'report' ? h.properties : null
      const unconfirmed = report ? isUnconfirmed(report) : isForecast(h)
      return {
        ...h,
        properties: {
          ...h.properties,
          hid: hazardId(h),
          unsafe: isUnsafe(h),
          unconfirmed,
          color: HEX[colorOf(h.properties)],
          // a spot nobody has confirmed lately dims, but stays until someone clears it
          fade: report && !unconfirmed ? stillThereOpacity(report.confidence_score) : 1,
        },
      }
    }),
  }
}

function styledAi(aiRisk: AiRisk[], colors: ReadonlySet<ColorKey>): FeatureCollection {
  return {
    type: 'FeatureCollection',
    features: aiRisk
      .filter((a) => colors.has(colorOf(a.properties)))
      .map((a) => ({
        ...a,
        properties: { ...a.properties, hid: aiRiskId(a.properties.segment_id), color: HEX[colorOf(a.properties)] },
      })),
  }
}

/** "Still there" badges for flood spots someone saw (not unconfirmed machine signals). */
function badges(hazards: Hazard[]): Badge[] {
  return hazards.flatMap((h) =>
    h.properties.hazard_type === 'report' && !isUnconfirmed(h.properties)
      ? [{ id: hazardId(h), lngLat: h.geometry.coordinates as [number, number], confidence: h.properties.confidence_score }]
      : [],
  )
}

export default function MapView({
  hazards,
  aiRisk,
  colors,
  position,
  reportPin,
  onReportPinMove,
  onMapPick,
  onSelect,
  followToken,
  centerRef,
  knownSpots = null,
  focus = null,
}: Props) {
  const el = useRef<HTMLDivElement>(null)
  const map = useRef<MLMap | null>(null)
  const ready = useRef(false)
  const pin = useRef<Marker | null>(null)
  const centeredOnce = useRef(false)
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect
  const onPinMoveRef = useRef(onReportPinMove)
  onPinMoveRef.current = onReportPinMove
  const onPickRef = useRef(onMapPick)
  onPickRef.current = onMapPick
  const reportingRef = useRef(reportPin !== null)
  reportingRef.current = reportPin !== null
  const latestData = useRef<FeatureCollection>(EMPTY)
  const latestAi = useRef<FeatureCollection>(EMPTY)
  const latestBadges = useRef<Badge[]>([])
  const badgeLayer = useRef<StillThereBadges | null>(null)
  const latestKnown = useRef<FeatureCollection>(EMPTY)

  useEffect(() => {
    if (!el.current) return
    const m = new MLMap({
      container: el.current,
      style: osmRasterStyle,
      center: DEFAULT_CENTER,
      zoom: 14,
      attributionControl: { compact: true },
    })
    m.addControl(new NavigationControl({ showCompass: false }), 'bottom-right')

    let raf = 0
    m.on('load', () => {
      m.addSource('hazards', { type: 'geojson', data: latestData.current })
      m.addSource('me', { type: 'geojson', data: EMPTY })
      m.addSource('known', { type: 'geojson', data: latestKnown.current })
      m.addSource('ai', { type: 'geojson', data: latestAi.current })

      // Past flood spots (optional): faint teal rings under everything else, for reference only.
      m.addLayer({
        id: 'known-spots',
        type: 'circle',
        source: 'known',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 4, 16, 11],
          'circle-color': '#5eead4',
          'circle-opacity': 0.15,
          'circle-stroke-color': '#0d9488',
          'circle-stroke-width': 2,
          'circle-stroke-opacity': 0.8,
        },
      })

      // Flood-prone road segments (shown while raining, offline in a storm, or forecast).
      m.addLayer({
        id: 'segments',
        type: 'line',
        source: 'hazards',
        filter: ['==', ['get', 'hazard_type'], 'segment_risk'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        // Light enough that the road and its name stay readable underneath.
        paint: { 'line-color': ['get', 'color'], 'line-width': 7, 'line-opacity': 0.4, 'line-dasharray': [1.5, 1] },
      })
      // AI risk (forecast and now): yellow / orange / red by risk, dashed until people confirm water.
      m.addLayer({
        id: 'ai-risk',
        type: 'line',
        source: 'ai',
        filter: ['!', ['get', 'confirmed']],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': ['get', 'color'], 'line-width': 6, 'line-opacity': 0.4, 'line-dasharray': [1.5, 1] },
      })
      m.addLayer({
        id: 'ai-risk-confirmed',
        type: 'line',
        source: 'ai',
        filter: ['get', 'confirmed'],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': ['get', 'color'], 'line-width': 9, 'line-opacity': 0.55 },
      })
      // Pulsing halo behind unconfirmed (traffic anomaly / AI) pins.
      m.addLayer({
        id: 'pulse',
        type: 'circle',
        source: 'hazards',
        filter: ['all', ['==', ['get', 'hazard_type'], 'report'], ['get', 'unconfirmed']],
        paint: { 'circle-color': UNCONFIRMED_COLOR, 'circle-radius': 14, 'circle-opacity': 0.35, 'circle-blur': 0.4 },
      })
      m.addLayer({
        id: 'pins',
        type: 'circle',
        source: 'hazards',
        filter: ['==', ['get', 'hazard_type'], 'report'],
        paint: {
          'circle-color': ['get', 'color'],
          // Hazards beyond the vehicle's clearance are big and solid; passable ones recede.
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, ['case', ['get', 'unsafe'], 6, 4], 16, ['case', ['get', 'unsafe'], 15, 9]],
          // semi-transparent so the road under a pin stays visible; the white ring keeps it findable
          'circle-opacity': ['*', ['get', 'fade'], ['case', ['get', 'unsafe'], 0.7, 0.4]],
          'circle-stroke-width': ['case', ['get', 'unsafe'], 3, 1.5],
          'circle-stroke-color': ['case', ['get', 'unsafe'], '#ffffff', '#e2e8f0'],
        },
      })
      m.addLayer({
        id: 'me-accuracy',
        type: 'circle',
        source: 'me',
        paint: { 'circle-radius': 16, 'circle-color': '#3b82f6', 'circle-opacity': 0.2 },
      })
      m.addLayer({
        id: 'me',
        type: 'circle',
        source: 'me',
        paint: { 'circle-radius': 7, 'circle-color': '#2563eb', 'circle-stroke-width': 3, 'circle-stroke-color': '#fff' },
      })

      const select = (e: MapLayerMouseEvent) => {
        const hid = e.features?.[0]?.properties?.hid
        if (typeof hid === 'string') onSelectRef.current(hid)
      }
      for (const layer of ['pins', 'segments', 'ai-risk', 'ai-risk-confirmed']) {
        m.on('click', layer, select)
        m.on('mouseenter', layer, () => (m.getCanvas().style.cursor = 'pointer'))
        m.on('mouseleave', layer, () => (m.getCanvas().style.cursor = ''))
      }

      // Report anywhere: no distance limit from the driver's own position.
      let lastPickAt = 0
      const pick = (ll: { lng: number; lat: number }) => {
        lastPickAt = Date.now()
        onPickRef.current?.([ll.lng, ll.lat])
      }
      m.on('click', (e) => {
        if (reportingRef.current) pick(e.lngLat)
      })
      m.on('contextmenu', (e) => {
        // Android also fires contextmenu after our own long-press: count it once.
        if (Date.now() - lastPickAt > 1000) pick(e.lngLat)
      })
      let pressTimer: ReturnType<typeof setTimeout> | undefined
      let pressStart: { x: number; y: number } | null = null
      const cancelPress = () => {
        clearTimeout(pressTimer)
        pressTimer = undefined
        pressStart = null
      }
      m.on('touchstart', (e) => {
        cancelPress()
        if (e.originalEvent.touches.length !== 1) return
        pressStart = e.point
        const at = e.lngLat
        pressTimer = setTimeout(() => {
          pressTimer = undefined
          navigator.vibrate?.(30)
          pick(at)
        }, 550)
      })
      m.on('touchmove', (e) => {
        if (pressStart && Math.hypot(e.point.x - pressStart.x, e.point.y - pressStart.y) > 10) cancelPress()
      })
      m.on('touchend', cancelPress)
      m.on('touchcancel', cancelPress)
      m.on('movestart', cancelPress)

      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      if (!reduced) {
        let last = 0
        const tick = (t: number) => {
          raf = requestAnimationFrame(tick)
          if (t - last < 50) return // ~20 fps is plenty
          last = t
          const phase = (t % 1600) / 1600
          m.setPaintProperty('pulse', 'circle-radius', 10 + phase * 18)
          m.setPaintProperty('pulse', 'circle-opacity', 0.5 * (1 - phase))
        }
        raf = requestAnimationFrame(tick)
      }
      ready.current = true
      ;(m.getSource('hazards') as GeoJSONSource).setData(latestData.current)
      ;(m.getSource('known') as GeoJSONSource).setData(latestKnown.current)
      ;(m.getSource('ai') as GeoJSONSource).setData(latestAi.current)
      badgeLayer.current = new StillThereBadges(m, (id) => onSelectRef.current(id))
      badgeLayer.current.set(latestBadges.current)
    })
    map.current = m
    if (centerRef) centerRef.current = () => m.getCenter().toArray() as LngLat
    return () => {
      cancelAnimationFrame(raf)
      ready.current = false
      badgeLayer.current?.clear()
      badgeLayer.current = null
      m.remove()
    }
  }, [])

  // Hazard and AI risk data, filtered to the chosen colors
  useEffect(() => {
    latestData.current = styled(hazards, aiRisk, colors)
    latestAi.current = styledAi(aiRisk, colors)
    const shown = new Set(latestData.current.features.map((f) => f.properties?.hid))
    latestBadges.current = badges(hazards).filter((b) => shown.has(b.id))
    if (ready.current) {
      ;(map.current?.getSource('hazards') as GeoJSONSource).setData(latestData.current)
      ;(map.current?.getSource('ai') as GeoJSONSource).setData(latestAi.current)
    }
    badgeLayer.current?.set(latestBadges.current)
  }, [hazards, aiRisk, colors])

  // "Show on map"
  useEffect(() => {
    if (focus) map.current?.easeTo({ center: focus.at, zoom: Math.max(15, map.current.getZoom()) })
  }, [focus])

  // Past flood spots layer
  useEffect(() => {
    latestKnown.current = knownSpots ?? EMPTY
    if (ready.current) (map.current?.getSource('known') as GeoJSONSource | undefined)?.setData(latestKnown.current)
  }, [knownSpots])

  // Driver position; centre on the first fix
  useEffect(() => {
    const m = map.current
    if (!m || !position) return
    const src = m.getSource('me') as GeoJSONSource | undefined
    src?.setData({ type: 'Feature', geometry: { type: 'Point', coordinates: position }, properties: {} })
    if (!centeredOnce.current && ready.current) {
      centeredOnce.current = true
      m.jumpTo({ center: position, zoom: 15 })
    }
  }, [position])

  // "Locate me" button
  useEffect(() => {
    if (followToken && position) map.current?.easeTo({ center: position, zoom: Math.max(15, map.current.getZoom()) })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [followToken])

  // Draggable report pin
  useEffect(() => {
    const m = map.current
    if (!m) return
    if (!reportPin) {
      pin.current?.remove()
      pin.current = null
      return
    }
    if (!pin.current) {
      pin.current = new Marker({ color: '#dc2626', draggable: true, scale: 1.3 }).setLngLat(reportPin).addTo(m)
      pin.current.on('dragend', () => {
        const ll = pin.current!.getLngLat()
        onPinMoveRef.current([ll.lng, ll.lat])
      })
      // Keep the pin visible above the bottom sheet.
      m.easeTo({ center: reportPin, padding: { bottom: 320, top: 0, left: 0, right: 0 } })
    } else {
      pin.current.setLngLat(reportPin)
    }
  }, [reportPin])

  // Sized with h-full/w-full: maplibre-gl.css sets position: relative on the map element,
  // which would cancel an "absolute inset-0" layout and collapse it to zero height.
  return <div ref={el} className="h-full w-full" aria-label={t('mapLabel')} />
}

