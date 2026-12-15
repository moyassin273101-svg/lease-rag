import type { Highlight } from '../ports/search'

export interface Segment {
  readonly text: string
  readonly marked: boolean
}

/**
 * Splits `text` into plain and highlighted pieces at the server's offsets (UTF-16, `end`
 * exclusive). Out-of-range, empty, and overlapping ranges are dropped rather than guessed at.
 * The pieces are rendered as React text nodes: nothing here is ever interpreted as markup.
 */
export function splitHighlights(text: string, highlights: readonly Highlight[]): Segment[] {
  const ranges = highlights
    .filter(
      (range) =>
        Number.isInteger(range.start) &&
        Number.isInteger(range.end) &&
        range.start >= 0 &&
        range.end <= text.length &&
        range.start < range.end,
    )
    .slice()
    .sort((a, b) => a.start - b.start)

  const segments: Segment[] = []
  let cursor = 0
  for (const range of ranges) {
    if (range.start < cursor) {
      continue
    }
    if (range.start > cursor) {
      segments.push({ text: text.slice(cursor, range.start), marked: false })
    }
    segments.push({ text: text.slice(range.start, range.end), marked: true })
    cursor = range.end
  }
  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), marked: false })
  }
  return segments
}
