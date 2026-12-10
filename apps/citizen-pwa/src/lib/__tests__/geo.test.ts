import { describe, expect, it } from 'vitest'
import { formatDistance, haversineM } from '../geo'

describe('formatDistance', () => {
  it('rounds metres, then km with one decimal, then whole km', () => {
    expect(formatDistance(42)).toBe('40 m')
    expect(formatDistance(4230)).toBe('4.2 km')
    expect(formatDistance(38400)).toBe('38 km')
    expect(formatDistance(4230, { m: 'م', km: 'كم' })).toBe('4.2 كم')
  })

  it('handles report pins far from the driver', () => {
    // Misrata to Tripoli: a pin can be placed anywhere, any distance away
    const d = haversineM([15.0925, 32.3754], [13.1913, 32.8872])
    expect(formatDistance(d)).toMatch(/^1\d\d km$/)
  })
})
