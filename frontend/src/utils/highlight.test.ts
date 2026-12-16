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

  it('drops empty, reversed, overlapping, and wholly out-of-range ranges', () => {
    expect(
      splitHighlights('abcdef', [
        { start: 4, end: 6 },
        { start: 2, end: 2 },
        { start: 3, end: 1 },
        { start: 5, end: 6 },
        { start: -1, end: 2 },
        { start: 7, end: 9 },
      ]),
    ).toEqual([
      { text: 'abcd', marked: false },
      { text: 'ef', marked: true },
    ])
  })

  it('returns the whole text when there is nothing to highlight', () => {
    expect(splitHighlights('نص', [])).toEqual([{ text: 'نص', marked: false }])
  })

  it('clamps an end past the text to its length', () => {
    expect(splitHighlights('abcdef', [{ start: 4, end: 99 }])).toEqual([
      { text: 'abcd', marked: false },
      { text: 'ef', marked: true },
    ])
  })

  it('sorts out-of-order ranges and keeps the first of overlapping ones', () => {
    expect(
      splitHighlights('abcdefgh', [
        { start: 5, end: 7 },
        { start: 0, end: 2 },
        { start: 1, end: 6 },
      ]),
    ).toEqual([
      { text: 'ab', marked: true },
      { text: 'cde', marked: false },
      { text: 'fg', marked: true },
      { text: 'h', marked: false },
    ])
  })

  it('uses UTF-16 offsets: an emoji before a highlight counts as two units', () => {
    const text = '😀 تجديد العقد'
    expect(text.indexOf('تجديد')).toBe(3)
    expect(splitHighlights(text, [{ start: 3, end: 8 }])).toEqual([
      { text: '😀 ', marked: false },
      { text: 'تجديد', marked: true },
      { text: ' العقد', marked: false },
    ])
  })

  it('drops a range whose edge would split a surrogate pair', () => {
    expect(splitHighlights('a😀b', [{ start: 2, end: 4 }])).toEqual([{ text: 'a😀b', marked: false }])
    expect(splitHighlights('a😀b', [{ start: 1, end: 3 }])).toEqual([
      { text: 'a', marked: false },
      { text: '😀', marked: true },
      { text: 'b', marked: false },
    ])
  })
})
