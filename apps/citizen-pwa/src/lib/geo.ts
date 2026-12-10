export type LngLat = [number, number]

const R = 6371008.8
const toRad = (d: number) => (d * Math.PI) / 180
const toDeg = (r: number) => (r * 180) / Math.PI

/** Great-circle distance in metres. */
export function haversineM(a: LngLat, b: LngLat): number {
  const dLat = toRad(b[1] - a[1])
  const dLon = toRad(b[0] - a[0])
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a[1])) * Math.cos(toRad(b[1])) * Math.sin(dLon / 2) ** 2
  return 2 * R * Math.asin(Math.sqrt(h))
}

/** "350 m" / "4.2 km" / "38 km": how far a report pin is from the driver. */
export function formatDistance(m: number, units = { m: 'm', km: 'km' }): string {
  if (m < 1000) return `${Math.round(m / 10) * 10} ${units.m}`
  return m < 10000 ? `${(m / 1000).toFixed(1)} ${units.km}` : `${Math.round(m / 1000)} ${units.km}`
}

/** Initial bearing from a to b, degrees clockwise from north, 0..360. */
export function bearingDeg(a: LngLat, b: LngLat): number {
  const [l1, p1, l2, p2] = [toRad(a[0]), toRad(a[1]), toRad(b[0]), toRad(b[1])]
  const y = Math.sin(l2 - l1) * Math.cos(p2)
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(l2 - l1)
  return (toDeg(Math.atan2(y, x)) + 360) % 360
}

/** Smallest absolute difference between two bearings, 0..180. */
export function angleDiff(a: number, b: number): number {
  const d = Math.abs(a - b) % 360
  return d > 180 ? 360 - d : d
}

/** Closest point on a polyline to p (local flat-earth projection, fine at road scale). */
export function nearestPointOnLine(p: LngLat, line: LngLat[]): LngLat {
  const kx = Math.cos(toRad(p[1]))
  let best: LngLat = line[0]
  let bestD = Infinity
  for (let i = 0; i < line.length - 1; i++) {
    const [ax, ay] = line[i]
    const [bx, by] = line[i + 1]
    const dx = (bx - ax) * kx
    const dy = by - ay
    const len2 = dx * dx + dy * dy
    const t = len2 === 0 ? 0 : Math.max(0, Math.min(1, ((p[0] - ax) * kx * dx + (p[1] - ay) * dy) / len2))
    const q: LngLat = [ax + (bx - ax) * t, ay + (by - ay) * t]
    const d = haversineM(p, q)
    if (d < bestD) {
      bestD = d
      best = q
    }
  }
  return best
}
