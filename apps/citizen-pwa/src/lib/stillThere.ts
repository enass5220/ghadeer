import { type Map as MLMap, Marker } from 'maplibre-gl'

/**
 * "Still there": how sure we are that a flood spot is still flooded, 0-100 (the report's
 * confidence_score). Floodwater here rarely drains, so time alone only dims a spot down to
 * this floor; it leaves the map only when someone confirms it is gone. Mirrors
 * STILL_THERE_FLOOR in backend/services/scheduler.py.
 */
export const STILL_THERE_FLOOR = 20

export const stillThere = (confidence: number) => Math.round(Math.min(100, Math.max(0, confidence)))

/** Pin opacity: a spot nobody has confirmed lately fades toward 0.45, but never disappears. */
export function stillThereOpacity(confidence: number): number {
  const t = (confidence - STILL_THERE_FLOOR) / (100 - STILL_THERE_FLOOR)
  return 0.45 + 0.55 * Math.min(1, Math.max(0, t))
}

/** One line for drivers and operators about how fresh a spot is. */
export function stillThereNote(confidence: number): string {
  if (confidence >= 60) return 'Likely still flooded.'
  if (confidence > STILL_THERE_FLOOR + 1) return 'Probably still flooded: nobody has confirmed it lately.'
  return 'Not confirmed for days. Water here rarely drains, so it stays on the map until someone says it is gone.'
}

export function stillThereColor(confidence: number): string {
  if (confidence >= 60) return '#dc2626'
  if (confidence > STILL_THERE_FLOOR + 1) return '#ea580c'
  return '#64748b'
}

export interface Badge {
  id: string
  lngLat: [number, number]
  confidence: number
}

/**
 * Small "62%" badges beside flood pins, kept in sync with the hazard data. They are HTML
 * markers because the free OSM raster style carries no glyphs for map text.
 */
export class StillThereBadges {
  private markers = new Map<string, { marker: Marker; el: HTMLButtonElement }>()
  private visible = true

  constructor(
    private map: MLMap,
    private onClick: (id: string) => void,
  ) {}

  set(badges: Badge[]): void {
    const keep = new Set(badges.map((b) => b.id))
    for (const [id, m] of this.markers) {
      if (!keep.has(id)) {
        m.marker.remove()
        this.markers.delete(id)
      }
    }
    for (const b of badges) {
      let m = this.markers.get(b.id)
      if (!m) {
        const el = document.createElement('button')
        el.type = 'button'
        el.style.cssText =
          'border:0;border-radius:9999px;padding:1px 6px;font:700 11px/16px system-ui,sans-serif;' +
          'color:#fff;box-shadow:0 1px 3px rgba(0,0,0,.35);cursor:pointer;white-space:nowrap'
        el.addEventListener('click', (e) => {
          e.stopPropagation()
          this.onClick(b.id)
        })
        const marker = new Marker({ element: el, anchor: 'left', offset: [9, -11] }).setLngLat(b.lngLat)
        if (this.visible) marker.addTo(this.map)
        m = { marker, el }
        this.markers.set(b.id, m)
      }
      m.marker.setLngLat(b.lngLat)
      const pct = stillThere(b.confidence)
      m.el.textContent = `${pct}%`
      m.el.style.background = stillThereColor(b.confidence)
      m.el.style.opacity = String(stillThereOpacity(b.confidence))
      m.el.title = `Still there: ${pct}%`
      m.el.setAttribute('aria-label', `Flood spot, still there ${pct}%`)
    }
  }

  setVisible(visible: boolean): void {
    if (visible === this.visible) return
    this.visible = visible
    for (const { marker } of this.markers.values()) {
      if (visible) marker.addTo(this.map)
      else marker.remove()
    }
  }

  clear(): void {
    for (const { marker } of this.markers.values()) marker.remove()
    this.markers.clear()
  }
}
