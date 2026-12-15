import { describe, expect, it } from 'vitest'

import { splitHighlights } from './highlight'

describe('splitHighlights', () => {
  it('splits at the given offsets', () => {
    expect(splitHighlights('abcdef', [{ start: 1, end: 3 }])).toEqual([
      { text: 'a', marked: false },
      { text: 'bc', marked: true },
      { text: 'def', marked: false },
    ])
  })

  it('drops empty, reversed, overlapping, and out-of-range ranges', () => {
    expect(
      splitHighlights('abcdef', [
        { start: 4, end: 6 },
        { start: 2, end: 2 },
        { start: 3, end: 1 },
        { start: 5, end: 6 },
        { start: -1, end: 2 },
        { start: 0, end: 7 },
      ]),
    ).toEqual([
      { text: 'abcd', marked: false },
      { text: 'ef', marked: true },
    ])
  })

  it('returns the whole text when there is nothing to highlight', () => {
    expect(splitHighlights('نص', [])).toEqual([{ text: 'نص', marked: false }])
  })
})
