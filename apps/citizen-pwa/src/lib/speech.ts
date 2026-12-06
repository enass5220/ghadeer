/** Hands-free alerts via the browser's built-in Web Speech API (free, offline-capable). */
export function speak(text: string): void {
  if (!('speechSynthesis' in window)) return
  const u = new SpeechSynthesisUtterance(text)
  u.rate = 1.0
  u.pitch = 1.0
  window.speechSynthesis.cancel()
  window.speechSynthesis.speak(u)
}

const SEVERITY_WORDS = ['', 'shallow water', 'curb-high water', 'impassable flooding'] as const

export function hazardAnnouncement(severity: 1 | 2 | 3, distanceM: number): string {
  const rounded = Math.max(50, Math.round(distanceM / 50) * 50)
  return `Caution. ${SEVERITY_WORDS[severity]} reported ${rounded} metres ahead.`
}

export function segmentAnnouncement(roadName: string | null, distanceM: number): string {
  const rounded = Math.max(50, Math.round(distanceM / 50) * 50)
  const road = roadName ? `on ${roadName} ` : ''
  return `Warning. Flood-prone road ${road}${rounded} metres ahead. Avoid if possible.`
}
