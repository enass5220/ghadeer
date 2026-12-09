import { describe, expect, it } from 'vitest'
import { STILL_THERE_FLOOR, stillThere, stillThereNote, stillThereOpacity } from '../stillThere'

describe('still there', () => {
  it('rounds and clamps the percentage', () => {
    expect(stillThere(61.6)).toBe(62)
    expect(stillThere(120)).toBe(100)
    expect(stillThere(-3)).toBe(0)
  })

  it('dims a stale spot but never hides it', () => {
    expect(stillThereOpacity(100)).toBe(1)
    expect(stillThereOpacity(STILL_THERE_FLOOR)).toBeCloseTo(0.45)
    expect(stillThereOpacity(5)).toBeCloseTo(0.45)
    expect(stillThereOpacity(60)).toBeGreaterThan(stillThereOpacity(30))
  })

  it('says a spot at the floor stays until someone clears it', () => {
    expect(stillThereNote(90)).toMatch(/Likely/)
    expect(stillThereNote(STILL_THERE_FLOOR)).toMatch(/until someone says it is gone/)
  })
})
